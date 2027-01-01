"""Scoring job DB orchestration (PBI-23): load a finished viva's turns, score them
with vivacode.scoring.scorer, persist Score and Flag rows, and move the viva on."""

from __future__ import annotations

import uuid
from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.ai.prompts import load_prompt
from vivacode.ai.router import get_router
from vivacode.config import Settings
from vivacode.jobs import JobContext, JobFailure, JobHandler
from vivacode.models import (
    Accommodation,
    Assignment,
    Flag,
    IntegrityEvent,
    Question,
    Score,
    Turn,
    VivaSession,
)
from vivacode.scoring.scorer import ScoredViva, ScoringQuestion, score_viva
from vivacode.services.vivas import _viva_author_names
from vivacode.viva import state_machine
from vivacode.viva.integrity import IntegrityFlag, integrity_flags

# Severity rules from design section 6 (03-voice-and-integrity.md):
# "review" flags sort first in the vivas list (L10); all others are "info".
_REVIEW_FLAGS = frozenset(
    {
        "delay_pattern",
        "second_tab",
        "repeated_reloads",
        "injection",
        "no_evidence",
        "needs_audio_review",
        "second_voice",
        "incomplete",
    }
)


def _severity(flag_type: str) -> str:
    return "review" if flag_type in _REVIEW_FLAGS else "info"


def _scoring_questions(
    turns: list[Turn], questions: dict[uuid.UUID, Question]
) -> list[ScoringQuestion]:
    """Group asked questions and their answers in the order each question was first asked.

    Includes asked questions that have no answer turn (for example after grace
    expiry) with an empty transcript so they are still scored 0 rather than
    silently omitted. A question with an answer that could not be transcribed is
    marked, so it stays unscored until a person has listened to it.
    """
    answers: dict[uuid.UUID, list[Turn]] = defaultdict(list)
    question_turn_id: dict[uuid.UUID, uuid.UUID] = {}
    first_seq: dict[uuid.UUID, int] = {}
    for turn in turns:
        if turn.question_id is None:
            continue
        first_seq[turn.question_id] = min(first_seq.get(turn.question_id, turn.seq), turn.seq)
        if turn.kind == "question" and turn.question_id not in question_turn_id:
            question_turn_id[turn.question_id] = turn.id
        elif turn.kind == "answer":
            answers[turn.question_id].append(turn)

    result: list[ScoringQuestion] = []
    for question_id in sorted(first_seq, key=lambda qid: first_seq[qid]):
        question = questions.get(question_id)
        if question is None:
            continue
        ordered = sorted(answers.get(question_id, ()), key=lambda turn: turn.seq)
        transcript = " ".join(turn.text.strip() for turn in ordered if turn.text)
        linked_turn_id = ordered[-1].id if ordered else question_turn_id.get(question_id)
        result.append(
            ScoringQuestion(
                question_id=question_id,
                text=question.text,
                snippet=question.snippet,
                expected_points=list(question.expected_points),
                transcript=transcript,
                turn_id=linked_turn_id,
                file_path=question.file_path,
                hotspot_id=question.hotspot_id,
                needs_audio_review=any(turn.needs_audio_review for turn in ordered),
            )
        )
    return result


def _persist(
    session: Session,
    viva: VivaSession,
    prompt_version: str,
    scored: ScoredViva,
    viva_flags: list[IntegrityFlag],
) -> None:
    for question in scored.questions:
        for criterion in question.scores:
            session.add(
                Score(
                    session_id=viva.id,
                    question_id=question.question_id,
                    criterion=criterion.criterion,
                    value=criterion.value,
                    evidence_quote=criterion.evidence_quote or None,
                    confidence=criterion.confidence,
                    source="ai",
                    prompt_version=prompt_version,
                )
            )
        for flag_type, reason in question.flags:
            session.add(
                Flag(
                    session_id=viva.id,
                    turn_id=question.turn_id,
                    type=flag_type,
                    reason=reason,
                    severity=_severity(flag_type),
                )
            )
    for flag_type, reason in scored.session_flags:
        session.add(
            Flag(
                session_id=viva.id,
                turn_id=None,
                type=flag_type,
                reason=reason,
                severity=_severity(flag_type),
            )
        )
    for found in viva_flags:
        session.add(
            Flag(
                session_id=viva.id,
                turn_id=found.turn_id,
                type=found.type,
                reason=found.reason,
                severity=_severity(found.type),
            )
        )


def run_scoring_job(session: Session, settings: Settings, viva_id: uuid.UUID) -> None:
    """Score every question of one finished viva and move it from `scoring` to `submitted`.

    Never holds a row lock across the external AI call: reads the viva's turns,
    runs the AI scoring call unlocked, then locks the VivaSession (`FOR UPDATE`)
    to confirm it is still in `scoring` before writing.
    """
    viva = session.get(VivaSession, viva_id)
    if viva is None:
        raise JobFailure("This viva no longer exists.")
    if viva.state != "scoring":
        raise JobFailure("This viva isn't ready to be scored.")
    if viva.assignment_id is None:
        raise JobFailure("A practice viva isn't scored.")

    assignment = session.get(Assignment, viva.assignment_id)
    if assignment is None:
        raise JobFailure("This viva's assignment no longer exists.")

    turns = list(
        session.scalars(select(Turn).where(Turn.session_id == viva.id).order_by(Turn.seq)).all()
    )
    question_ids = {turn.question_id for turn in turns if turn.question_id is not None}
    questions = (
        {
            question.id: question
            for question in session.scalars(
                select(Question).where(Question.id.in_(question_ids))
            ).all()
        }
        if question_ids
        else {}
    )
    scoring_questions = _scoring_questions(turns, questions)
    author_names = _viva_author_names(session, assignment.id, viva.user_id)
    course_id = assignment.course_id

    prompt = load_prompt("scoring")
    router = get_router(session, settings)
    scored = score_viva(
        router,
        prompt,
        scoring_questions,
        course_id=course_id,
        author_names=author_names,
    )

    extra_time_pct = session.scalar(
        select(Accommodation.extra_time_pct).where(
            Accommodation.assignment_id == assignment.id, Accommodation.user_id == viva.user_id
        )
    )
    viva_flags = integrity_flags(
        turns,
        list(session.scalars(select(IntegrityEvent).where(IntegrityEvent.session_id == viva.id))),
        {question.id: question.type for question in questions.values()},
        extra_time_pct or 0,
    )

    locked_viva = session.scalar(
        select(VivaSession)
        .where(VivaSession.id == viva_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if locked_viva is None:
        raise JobFailure("This viva no longer exists.")
    if locked_viva.state != "scoring":
        raise JobFailure("This viva is no longer waiting to be scored.")

    _persist(session, locked_viva, f"{prompt.task}.v{prompt.version}", scored, viva_flags)
    state_machine.transition(locked_viva, "submitted")
    session.commit()


def make_scoring_job_handler(settings: Settings) -> JobHandler:
    """Build the `score` job handler; the job's target is the VivaSession."""

    def handle(context: JobContext) -> None:
        context.set_step("scoring", 10, "Scoring the viva's answers.")
        with context.open_session() as session:
            run_scoring_job(session, settings, context.target_id)
        context.set_progress(95, "Scoring finished.")

    return handle
