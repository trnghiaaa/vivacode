"""Rubric scoring with evidence (PBI-23, design section 9, M15).

One AI call scores every question of a finished viva. Every evidence quote is
checked against that question's own transcript; a missing or invented quote
does not get trusted, it gets a "no_evidence" flag instead. A low-confidence
question and a wide spread between a viva's best and worst questions get their
own flags, for the lecturer to look at on L11.
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass

from vivacode.ai.prompts import Prompt
from vivacode.ai.redaction import redact_code_text
from vivacode.ai.router import LLMRouter
from vivacode.schemas.vivas import QuestionScoring, ScoringResult

CRITERIA: tuple[str, ...] = ("understanding", "reasoning", "ownership")
MAX_CRITERION_VALUE = 3
# What each value from 0 to 3 means (design section 5, M15), shown beside a
# score on L11. The prompt the AI scores with uses the same wording.
LEVEL_TEXT: dict[str, tuple[str, str, str, str]] = {
    "understanding": (
        "Wrong or no answer",
        "Partly correct, major gaps",
        "Mostly correct",
        "Correct and complete",
    ),
    "reasoning": (
        "None",
        "Restates the code",
        "Gives a reason",
        "Weighs alternatives or consequences",
    ),
    "ownership": (
        "None",
        "Generic only",
        "Some specific details",
        "Names specific choices, bugs or history",
    ),
}
# Shown instead for a question the AI returned no score for: `_unscored()` saves
# a 0 with no confidence, which is no judgement of the answer.
UNSCORED_TEXT = "The AI returned no score"
# The same for a question with an answer that needs an audio review (design section 10):
# the AI is never asked about it, and it counts once a person has scored it.
AUDIO_REVIEW_TEXT = "Not scored: the answer could not be turned into text. Listen to the recording."
# A "big gap": with at least this many scored questions, the viva's highest
# and lowest question totals (each out of 3 criteria x 3 points) differ by
# at least this many points - strong on some answers, near zero on others.
MIN_QUESTIONS_FOR_GAP_FLAG = 2
BIG_GAP_THRESHOLD = 6


@dataclass(frozen=True)
class ScoringQuestion:
    """One question's data for the scoring prompt: its own answers' transcript only."""

    question_id: uuid.UUID
    text: str
    snippet: str
    expected_points: list[str]
    transcript: str
    turn_id: uuid.UUID | None = None
    file_path: str = ""
    hotspot_id: uuid.UUID | None = None
    # One of its answers could not be transcribed, so its transcript is missing words.
    needs_audio_review: bool = False


@dataclass(frozen=True)
class ScoredCriterion:
    criterion: str
    value: int
    evidence_quote: str
    confidence: str | None


@dataclass(frozen=True)
class ScoredQuestion:
    question_id: uuid.UUID
    scores: tuple[ScoredCriterion, ...]
    flags: tuple[tuple[str, str], ...]  # (flag type, reason)
    turn_id: uuid.UUID | None = None
    file_path: str = ""
    hotspot_id: uuid.UUID | None = None


@dataclass(frozen=True)
class ScoredViva:
    """Per-question scores/flags plus session-level flags (such as `big_gap`)."""

    questions: tuple[ScoredQuestion, ...]
    session_flags: tuple[tuple[str, str], ...] = ()


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


def score_viva(
    router: LLMRouter,
    prompt: Prompt,
    questions: list[ScoringQuestion],
    *,
    course_id: uuid.UUID,
    author_names: Iterable[str] = (),
) -> ScoredViva:
    """Score every question of one viva, checked against its own transcript."""
    unheard = {
        str(question.question_id): _unscored(question)
        for question in questions
        if question.needs_audio_review
    }
    asked = questions
    questions = [question for question in asked if not question.needs_audio_review]
    if not questions:
        return ScoredViva(questions=tuple(unheard.values()), session_flags=())

    names = list(author_names)
    redacted_transcripts = {
        question.question_id: redact_code_text(question.transcript, author_names=names)
        for question in questions
    }
    prompt_version = f"{prompt.task}.v{prompt.version}"
    data = {
        "questions": [
            {
                "question_id": str(question.question_id),
                "text": redact_code_text(question.text, author_names=names),
                "snippet": redact_code_text(question.snippet, author_names=names),
                # A question written by hand may name the student here (S8).
                "expected_points": [
                    redact_code_text(point, author_names=names)
                    for point in question.expected_points
                ],
                "transcript": redacted_transcripts[question.question_id],
            }
            for question in questions
        ]
    }
    result = router.complete(
        "scoring",
        prompt.build_messages(json.dumps(data, ensure_ascii=False)),
        ScoringResult,
        course_id=course_id,
        prompt_version=prompt_version,
    )
    parsed = result.parsed

    scored_by_id: dict[str, ScoredQuestion] = dict(unheard)
    if isinstance(parsed, ScoringResult):
        for item in parsed.questions:
            question = next((q for q in questions if str(q.question_id) == item.question_id), None)
            if question is not None:
                scored_by_id[item.question_id] = _score_question(
                    question,
                    item,
                    redacted_transcript=redacted_transcripts[question.question_id],
                )

    for question in questions:
        key = str(question.question_id)
        if key not in scored_by_id:
            scored_by_id[key] = _unscored(
                question, ("no_evidence", "No score was returned for this question.")
            )

    ordered = tuple(scored_by_id[str(question.question_id)] for question in asked)
    return ScoredViva(questions=ordered, session_flags=_big_gap_flags(ordered))


def _quote_in_transcript(evidence: str, transcript: str, redacted_transcript: str) -> bool:
    if not evidence:
        return False
    if evidence in transcript or evidence in redacted_transcript:
        return True
    norm_evidence = _normalize_ws(evidence)
    return norm_evidence in _normalize_ws(transcript) or norm_evidence in _normalize_ws(
        redacted_transcript
    )


def _score_question(
    question: ScoringQuestion,
    item: QuestionScoring,
    *,
    redacted_transcript: str,
) -> ScoredQuestion:
    criteria = {
        "understanding": item.scores.understanding,
        "reasoning": item.scores.reasoning,
        "ownership": item.scores.ownership,
    }
    scores: list[ScoredCriterion] = []
    flags: list[tuple[str, str]] = []
    for criterion, score in criteria.items():
        evidence = score.evidence.strip()
        has_evidence = _quote_in_transcript(evidence, question.transcript, redacted_transcript)
        scores.append(
            ScoredCriterion(
                criterion=criterion,
                value=score.value,
                evidence_quote=evidence if has_evidence else "",
                confidence=item.confidence,
            )
        )
        if score.value > 0 and not has_evidence:
            flags.append(
                (
                    "no_evidence",
                    f"The AI scored '{criterion}' {score.value} without a quote "
                    "that appears in the transcript.",
                )
            )
    if item.confidence == "low":
        flags.append(("low_confidence", "The AI was not confident in this question's scores."))
    return ScoredQuestion(
        question_id=question.question_id,
        scores=tuple(scores),
        flags=tuple(flags),
        turn_id=question.turn_id,
        file_path=question.file_path,
        hotspot_id=question.hotspot_id,
    )


def _unscored(question: ScoringQuestion, *flags: tuple[str, str]) -> ScoredQuestion:
    scores = tuple(
        ScoredCriterion(criterion=criterion, value=0, evidence_quote="", confidence=None)
        for criterion in CRITERIA
    )
    return ScoredQuestion(
        question_id=question.question_id,
        scores=scores,
        flags=flags,
        turn_id=question.turn_id,
        file_path=question.file_path,
        hotspot_id=question.hotspot_id,
    )


def _big_gap_flags(scored: tuple[ScoredQuestion, ...]) -> tuple[tuple[str, str], ...]:
    """Raise one session-level `big_gap` flag when answers about the same file
    or hot spot span at least BIG_GAP_THRESHOLD points out of 9 (M15, §6)."""
    groups: dict[tuple[str, str], list[ScoredQuestion]] = defaultdict(list)
    for question in scored:
        if all(score.confidence is None for score in question.scores):
            continue  # Unscored: its 0 is no judgement to compare.
        file_path = question.file_path.strip()
        if file_path:
            groups[("file", file_path)].append(question)
        elif question.hotspot_id is not None:
            groups[("hotspot", str(question.hotspot_id))].append(question)

    widest: tuple[int, int, int, str] | None = None  # (spread, low, high, label)
    for (kind, key), members in groups.items():
        if len(members) < MIN_QUESTIONS_FOR_GAP_FLAG:
            continue
        totals = [sum(s.value for s in question.scores) for question in members]
        low, high = min(totals), max(totals)
        spread = high - low
        if spread >= BIG_GAP_THRESHOLD and (widest is None or spread > widest[0]):
            label = f" in {key}" if kind == "file" else " on the same hot spot"
            widest = (spread, low, high, label)

    if widest is None:
        return ()
    _, low, high, label = widest
    reason = (
        f"Questions{label} range from {low} to {high} out of "
        f"{MAX_CRITERION_VALUE * len(CRITERIA)}: strong on some answers, "
        "near zero on others about similar code."
    )
    return (("big_gap", reason),)
