"""Database constraints and cascade behavior for Stage 1 viva tables (§11)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from tests.factories import create_turn, create_viva_session

from vivacode.models import Flag, IntegrityEvent, SurveyResponse, Turn, VivaSession


def test_integrity_event_constraints_and_cascades(db_session: Session) -> None:
    viva = create_viva_session(db_session, state="question_shown")
    turn = create_turn(db_session, viva_session=viva, seq=1)
    event = IntegrityEvent(
        session_id=viva.id,
        turn_id=turn.id,
        type="tab_hidden",
        source="browser",
        at=datetime.now(UTC),
        detail={"seconds_away": 5},
    )
    db_session.add(event)
    db_session.commit()
    db_session.refresh(event)
    assert event.detail == {"seconds_away": 5}

    # Deleting Turn sets turn_id to NULL rather than deleting the event.
    db_session.delete(turn)
    db_session.commit()
    db_session.expunge_all()
    refreshed_event = db_session.get(IntegrityEvent, event.id)
    assert refreshed_event is not None
    assert refreshed_event.turn_id is None

    # Deleting VivaSession cascades to IntegrityEvent.
    viva_row = db_session.get(VivaSession, viva.id)
    assert viva_row is not None
    db_session.delete(viva_row)
    db_session.commit()
    db_session.expunge_all()
    assert db_session.get(IntegrityEvent, event.id) is None


def test_integrity_event_rejects_invalid_type_or_source(db_session: Session) -> None:
    viva = create_viva_session(db_session, state="question_shown")
    db_session.add(
        IntegrityEvent(
            session_id=viva.id,
            type="not_a_valid_type",
            source="browser",
            at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    db_session.add(
        IntegrityEvent(
            session_id=viva.id,
            type="tab_hidden",
            source="student",
            at=datetime.now(UTC),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_flag_constraints_and_cascades(db_session: Session) -> None:
    viva = create_viva_session(db_session, state="submitted")
    turn = create_turn(db_session, viva_session=viva, seq=1)
    flag = Flag(
        session_id=viva.id,
        turn_id=turn.id,
        type="slow_start",
        reason="Started speaking after 14 s (your median: 3 s).",
        severity="info",
    )
    db_session.add(flag)
    db_session.commit()
    db_session.refresh(flag)
    assert flag.marked_not_useful is False

    db_session.delete(turn)
    db_session.commit()
    db_session.expunge_all()
    refreshed_flag = db_session.get(Flag, flag.id)
    assert refreshed_flag is not None
    assert refreshed_flag.turn_id is None

    viva_row = db_session.get(VivaSession, viva.id)
    assert viva_row is not None
    db_session.delete(viva_row)
    db_session.commit()
    db_session.expunge_all()
    assert db_session.get(Flag, flag.id) is None


def test_flag_rejects_invalid_type_or_severity(db_session: Session) -> None:
    viva = create_viva_session(db_session, state="submitted")
    db_session.add(
        Flag(
            session_id=viva.id,
            type="bogus_flag",
            reason="Nope",
            severity="info",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    db_session.add(
        Flag(
            session_id=viva.id,
            type="slow_start",
            reason="Slow",
            severity="critical",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()


def test_survey_response_unique_per_session_and_cascades(db_session: Session) -> None:
    viva = create_viva_session(db_session, state="submitted")
    survey = SurveyResponse(
        session_id=viva.id,
        answers={"q1": 5, "q2": 4},
        comment="Fair questions.",
    )
    db_session.add(survey)
    db_session.commit()

    viva_id = viva.id
    survey_id = survey.id
    duplicate = SurveyResponse(
        session_id=viva_id,
        answers={"q1": 1},
    )
    db_session.add(duplicate)
    with pytest.raises(IntegrityError):
        db_session.flush()
    db_session.rollback()

    # Re-fetch after rollback and verify cascade delete.
    db_session.expunge_all()
    persisted_viva = db_session.get(VivaSession, viva_id)
    assert persisted_viva is not None
    persisted_turn_count = (
        db_session.query(Turn).filter(Turn.session_id == persisted_viva.id).count()
    )
    assert persisted_turn_count == 0
    db_session.delete(persisted_viva)
    db_session.commit()
    db_session.expunge_all()
    assert db_session.get(SurveyResponse, survey_id) is None
