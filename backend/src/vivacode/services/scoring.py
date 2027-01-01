"""Scoring job DB orchestration (PBI-23): load a finished viva's turns, score them
with vivacode.scoring.scorer, persist Score and Flag rows, and move the viva on."""

from __future__ import annotations

import uuid
from collections import defaultdict
from statistics import median_low

from sqlalchemy import select
from sqlalchemy.orm import Session

from vivacode.ai.prompts import load_prompt
from vivacode.ai.router import get_router
from vivacode.config import Settings
from vivacode.jobs import JobContext, JobFailure, JobHandler
from vivacode.models import Assignment, Flag, IntegrityEvent, Question, Score, Turn, VivaSession
from vivacode.scoring.scorer import ScoredViva, ScoringQuestion, score_viva
from vivacode.services.vivas import _viva_author_names
from vivacode.viva import state_machine

# Severity rules from design section 6 (03-voice-and-integrity.md):
# "review" flags sort first in the vivas list (L10); all others are "info".
_FLAG_SEVERITY: dict[str, str] = {
    "no_evidence": "review",
    "left_page": "review",
    "slow_start": "info",
    "long_pause": "info",
    "no_answer": "review",
    "delay_pattern": "review",
    "left_fullscreen": "info",
    "second_tab": "review",
    "repeated_reloads": "review",
    "line_miss": "info",
    "short_answer": "info",
    "silent_audio": "review",
    "injection": "review",
    "low_confidence": "info",
    "big_gap": "info",
    "needs_audio_review": "review",
    "second_voice": "review",
    "incomplete": "review",
}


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


def _calculate_integrity_flags(
    session: Session, viva: VivaSession, turns: list[Turn]
) -> list[tuple[str, str, uuid.UUID | None]]:
    """Calculate integrity flags from turn data and browser events (PBI-25, PBI-32, design section 6).

    Returns list of (flag_type, reason, turn_id) tuples ready for _persist.
    Response delay is measured from Whisper segments (browser marks speech when mic level >threshold for 300ms).
    Checks against each student's own median to detect patterns relative to their norm.
    """
    flags: list[tuple[str, str, uuid.UUID | None]] = []
    turns_by_id = {turn.id: turn for turn in turns}

    # No-answer and silent flags from turn data
    for turn in turns:
        if turn.kind != "answer":
            continue
        if turn.no_answer:
            flags.append(("no_answer", "No answer was recorded before the deadline", turn.id))
        elif turn.silent:
            flags.append(("silent_audio", "The audio contained no speech", turn.id))

    # Response delay: slow start and long pause
    answer_turns = [t for t in turns if t.kind == "answer"]
    if answer_turns:
        # Calculate baseline: student's own median response delay
        response_times = [t.speech_start_ms for t in answer_turns if t.speech_start_ms is not None]
        if response_times:
            student_median = median_low(response_times)
            slow_start_threshold = max(10000, student_median * 2)  # ms

            slow_start_count = 0
            long_pause_count = 0

            for turn in answer_turns:
                if turn.no_answer or turn.silent:
                    continue

                # Slow start: >10s AND >2x median
                if turn.speech_start_ms is not None and turn.speech_start_ms > slow_start_threshold:
                    flags.append((
                        "slow_start",
                        f"Started speaking after {turn.speech_start_ms // 1000}s (your median: {student_median // 1000}s)",
                        turn.id,
                    ))
                    slow_start_count += 1

                # Long pause: >8s silence inside answer
                if (
                    turn.longest_pause_ms is not None
                    and turn.longest_pause_ms > 8000
                ):
                    flags.append((
                        "long_pause",
                        f"Paused for {turn.longest_pause_ms // 1000}s during the answer",
                        turn.id,
                    ))
                    long_pause_count += 1

                # Short answer: <5s speech
                if turn.audio_seconds is not None and turn.audio_seconds < 5:
                    flags.append((
                        "short_answer",
                        f"Answer was only {turn.audio_seconds:.1f}s long",
                        turn.id,
                    ))

            # Pattern: 3+ slow starts or long pauses
            if slow_start_count + long_pause_count >= 3:
                flags.append((
                    "delay_pattern",
                    f"Pattern of delays: {slow_start_count} slow starts and {long_pause_count} long pauses",
                    None,
                ))

    # Browser integrity events
    events = list(
        session.scalars(select(IntegrityEvent).where(IntegrityEvent.session_id == viva.id))
    )
    if events:
        reload_count = 0
        tab_left = False
        fullscreen_exits = 0
        second_tab_found = False

        for event in events:
            if event.type == "reload":
                reload_count += 1
            elif event.type == "tab_hidden":
                tab_left = True
            elif event.type == "fullscreen_exit":
                fullscreen_exits += 1
            elif event.type == "second_tab":
                second_tab_found = True

        if tab_left:
            flags.append((
                "left_page",
                "Left the viva page during a question",
                None,
            ))

        if fullscreen_exits > 0:
            flags.append((
                "left_fullscreen",
                f"Left fullscreen {fullscreen_exits} time(s)",
                None,
            ))

        if second_tab_found:
            flags.append((
                "second_tab",
                "The viva was opened in another tab or device",
                None,
            ))

        if reload_count >= 2:
            flags.append((
                "repeated_reloads",
                f"Reloaded or reconnected {reload_count} times",
                None,
            ))

    return flags


def _persist(
    session: Session,
    viva: VivaSession,
    prompt_version: str,
    scored: ScoredViva,
    integrity_flags: list[tuple[str, str, uuid.UUID | None]] | None = None,
) -> None:
    """Persist scores and flags (from scoring and integrity checks) to the database."""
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
                    severity=_FLAG_SEVERITY.get(flag_type, "info"),
                )
            )
    for flag_type, reason in scored.session_flags:
        session.add(
            Flag(
                session_id=viva.id,
                turn_id=None,
                type=flag_type,
                reason=reason,
                severity=_FLAG_SEVERITY.get(flag_type, "info"),
            )
        )
    # Add integrity flags (response delay, browser events, etc.)
    if integrity_flags:
        for flag_type, reason, turn_id in integrity_flags:
            session.add(
                Flag(
                    session_id=viva.id,
                    turn_id=turn_id,
                    type=flag_type,
                    reason=reason,
                    severity=_FLAG_SEVERITY.get(flag_type, "info"),
                )
            )


def run_scoring_job(session: Session, settings: Settings, viva_id: uuid.UUID) -> None:
    """Score every question of one finished viva and move it from `scoring` to `submitted`.

    Calculates scores, scoring-related flags, and integrity flags (response delay,
    browser events, patterns). Never holds a row lock across the external AI call:
    reads the viva's turns, runs the AI scoring call unlocked, then locks the VivaSession
    (`FOR UPDATE`) to confirm it is still in `scoring` before writing all flags and scores.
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

    # Calculate integrity flags (response delay, browser events, patterns)
    integrity_flags = _calculate_integrity_flags(session, viva, turns)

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

    _persist(session, locked_viva, f"{prompt.task}.v{prompt.version}", scored, integrity_flags)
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
