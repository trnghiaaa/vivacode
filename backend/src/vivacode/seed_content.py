"""The demo questions and vivas, saved from `seed/questions.json` and `seed/viva.json`.

The questions were written once by the app's own generator from the demo repos and then
checked by a person. Running the seed never calls an AI: each saved question goes through
the validator again, and a repo change that breaks one stops the seed instead of putting
a wrong question on a page.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.models import (
    Assignment,
    Flag,
    IntegrityEvent,
    Job,
    Question,
    Score,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.questions.validator import validate_question
from vivacode.seed_repos import seed_folder
from vivacode.services.questions import hotspot_id_for_question, student_sources
from vivacode.viva import state_machine
from vivacode.viva.consent import CONSENT_VERSION
from vivacode.viva.deadlines import compute_turn_timing
from vivacode.viva.timing import Timings


@dataclass(frozen=True)
class Timeline:
    """When the demo's steps happened: before now, and in the order the app needs."""

    imported: datetime
    generated: datetime
    approved: datetime
    opened: datetime
    viva_started: datetime

    @classmethod
    def before(cls, now: datetime, assignment: Assignment) -> "Timeline":
        started = min(assignment.viva_opens_at + timedelta(hours=10), now - timedelta(hours=1))
        return cls(
            imported=started - timedelta(hours=4),
            generated=started - timedelta(hours=3),
            approved=started - timedelta(hours=2),
            opened=started - timedelta(hours=1),
            viva_started=started,
        )


def _load(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((seed_folder() / name).read_text(encoding="utf-8"))
    return data


def add_generation_job(
    session: Session, assignment: Assignment, *, at: datetime, questions: int
) -> None:
    """The finished job L5 would show had the questions been generated here."""
    session.add(
        Job(
            type="generate",
            target_id=assignment.id,
            course_id=assignment.course_id,
            status="done",
            progress=100,
            current_step="validating",
            log=f"Added {questions} saved demo questions.",
            attempts=1,
            started_at=at,
            finished_at=at,
        )
    )
    session.flush()


def add_questions(
    session: Session,
    assignment: Assignment,
    student: User,
    *,
    written_for: str,
    at: datetime,
) -> list[Question]:
    """Save the pool written for demo student `written_for` (`student1`...) as `student`'s.

    Returns the questions meant for the viva, still unselected.
    """
    saved = _load("questions.json")
    sources = student_sources(session, assignment.id, student.id)
    if sources is None:
        raise RuntimeError(f"{student.email} has no imported repo to ask about.")
    for_viva: list[Question] = []
    for index, entry in enumerate(saved["students"][written_for]):
        in_viva = entry["in_viva"]
        raw = {key: value for key, value in entry.items() if key != "in_viva"}
        validation = validate_question(raw, sources.validation_context)
        checked = validation.question
        if checked is None or not validation.valid:
            failed = "; ".join(check.detail for check in validation.checks if not check.ok)
            raise RuntimeError(
                f"Demo question {index + 1} of {written_for} no longer fits the demo repo: {failed}"
            )
        lines = sources.original_files[checked.file_path].splitlines()
        question = Question(
            user_id=student.id,
            assignment_id=assignment.id,
            hotspot_id=hotspot_id_for_question(checked, sources.hotspots),
            text=checked.text,
            type=checked.type,
            difficulty=checked.difficulty,
            file_path=checked.file_path,
            start_line=checked.start_line,
            end_line=checked.end_line,
            snippet="\n".join(lines[checked.start_line - 1 : checked.end_line]),
            expected_points=list(checked.expected_points),
            source="ai",
            status="pool",
            prompt_version=saved["prompt_version"],
            validation_log=[asdict(check) for check in validation.checks],
            attempts_used=0,
            # The viva asks the questions in the order they were made.
            created_at=at + timedelta(seconds=index),
        )
        session.add(question)
        if in_viva:
            for_viva.append(question)
    session.flush()
    return for_viva


def approve_questions(
    session: Session,
    assignment: Assignment,
    student: User,
    questions: Sequence[Question],
    *,
    lecturer: User,
    at: datetime,
) -> None:
    """Select and approve the student's questions, as Approve on L9 does."""
    for question in questions:
        question.status = "selected"
        question.approved_at = at
    member_id = session.scalar(
        select(TeamMember.id).where(
            TeamMember.assignment_id == assignment.id, TeamMember.user_id == student.id
        )
    )
    assert member_id is not None
    write_audit(
        session,
        course_id=assignment.course_id,
        actor_id=lecturer.id,
        entity="TeamMember",
        entity_id=member_id,
        action="approve_questions",
        after={
            "user_id": str(student.id),
            "question_ids": [str(question.id) for question in questions],
        },
    ).at = at


def open_viva(
    session: Session,
    assignment: Assignment,
    student: User,
    *,
    lecturer: User,
    at: datetime,
) -> VivaSession:
    """Open the student's viva, as Open vivas on L5 does, but without sending an email."""
    viva = VivaSession(
        user_id=student.id, assignment_id=assignment.id, attempt=1, state="not_open", created_at=at
    )
    session.add(viva)
    session.flush()
    previous = state_machine.transition(viva, "ready")
    write_audit(
        session,
        course_id=assignment.course_id,
        actor_id=lecturer.id,
        entity="VivaSession",
        entity_id=viva.id,
        action="open",
        before={"state": previous},
        after={"state": viva.state, "user_id": str(student.id)},
    ).at = at
    if assignment.vivas_opened_at is None:
        assignment.vivas_opened_at = at
    return viva


def add_finished_viva(
    session: Session,
    assignment: Assignment,
    viva: VivaSession,
    questions: Sequence[Question],
    *,
    started_at: datetime,
) -> None:
    """Take an open viva through to submitted and scored, with the saved answers.

    The answers have no recording (`audio_key` stays empty), and the scores were written
    by hand in the AI's place, so they carry no prompt version.
    """
    script = _load("viva.json")
    if len(script["questions"]) != len(questions):
        raise RuntimeError("seed/viva.json must answer every question of the finished viva.")
    timings = Timings.from_settings(assignment.settings)

    consent_at = started_at - timedelta(minutes=3)
    previous = viva.state
    state_machine.give_consent(viva, version=CONSENT_VERSION, now=consent_at)
    write_audit(
        session,
        course_id=assignment.course_id,
        actor_id=viva.user_id,
        entity="VivaSession",
        entity_id=viva.id,
        action="consent",
        before={"state": previous},
        after={"state": viva.state, "consent_version": CONSENT_VERSION},
    ).at = consent_at
    viva.mic_check_tries = 1
    viva.mic_check_transcript = script["mic_check_transcript"]
    viva.mic_check_confirmed_at = started_at - timedelta(minutes=1)
    viva.mode = "voice"
    viva.started_at = started_at
    if assignment.settings_locked_at is None:
        assignment.settings_locked_at = started_at

    clock = started_at
    seq = 0
    for number, (question, entry) in enumerate(
        zip(questions, script["questions"], strict=True), start=1
    ):
        viva.current_question = number
        question.first_shown_at = clock
        for answer in entry["answers"]:
            follow_up = answer.get("follow_up")
            text = follow_up or question.text
            timing = compute_turn_timing(text, timings, shown_at=clock)
            state_machine.transition(viva, "question_shown")
            seq += 1
            prompt = Turn(
                session_id=viva.id,
                question_id=question.id,
                seq=seq,
                kind="follow_up" if follow_up else "question",
                text=text,
                shown_at=clock,
                answer_deadline=timing.answer_deadline,
                created_at=clock,
            )
            session.add(prompt)
            session.flush()
            if follow_up:
                viva.follow_ups_used += 1
            if number == script["second_tab_at_question"] and not follow_up:
                _add_second_tab(session, viva, prompt, at=clock + timedelta(seconds=6))

            recording_at = clock + timedelta(
                seconds=timing.read_aloud_seconds + timing.thinking_seconds
            )
            answered_at = recording_at + timedelta(seconds=answer["seconds"])
            state_machine.transition(viva, "transcribing")
            seq += 1
            session.add(
                Turn(
                    session_id=viva.id,
                    question_id=question.id,
                    reply_to_turn_id=prompt.id,
                    seq=seq,
                    kind="answer",
                    text=answer["text"],
                    started_at=recording_at,
                    speech_start_ms=answer["speech_start_ms"],
                    pauses_ms=answer["pauses_ms"],
                    longest_pause_ms=max(answer["pauses_ms"]),
                    created_at=answered_at,
                )
            )
            state_machine.transition(viva, "deciding")
            clock = answered_at + timedelta(seconds=4)

        for criterion, (value, quote) in entry["scores"].items():
            session.add(
                Score(
                    session_id=viva.id,
                    question_id=question.id,
                    criterion=criterion,
                    value=value,
                    evidence_quote=quote,
                    confidence=entry["confidence"],
                    source="ai",
                    created_at=clock,
                )
            )

    state_machine.transition(viva, "scoring")
    viva.finished_at = clock
    state_machine.transition(viva, "submitted")
    session.flush()


def _add_second_tab(session: Session, viva: VivaSession, prompt: Turn, *, at: datetime) -> None:
    session.add(
        IntegrityEvent(
            session_id=viva.id,
            turn_id=prompt.id,
            type="second_tab",
            source="server",
            at=at,
            detail={},
        )
    )
    session.add(
        Flag(
            session_id=viva.id,
            turn_id=prompt.id,
            type="second_tab",
            reason="The viva was opened in a second tab or on another device.",
            severity="review",
            created_at=at,
        )
    )


def add_starting_points(
    session: Session,
    assignment: Assignment,
    users: Mapping[str, User],
    *,
    lecturer: User,
    timeline: Timeline,
) -> None:
    """Put each demo student at a different step (`users` maps `student1`... to accounts).

    1: viva submitted and scored, one flag to review, no decision yet.
    2: questions approved, viva open.
    3: questions waiting for review.
    4: questions approved, viva not open.
    5: low contribution, few questions, no shorter viva approved yet.
    """
    pools = {
        name: add_questions(session, assignment, student, written_for=name, at=timeline.generated)
        for name, student in users.items()
    }
    add_generation_job(
        session,
        assignment,
        at=timeline.generated,
        questions=len(
            session.scalars(
                select(Question.id).where(Question.assignment_id == assignment.id)
            ).all()
        ),
    )
    for name in ("student1", "student2", "student4"):
        approve_questions(
            session,
            assignment,
            users[name],
            pools[name],
            lecturer=lecturer,
            at=timeline.approved,
        )
    vivas = {
        name: open_viva(session, assignment, users[name], lecturer=lecturer, at=timeline.opened)
        for name in ("student1", "student2")
    }
    add_finished_viva(
        session,
        assignment,
        vivas["student1"],
        pools["student1"],
        started_at=timeline.viva_started,
    )
