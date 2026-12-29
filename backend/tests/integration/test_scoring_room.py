"""Scoring waits for room in the AI's per-minute limit while vivas are live (M19, PBI-23)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import create_course, create_job, create_viva_session

from vivacode.jobs.worker import JobWorker
from vivacode.models import Job, LLMCall
from vivacode.services.scoring_room import room_for_scoring


def _used(session: Session, tokens: int, *, task: str = "scoring", seconds_ago: int = 20) -> None:
    session.add(
        LLMCall(
            task=task,
            provider="groq",
            model="openai/gpt-oss-120b",
            tokens_in=tokens - 100,
            tokens_out=100,
            latency_ms=400,
            ok=True,
            created_at=datetime.now(UTC) - timedelta(seconds=seconds_ago),
        )
    )
    session.commit()


def test_room_for_scoring_is_one_call_a_minute_while_a_viva_is_live(db_session: Session) -> None:
    create_viva_session(db_session, state="recording")
    now = datetime.now(UTC)
    # The live vivas' own calls don't count: their share is kept for them anyway.
    _used(db_session, 700, task="follow_up_decision")
    assert room_for_scoring(db_session, now) is True
    _used(db_session, 2_300)
    assert room_for_scoring(db_session, now) is False
    assert room_for_scoring(db_session, now + timedelta(seconds=41)) is True


@pytest.mark.parametrize(("tokens", "room"), [(5_200, True), (5_201, False)])
def test_room_for_scoring_uses_the_whole_limit_when_no_viva_is_live(
    db_session: Session, tokens: int, room: bool
) -> None:
    create_viva_session(db_session, state="submitted")
    _used(db_session, tokens, task="follow_up_decision")
    assert room_for_scoring(db_session, datetime.now(UTC)) is room


def _worker(session: Session, ran: list[str]) -> JobWorker:
    factory = sessionmaker(
        bind=session.connection(),
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )

    def record(context) -> None:
        ran.append(context.job_type)

    return JobWorker(session_factory=factory, handlers={"score": record, "import": record})


def test_worker_leaves_scoring_queued_without_room_and_runs_the_job_behind_it(
    db_session: Session,
) -> None:
    course = create_course(db_session)
    create_viva_session(db_session, state="recording")
    score = create_job(db_session, course=course, job_type="score", status="queued")
    create_job(db_session, course=course, job_type="import", status="queued")
    _used(db_session, 6_000)
    ran: list[str] = []
    worker = _worker(db_session, ran)

    assert worker.run_once() is True
    assert worker.run_once() is False
    assert ran == ["import"]
    db_session.expire_all()
    waiting = db_session.get(Job, score.id)
    assert waiting is not None and waiting.status == "queued"

    # After 10 minutes the viva is scored even without room.
    waiting.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db_session.commit()
    assert worker.run_once() is True
    assert ran == ["import", "score"]
