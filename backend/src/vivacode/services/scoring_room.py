"""Whether scoring can run now without taking the tokens live vivas need (M19).

Follow-up decisions and scoring use the same model, so they share its tokens-per-minute
limit. One scoring call is as big as several follow-up calls: started at the wrong moment,
it would leave a student in a viva waiting for their next question.
"""

from datetime import datetime, timedelta

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session

from vivacode.models import LLMCall, VivaSession
from vivacode.viva.queue import SLOT_HOLDING_ACTIVE_STATES
from vivacode.viva.timing import PROVIDER_TOKENS_PER_MINUTE

# One scoring call for 8 questions used 2,300 to 2,800 tokens in the load test (PBI-55).
TOKENS_PER_SCORING_CALL = 2_800
# Kept for the vivas in progress: with the default cap of 4, the load test had at most 6
# follow-up calls in a minute, of up to 800 tokens each.
LIVE_RESERVE_TOKENS = 4_800
# A viva is scored after this long even on a busy day; the router still waits out a 429.
LONGEST_WAIT = timedelta(minutes=10)


def room_for_scoring(session: Session, now: datetime) -> bool:
    """True when a scoring call fits in what the last minute's calls left of the limit.

    While a viva is live, its follow-up calls have their own share, whether they used it in
    the last minute or not, and scoring gets the rest: about one call a minute.
    """
    live = session.scalar(
        select(
            exists().where(
                VivaSession.state.in_(SLOT_HOLDING_ACTIVE_STATES),
                VivaSession.updated_at > now - timedelta(minutes=10),
            )
        )
    )
    tokens = func.coalesce(LLMCall.tokens_in, 0) + func.coalesce(LLMCall.tokens_out, 0)
    used = select(func.coalesce(func.sum(tokens), 0)).where(
        LLMCall.created_at > now - timedelta(minutes=1)
    )
    if live:
        used = used.where(LLMCall.task != "follow_up_decision")
    limit = PROVIDER_TOKENS_PER_MINUTE - (LIVE_RESERVE_TOKENS if live else 0)
    return session.scalar(used) + TOKENS_PER_SCORING_CALL <= limit
