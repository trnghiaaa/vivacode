"""Timing rules on PATCH /assignments/{id} and GET /assignments/{id}/timing-estimate
(M13, design section 6, L6)."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    create_assignment,
    create_course,
    create_user,
    csrf_headers,
    sign_in,
)

from vivacode.models import Assignment, Course, User
from vivacode.schemas.assignments import default_assignment_settings

# 09:00 on 10 March to 23:59 on 17 March, Vietnam time (UTC+7).
OPENS = datetime(2027, 3, 10, 2, 0, tzinfo=UTC)
CLOSES = datetime(2027, 3, 17, 16, 59, tzinfo=UTC)
VIETNAM = "+07:00"


def _vn(moment: datetime) -> str:
    """The same instant written in Vietnam time, as L6 would send it after conversion."""
    return (moment + timedelta(hours=7)).replace(tzinfo=None).isoformat() + VIETNAM


def _utc(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, f"/api/v1{path}", json=body, headers=csrf_headers(client))


def _setup(db_session: Session, **kwargs: Any) -> tuple[User, Course, Assignment]:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=OPENS - timedelta(days=1),
        viva_opens_at=OPENS,
        viva_closes_at=CLOSES,
        **kwargs,
    )
    return owner, course, assignment


def _lock(db_session: Session, assignment: Assignment) -> None:
    assignment.settings_locked_at = datetime.now(UTC)
    db_session.commit()


def _estimate(client: TestClient, assignment: Assignment, query: str = "") -> Any:
    return client.get(f"/api/v1/assignments/{assignment.id}/timing-estimate{query}")


# Timing estimate -------------------------------------------------------------------------


def test_timing_estimate_default_timings_match_section_6(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)

    resp = _estimate(client, assignment)

    assert resp.status_code == 200
    assert resp.json() == {
        "standard_minutes": 17,
        "longest_minutes": 27,
        "slot_minutes": 30,
        "grace_minutes": 45,
        "suggested_cap": 4,
        "turn_seconds": 115,
        "follow_ups": 6,
    }


def test_timing_estimate_uses_given_timings_over_saved_ones(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)

    resp = _estimate(
        client,
        assignment,
        "?thinking_seconds=30&answer_seconds=120&follow_ups_per_question=2&follow_ups_per_viva=6",
    )
    no_follow_ups = _estimate(client, assignment, "?follow_ups_per_question=0")

    assert resp.status_code == 200
    assert resp.json() == {
        "standard_minutes": 24,
        "longest_minutes": 39,
        "slot_minutes": 40,
        "grace_minutes": 55,
        "suggested_cap": 5,
        "turn_seconds": 165,
        "follow_ups": 6,
    }
    # 8 turns of 115 s: 920 s.
    assert no_follow_ups.json()["follow_ups"] == 0
    assert no_follow_ups.json()["longest_minutes"] == 16
    # The estimate never saves anything.
    db_session.refresh(assignment)
    assert assignment.settings == default_assignment_settings()


def test_timing_estimate_timings_left_out_use_saved_settings(
    client: TestClient, db_session: Session
) -> None:
    settings = {**default_assignment_settings(), "thinking_seconds": 30, "answer_seconds": 120}
    owner, _, assignment = _setup(db_session, settings=settings)
    sign_in(client, owner)

    resp = _estimate(client, assignment, "?follow_ups_per_viva=6")

    assert resp.json()["turn_seconds"] == 165


def test_timing_estimate_out_of_range_or_not_a_number_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)

    out_of_range = _estimate(client, assignment, "?thinking_seconds=31&answer_seconds=44")
    not_a_number = _estimate(client, assignment, "?follow_ups_per_viva=many")

    assert out_of_range.status_code == 422
    assert out_of_range.json()["error"]["code"] == "validation_error"
    assert out_of_range.json()["error"]["fields"] == {
        "thinking_seconds": "Must be between 0 and 30.",
        "answer_seconds": "Must be between 45 and 120.",
    }
    assert not_a_number.status_code == 422
    assert "follow_ups_per_viva" in not_a_number.json()["error"]["fields"]


def test_timing_estimate_tutor_reads_other_lecturer_and_student_get_not_found(
    client: TestClient, db_session: Session
) -> None:
    _, course, assignment = _setup(db_session)
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    student = create_user(db_session, role="student")
    add_course_member(db_session, course=course, user=student, role="student")
    other_lecturer = create_user(db_session, role="lecturer")
    create_course(db_session, owner=other_lecturer)

    sign_in(client, tutor)
    tutor_resp = _estimate(client, assignment)
    sign_in(client, other_lecturer)
    other_resp = _estimate(client, assignment)
    sign_in(client, student)
    student_resp = _estimate(client, assignment)

    assert tutor_resp.status_code == 200
    assert other_resp.status_code == 404
    assert other_resp.json()["error"]["code"] == "not_found"
    assert student_resp.status_code == 404


def test_timing_estimate_unknown_assignment_returns_not_found(
    client: TestClient, db_session: Session
) -> None:
    owner, _, _ = _setup(db_session)
    sign_in(client, owner)

    resp = client.get("/api/v1/assignments/00000000-0000-0000-0000-000000000000/timing-estimate")

    assert resp.status_code == 404


# Ranges on save --------------------------------------------------------------------------


def test_patch_settings_out_of_range_names_each_field_and_saves_nothing(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {
            "title": "Not saved",
            "settings": {
                "thinking_seconds": 31,
                "answer_seconds": 44,
                "follow_ups_per_question": 3,
                "follow_ups_per_viva": 7,
                "concurrency_cap": 0,
            },
        },
    )

    assert resp.status_code == 422
    assert resp.json()["error"]["fields"] == {
        "settings.thinking_seconds": "Must be between 0 and 30.",
        "settings.answer_seconds": "Must be between 45 and 120.",
        "settings.follow_ups_per_question": "Must be between 0 and 2.",
        "settings.follow_ups_per_viva": "Must be between 0 and 6.",
        "settings.concurrency_cap": "Must be between 1 and 20.",
    }
    db_session.refresh(assignment)
    assert assignment.title != "Not saved"
    assert assignment.settings == default_assignment_settings()


def test_patch_settings_range_edges_are_accepted(client: TestClient, db_session: Session) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)
    path = f"/assignments/{assignment.id}"

    lowest = _send(
        client,
        "PATCH",
        path,
        {"settings": {"thinking_seconds": 0, "answer_seconds": 45, "follow_ups_per_viva": 0}},
    )
    highest = _send(
        client,
        "PATCH",
        path,
        {"settings": {"thinking_seconds": 30, "answer_seconds": 120, "follow_ups_per_viva": 6}},
    )

    assert (lowest.status_code, highest.status_code) == (200, 200)
    assert highest.json()["settings"]["answer_seconds"] == 120


def test_patch_question_mix_merges_and_must_add_up_to_8(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)
    path = f"/assignments/{assignment.id}"

    nine = _send(client, "PATCH", path, {"settings": {"question_mix": {"trace": 2}}})
    seven = _send(client, "PATCH", path, {"settings": {"question_mix": {"why": 2}}})
    moved = _send(client, "PATCH", path, {"settings": {"question_mix": {"why": 2, "trace": 2}}})

    assert nine.status_code == 422
    assert nine.json()["error"]["fields"] == {
        "settings.question_mix": "The question mix must add up to 8; it adds up to 9."
    }
    assert seven.status_code == 422
    assert moved.status_code == 200
    assert moved.json()["settings"]["question_mix"] == {
        "explain": 2,
        "why": 2,
        "what_if": 2,
        "trace": 2,
    }


def test_patch_slot_length_checked_against_longest_viva_only_while_slots_are_on(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)
    path = f"/assignments/{assignment.id}"
    longest = {"thinking_seconds": 30, "answer_seconds": 120}

    # Slots off: the 30-minute default stays, and longer timings still save.
    off = _send(client, "PATCH", path, {"settings": longest})
    # Turning slots on with 30-minute slots: the longest viva is now 38.5 minutes.
    too_short = _send(client, "PATCH", path, {"settings": {"slots": {"enabled": True}}})
    long_enough = _send(
        client, "PATCH", path, {"settings": {"slots": {"enabled": True, "slot_minutes": 40}}}
    )
    # With slots on, timings that no longer fit the slot are refused.
    shorter_slot = _send(client, "PATCH", path, {"settings": {"slots": {"slot_minutes": 35}}})

    assert off.status_code == 200
    assert too_short.status_code == 422
    assert too_short.json()["error"]["fields"] == {
        "settings.slots.slot_minutes": (
            "Must be at least 40 minutes, the longest viva with these timings."
        )
    }
    assert long_enough.status_code == 200
    assert shorter_slot.status_code == 422


# Settings lock ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "settings",
    [
        {"thinking_seconds": 20},
        {"answer_seconds": 120},
        {"follow_ups_per_question": 1},
        {"follow_ups_per_viva": 3},
        {"question_mix": {"why": 2, "trace": 2}},
        {"per_type_timings": {"trace": {"thinking_seconds": 20, "answer_seconds": 120}}},
    ],
    ids=lambda settings: next(iter(settings)),
)
def test_patch_locked_refuses_every_timing_field_and_the_mix(
    client: TestClient, db_session: Session, settings: dict[str, Any]
) -> None:
    owner, _, assignment = _setup(db_session)
    _lock(db_session, assignment)
    sign_in(client, owner)

    resp = _send(client, "PATCH", f"/assignments/{assignment.id}", {"settings": settings})

    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    db_session.refresh(assignment)
    assert assignment.settings == default_assignment_settings()


def test_patch_locked_allows_the_same_timings_and_unlocked_settings(
    client: TestClient, db_session: Session
) -> None:
    owner, _, assignment = _setup(db_session)
    _lock(db_session, assignment)
    sign_in(client, owner)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {
            "settings": {
                "thinking_seconds": 10,
                "answer_seconds": 90,
                "question_mix": {"explain": 2},
                "concurrency_cap": 8,
                "language": "vi",
            }
        },
    )

    assert resp.status_code == 200
    assert resp.json()["settings"]["concurrency_cap"] == 8


def test_timing_estimate_still_works_once_locked(client: TestClient, db_session: Session) -> None:
    owner, _, assignment = _setup(db_session)
    _lock(db_session, assignment)
    sign_in(client, owner)

    assert _estimate(client, assignment).json()["longest_minutes"] == 27


# Viva window edges, in UTC and Vietnam time -----------------------------------------------


@pytest.mark.parametrize("write", [_utc, _vn], ids=["utc", "vietnam"])
def test_patch_window_must_close_after_it_opens(
    client: TestClient, db_session: Session, write: Any
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)
    path = f"/assignments/{assignment.id}"

    same = _send(client, "PATCH", path, {"viva_closes_at": write(OPENS)})
    before = _send(client, "PATCH", path, {"viva_closes_at": write(OPENS - timedelta(seconds=1))})
    one_second = _send(
        client, "PATCH", path, {"viva_closes_at": write(OPENS + timedelta(seconds=1))}
    )

    assert (same.status_code, before.status_code) == (422, 422)
    assert same.json()["error"]["fields"] == {
        "viva_closes_at": "The viva window must close after it opens."
    }
    assert one_second.status_code == 200
    db_session.refresh(assignment)
    assert assignment.viva_closes_at == OPENS + timedelta(seconds=1)


@pytest.mark.parametrize("write", [_utc, _vn], ids=["utc", "vietnam"])
def test_patch_window_shortened_freely_before_any_student_starts(
    client: TestClient, db_session: Session, write: Any
) -> None:
    owner, _, assignment = _setup(db_session)
    sign_in(client, owner)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {
            "viva_opens_at": write(OPENS + timedelta(days=1)),
            "viva_closes_at": write(CLOSES - timedelta(days=1)),
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert datetime.fromisoformat(body["viva_opens_at"]) == OPENS + timedelta(days=1)
    assert datetime.fromisoformat(body["viva_closes_at"]) == CLOSES - timedelta(days=1)
    db_session.refresh(assignment)
    # The same instants whichever offset they were sent with. (The offset the
    # API answers with follows the database time zone: docs/fix-later.md.)
    assert assignment.viva_opens_at == OPENS + timedelta(days=1)
    assert assignment.viva_closes_at == CLOSES - timedelta(days=1)


@pytest.mark.parametrize("write", [_utc, _vn], ids=["utc", "vietnam"])
@pytest.mark.parametrize(
    ("field", "shift", "expected"),
    [
        ("viva_closes_at", timedelta(0), 200),
        ("viva_closes_at", timedelta(seconds=1), 200),
        ("viva_closes_at", -timedelta(seconds=1), 409),
        ("viva_opens_at", timedelta(0), 200),
        ("viva_opens_at", -timedelta(seconds=1), 200),
        ("viva_opens_at", timedelta(seconds=1), 409),
    ],
    ids=["close-same", "close-later", "close-earlier", "open-same", "open-earlier", "open-later"],
)
def test_patch_window_once_started_extends_but_never_shortens(
    client: TestClient,
    db_session: Session,
    write: Any,
    field: str,
    shift: timedelta,
    expected: int,
) -> None:
    owner, _, assignment = _setup(db_session)
    _lock(db_session, assignment)
    sign_in(client, owner)
    current = OPENS if field == "viva_opens_at" else CLOSES

    resp = _send(client, "PATCH", f"/assignments/{assignment.id}", {field: write(current + shift)})

    assert resp.status_code == expected
    db_session.refresh(assignment)
    if expected == 200:
        assert getattr(assignment, field) == current + shift
    else:
        assert resp.json()["error"]["code"] == "conflict"
        assert (assignment.viva_opens_at, assignment.viva_closes_at) == (OPENS, CLOSES)


def test_patch_window_can_be_extended_after_it_has_closed(
    client: TestClient, db_session: Session
) -> None:
    owner = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=owner)
    closed = datetime.now(UTC) - timedelta(hours=1)
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=closed - timedelta(days=8),
        viva_opens_at=closed - timedelta(days=7),
        viva_closes_at=closed,
    )
    _lock(db_session, assignment)
    sign_in(client, owner)
    reopened = datetime.now(UTC) + timedelta(days=1)

    resp = _send(
        client, "PATCH", f"/assignments/{assignment.id}", {"viva_closes_at": _vn(reopened)}
    )

    assert resp.status_code == 200
    db_session.refresh(assignment)
    assert assignment.viva_closes_at == reopened
