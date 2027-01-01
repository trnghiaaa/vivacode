"""Rubric scoring with evidence (PBI-23)."""

from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from vivacode.ai.prompts import load_prompt
from vivacode.schemas.vivas import QuestionScores, QuestionScoring, ScoreValue, ScoringResult
from vivacode.scoring.scorer import BIG_GAP_THRESHOLD, ScoringQuestion, score_viva

PROMPT = load_prompt("scoring")


class StubRouter:
    def __init__(self, result: ScoringResult | None) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    def complete(self, task, messages, schema=None, **kwargs):
        self.calls.append({"task": task, "messages": messages, **kwargs})
        return SimpleNamespace(parsed=self.result)


def _question(
    question_id,
    transcript: str = "It retries after a timeout.",
    snippet: str = "for attempt in range(3): ...",
    turn_id=None,
    file_path: str = "src/orders.py",
    hotspot_id=None,
    needs_audio_review: bool = False,
    expected_points: list[str] | None = None,
) -> ScoringQuestion:
    return ScoringQuestion(
        question_id=question_id,
        text="Why does this retry?",
        snippet=snippet,
        expected_points=expected_points or ["Retries guard against a flaky network."],
        transcript=transcript,
        turn_id=turn_id,
        file_path=file_path,
        hotspot_id=hotspot_id,
        needs_audio_review=needs_audio_review,
    )


def _scoring(
    question_id, *, evidence: str, value: int = 2, confidence: str = "high"
) -> QuestionScoring:
    criterion = ScoreValue(value=value, evidence=evidence)
    return QuestionScoring(
        question_id=str(question_id),
        scores=QuestionScores(understanding=criterion, reasoning=criterion, ownership=criterion),
        confidence=confidence,
    )


def test_score_viva_keeps_a_quote_that_appears_in_the_transcript() -> None:
    question_id, turn_id = uuid4(), uuid4()
    router = StubRouter(
        ScoringResult(
            questions=[_scoring(question_id, evidence="It retries after a timeout.")],
        )
    )

    result = score_viva(
        router, PROMPT, [_question(question_id, turn_id=turn_id)], course_id=uuid4()
    )

    assert len(result.questions) == 1
    assert result.questions[0].turn_id == turn_id
    assert all(
        c.evidence_quote == "It retries after a timeout." for c in result.questions[0].scores
    )
    assert result.questions[0].flags == ()
    assert result.session_flags == ()


def test_score_viva_flags_no_evidence_for_an_invented_quote() -> None:
    question_id = uuid4()
    router = StubRouter(
        ScoringResult(questions=[_scoring(question_id, evidence="Something never said.")])
    )

    result = score_viva(router, PROMPT, [_question(question_id)], course_id=uuid4())

    assert all(c.evidence_quote == "" for c in result.questions[0].scores)
    assert all(flag_type == "no_evidence" for flag_type, _ in result.questions[0].flags)
    assert len(result.questions[0].flags) == 3  # understanding, reasoning, ownership


def test_score_viva_flags_low_confidence() -> None:
    question_id = uuid4()
    router = StubRouter(
        ScoringResult(
            questions=[
                _scoring(
                    question_id,
                    evidence="It retries after a timeout.",
                    confidence="low",
                )
            ]
        )
    )

    result = score_viva(router, PROMPT, [_question(question_id)], course_id=uuid4())

    assert ("low_confidence", "The AI was not confident in this question's scores.") in (
        result.questions[0].flags
    )


def test_score_viva_emits_a_single_session_big_gap_flag() -> None:
    strong_id, weak_id = uuid4(), uuid4()
    router = StubRouter(
        ScoringResult(
            questions=[
                _scoring(strong_id, evidence="Strong transcript.", value=3),
                _scoring(weak_id, evidence="Weak.", value=0),
            ]
        )
    )
    questions = [
        _question(strong_id, transcript="Strong transcript.", file_path="src/orders.py"),
        _question(weak_id, transcript="Weak.", file_path="src/orders.py"),
    ]
    assert BIG_GAP_THRESHOLD <= (3 * 3) - (0 * 3)

    result = score_viva(router, PROMPT, questions, course_id=uuid4())

    assert len(result.session_flags) == 1
    assert result.session_flags[0][0] == "big_gap"
    assert "src/orders.py" in result.session_flags[0][1]
    assert not any(flag_type == "big_gap" for q in result.questions for flag_type, _ in q.flags)


def test_score_viva_does_not_flag_big_gap_across_different_files() -> None:
    strong_id, weak_id = uuid4(), uuid4()
    router = StubRouter(
        ScoringResult(
            questions=[
                _scoring(strong_id, evidence="Strong transcript.", value=3),
                _scoring(weak_id, evidence="Weak.", value=0),
            ]
        )
    )
    questions = [
        _question(strong_id, transcript="Strong transcript.", file_path="src/orders.py"),
        _question(weak_id, transcript="Weak.", file_path="src/payments.py"),
    ]

    result = score_viva(router, PROMPT, questions, course_id=uuid4())

    assert result.session_flags == ()


def test_score_viva_flags_big_gap_for_same_hotspot_when_file_path_is_blank() -> None:
    strong_id, weak_id, hotspot_id = uuid4(), uuid4(), uuid4()
    router = StubRouter(
        ScoringResult(
            questions=[
                _scoring(strong_id, evidence="Strong transcript.", value=3),
                _scoring(weak_id, evidence="Weak.", value=0),
            ]
        )
    )
    questions = [
        _question(
            strong_id,
            transcript="Strong transcript.",
            file_path="",
            hotspot_id=hotspot_id,
        ),
        _question(
            weak_id,
            transcript="Weak.",
            file_path="",
            hotspot_id=hotspot_id,
        ),
    ]

    result = score_viva(router, PROMPT, questions, course_id=uuid4())

    assert len(result.session_flags) == 1
    assert result.session_flags[0][0] == "big_gap"


def test_score_viva_leaves_a_small_gap_unflagged() -> None:
    first_id, second_id = uuid4(), uuid4()
    router = StubRouter(
        ScoringResult(
            questions=[
                _scoring(first_id, evidence="Good.", value=2),
                _scoring(second_id, evidence="Also good.", value=2),
            ]
        )
    )
    questions = [
        _question(first_id, transcript="Good."),
        _question(second_id, transcript="Also good."),
    ]

    result = score_viva(router, PROMPT, questions, course_id=uuid4())

    assert result.session_flags == ()


def test_score_viva_redacts_names_emails_and_secrets_and_validates_redacted_quotes() -> None:
    question_id = uuid4()
    fake_token = "ghp_" + "a" * 16
    router = StubRouter(
        ScoringResult(
            questions=[
                _scoring(question_id, evidence="As the author I added retries."),
            ]
        )
    )
    question = _question(
        question_id,
        snippet=f'# An Nguyen <an@example.edu> token="{fake_token}"',
        transcript="As An Nguyen I added retries.",
        expected_points=["An Nguyen says why three tries", "Names an@example.edu's timeout"],
    )

    result = score_viva(router, PROMPT, [question], course_id=uuid4(), author_names=["An Nguyen"])

    sent = "\n".join(msg["content"] for msg in router.calls[0]["messages"])
    assert "An Nguyen" not in sent
    assert "an@example.edu" not in sent
    assert fake_token not in sent
    assert "the author" in sent
    assert result.questions[0].flags == ()


def test_score_viva_handles_a_question_missing_from_the_ai_response() -> None:
    present, missing = uuid4(), uuid4()
    router = StubRouter(ScoringResult(questions=[_scoring(present, evidence="Said it.")]))
    questions = [_question(present, transcript="Said it."), _question(missing, transcript="")]

    result = score_viva(router, PROMPT, questions, course_id=uuid4())

    missing_result = next(q for q in result.questions if q.question_id == missing)
    assert missing_result.flags[0][0] == "no_evidence"
    assert all(c.value == 0 for c in missing_result.scores)


def test_score_viva_handles_an_invalid_ai_result() -> None:
    router = StubRouter(None)
    question_id = uuid4()

    result = score_viva(router, PROMPT, [_question(question_id)], course_id=uuid4())

    assert result.questions[0].flags[0][0] == "no_evidence"


def test_score_viva_returns_nothing_for_an_empty_question_list() -> None:
    router = StubRouter(None)
    result = score_viva(router, PROMPT, [], course_id=uuid4())
    assert result.questions == ()
    assert result.session_flags == ()


def test_a_question_that_could_not_be_transcribed_is_not_scored_by_the_ai() -> None:
    strong_id, unheard_id = uuid4(), uuid4()
    router = StubRouter(
        ScoringResult(questions=[_scoring(strong_id, evidence="It retries", value=3)])
    )
    questions = [
        _question(strong_id),
        _question(unheard_id, transcript="", needs_audio_review=True),
    ]

    result = score_viva(router, PROMPT, questions, course_id=uuid4())

    assert str(unheard_id) not in str(router.calls[0]["messages"])
    unheard = result.questions[1]
    assert unheard.question_id == unheard_id
    assert [(s.value, s.confidence) for s in unheard.scores] == [(0, None)] * 3
    # The turn already has its "Transcription failed" flag, and a 0 that is no
    # judgement is no gap between answers.
    assert unheard.flags == ()
    assert result.session_flags == ()


def test_no_ai_call_when_no_answer_could_be_transcribed() -> None:
    router = StubRouter(None)

    result = score_viva(
        router,
        PROMPT,
        [_question(uuid4(), transcript="", needs_audio_review=True)],
        course_id=uuid4(),
    )

    assert router.calls == []
    assert len(result.questions) == 1
