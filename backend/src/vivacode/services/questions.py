"""Question generation enqueue and background job (M6/M7)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import delete, exists, func, select, update
from sqlalchemy.orm import Session

from vivacode.ai.prompts import Prompt, load_prompt
from vivacode.ai.redaction import redact_hotspot_payload, redact_source_content
from vivacode.ai.router import get_router
from vivacode.analysis.blame import decode_line_emails
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.jobs import JobContext, JobFailure, JobHandler
from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Assignment,
    Authorship,
    Course,
    FunctionUnit,
    GitAlias,
    HotSpot,
    Job,
    Question,
    Repository,
    RepositoryFile,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.questions.generator import GeneratedQuestionResult, generate_question_pool
from vivacode.questions.validator import QuestionValidationContext, SourceFile
from vivacode.schemas.common import Job as JobOut
from vivacode.services.courses import NOT_OPENED_STATES, require_course_access
from vivacode.services.jobs import enqueue_job, job_to_schema


@dataclass(frozen=True)
class StudentQuestionSources:
    repository_ids: tuple[uuid.UUID, ...]
    team_ids: tuple[uuid.UUID, ...]
    hotspots: list[tuple[HotSpot, FunctionUnit]]
    hotspot_payload: list[dict[str, Any]]
    validation_context: QuestionValidationContext
    original_files: dict[str, str] = field(default_factory=dict)
    author_names: tuple[str, ...] = ()


def enqueue_question_generation(
    session: Session,
    user: Any,
    assignment_id: uuid.UUID,
) -> JobOut:
    """Start at most one generation job for an assignment; repeated calls are safe."""
    assignment = session.scalar(
        select(Assignment).where(Assignment.id == assignment_id).with_for_update()
    )
    if assignment is None:
        raise AppError("not_found", "Not found.")
    course, _ = require_course_access(
        session,
        user,
        session.get(Course, assignment.course_id),
        "read",
    )
    if assignment.vivas_opened_at is not None:
        raise AppError("conflict", "Questions cannot be generated after vivas are opened.")

    existing = session.scalar(
        select(Job)
        .where(Job.type == "generate", Job.target_id == assignment.id)
        .order_by(Job.created_at.desc(), Job.id.desc())
        .limit(1)
        .with_for_update()
    )
    if existing is not None:
        if existing.status == "failed":
            raise AppError("conflict", "Retry the failed generation job instead.")
        result = job_to_schema(existing)
        session.rollback()
        return result

    # A student's own pool regeneration (target: their TeamMember row) would
    # race this job over the same questions.
    regenerating = session.scalar(
        select(
            exists().where(
                Job.type == "generate",
                Job.status.in_(("queued", "running")),
                Job.target_id.in_(
                    select(TeamMember.id).where(TeamMember.assignment_id == assignment.id)
                ),
            )
        )
    )
    if regenerating:
        raise AppError(
            "conflict", "A student's questions are being regenerated. Try again when it finishes."
        )

    job = enqueue_job(
        session,
        job_type="generate",
        target_id=assignment.id,
        course_id=course.id,
    )
    session.commit()
    session.refresh(job)
    return job_to_schema(job)


def _students_for_assignment(session: Session, assignment_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        session.scalars(
            select(TeamMember.user_id)
            .where(TeamMember.assignment_id == assignment_id)
            .order_by(TeamMember.user_id.asc())
        ).all()
    )


def _student_repositories(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> tuple[tuple[uuid.UUID, ...], tuple[uuid.UUID, ...]]:
    """The student's teams for the assignment, and those teams' repositories."""
    membership_rows = session.execute(
        select(Team.id, Repository.id)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .outerjoin(Repository, Repository.team_id == Team.id)
        .where(Team.assignment_id == assignment_id, TeamMember.user_id == student_id)
        .order_by(Team.id.asc())
    ).all()
    repository_ids = tuple(repo_id for _, repo_id in membership_rows if repo_id is not None)
    team_ids = tuple(team_id for team_id, _ in membership_rows)
    return team_ids, repository_ids


def _student_hotspots(
    session: Session,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
    repository_ids: tuple[uuid.UUID, ...],
) -> list[tuple[HotSpot, FunctionUnit]]:
    return [
        (hotspot, unit)
        for hotspot, unit in session.execute(
            select(HotSpot, FunctionUnit)
            .join(FunctionUnit, FunctionUnit.id == HotSpot.function_id)
            .join(Repository, Repository.id == FunctionUnit.repository_id)
            .join(Team, Team.id == Repository.team_id)
            .where(
                Team.assignment_id == assignment_id,
                HotSpot.user_id == student_id,
                Repository.id.in_(repository_ids),
            )
            .order_by(Repository.id.asc(), HotSpot.rank.asc(), FunctionUnit.file_path.asc())
        )
    ]


def _analysed_files(
    session: Session, repository_ids: tuple[uuid.UUID, ...]
) -> list[RepositoryFile]:
    return list(
        session.scalars(
            select(RepositoryFile).where(
                RepositoryFile.repository_id.in_(repository_ids),
                RepositoryFile.skip_reason.is_(None),
            )
        ).all()
    )


def _validation_context(
    session: Session,
    student_id: uuid.UUID,
    *,
    team_ids: tuple[uuid.UUID, ...],
    repository_ids: tuple[uuid.UUID, ...],
    hotspots: list[tuple[HotSpot, FunctionUnit]],
    files: dict[str, SourceFile],
) -> QuestionValidationContext:
    """What the validator checks a question against: the files, and which lines count as
    the student's (M7)."""
    student_emails = frozenset(
        email.casefold()
        for email in session.scalars(
            select(GitAlias.git_email).where(
                GitAlias.team_id.in_(team_ids),
                GitAlias.user_id == student_id,
                GitAlias.ignored.is_(False),
            )
        ).all()
    )
    claimed_ranges: dict[str, list[tuple[int, int]]] = {}
    claimed_units = session.execute(
        select(FunctionUnit.file_path, FunctionUnit.start_line, FunctionUnit.end_line)
        .join(Authorship, Authorship.function_id == FunctionUnit.id)
        .where(
            FunctionUnit.repository_id.in_(repository_ids),
            Authorship.user_id == student_id,
            Authorship.claimed.is_(True),
        )
    ).all()
    for file_path, start_line, end_line in claimed_units:
        claimed_ranges.setdefault(file_path, []).append((start_line, end_line))

    shared_ranges: dict[str, list[tuple[int, int]]] = {}
    for hotspot, unit in hotspots:
        if isinstance(hotspot.signals, dict) and hotspot.signals.get("shared"):
            shared_ranges.setdefault(unit.file_path, []).append((unit.start_line, unit.end_line))

    has_low_contribution_flag = bool(
        session.scalar(
            select(
                exists().where(
                    AnalysisFlag.repository_id.in_(repository_ids),
                    AnalysisFlag.user_id == student_id,
                    AnalysisFlag.type == "low_contribution",
                    # Only the picker's flag (<4 candidates even after fallback)
                    # or a shared-fallback hot spot lowers the threshold (M5);
                    # the job's own flag says nothing about ownership.
                    AnalysisFlag.source == "analysis",
                )
            )
        )
    )
    return QuestionValidationContext(
        files=files,
        student_emails=student_emails,
        claimed_ranges={path: tuple(ranges) for path, ranges in claimed_ranges.items()},
        shared_ranges={path: tuple(ranges) for path, ranges in shared_ranges.items()},
        low_contribution=has_low_contribution_flag,
    )


def staff_validation_context(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> QuestionValidationContext:
    """What a question written or edited by staff is checked against (M7, S8).

    Unlike `student_sources()`, the files are not redacted, because nothing here goes to
    an AI provider, and a student with no hot spots still has their files: they are the
    one who most needs questions written by hand (M5).
    """
    team_ids, repository_ids = _student_repositories(session, assignment_id, student_id)
    if not repository_ids:
        return QuestionValidationContext({}, frozenset(), {})
    return _validation_context(
        session,
        student_id,
        team_ids=team_ids,
        repository_ids=repository_ids,
        hotspots=_student_hotspots(session, assignment_id, student_id, repository_ids),
        files={
            row.file_path: SourceFile(
                content=row.content, line_emails=tuple(decode_line_emails(row.line_emails))
            )
            for row in _analysed_files(session, repository_ids)
            if row.content is not None
        },
    )


def student_sources(
    session: Session,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
) -> StudentQuestionSources | None:
    team_ids, repository_ids = _student_repositories(session, assignment_id, student_id)
    if not repository_ids:
        return None

    hotspots = _student_hotspots(session, assignment_id, student_id, repository_ids)
    if not hotspots:
        return StudentQuestionSources(
            repository_ids=repository_ids,
            team_ids=team_ids,
            hotspots=[],
            hotspot_payload=[],
            validation_context=QuestionValidationContext({}, frozenset(), {}),
        )

    files = _analysed_files(session, repository_ids)
    files_by_key = {(row.repository_id, row.file_path): row for row in files}
    hotspot_payload: list[dict[str, Any]] = []
    for _, unit in hotspots:
        source_file = files_by_key.get((unit.repository_id, unit.file_path))
        if source_file is None or source_file.content is None:
            continue
        lines = source_file.content.splitlines()
        if unit.start_line < 1 or unit.end_line > len(lines):
            continue
        hotspot_payload.append(
            {
                "file_path": unit.file_path,
                "name": unit.name,
                "start_line": unit.start_line,
                "end_line": unit.end_line,
                # Numbered, so a question about part of a hot spot (a function
                # inside a 30-line block of a language without a parser) can
                # copy its line numbers instead of counting them.
                "lines": {
                    str(number): lines[number - 1]
                    for number in range(unit.start_line, unit.end_line + 1)
                },
            }
        )
    author_names: list[str] = []
    if hotspot_payload:
        git_rows = session.execute(
            select(GitAlias.git_name, GitAlias.git_email).where(GitAlias.team_id.in_(team_ids))
        ).all()
        member_rows = session.execute(
            select(User.display_name, User.email)
            .join(TeamMember, TeamMember.user_id == User.id)
            .where(TeamMember.team_id.in_(team_ids))
        ).all()
        author_names = [value for pair in (*git_rows, *member_rows) for value in pair if value]
        hotspot_payload = redact_hotspot_payload(hotspot_payload, author_names=author_names)
    if not hotspot_payload:
        return StudentQuestionSources(
            repository_ids=repository_ids,
            team_ids=team_ids,
            hotspots=hotspots,
            hotspot_payload=[],
            validation_context=QuestionValidationContext({}, frozenset(), {}),
        )

    original_files = {row.file_path: row.content for row in files if row.content is not None}
    source_files = {
        row.file_path: SourceFile(
            content=redact_source_content(row.content, author_names=author_names),
            line_emails=tuple(decode_line_emails(row.line_emails)),
        )
        for row in files
        if row.content is not None
    }
    context = _validation_context(
        session,
        student_id,
        team_ids=team_ids,
        repository_ids=repository_ids,
        hotspots=hotspots,
        files=source_files,
    )
    return StudentQuestionSources(
        repository_ids=repository_ids,
        team_ids=team_ids,
        hotspots=hotspots,
        hotspot_payload=hotspot_payload,
        validation_context=context,
        original_files=original_files,
        author_names=tuple(author_names),
    )


def hotspot_id_for_question(
    question: Any,
    hotspots: list[tuple[HotSpot, FunctionUnit]],
) -> uuid.UUID | None:
    for hotspot, unit in hotspots:
        if (
            unit.file_path == question.file_path
            and unit.start_line <= question.start_line
            and question.end_line <= unit.end_line
        ):
            return hotspot.id
    return None


LOW_QUESTION_FLAG_SOURCE = "question_generation"


def _record_low_question_count(
    session: Session,
    sources: StudentQuestionSources,
    student_id: uuid.UUID,
    valid_count: int,
) -> None:
    """Keep the job's own Low contribution flag in step with the last run (M5).

    Fewer than 8 valid questions raises it, or updates its count; a later run
    with 8 or more removes it. The picker's flags (`source="analysis"`) are
    never touched here.
    """
    existing = list(
        session.scalars(
            select(AnalysisFlag).where(
                AnalysisFlag.repository_id.in_(sources.repository_ids),
                AnalysisFlag.user_id == student_id,
                AnalysisFlag.type == "low_contribution",
                AnalysisFlag.source == LOW_QUESTION_FLAG_SOURCE,
            )
        ).all()
    )
    if valid_count >= 8:
        for flag in existing:
            session.delete(flag)
        return
    detail = f"Only {valid_count} valid questions could be built; at least 8 are required."
    if existing:
        existing[0].detail = detail
        for extra in existing[1:]:
            session.delete(extra)
        return
    session.add(
        AnalysisFlag(
            repository_id=sources.repository_ids[0],
            user_id=student_id,
            type="low_contribution",
            file_path=None,
            line=None,
            detail=detail,
            source=LOW_QUESTION_FLAG_SOURCE,
        )
    )


# Shared with the question review routes ---------------------------------------------------


def is_seen(question: Question) -> bool:
    """True once the student has been shown this question in any viva attempt (M8, M20)."""
    return question.first_shown_at is not None


def student_viva_opened(session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID) -> bool:
    """True while the student has an opened viva for the assignment (any state
    other than `not_open`, `cancelled`, and `reset`). Their selection is then frozen."""
    return bool(
        session.scalar(
            select(
                exists().where(
                    VivaSession.assignment_id == assignment_id,
                    VivaSession.user_id == student_id,
                    VivaSession.state.not_in(NOT_OPENED_STATES),
                )
            )
        )
    )


def student_has_seen_questions(
    session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID
) -> bool:
    """True once the student has seen any of their questions (M8 lock)."""
    return bool(
        session.scalar(
            select(
                exists().where(
                    Question.assignment_id == assignment_id,
                    Question.user_id == student_id,
                    Question.first_shown_at.is_not(None),
                )
            )
        )
    )


def clear_approval(session: Session, assignment_id: uuid.UUID, student_id: uuid.UUID) -> None:
    """A changed selection needs approving again: clear `approved_at` and any
    shorter viva approved for it (M5, M8)."""
    session.execute(
        update(Question)
        .where(
            Question.assignment_id == assignment_id,
            Question.user_id == student_id,
            Question.approved_at.is_not(None),
        )
        .values(approved_at=None)
    )
    session.execute(
        update(Accommodation)
        .where(
            Accommodation.assignment_id == assignment_id,
            Accommodation.user_id == student_id,
            Accommodation.short_viva_questions.is_not(None),
        )
        .values(short_viva_questions=None)
    )


# The generation job ------------------------------------------------------------------------


@dataclass
class _StudentRun:
    """One student's generated pool, before it is saved."""

    sources: StudentQuestionSources | None
    generated: list[GeneratedQuestionResult]
    # Why nothing was generated: no analysed repository, no usable hot spot, or an AI failure.
    skipped: str | None = None


def _generate_for_student(
    session: Session,
    settings: Settings,
    prompt: Prompt,
    assignment: Assignment,
    student_id: uuid.UUID,
) -> _StudentRun:
    sources = student_sources(session, assignment.id, student_id)
    if sources is None:
        return _StudentRun(None, [], skipped="no_repository")
    if not sources.hotspot_payload:
        return _StudentRun(sources, [], skipped="no_hotspots")
    try:
        generated = generate_question_pool(
            get_router(session, settings),
            prompt,
            sources.validation_context,
            sources.hotspot_payload,
            course_id=assignment.course_id,
        )
    except AppError:
        # An AI outage says nothing about the student's code, so no Low
        # contribution flag.
        return _StudentRun(sources, [], skipped="ai_failed")
    return _StudentRun(sources, generated)


def _hotspots_still_there(session: Session, sources: StudentQuestionSources) -> bool:
    """False when a hot spot the questions were written from is gone: the student's data
    was deleted (L4) or the hot spots were picked again during the AI call."""
    ids = [hotspot.id for hotspot, _ in sources.hotspots]
    found = session.scalar(select(func.count()).select_from(HotSpot).where(HotSpot.id.in_(ids)))
    return found == len(ids)


def _save_pool(
    session: Session,
    context: JobContext,
    prompt: Prompt,
    assignment: Assignment,
    student_id: uuid.UUID,
    run: _StudentRun,
) -> int:
    """Add the generated questions and update the job's flag; returns how many are valid."""
    assert run.sources is not None
    valid_count = 0
    for result in run.generated:
        if result.question is None:
            context.append_log(
                f"Dropped an invalid question for student {student_id}; "
                f"validation failed after {result.attempts_used} regenerations."
            )
            continue
        session.add(
            question_from_result(
                result,
                student_id=student_id,
                assignment_id=assignment.id,
                hotspot_id=hotspot_id_for_question(result.question, run.sources.hotspots),
                prompt=prompt,
                original_files=run.sources.original_files,
            )
        )
        if result.valid:
            valid_count += 1
        else:
            context.append_log(
                f"Dropped a question for student {student_id} after "
                f"{result.attempts_used} regenerations."
            )
    _record_low_question_count(session, run.sources, student_id, valid_count)
    return valid_count


def _original_snippet(question: Any, original_files: Mapping[str, str] | None) -> str:
    """Return the unredacted source lines for `question.start_line..end_line`.

    Redaction preserves line count, so line ranges validated against redacted
    source map 1-to-1 to the original file (design §15 only redacts text sent
    to AI providers, never what students or lecturers see).
    """
    if not original_files:
        return str(question.snippet)
    content = original_files.get(question.file_path)
    if content is None:
        return str(question.snippet)
    lines = content.splitlines()
    if (
        question.start_line < 1
        or question.end_line > len(lines)
        or question.start_line > question.end_line
    ):
        return str(question.snippet)
    return "\n".join(lines[question.start_line - 1 : question.end_line])


def question_from_result(
    result: GeneratedQuestionResult,
    *,
    student_id: uuid.UUID,
    assignment_id: uuid.UUID,
    hotspot_id: uuid.UUID | None,
    prompt: Prompt,
    status: str | None = None,
    original_files: Mapping[str, str] | None = None,
) -> Question:
    """A Question row for a generated question; invalid ones are saved as dropped."""
    question = result.question
    assert question is not None
    return Question(
        user_id=student_id,
        assignment_id=assignment_id,
        hotspot_id=hotspot_id,
        text=question.text,
        type=question.type,
        difficulty=question.difficulty,
        file_path=question.file_path,
        start_line=question.start_line,
        end_line=question.end_line,
        snippet=_original_snippet(question, original_files),
        expected_points=question.expected_points,
        source="ai",
        status=status or ("pool" if result.valid else "dropped"),
        prompt_version=f"question_generation.v{prompt.version}",
        validation_log=result.validation_log,
        attempts_used=result.attempts_used,
    )


def _run_assignment(
    session: Session,
    context: JobContext,
    settings: Settings,
    prompt: Prompt,
    assignment: Assignment,
) -> None:
    """Build a pool for every student in the assignment (`target_id` is the assignment)."""
    students = _students_for_assignment(session, assignment.id)
    if not students:
        raise JobFailure("There are no students in this assignment yet.")

    session.execute(
        delete(Question).where(
            Question.assignment_id == assignment.id,
            Question.source == "ai",
            Question.status.in_(("pool", "dropped")),
        )
    )
    session.commit()
    context.set_step("generating", 5, f"Generating pools for {len(students)} students.")

    total_valid = 0
    for index, student_id in enumerate(students, start=1):
        progress = min(90, 5 + round(index / len(students) * 85))
        run = _generate_for_student(session, settings, prompt, assignment, student_id)
        if run.skipped == "no_repository":
            context.append_log(f"Student {student_id} has no analysed repository; skipped.")
            continue
        if run.skipped == "no_hotspots":
            assert run.sources is not None
            context.hold_course(session)
            _record_low_question_count(session, run.sources, student_id, 0)
            session.commit()
            context.append_log(f"Student {student_id} has no valid hotspot source; skipped.")
            continue
        if run.skipped == "ai_failed":
            context.append_log(
                f"Question generation failed for student {student_id}; "
                "continuing with the remaining students."
            )
            context.set_progress(progress, "Skipped one student after an AI generation failure.")
            continue

        assert run.sources is not None
        context.hold_course(session)
        if not _hotspots_still_there(session, run.sources):
            session.rollback()
            context.append_log(
                f"The hot spots of student {student_id} changed or were deleted while "
                "their questions were generated; skipped."
            )
            continue
        valid_count = _save_pool(session, context, prompt, assignment, student_id, run)
        total_valid += valid_count
        session.commit()
        context.set_progress(progress, f"Saved {valid_count} valid questions for one student.")

    if total_valid == 0:
        raise JobFailure("No valid questions could be generated for this assignment.")
    context.set_step("validating", 95, f"Saved {total_valid} valid questions.")


def _run_student(
    session: Session,
    context: JobContext,
    settings: Settings,
    prompt: Prompt,
    member: TeamMember,
) -> None:
    """Regenerate one student's whole pool (`target_id` is their TeamMember row, L9).

    The new pool is built first; only when it has a valid question does it
    replace the student's AI questions, so a failure keeps the old ones. Questions
    written by hand are kept, unselected.
    """
    assignment = session.get(Assignment, member.assignment_id)
    if assignment is None:
        raise JobFailure("The assignment for this job no longer exists.")
    student_id = member.user_id
    if student_viva_opened(session, assignment.id, student_id) or student_has_seen_questions(
        session, assignment.id, student_id
    ):
        raise JobFailure("This student's viva is already open, so their questions are kept.")

    context.set_step("generating", 5, "Generating a new pool for one student.")
    run = _generate_for_student(session, settings, prompt, assignment, student_id)
    context.hold_course(session)
    # Deleting the data of a student who was removed can't stop this job: its target,
    # their TeamMember row, is already gone.
    if run.sources is not None and not _hotspots_still_there(session, run.sources):
        raise JobFailure("This student's hot spots changed or were deleted. Try again if needed.")
    if run.skipped == "no_repository":
        raise JobFailure("This student's team has no analysed repository yet.")
    if run.skipped == "no_hotspots":
        assert run.sources is not None
        _record_low_question_count(session, run.sources, student_id, 0)
        session.commit()
        raise JobFailure("None of this student's code could be used for questions.")
    if run.skipped == "ai_failed":
        raise JobFailure("The AI service is unavailable. Try again in a few minutes.")
    if not any(result.valid for result in run.generated):
        assert run.sources is not None
        _record_low_question_count(session, run.sources, student_id, 0)
        session.commit()
        raise JobFailure("No valid questions could be generated for this student.")

    context.set_step("validating", 90, "Replacing the old pool.")
    session.execute(
        delete(Question).where(
            Question.assignment_id == assignment.id,
            Question.user_id == student_id,
            Question.source == "ai",
        )
    )
    session.execute(
        update(Question)
        .where(
            Question.assignment_id == assignment.id,
            Question.user_id == student_id,
            # Questions written by hand stay (S8); one that was dropped stays dropped.
            Question.status == "selected",
        )
        .values(status="pool")
    )
    clear_approval(session, assignment.id, student_id)
    valid_count = _save_pool(session, context, prompt, assignment, student_id, run)
    session.commit()
    context.set_progress(95, f"Saved {valid_count} valid questions.")


def make_question_generation_job_handler(settings: Settings) -> JobHandler:
    """Build the `generate` job handler bound to the app's provider settings.

    The job's target is the assignment (every student, M6) or one student's
    TeamMember row (Regenerate pool on L9).
    """

    def handle(context: JobContext) -> None:
        prompt = load_prompt("question_generation")
        with context.open_session() as session:
            assignment = session.get(Assignment, context.target_id)
            if assignment is not None:
                _run_assignment(session, context, settings, prompt, assignment)
                return
            member = session.get(TeamMember, context.target_id)
            if member is not None:
                _run_student(session, context, settings, prompt, member)
                return
            raise JobFailure("The assignment or student for this job no longer exists.")

    return handle
