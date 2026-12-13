"""Question generation enqueue and background job (M6/M7)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import delete, exists, select
from sqlalchemy.orm import Session

from vivacode.ai.prompts import load_prompt
from vivacode.ai.router import get_router
from vivacode.analysis.blame import decode_line_emails
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.jobs import JobContext, JobFailure, JobHandler
from vivacode.models import (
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
)
from vivacode.questions.generator import generate_question_pool
from vivacode.questions.validator import QuestionValidationContext, SourceFile
from vivacode.schemas.common import Job as JobOut
from vivacode.services.courses import require_course_access
from vivacode.services.jobs import enqueue_job, job_to_schema


@dataclass(frozen=True)
class StudentQuestionSources:
    repository_ids: tuple[uuid.UUID, ...]
    team_ids: tuple[uuid.UUID, ...]
    hotspots: list[tuple[HotSpot, FunctionUnit]]
    hotspot_payload: list[dict[str, Any]]
    validation_context: QuestionValidationContext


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


def _student_sources(
    session: Session,
    assignment_id: uuid.UUID,
    student_id: uuid.UUID,
) -> StudentQuestionSources | None:
    membership_rows = session.execute(
        select(Team.id, Repository.id)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .outerjoin(Repository, Repository.team_id == Team.id)
        .where(Team.assignment_id == assignment_id, TeamMember.user_id == student_id)
        .order_by(Team.id.asc())
    ).all()
    repository_ids = tuple(repo_id for _, repo_id in membership_rows if repo_id is not None)
    team_ids = tuple(team_id for team_id, _ in membership_rows)
    if not repository_ids:
        return None

    hotspots = list(
        session.execute(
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
        ).all()
    )
    if not hotspots:
        return StudentQuestionSources(
            repository_ids=repository_ids,
            team_ids=team_ids,
            hotspots=[],
            hotspot_payload=[],
            validation_context=QuestionValidationContext({}, frozenset(), {}),
        )

    files = list(
        session.scalars(
            select(RepositoryFile).where(
                RepositoryFile.repository_id.in_(repository_ids),
                RepositoryFile.skip_reason.is_(None),
            )
        ).all()
    )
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
    if not hotspot_payload:
        return StudentQuestionSources(
            repository_ids=repository_ids,
            team_ids=team_ids,
            hotspots=hotspots,
            hotspot_payload=[],
            validation_context=QuestionValidationContext({}, frozenset(), {}),
        )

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
    source_files = {
        row.file_path: SourceFile(
            content=row.content,
            line_emails=tuple(decode_line_emails(row.line_emails)),
        )
        for row in files
        if row.content is not None
    }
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

    has_low_contribution_flag = bool(
        session.scalar(
            select(
                exists().where(
                    AnalysisFlag.repository_id.in_(repository_ids),
                    AnalysisFlag.user_id == student_id,
                    AnalysisFlag.type == "low_contribution",
                )
            )
        )
    )
    context = QuestionValidationContext(
        files=source_files,
        student_emails=student_emails,
        claimed_ranges={path: tuple(ranges) for path, ranges in claimed_ranges.items()},
        low_contribution=has_low_contribution_flag,
    )
    return StudentQuestionSources(
        repository_ids=repository_ids,
        team_ids=team_ids,
        hotspots=hotspots,
        hotspot_payload=hotspot_payload,
        validation_context=context,
    )


def _hotspot_id_for_question(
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


def _record_low_question_count(
    session: Session,
    sources: StudentQuestionSources,
    student_id: uuid.UUID,
    valid_count: int,
) -> None:
    if valid_count >= 8:
        return
    existing = session.scalar(
        select(AnalysisFlag.id).where(
            AnalysisFlag.repository_id.in_(sources.repository_ids),
            AnalysisFlag.user_id == student_id,
            AnalysisFlag.type == "low_contribution",
        )
    )
    if existing is None:
        session.add(
            AnalysisFlag(
                repository_id=sources.repository_ids[0],
                user_id=student_id,
                type="low_contribution",
                file_path=None,
                line=None,
                detail=(
                    f"Only {valid_count} valid questions could be built; at least 8 are required."
                ),
            )
        )


def make_question_generation_job_handler(settings: Settings) -> JobHandler:
    """Build the `generate` job handler bound to the app's provider settings."""

    def handle(context: JobContext) -> None:
        prompt = load_prompt("question_generation")
        with context.open_session() as session:
            assignment = session.get(Assignment, context.target_id)
            if assignment is None:
                raise JobFailure("The assignment for this job no longer exists.")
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
                sources = _student_sources(session, assignment.id, student_id)
                if sources is None:
                    context.append_log(f"Student {student_id} has no analysed repository; skipped.")
                    continue
                if not sources.hotspot_payload:
                    _record_low_question_count(session, sources, student_id, 0)
                    session.commit()
                    context.append_log(
                        f"Student {student_id} has no valid hotspot source; skipped."
                    )
                    continue

                try:
                    generated = generate_question_pool(
                        get_router(session, settings),
                        prompt,
                        sources.validation_context,
                        sources.hotspot_payload,
                        course_id=assignment.course_id,
                    )
                except AppError:
                    # An AI outage says nothing about the student's code, so no
                    # Low contribution flag: that flag also lowers the ownership
                    # threshold on the next run.
                    context.append_log(
                        f"Question generation failed for student {student_id}; "
                        "continuing with the remaining students."
                    )
                    progress = min(90, 5 + round(index / len(students) * 85))
                    context.set_progress(
                        progress,
                        "Skipped one student after an AI generation failure.",
                    )
                    continue

                valid_count = 0
                for result in generated:
                    if result.question is None:
                        context.append_log(
                            f"Dropped an invalid question for student {student_id}; "
                            f"validation failed after {result.attempts_used} regenerations."
                        )
                        continue
                    question = result.question
                    valid = result.valid
                    session.add(
                        Question(
                            user_id=student_id,
                            assignment_id=assignment.id,
                            hotspot_id=_hotspot_id_for_question(question, sources.hotspots),
                            text=question.text,
                            type=question.type,
                            difficulty=question.difficulty,
                            file_path=question.file_path,
                            start_line=question.start_line,
                            end_line=question.end_line,
                            snippet=question.snippet,
                            expected_points=question.expected_points,
                            source="ai",
                            status="pool" if valid else "dropped",
                            prompt_version=f"question_generation.v{prompt.version}",
                            validation_log=result.validation_log,
                            attempts_used=result.attempts_used,
                        )
                    )
                    if valid:
                        valid_count += 1
                        total_valid += 1
                    else:
                        context.append_log(
                            f"Dropped a question for student {student_id} after "
                            f"{result.attempts_used} regenerations."
                        )
                _record_low_question_count(session, sources, student_id, valid_count)
                session.commit()
                progress = min(90, 5 + round(index / len(students) * 85))
                context.set_progress(
                    progress, f"Saved {valid_count} valid questions for one student."
                )

            if total_valid == 0:
                raise JobFailure("No valid questions could be generated for this assignment.")
            context.set_step("validating", 95, f"Saved {total_valid} valid questions.")

    return handle
