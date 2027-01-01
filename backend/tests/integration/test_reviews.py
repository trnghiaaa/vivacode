"""Viva review routes for staff (PBI-24, L10, L11, M16): the Vivas list, the
review page, score overrides, the decision with its version, and marking a
transcript or a flag. Who may call each route is also checked by the permission
matrix (tests/permissions.py)."""

import threading
import uuid
from collections.abc import Callable, Generator
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_flag,
    create_repository,
    create_repository_file,
    create_score,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.email import Mailer, MemoryBackend
from vivacode.models import (
    AnalysisFlag,
    AuditLog,
    Decision,
    Flag,
    Question,
    Score,
    Turn,
    User,
    VivaSession,
)
from vivacode.models import Course as CourseRow
from vivacode.schemas.reviews import (
    DecisionRequest,
    FlagChange,
    ScoreOverrideRequest,
)
from vivacode.services import reviews as review_service

SOURCE = "\n".join(f"line {n}" for n in range(1, 21)) + "\n"


class Course:
    """A course with a lecturer, a tutor, an assignment and a team of students."""

    def __init__(self, db_session: Session) -> None:
        self.db = db_session
        self.owner = create_user(db_session, role="lecturer", display_name="Dr Ha")
        self.course = create_course(db_session, owner=self.owner, code="ISYS2101")
        self.tutor = create_user(db_session, role="tutor", display_name="Tutor Lan")
        add_course_member(db_session, course=self.course, user=self.tutor, role="tutor")
        self.assignment = create_assignment(db_session, course=self.course, title="Assignment 2")
        self.team = create_team(db_session, assignment=self.assignment, name="Team 1")
        self.repo = create_repository(db_session, team=self.team, status="analysed")
        create_repository_file(
            db_session,
            repository=self.repo,
            file_path="src/Cart.java",
            language="java",
            line_count=20,
            content=SOURCE,
            line_emails=None,
        )

    def student(self, name: str, *, team: bool = True) -> User:
        student = create_user(self.db, role="student", display_name=name)
        add_course_member(self.db, course=self.course, user=student, role="student")
        if team:
            add_team_member(self.db, team=self.team, user=student)
        return student

    def viva(self, student: User, state: str = "submitted", **fields: Any) -> VivaSession:
        viva = create_viva_session(
            self.db,
            assignment=self.assignment,
            user=student,
            state=state,
            **{k: v for k, v in fields.items() if k in ("attempt", "started_at")},
        )
        for key, value in fields.items():
            if key not in ("attempt", "started_at"):
                setattr(viva, key, value)
        self.db.commit()
        return viva

    def question(self, student: User, *, start: int = 8, end: int = 10) -> Question:
        question = Question(
            user_id=student.id,
            assignment_id=self.assignment.id,
            text="Why do you cap the discount at the subtotal?",
            type="why",
            difficulty="medium",
            file_path="src/Cart.java",
            start_line=start,
            end_line=end,
            snippet="\n".join(f"line {n}" for n in range(start, end + 1)),
            expected_points=["It never goes negative.", "The order total stays valid."],
            status="selected",
        )
        self.db.add(question)
        self.db.commit()
        return question


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, path, json=body, headers=csrf_headers(client))


def _audit(db_session: Session, action: str) -> list[AuditLog]:
    return list(db_session.scalars(select(AuditLog).where(AuditLog.action == action)).all())


def _played_viva(
    c: Course, student: User, attempt: int = 1
) -> tuple[VivaSession, Question, dict[str, Turn]]:
    """A submitted voice viva: a question, its answer, a follow-up and its answer."""
    start = datetime(2026, 11, 20, 2, 0, tzinfo=UTC)
    viva = c.viva(
        student, attempt=attempt, started_at=start, finished_at=start + timedelta(minutes=14)
    )
    question = c.question(student)
    asked = create_turn(c.db, viva_session=viva, seq=1, kind="question", text=question.text)
    asked.question_id = question.id
    asked.shown_at = start + timedelta(seconds=5)
    answer = create_turn(
        c.db,
        viva_session=viva,
        seq=2,
        kind="answer",
        text="So the total is never below zero.",
        reply_to=asked,
    )
    answer.question_id = question.id
    answer.started_at = start + timedelta(seconds=20)
    answer.audio_key = f"answers/{viva.id}/{uuid.uuid4()}.webm"
    answer.audio_seconds = Decimal("31.50")
    follow = create_turn(
        c.db, viva_session=viva, seq=3, kind="follow_up", text="What happens to a coupon of 100%?"
    )
    follow.question_id = question.id
    follow.shown_at = start + timedelta(seconds=60)
    silent = create_turn(
        c.db, viva_session=viva, seq=4, kind="answer", text="Thank you.", reply_to=follow
    )
    silent.question_id = question.id
    silent.silent = True
    c.db.commit()
    return viva, question, {"asked": asked, "answer": answer, "follow": follow, "silent": silent}


# GET /assignments/{id}/vivas -------------------------------------------------------------------


def test_list_shows_every_students_latest_viva_and_live_counts(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    an = c.student("An Nguyen")
    binh = c.student("Binh Tran")
    chi = c.student("Chi Le")
    dung = c.student("Dung Pham")
    c.student("Em Vo", team=False)  # in no team and no viva: not listed
    first = c.viva(an, "reset", attempt=1, reset_type="technical")
    latest = c.viva(
        an,
        "submitted",
        attempt=2,
        started_at=datetime(2026, 11, 20, 2, 0, tzinfo=UTC),
        finished_at=datetime(2026, 11, 20, 2, 12, 30, tzinfo=UTC),
    )
    c.viva(binh, "recording")
    c.viva(chi, "paused", paused_reason="interruptions", current_question=3)
    db_session.add(Decision(session_id=latest.id, reviewer_id=c.owner.id, outcome="concern"))
    db_session.commit()
    sign_in(client, c.tutor)

    resp = client.get(f"/api/v1/assignments/{c.assignment.id}/vivas")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    rows = {row["student"]["name"]: row for row in body["items"]}
    assert list(rows) == ["An Nguyen", "Binh Tran", "Chi Le", "Dung Pham"]
    assert rows["An Nguyen"]["id"] == str(latest.id) != str(first.id)
    assert (rows["An Nguyen"]["status"], rows["An Nguyen"]["attempt"]) == ("submitted", 2)
    assert rows["An Nguyen"]["duration_seconds"] == 750
    assert rows["An Nguyen"]["decision"] == "concern"
    assert rows["An Nguyen"]["team"] == "Team 1"
    assert rows["Binh Tran"]["status"] == "in_progress"
    assert rows["An Nguyen"]["can_reset"] is True
    assert rows["Binh Tran"]["can_reset"] is True
    assert rows["Chi Le"]["can_reset"] is True
    assert rows["Chi Le"]["paused"] == {"reason": "interruptions", "question": 3}
    assert rows["Chi Le"]["can_continue"] is True
    assert rows["Binh Tran"]["can_continue"] is False
    assert rows["Dung Pham"] | {"student": None} == {
        "id": None,
        "student": None,
        "team": "Team 1",
        "status": "not_started",
        "attempt": 1,
        "started_at": None,
        "duration_seconds": None,
        "averages": None,
        "flags": {"review": 0, "info": 0},
        "decision": None,
        "appeal_waiting": False,
        "paused": None,
        "can_reset": False,
        "can_continue": False,
    }
    assert dung.id  # listed from the team, with no viva yet
    assert body["live"] == {"in_progress": 1, "waiting": 0, "paused": 1}


def _start(hour: int) -> datetime:
    return datetime(2026, 11, 20, hour, tzinfo=UTC)


def _order(client: TestClient, c: Course) -> list[str]:
    """The students' names in the order the list returns them."""
    resp = client.get(f"/api/v1/assignments/{c.assignment.id}/vivas")
    assert resp.status_code == 200, resp.text
    return [row["student"]["name"] for row in resp.json()["items"]]


def test_list_puts_review_flags_first_then_the_latest_start(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    c.student("An Nguyen")  # no viva at all
    c.viva(c.student("Binh Tran"), "ready")
    c.viva(c.student("Chi Le"), started_at=_start(5))
    info = c.viva(c.student("Dung Pham"), started_at=_start(4))
    early = c.viva(c.student("Em Vo"), started_at=_start(1))
    late = c.viva(c.student("Giang Do"), started_at=_start(2))
    unstarted = c.student("Hoa Bui")
    c.viva(unstarted, "ready")
    # Info flags don't move a viva up, however many it has, and neither do more review flags.
    for kind in ("low_confidence", "big_gap", "slow_start"):
        create_flag(db_session, viva_session=info, type=kind)
    create_flag(db_session, viva_session=early, severity="review", type="injection")
    create_flag(db_session, viva_session=early, severity="review", type="no_evidence")
    create_flag(db_session, viva_session=late, severity="review", type="injection")
    # A commit mismatch is a review flag, even on a viva nobody has started.
    db_session.add(
        AnalysisFlag(
            repository_id=c.repo.id, user_id=unstarted.id, type="commit_mismatch", detail="Forged."
        )
    )
    db_session.commit()
    sign_in(client, c.tutor)

    assert _order(client, c) == [
        "Giang Do",
        "Em Vo",
        "Hoa Bui",
        "Chi Le",
        "Dung Pham",
        "An Nguyen",
        "Binh Tran",
    ]


def test_list_breaks_ties_by_student_name(client: TestClient, db_session: Session) -> None:
    c = Course(db_session)
    for name in ("binh Tran", "Chi Le", "An Nguyen"):
        viva = c.viva(c.student(name), started_at=_start(2))
        create_flag(db_session, viva_session=viva, severity="review", type="injection")
    for name in ("Em Vo", "Dung Pham"):
        c.viva(c.student(name), started_at=_start(3))
    for name in ("Hoa Bui", "Giang Do"):
        c.student(name)
    sign_in(client, c.tutor)

    assert _order(client, c) == [
        "An Nguyen",
        "binh Tran",
        "Chi Le",
        "Dung Pham",
        "Em Vo",
        "Giang Do",
        "Hoa Bui",
    ]


def test_not_useful_flags_stop_counting_in_the_order_but_a_decision_changes_nothing(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    flagged = c.viva(c.student("An Nguyen"), started_at=_start(1))
    c.viva(c.student("Binh Tran"), started_at=_start(2))
    flag = create_flag(db_session, viva_session=flagged, severity="review", type="injection")
    sign_in(client, c.tutor)
    assert _order(client, c) == ["An Nguyen", "Binh Tran"]

    decided = _send(
        client,
        "POST",
        f"/api/v1/vivas/{flagged.id}/decision",
        {"decision": "accept", "note": "", "version": 0},
    )
    assert decided.status_code == 200, decided.text
    assert _order(client, c) == ["An Nguyen", "Binh Tran"]

    path = f"/api/v1/flags/{flag.id}"
    assert _send(client, "PATCH", path, {"not_useful": True}).status_code == 200
    assert _order(client, c) == ["Binh Tran", "An Nguyen"]

    assert _send(client, "PATCH", path, {"not_useful": False}).status_code == 200
    assert _order(client, c) == ["An Nguyen", "Binh Tran"]


def test_list_of_another_courses_assignment_is_not_found(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    other = create_user(db_session, role="lecturer")
    create_course(db_session, owner=other)
    sign_in(client, other)

    assert client.get(f"/api/v1/assignments/{c.assignment.id}/vivas").status_code == 404


# GET /vivas/{id}/review ------------------------------------------------------------------------


def test_review_groups_answers_and_follow_ups_under_their_question(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    student = c.student("An Nguyen")
    viva, question, turns = _played_viva(c, student)
    sign_in(client, c.owner)

    resp = client.get(f"/api/v1/vivas/{viva.id}/review")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["student"] == {"id": str(student.id), "name": "An Nguyen"}
    assert (body["team"], body["status"], body["mode"]) == ("Team 1", "submitted", "voice")
    assert body["assignment"]["title"] == "Assignment 2"
    assert body["course"]["code"] == "ISYS2101"
    assert body["duration_seconds"] == 840
    assert (body["averages"], body["decision"], body["version"]) == (None, None, 0)
    [asked] = body["questions"]
    assert (asked["index"], asked["type"], asked["text"]) == (1, "why", question.text)
    assert (asked["file_path"], asked["start_line"], asked["end_line"]) == ("src/Cart.java", 8, 10)
    assert asked["code"]["first_line"] == 5
    assert asked["code"]["text"].splitlines() == [f"line {n}" for n in range(5, 14)]
    assert asked["scores"] == []
    answer, follow = asked["turns"]
    assert answer == {
        "id": str(turns["answer"].id),
        "kind": "answer",
        "question": None,
        "offset_seconds": 20.0,
        "audio_seconds": 31.5,
        "audio_url": f"/api/v1/turns/{turns['answer'].id}/audio",
        "transcript": "So the total is never below zero.",
        "not_accurate": False,
    }
    assert (follow["kind"], follow["question"]) == (
        "follow_up",
        "What happens to a coupon of 100%?",
    )
    # Silent clip: no audio, and the text Whisper invented is hidden.
    assert (follow["audio_url"], follow["transcript"], follow["offset_seconds"]) == (None, "", 60.0)


def test_review_lists_analysis_flags_attempts_and_position(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    an = c.student("An Nguyen")
    binh = c.student("Binh Tran")
    chi = c.student("Chi Le")
    old = c.viva(binh, "reset", attempt=1, reset_type="second_chance", reset_by=c.owner.id)
    old.reset_reason = "Fire alarm."
    viva, _, _ = _played_viva(c, binh, attempt=2)
    # The list's order: the two with a commit mismatch by latest start, then An.
    chi_viva = c.viva(chi, "submitted", started_at=_start(3))
    an_viva = c.viva(an, "submitted", started_at=_start(4))
    db_session.add_all(
        [
            AnalysisFlag(
                repository_id=c.repo.id,
                user_id=binh.id,
                type="late_push",
                detail="Pushed 2 hours after the deadline.",
            ),
            AnalysisFlag(
                repository_id=c.repo.id,
                user_id=chi.id,
                type="commit_mismatch",
                file_path="src/Cart.java",
                line=9,
                detail="Committed by Chi Le with Binh Tran as the author.",
            ),
            # Someone else's flag on code this viva didn't ask about: not shown.
            AnalysisFlag(
                repository_id=c.repo.id,
                user_id=chi.id,
                type="commit_mismatch",
                file_path="src/Other.java",
                detail="Not about this viva.",
            ),
            # Other flag types are not part of the review page.
            AnalysisFlag(
                repository_id=c.repo.id,
                user_id=binh.id,
                type="low_contribution",
                detail="Too little code.",
            ),
        ]
    )
    db_session.commit()
    sign_in(client, c.tutor)

    body = client.get(f"/api/v1/vivas/{viva.id}/review").json()

    assert [(f["kind"], f["title"], f["question"]) for f in body["flags"]] == [
        ("review", "Commit author mismatch", 1),
        ("info", "Pushed after the deadline", None),
    ]
    assert [(a["number"], a["reset"]) for a in body["attempts"]] == [
        (2, None),
        (1, {"type": "second_chance", "note": "Fire alarm.", "by": "Dr Ha"}),
    ]
    assert body["position"] == {
        "index": 2,
        "total": 3,
        "previous_id": str(chi_viva.id),
        "next_id": str(an_viva.id),
    }


def test_previous_and_next_follow_the_lists_flagged_first_order(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    c.viva(c.student("An Nguyen"), started_at=_start(3))
    c.viva(c.student("Binh Tran"), "ready")
    c.student("Chi Le")  # listed, with no viva to open
    dung = c.student("Dung Pham")
    old = c.viva(dung, "reset", attempt=1, reset_type="technical", started_at=_start(5))
    # A flag on an old attempt doesn't count for the newest one.
    create_flag(db_session, viva_session=old, severity="review", type="injection")
    c.viva(dung, attempt=2, started_at=_start(4))
    for name, hour in (("Em Vo", 1), ("Giang Do", 2)):
        viva = c.viva(c.student(name), started_at=_start(hour))
        create_flag(db_session, viva_session=viva, severity="review", type="injection")
    sign_in(client, c.tutor)
    items = client.get(f"/api/v1/assignments/{c.assignment.id}/vivas").json()["items"]
    listed = [row["id"] for row in items if row["id"] is not None]
    assert [row["student"]["name"] for row in items] == [
        "Giang Do",
        "Em Vo",
        "Dung Pham",
        "An Nguyen",
        "Binh Tran",
        "Chi Le",
    ]

    positions = [
        client.get(f"/api/v1/vivas/{viva_id}/review").json()["position"] for viva_id in listed
    ]

    assert positions == [
        {
            "index": place + 1,
            "total": 5,
            "previous_id": listed[place - 1] if place > 0 else None,
            "next_id": listed[place + 1] if place < 4 else None,
        }
        for place in range(5)
    ]
    # An old attempt isn't on the list, so it has no neighbours.
    assert client.get(f"/api/v1/vivas/{old.id}/review").json()["position"] == {
        "index": 0,
        "total": 5,
        "previous_id": None,
        "next_id": None,
    }


def test_review_of_a_practice_viva_or_another_course_is_not_found(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva = c.viva(c.student("An Nguyen"))
    practice = VivaSession(user_id=viva.user_id, assignment_id=None, is_practice=True)
    db_session.add(practice)
    db_session.commit()
    sign_in(client, c.owner)

    assert client.get(f"/api/v1/vivas/{practice.id}/review").status_code == 404
    assert client.get(f"/api/v1/vivas/{uuid.uuid4()}/review").status_code == 404
    outsider = create_user(db_session, role="tutor")
    sign_in(client, outsider)
    assert client.get(f"/api/v1/vivas/{viva.id}/review").status_code == 404


# POST /vivas/{id}/decision -----------------------------------------------------------------------


def test_decision_moves_the_viva_to_reviewed_and_writes_an_audit_row(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva = c.viva(c.student("An Nguyen"))
    sign_in(client, c.tutor)
    path = f"/api/v1/vivas/{viva.id}/decision"

    resp = _send(
        client, "POST", path, {"decision": "accept", "note": " Clear answers. ", "version": 0}
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["version"] == 1
    assert (body["decision"]["value"], body["decision"]["note"], body["decision"]["by"]) == (
        "accept",
        "Clear answers.",
        "Tutor Lan",
    )
    db_session.refresh(viva)
    assert viva.state == "reviewed"
    row = _audit(db_session, "decide")[0]
    assert (row.entity, row.actor_id) == ("Decision", c.tutor.id)
    assert row.before == {"session_id": str(viva.id), "outcome": None, "state": "submitted"}
    assert row.after == {"session_id": str(viva.id), "outcome": "accept", "state": "reviewed"}
    # The note is staff text: it stays out of the audit log.
    assert "note" not in (row.after or {})

    review = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    assert (review["status"], review["version"], review["decision"]["value"]) == (
        "reviewed",
        1,
        "accept",
    )


def test_an_outdated_version_gets_conflict_and_a_change_adds_a_row(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva = c.viva(c.student("An Nguyen"))
    path = f"/api/v1/vivas/{viva.id}/decision"
    sign_in(client, c.owner)
    assert _send(client, "POST", path, {"decision": "accept", "version": 0}).status_code == 200

    # The tutor's page still shows version 0: someone saved first.
    sign_in(client, c.tutor)
    stale = _send(client, "POST", path, {"decision": "concern", "version": 0})
    assert stale.status_code == 409
    assert "Reload" in stale.json()["error"]["message"]

    changed = _send(
        client,
        "POST",
        path,
        {"decision": "needs_follow_up", "note": "Meet in person.", "version": 1},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == 2
    rows = list(
        db_session.scalars(
            select(Decision).where(Decision.session_id == viva.id).order_by(Decision.decided_at)
        ).all()
    )
    assert [row.outcome for row in rows] == ["accept", "needs_follow_up"]
    assert rows[1].based_on_id == rows[0].id
    # One audit row per saved decision, none for the refused one.
    audit = {row.entity_id: row for row in _audit(db_session, "decide")}
    assert set(audit) == {rows[0].id, rows[1].id}
    change = audit[rows[1].id]
    assert change.actor_id == c.tutor.id
    assert (change.before["outcome"], change.after["outcome"]) == ("accept", "needs_follow_up")
    db_session.refresh(viva)
    assert viva.state == "reviewed"
    listed = client.get(f"/api/v1/assignments/{c.assignment.id}/vivas").json()["items"][0]
    assert listed["decision"] == "needs_follow_up"


def test_decision_needs_a_submitted_viva_and_a_valid_body(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    running = c.viva(c.student("An Nguyen"), "recording")
    submitted = c.viva(c.student("Binh Tran"))
    sign_in(client, c.owner)

    refused = _send(
        client, "POST", f"/api/v1/vivas/{running.id}/decision", {"decision": "accept", "version": 0}
    )
    assert refused.status_code == 409
    path = f"/api/v1/vivas/{submitted.id}/decision"
    for body in (
        {"decision": "follow_up", "version": 0},
        {"decision": "accept", "version": -1},
        {"decision": "accept"},
        {"decision": "accept", "version": 0, "note": "x" * 2001},
    ):
        resp = _send(client, "POST", path, body)
        assert resp.status_code == 422, body
    assert db_session.scalars(select(Decision)).all() == []


# PATCH /turns/{id} -------------------------------------------------------------------------------


def test_marking_a_transcript_not_accurate(client: TestClient, db_session: Session) -> None:
    c = Course(db_session)
    viva, _, turns = _played_viva(c, c.student("An Nguyen"))
    answer = turns["answer"]
    sign_in(client, c.tutor)
    path = f"/api/v1/turns/{answer.id}"

    marked = _send(client, "PATCH", path, {"not_accurate": True})
    assert marked.status_code == 200, marked.text
    assert marked.json() == {"id": str(answer.id), "not_accurate": True}
    assert _send(client, "PATCH", path, {"not_accurate": True}).status_code == 200
    review = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    assert review["questions"][0]["turns"][0]["not_accurate"] is True
    assert len(_audit(db_session, "mark_not_accurate")) == 1  # repeating changes nothing

    cleared = _send(client, "PATCH", path, {"not_accurate": False})
    assert cleared.json()["not_accurate"] is False
    assert _audit(db_session, "clear_not_accurate")[0].after == {"not_accurate": False}


def test_only_an_answer_can_be_marked(client: TestClient, db_session: Session) -> None:
    c = Course(db_session)
    _, _, turns = _played_viva(c, c.student("An Nguyen"))
    sign_in(client, c.owner)

    question = _send(client, "PATCH", f"/api/v1/turns/{turns['asked'].id}", {"not_accurate": True})
    assert question.status_code == 409
    missing = _send(client, "PATCH", f"/api/v1/turns/{uuid.uuid4()}", {"not_accurate": True})
    assert missing.status_code == 404
    empty = _send(client, "PATCH", f"/api/v1/turns/{turns['answer'].id}", {})
    assert empty.status_code == 422


# Scores (M15) ------------------------------------------------------------------------------------


def _score(c: Course, viva: VivaSession, question: Question, *values: int) -> None:
    """The AI's three scores for a question, quoting the answer."""
    for criterion, value in zip(("understanding", "reasoning", "ownership"), values, strict=True):
        create_score(
            c.db,
            viva_session=viva,
            question_id=question.id,
            criterion=criterion,
            value=value,
            evidence_quote="never below zero",
        )


def _ask(c: Course, viva: VivaSession, question: Question, seq: int) -> Turn:
    return create_turn(c.db, viva_session=viva, seq=seq, question_id=question.id)


def _shown_score(client: TestClient, viva: VivaSession, question: int, criterion: str) -> str:
    """The ID of the score the review page shows now, or a made-up one when it shows none."""
    review = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    for asked in review.get("questions", []):
        for score in asked["scores"]:
            if (asked["index"], score["criterion"]) == (question, criterion):
                return score["id"]
    return str(uuid.uuid4())


def _override(client: TestClient, viva: VivaSession, **body: Any) -> Any:
    """Override a score from an up-to-date review page, unless `based_on_id` says otherwise."""
    payload = {"question": 1, "criterion": "reasoning", "score": 3, "note": "Clear follow-up."}
    payload |= body
    if "based_on_id" not in payload:
        payload["based_on_id"] = _shown_score(
            client, viva, payload["question"], payload["criterion"]
        )
    return _send(client, "POST", f"/api/v1/vivas/{viva.id}/scores", payload)


def _list_rows(client: TestClient, c: Course) -> dict[str, Any]:
    body = client.get(f"/api/v1/assignments/{c.assignment.id}/vivas").json()
    return {row["student"]["name"]: row for row in body["items"]}


def test_review_shows_each_questions_scores_with_the_rubric_wording(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    _score(c, viva, question, 3, 2, 0)
    # A question the AI returned nothing for: zeros, with no confidence or quote.
    second = c.question(db_session.get(User, viva.user_id), start=12, end=13)
    _ask(c, viva, second, 5)
    for criterion in ("understanding", "reasoning", "ownership"):
        create_score(
            db_session,
            viva_session=viva,
            question_id=second.id,
            criterion=criterion,
            value=0,
            confidence=None,
        )
    sign_in(client, c.owner)

    body = client.get(f"/api/v1/vivas/{viva.id}/review").json()

    first, unscored = body["questions"]
    assert [
        (s["criterion"], s["score"], s["ai_score"], s["level_text"]) for s in first["scores"]
    ] == [
        ("understanding", 3, 3, "Correct and complete"),
        ("reasoning", 2, 2, "Gives a reason"),
        ("ownership", 0, 0, "None"),
    ]
    assert first["scores"][0]["confidence"] == "medium"
    assert first["scores"][0]["quote"] == "never below zero"
    assert first["scores"][0]["overridden"] is None
    assert [
        (s["score"], s["level_text"], s["confidence"], s["quote"]) for s in unscored["scores"]
    ] == [(0, "The AI returned no score", None, None)] * 3
    # A 0 that is no judgement of the answer doesn't lower the averages.
    assert body["averages"] == {"understanding": 3.0, "reasoning": 2.0, "ownership": 0.0}
    assert _list_rows(client, c)["An Nguyen"]["averages"] == body["averages"]


def test_an_answer_that_could_not_be_transcribed_counts_once_a_person_scores_it(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    _score(c, viva, question, 3, 2, 3)
    unheard = c.question(db_session.get(User, viva.user_id), start=12, end=13)
    asked = _ask(c, viva, unheard, 5)
    answer = create_turn(
        db_session, viva_session=viva, seq=6, kind="answer", text=None, reply_to=asked
    )
    answer.question_id = unheard.id
    answer.needs_audio_review = True
    for criterion in ("understanding", "reasoning", "ownership"):
        create_score(
            db_session,
            viva_session=viva,
            question_id=unheard.id,
            criterion=criterion,
            value=0,
            confidence=None,
        )
    db_session.commit()
    sign_in(client, c.owner)

    body = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    assert {s["level_text"] for s in body["questions"][1]["scores"]} == {
        "Not scored: the answer could not be turned into text. Listen to the recording."
    }
    assert body["averages"] == {"understanding": 3.0, "reasoning": 2.0, "ownership": 3.0}

    saved = _override(client, viva, question=2, criterion="reasoning", score=0, note="Listened.")
    assert saved.status_code == 200, saved.text
    assert (saved.json()["score"], saved.json()["level_text"]) == (0, "None")
    body = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    # A person's 0 is a judgement; the two criteria nobody scored are still left out.
    assert body["averages"] == {"understanding": 3.0, "reasoning": 1.0, "ownership": 3.0}


def test_override_adds_a_row_keeps_the_old_one_and_the_newest_counts(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    _score(c, viva, question, 3, 1, 2)
    original = db_session.scalars(select(Score).where(Score.criterion == "reasoning")).one()
    sign_in(client, c.tutor)

    first = _override(client, viva, score=3, note="  Explained it in the follow-up.  ")

    assert first.status_code == 200, first.text
    saved = first.json()
    assert (saved["score"], saved["ai_score"], saved["level_text"]) == (
        3,
        1,
        "Weighs alternatives or consequences",
    )
    assert (saved["overridden"]["by"], saved["overridden"]["note"]) == (
        "Tutor Lan",
        "Explained it in the follow-up.",
    )
    # The page can change it again without reloading.
    assert saved["id"] == _shown_score(client, viva, 1, "reasoning") != str(original.id)
    # The AI's quote and confidence stay beside the new score.
    assert (saved["quote"], saved["confidence"]) == ("never below zero", "medium")

    sign_in(client, c.owner)
    assert _override(client, viva, score=2, note="Two is fairer.").status_code == 200

    db_session.refresh(original)
    assert (original.value, original.source, original.note) == (1, "ai", None)
    rows = db_session.scalars(
        select(Score).where(Score.criterion == "reasoning").order_by(Score.created_at)
    ).all()
    assert [(r.value, r.source, r.scored_by) for r in rows] == [
        (1, "ai", None),
        (3, "human", c.tutor.id),
        (2, "human", c.owner.id),
    ]

    review = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    understanding, reasoning, _ = review["questions"][0]["scores"]
    assert understanding["overridden"] is None
    assert (reasoning["score"], reasoning["ai_score"], reasoning["level_text"]) == (
        2,
        1,
        "Gives a reason",
    )
    assert (reasoning["overridden"]["by"], reasoning["overridden"]["note"]) == (
        "Dr Ha",
        "Two is fairer.",
    )
    assert review["averages"] == {"understanding": 3.0, "reasoning": 2.0, "ownership": 2.0}
    assert _list_rows(client, c)["An Nguyen"]["averages"] == review["averages"]
    # An override isn't a decision: the viva still waits for one.
    assert (review["status"], review["version"]) == ("submitted", 0)

    audit = {row.entity_id: row for row in _audit(db_session, "override")}
    assert set(audit) == {rows[1].id, rows[2].id}
    target = {
        "session_id": str(viva.id),
        "question_id": str(question.id),
        "criterion": "reasoning",
    }
    one, two = audit[rows[1].id], audit[rows[2].id]
    assert (one.entity, one.actor_id, one.course_id) == ("Score", c.tutor.id, c.course.id)
    # The note is staff text: it stays out of the audit log.
    assert one.before == target | {"value": 1, "source": "ai", "confidence": "medium"}
    assert one.after == target | {"value": 3, "source": "human"}
    assert two.before == target | {"value": 3, "source": "human", "confidence": None}
    assert two.after == target | {"value": 2, "source": "human"}


def test_override_wins_over_a_row_with_a_later_timestamp(
    client: TestClient, db_session: Session
) -> None:
    """The server clock can step back between scoring and an override."""
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    create_score(
        db_session,
        viva_session=viva,
        question_id=question.id,
        criterion="reasoning",
        value=1,
        created_at=datetime.now(UTC) + timedelta(hours=1),
    )
    sign_in(client, c.owner)

    assert _override(client, viva, score=3).status_code == 200

    [score] = client.get(f"/api/v1/vivas/{viva.id}/review").json()["questions"][0]["scores"]
    assert (score["score"], score["ai_score"]) == (3, 1)


def test_override_without_a_note_or_with_a_bad_body_is_refused(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    _score(c, viva, question, 3, 1, 2)
    sign_in(client, c.owner)
    path = f"/api/v1/vivas/{viva.id}/scores"
    valid = {
        "question": 1,
        "criterion": "reasoning",
        "score": 3,
        "note": "Why.",
        "based_on_id": _shown_score(client, viva, 1, "reasoning"),
    }

    for field in ("note", "based_on_id"):
        missing = _send(client, "POST", path, {k: v for k, v in valid.items() if k != field})
        assert missing.status_code == 422
        assert field in missing.json()["error"]["fields"]
    for change in (
        {"note": ""},
        {"note": "   "},
        {"note": None},
        {"note": "x" * 2001},
        {"note": "a\x00b"},  # PostgreSQL can't store it
        {"score": 4},
        {"score": -1},
        {"criterion": "style"},
        {"question": 0},
        {"source": "ai"},
    ):
        resp = _send(client, "POST", path, valid | change)
        assert resp.status_code == 422, change
    assert len(db_session.scalars(select(Score)).all()) == 3
    assert _audit(db_session, "override") == []


def test_override_needs_a_submitted_viva_and_a_scored_question(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    scoring = c.viva(c.student("An Nguyen"), "scoring")
    viva, _, _ = _played_viva(c, c.student("Binh Tran"))
    reset, question, _ = _played_viva(c, c.student("Chi Le"))
    reset.state = "reset"  # an old attempt stays read-only, scores and all
    ai = create_score(
        db_session, viva_session=reset, question_id=question.id, criterion="reasoning"
    )
    sign_in(client, c.owner)

    assert _override(client, reset, based_on_id=str(ai.id)).status_code == 409

    assert _override(client, scoring).status_code == 409
    assert _override(client, viva).status_code == 409  # asked, but has no score
    assert _override(client, viva, question=2).status_code == 404  # never asked
    sign_in(client, create_user(db_session, role="tutor"))
    assert _override(client, viva).status_code == 404
    assert db_session.scalars(select(Score)).all() == [ai]


def test_an_override_based_on_an_outdated_score_gets_conflict(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    _score(c, viva, question, 3, 1, 2)
    sign_in(client, c.owner)
    seen = {name: _shown_score(client, viva, 1, name) for name in ("reasoning", "ownership")}
    sign_in(client, c.tutor)
    assert _override(client, viva, score=3).status_code == 200

    sign_in(client, c.owner)  # whose page still shows the AI's scores
    stale = _override(client, viva, score=0, based_on_id=seen["reasoning"])

    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "conflict"
    # Another score of the same viva isn't affected.
    other = _override(client, viva, criterion="ownership", based_on_id=seen["ownership"])
    assert other.status_code == 200, other.text
    scores = client.get(f"/api/v1/vivas/{viva.id}/review").json()["questions"][0]["scores"]
    assert [s["score"] for s in scores] == [3, 3, 3]
    assert len(_audit(db_session, "override")) == 2
    # Once the page shows the tutor's score, it can be changed.
    assert _override(client, viva, score=0).status_code == 200


def test_override_changes_only_the_question_it_names(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    student = c.student("An Nguyen")
    viva, first, _ = _played_viva(c, student)
    second = c.question(student, start=12, end=13)
    _ask(c, viva, second, 5)
    _score(c, viva, first, 3, 1, 2)
    _score(c, viva, second, 0, 0, 0)
    sign_in(client, c.owner)

    assert _override(client, viva, question=2, score=2).status_code == 200

    one, two = client.get(f"/api/v1/vivas/{viva.id}/review").json()["questions"]
    assert [s["score"] for s in one["scores"]] == [3, 1, 2]
    assert [s["score"] for s in two["scores"]] == [0, 2, 0]


def test_a_reviewed_vivas_score_can_be_overridden_and_the_decision_stays(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    _score(c, viva, question, 3, 1, 2)
    sign_in(client, c.owner)
    decision = {"decision": "accept", "note": "", "version": 0}
    path = f"/api/v1/vivas/{viva.id}/decision"
    assert _send(client, "POST", path, decision).status_code == 200

    assert _override(client, viva).status_code == 200

    review = client.get(f"/api/v1/vivas/{viva.id}/review").json()
    assert (review["status"], review["version"]) == ("reviewed", 1)
    assert review["decision"]["value"] == "accept"
    assert review["averages"]["reasoning"] == 3.0


# Flags (M14, M15) --------------------------------------------------------------------------------


def test_review_lists_the_vivas_flags_and_the_list_counts_them(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    an = c.student("An Nguyen")
    binh = c.student("Binh Tran")
    chi = c.student("Chi Le")
    viva, _, turns = _played_viva(c, an)
    second = c.question(an, start=12, end=13)
    asked = _ask(c, viva, second, 5)
    asked.shown_at = viva.started_at + timedelta(seconds=200)
    create_flag(db_session, viva_session=viva, turn=turns["answer"])
    create_flag(
        db_session,
        viva_session=viva,
        turn=asked,
        type="no_evidence",
        reason="No quote.",
        severity="review",
    )
    create_flag(db_session, viva_session=viva, type="big_gap", reason="Strong, then weak.")
    create_flag(
        db_session,
        viva_session=viva,
        turn=turns["silent"],
        type="needs_audio_review",
        reason="Listen.",
        severity="review",
    )
    # Another student's viva keeps its own flags, and so does a reset attempt.
    other = c.viva(binh)
    create_flag(db_session, viva_session=other, type="silent_audio", reason="Silent.")
    old = c.viva(chi, "reset", attempt=1, reset_type="technical")
    create_flag(db_session, viva_session=old, severity="review", type="second_tab")
    c.viva(chi, attempt=2)
    db_session.add(
        AnalysisFlag(
            repository_id=c.repo.id,
            user_id=an.id,
            type="late_push",
            detail="Pushed 2 hours after the deadline.",
        )
    )
    db_session.commit()
    sign_in(client, c.tutor)

    flags = client.get(f"/api/v1/vivas/{viva.id}/review").json()["flags"]

    assert [
        (f["kind"], f["title"], f["question"], f["at_seconds"], f["not_useful"]) for f in flags
    ] == [
        # "review" first; then by moment, with the flags that have none last.
        ("review", "Transcription failed", 1, 60.0, False),
        ("review", "Score without evidence", 2, 200.0, False),
        ("info", "Low AI confidence", 1, 20.0, False),
        ("info", "Big gap between questions", None, None, False),
        ("info", "Pushed after the deadline", None, None, None),
    ]
    assert flags[1]["description"] == "No quote."

    rows = _list_rows(client, c)
    assert rows["An Nguyen"]["flags"] == {"review": 2, "info": 3}
    assert rows["Binh Tran"]["flags"] == {"review": 0, "info": 1}
    assert rows["Chi Le"]["flags"] == {"review": 0, "info": 0}


def test_list_counts_analysis_flags_on_the_code_asked_about(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    an = c.student("An Nguyen")
    binh = c.student("Binh Tran")
    viva, _, _ = _played_viva(c, an)  # asked about src/Cart.java
    c.viva(binh)  # asked nothing
    db_session.add(
        AnalysisFlag(
            repository_id=c.repo.id,
            user_id=binh.id,
            type="commit_mismatch",
            file_path="src/Cart.java",
            line=9,
            detail="Committed by Binh Tran with An Nguyen as the author.",
        )
    )
    db_session.commit()
    sign_in(client, c.owner)

    rows = _list_rows(client, c)

    # An's own viva asked about the file; Binh is the person the flag is about.
    assert rows["An Nguyen"]["flags"] == {"review": 1, "info": 0}
    assert rows["Binh Tran"]["flags"] == {"review": 1, "info": 0}
    assert len(client.get(f"/api/v1/vivas/{viva.id}/review").json()["flags"]) == 1


def test_list_and_review_count_the_same_flags_across_teams(
    client: TestClient, db_session: Session
) -> None:
    """Two teams with the same file names: a repository's flags stay with its team."""
    c = Course(db_session)
    an = c.student("An Nguyen")
    binh = c.student("Binh Tran", team=False)
    other_team = create_team(db_session, assignment=c.assignment, name="Team 2")
    add_team_member(db_session, team=other_team, user=binh)
    other_repo = create_repository(db_session, team=other_team, status="analysed")
    vivas = {"An Nguyen": _played_viva(c, an)[0], "Binh Tran": _played_viva(c, binh)[0]}
    for repo, count in ((c.repo, 1), (other_repo, 2)):
        for line in range(1, count + 1):
            db_session.add(
                AnalysisFlag(
                    repository_id=repo.id,
                    type="commit_mismatch",
                    file_path="src/Cart.java",
                    line=line,
                    detail="The author and the committer differ.",
                )
            )
    db_session.commit()
    sign_in(client, c.owner)

    rows = _list_rows(client, c)

    assert rows["An Nguyen"]["flags"] == {"review": 1, "info": 0}
    assert rows["Binh Tran"]["flags"] == {"review": 2, "info": 0}
    for name, viva in vivas.items():
        flags = client.get(f"/api/v1/vivas/{viva.id}/review").json()["flags"]
        assert len(flags) == rows[name]["flags"]["review"]


def test_marking_a_flag_not_useful(client: TestClient, db_session: Session) -> None:
    c = Course(db_session)
    viva = c.viva(c.student("An Nguyen"))
    flag = create_flag(db_session, viva_session=viva, severity="review", type="injection")
    sign_in(client, c.tutor)
    path = f"/api/v1/flags/{flag.id}"

    marked = _send(client, "PATCH", path, {"not_useful": True})

    assert marked.status_code == 200, marked.text
    assert marked.json() == {"id": str(flag.id), "not_useful": True}
    assert _send(client, "PATCH", path, {"not_useful": True}).status_code == 200
    [row] = _audit(db_session, "mark_not_useful")  # repeating changes nothing
    assert (row.entity, row.entity_id, row.actor_id) == ("Flag", flag.id, c.tutor.id)
    assert (row.before, row.after) == ({"not_useful": False}, {"not_useful": True})
    # A marked flag is still listed.
    [listed] = client.get(f"/api/v1/vivas/{viva.id}/review").json()["flags"]
    assert listed["not_useful"] is True

    cleared = _send(client, "PATCH", path, {"not_useful": False})
    assert cleared.json()["not_useful"] is False
    assert len(_audit(db_session, "clear_not_useful")) == 1


def test_a_flag_marked_not_useful_leaves_the_list_counts_until_cleared(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    student = c.student("An Nguyen")
    viva = c.viva(student)
    other = c.viva(c.student("Binh Tran"))
    flag = create_flag(db_session, viva_session=viva, severity="review", type="injection")
    create_flag(db_session, viva_session=viva, type="low_confidence")
    create_flag(db_session, viva_session=other, severity="review", type="injection")
    # An analysis flag can't be marked, so it always counts.
    db_session.add(
        AnalysisFlag(repository_id=c.repo.id, user_id=student.id, type="late_push", detail="Late.")
    )
    db_session.commit()
    sign_in(client, c.tutor)
    path = f"/api/v1/flags/{flag.id}"
    assert _list_rows(client, c)["An Nguyen"]["flags"] == {"review": 1, "info": 2}

    assert _send(client, "PATCH", path, {"not_useful": True}).status_code == 200

    rows = _list_rows(client, c)
    assert rows["An Nguyen"]["flags"] == {"review": 0, "info": 2}
    assert rows["Binh Tran"]["flags"] == {"review": 1, "info": 0}
    # The review page still lists all three.
    assert len(client.get(f"/api/v1/vivas/{viva.id}/review").json()["flags"]) == 3

    assert _send(client, "PATCH", path, {"not_useful": False}).status_code == 200
    assert _list_rows(client, c)["An Nguyen"]["flags"] == {"review": 1, "info": 2}


def test_marking_a_flag_is_for_the_courses_staff_only(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    student = c.student("An Nguyen")
    flag = create_flag(db_session, viva_session=c.viva(student))
    analysis = AnalysisFlag(
        repository_id=c.repo.id, user_id=student.id, type="late_push", detail="Late."
    )
    db_session.add(analysis)
    db_session.commit()
    body = {"not_useful": True}
    other = create_user(db_session, role="lecturer")
    create_course(db_session, owner=other)

    for user in (student, other):
        sign_in(client, user)
        resp = _send(client, "PATCH", f"/api/v1/flags/{flag.id}", body)
        assert resp.status_code == 404, user.role
    sign_in(client, c.owner)
    for missing in (uuid.uuid4(), analysis.id):  # an analysis flag can't be marked
        assert _send(client, "PATCH", f"/api/v1/flags/{missing}", body).status_code == 404
    assert _send(client, "PATCH", f"/api/v1/flags/{flag.id}", {}).status_code == 422
    db_session.expire_all()
    assert db_session.get(Flag, flag.id).marked_not_useful is False
    assert _audit(db_session, "mark_not_useful") == []


def test_a_reset_attempts_flags_and_transcripts_stay_read_only(
    client: TestClient, db_session: Session
) -> None:
    c = Course(db_session)
    viva, _, turns = _played_viva(c, c.student("An Nguyen"))
    flag = create_flag(db_session, viva_session=viva, turn=turns["answer"])
    viva.state = "reset"
    db_session.commit()
    sign_in(client, c.owner)

    marks = (
        _send(client, "PATCH", f"/api/v1/flags/{flag.id}", {"not_useful": True}),
        _send(client, "PATCH", f"/api/v1/turns/{turns['answer'].id}", {"not_accurate": True}),
    )

    assert [mark.status_code for mark in marks] == [409, 409]
    db_session.expire_all()
    assert db_session.get(Flag, flag.id).marked_not_useful is False
    assert db_session.get(Turn, turns["answer"].id).transcript_marked_inaccurate is False


# The audit log and two staff at once --------------------------------------------------------------


def _change(
    kind: str, c: Course, viva: VivaSession, score: Score, flag: Flag
) -> Callable[[Session, User], Any]:
    if kind == "override":
        override = ScoreOverrideRequest(
            question=1, criterion="reasoning", score=3, note="Why.", based_on_id=score.id
        )
        return lambda s, user: review_service.override_score(s, user, viva.id, override)
    if kind == "decision":
        decision = DecisionRequest(decision="accept", version=0)
        mailer = Mailer(backend=MemoryBackend(), frontend_url="http://localhost:3000")
        return lambda s, user: review_service.save_decision(s, mailer, user, viva.id, decision)
    change = FlagChange(not_useful=True)
    return lambda s, user: review_service.change_flag(s, user, flag.id, change)


def _scored_viva(c: Course) -> tuple[VivaSession, Score, Flag]:
    viva, question, _ = _played_viva(c, c.student("An Nguyen"))
    score = create_score(c.db, viva_session=viva, question_id=question.id, criterion="reasoning")
    return viva, score, create_flag(c.db, viva_session=viva)


@pytest.mark.parametrize("kind", ["override", "decision", "flag"])
def test_nothing_is_saved_when_the_audit_row_fails(
    db_session: Session, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    c = Course(db_session)
    viva, score, flag = _scored_viva(c)

    def _fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("no audit row")

    monkeypatch.setattr(review_service, "write_audit", _fail)
    with pytest.raises(RuntimeError, match="no audit row"):
        _change(kind, c, viva, score, flag)(db_session, c.owner)
    db_session.rollback()
    db_session.expire_all()

    assert len(db_session.scalars(select(Score)).all()) == 1
    assert db_session.scalars(select(Decision)).all() == []
    assert db_session.get(VivaSession, viva.id).state == "submitted"
    assert db_session.get(Flag, flag.id).marked_not_useful is False


@pytest.fixture()
def committed(db_engine: Engine) -> Generator[tuple[sessionmaker[Session], Course], None, None]:
    """A course saved for real, so two connections can see it; deleted afterwards."""
    factory = sessionmaker(bind=db_engine, autoflush=False, expire_on_commit=False)
    with factory() as session:
        c = Course(session)
        try:
            yield factory, c
        finally:
            session.rollback()
            people = [c.owner.id, c.tutor.id]
            people += session.scalars(
                select(VivaSession.user_id).where(VivaSession.assignment_id == c.assignment.id)
            ).all()
            session.execute(delete(CourseRow).where(CourseRow.id == c.course.id))
            session.execute(delete(User).where(User.id.in_(people)))
            session.commit()


def _run_while_locked(
    factory: sessionmaker[Session], lock: Any, change: Callable[[Session], None], second: Any
) -> list[Any]:
    """Run `second` while another transaction holds `lock`. It must wait until that
    transaction has made its `change` and committed. Returns its result or error."""
    result: list[Any] = []

    def _second() -> None:
        with factory() as session:
            try:
                result.append(second(session))
            except Exception as error:
                result.append(error)

    thread = threading.Thread(target=_second, daemon=True)
    with factory() as first:
        first.execute(lock.with_for_update())
        thread.start()
        thread.join(timeout=0.5)
        change(first)
        first.commit()
    thread.join(timeout=10)
    assert not thread.is_alive()
    return result


def test_an_override_waits_for_a_colleagues_and_then_gets_conflict(
    committed: tuple[sessionmaker[Session], Course],
) -> None:
    factory, c = committed
    viva, score, flag = _scored_viva(c)

    def _colleague(session: Session) -> None:
        session.add(
            Score(
                session_id=viva.id,
                question_id=score.question_id,
                criterion="reasoning",
                value=3,
                source="human",
                note="Clear follow-up.",
                scored_by=c.tutor.id,
            )
        )

    [error] = _run_while_locked(
        factory,
        select(VivaSession.id).where(VivaSession.id == viva.id),
        _colleague,
        lambda s: _change("override", c, viva, score, flag)(s, s.get(User, c.owner.id)),
    )

    assert getattr(error, "code", error) == "conflict"
    with factory() as session:
        rows = session.scalars(select(Score).where(Score.session_id == viva.id)).all()
        assert sorted(row.source for row in rows) == ["ai", "human"]


def test_two_staff_marking_one_flag_write_one_audit_row(
    committed: tuple[sessionmaker[Session], Course],
) -> None:
    factory, c = committed
    viva, score, flag = _scored_viva(c)

    def _colleague(session: Session) -> None:
        row = session.get(Flag, flag.id)
        assert row is not None
        row.marked_not_useful = True

    [result] = _run_while_locked(
        factory,
        select(Flag.id).where(Flag.id == flag.id),
        _colleague,
        lambda s: _change("flag", c, viva, score, flag)(s, s.get(User, c.owner.id)),
    )

    assert result.not_useful is True
    with factory() as session:
        # The colleague already marked it, so there was nothing left to change.
        audit = select(AuditLog).where(AuditLog.course_id == c.course.id)
        assert session.scalars(audit).all() == []
