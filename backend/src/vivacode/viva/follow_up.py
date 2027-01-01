"""Follow-up decision after one answer (PBI-22, design section 9, M12).

Each answer's follow-up call sends only that question (its snippet and
expected points) and the transcript of its answers so far, never the whole
viva, to stay inside the free-tier token budget.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from vivacode.ai.prompts import Prompt
from vivacode.ai.redaction import redact_code_text
from vivacode.ai.router import LLMRouter
from vivacode.schemas.vivas import FollowUpDecision

# Default M12 / design section 6 limits (overridden by Assignment.settings).
DEFAULT_MAX_FOLLOW_UPS_PER_QUESTION = 2
DEFAULT_MAX_FOLLOW_UPS_PER_SESSION = 6


@dataclass(frozen=True)
class FollowUpContext:
    question_text: str
    snippet: str
    expected_points: list[str]
    transcript: str


def decide_follow_up(
    router: LLMRouter,
    prompt: Prompt,
    context: FollowUpContext,
    *,
    follow_ups_used_in_session: int,
    follow_ups_used_on_question: int,
    course_id: uuid.UUID,
    max_follow_ups_per_question: int = DEFAULT_MAX_FOLLOW_UPS_PER_QUESTION,
    max_follow_ups_per_session: int = DEFAULT_MAX_FOLLOW_UPS_PER_SESSION,
    author_names: Iterable[str] = (),
) -> FollowUpDecision:
    """Ask the AI whether to follow up or move on, then enforce assignment limits.

    The limits always win over the AI: once this question or session has used
    its configured follow-up allowance, the result is forced to "next" even if
    the AI asked for one more.
    """
    names = list(author_names)
    data = {
        "question": redact_code_text(context.question_text, author_names=names),
        "snippet": redact_code_text(context.snippet, author_names=names),
        # A question written by hand may name the student here (S8).
        "expected_points": [
            redact_code_text(point, author_names=names) for point in context.expected_points
        ],
        "transcript": redact_code_text(context.transcript, author_names=names),
    }
    prompt_version = f"{prompt.task}.v{prompt.version}"
    result = router.complete(
        "follow_up_decision",
        prompt.build_messages(json.dumps(data, ensure_ascii=False)),
        FollowUpDecision,
        course_id=course_id,
        prompt_version=prompt_version,
    )
    decision = result.parsed
    if not isinstance(decision, FollowUpDecision):
        return FollowUpDecision(action="next", reason="AI response was invalid.")

    at_limit = (
        follow_ups_used_on_question >= max_follow_ups_per_question
        or follow_ups_used_in_session >= max_follow_ups_per_session
    )
    if decision.action == "follow_up" and (at_limit or not decision.follow_up_text.strip()):
        return decision.model_copy(update={"action": "next", "follow_up_text": ""})
    return decision
