"""Viva review routes for staff (PBI-24, L10, L11, M16): the Vivas list, the
review page, the decision with its version, and marking a transcript. Who may
call each route is also checked by the permission matrix (tests/permissions.py)."""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_repository,
    create_repository_file,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.models import (
    AnalysisFlag,
    AuditLog,
    Decision,
    Question,
    Turn,
    User,
    VivaSession,
)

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
        "paused": None,
        "can_reset": False,
        "can_continue": False,
    }
    assert dung.id  # listed from the team, with no viva yet
    assert body["live"] == {"in_progress": 1, "waiting": 0, "paused": 1}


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
    first = c.viva(an, "submitted")
    last = c.viva(chi, "submitted")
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
        "previous_id": str(first.id),
        "next_id": str(last.id),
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
