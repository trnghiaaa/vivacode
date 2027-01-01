"""Question review and approval routes (M8, L9, PBI-18), the shorter viva (M5)
and Open vivas (L5): access, validation, conflicts, auto-select, the approval
gate, the lock once a question is seen, and audit rows. Who may call each route
is also checked by the permission matrix (tests/permissions.py)."""

import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_function_unit,
    create_git_alias,
    create_job,
    create_question,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.analysis.blame import encode_line_emails
from vivacode.config import Settings
from vivacode.email import Mailer, MemoryBackend
from vivacode.errors import AppError
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Assignment,
    AuditLog,
    EmailLog,
    HotSpot,
    Job,
    Question,
    RepositoryFile,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.questions import generator
from vivacode.services import questions as questions_service
from vivacode.services.questions import make_question_generation_job_handler

SOURCE = "def process_order(order):\n    total = order.total\n    return total\n"
SNIPPET = "def process_order(order):\n    total = order.total\n    return total"
POOL_TYPES = ["explain"] * 3 + ["why"] * 4 + ["what_if"] * 3 + ["trace"] * 2
DIFFICULTIES = ["easy", "medium", "hard"] * 4


@pytest.fixture()
def outbox(client: TestClient) -> MemoryBackend:
    backend = MemoryBackend()
    cast(FastAPI, client.app).state.mailer = Mailer(
        backend=backend, frontend_url="http://localhost:3000"
    )
    return backend


class Pool:
    """A course with a lecturer, a tutor and one student in a team whose
    repository is analysed, with a hot spot and a 12-question pool."""

    def __init__(self, db_session: Session, *, questions: bool = True) -> None:
        self.db = db_session
        now = datetime.now(UTC)
        self.owner = create_user(db_session, role="lecturer", display_name="Dr Ha")
        self.course = create_course(db_session, owner=self.owner)
        self.tutor = create_user(db_session, role="tutor")
        add_course_member(db_session, course=self.course, user=self.tutor, role="tutor")
        self.assignment = create_assignment(
            db_session,
            course=self.course,
            deadline=now - timedelta(days=2),
            viva_opens_at=now - timedelta(days=1),
            viva_closes_at=now + timedelta(days=6),
        )
        self.team = create_team(db_session, assignment=self.assignment, name="Team Alpha")
        self.student = self.add_student(self.team, "An Nguyen")
        self.member = self._member(self.student)
        self.repo = create_repository(db_session, team=self.team, status="analysed")
        create_git_alias(
            db_session, team=self.team, user=self.student, git_email=self.student.email
        )
        create_repository_file(
            db_session,
            repository=self.repo,
            file_path="src/orders.py",
            language="python",
            line_count=3,
            content=SOURCE,
            line_emails=encode_line_emails([self.student.email] * 3),
        )
        unit = create_function_unit(
            db_session,
            repository=self.repo,
            file_path="src/orders.py",
            language="python",
            name="process_order",
            start_line=1,
            end_line=3,
        )
        self.hotspot = HotSpot(
            function_id=unit.id,
            user_id=self.student.id,
            score=Decimal("0.900"),
            rank=1,
            signals={"ownership": 1.0},
        )
        db_session.add(self.hotspot)
        db_session.commit()
        self.questions: list[Question] = []
        if questions:
            self.questions = [
                self.question(type=kind, difficulty=difficulty)
                for kind, difficulty in zip(POOL_TYPES, DIFFICULTIES, strict=True)
            ]

    def add_student(self, team: Any, name: str) -> User:
        student = create_user(self.db, role="student", display_name=name)
        add_course_member(self.db, course=self.course, user=student, role="student")
        add_team_member(self.db, team=team, user=student)
        return student

    def _member(self, student: User) -> TeamMember:
        member = self.db.scalar(
            select(TeamMember).where(
                TeamMember.assignment_id == self.assignment.id, TeamMember.user_id == student.id
            )
        )
        assert member is not None
        return member

    def question(self, **fields: Any) -> Question:
        values: dict[str, Any] = {
            "assignment": self.assignment,
            "user": self.student,
            "end_line": 3,
            "snippet": SNIPPET,
            "hotspot_id": self.hotspot.id,
        }
        values.update(fields)
        return create_question(self.db, **values)

    def path(self, suffix: str = "questions") -> str:
        return f"/api/v1/students/{self.student.id}/{suffix}?assignment={self.assignment.id}"

    def select_mix(self) -> None:
        """Select 2 explain, 3 why, 2 what if and 1 trace."""
        wanted = Counter({"explain": 2, "why": 3, "what_if": 2, "trace": 1})
        for question in self.questions:
            if wanted[question.type] > 0:
                question.status = "selected"
                wanted[question.type] -= 1
        self.db.commit()

    def approve(self) -> None:
        self.select_mix()
        now = datetime.now(UTC)
        for question in self.questions:
            if question.status == "selected":
                question.approved_at = now
        self.db.commit()

    def open_viva(self, state: str = "ready") -> VivaSession:
        return create_viva_session(
            self.db, assignment=self.assignment, user=self.student, state=state
        )


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, path, json=body, headers=csrf_headers(client))


def _patch(client: TestClient, question: Question, body: dict[str, Any]) -> Any:
    return _send(client, "PATCH", f"/api/v1/questions/{question.id}", body)


def _audit(db_session: Session, action: str) -> list[AuditLog]:
    return list(db_session.scalars(select(AuditLog).where(AuditLog.action == action)).all())


def _selected(db_session: Session, pool: Pool) -> list[Question]:
    return list(
        db_session.scalars(
            select(Question).where(
                Question.user_id == pool.student.id, Question.status == "selected"
            )
        ).all()
    )


def _run_jobs(db_session: Session, settings: Settings) -> None:
    factory = sessionmaker(
        bind=db_session.connection(),
        autoflush=False,
        expire_on_commit=False,
        join_transaction_mode="create_savepoint",
    )
    worker = JobWorker(
        session_factory=factory,
        handlers={"generate": make_question_generation_job_handler(settings)},
    )
    assert worker.run_once()


# GET /students/{id}/questions ---------------------------------------------------------------


def test_pool_lists_questions_with_code_status_and_mix(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    pool.questions[0].status = "dropped"
    db_session.commit()
    sign_in(client, pool.tutor)

    resp = client.get(pool.path())

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["student"] == {
        "id": str(pool.student.id),
        "name": "An Nguyen",
        "team": "Team Alpha",
    }
    assert body["status"] == "needs_approval"
    assert body["mix"] == {"explain": 2, "why": 3, "what_if": 2, "trace": 1}
    assert len(body["questions"]) == 11  # the dropped one is not listed
    first = body["questions"][0]
    assert first["code"] == {"path": "src/orders.py", "first_line": 1, "text": SOURCE.rstrip("\n")}
    assert first["validator"] == {"passed": True, "message": None}
    assert (first["selected"], first["locked"]) == (False, False)
    assert [q["type"] for q in body["questions"]][:2] == ["explain", "explain"]
    assert body["approved_at"] is None
    assert body["low_contribution"] == {"flagged": False, "detail": None}
    assert body["short_viva_questions"] is None
    assert body["regenerate_job"] is None


def test_pool_waiting_without_questions_and_failed_validator_message(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    sign_in(client, pool.owner)
    assert client.get(pool.path()).json()["status"] == "waiting"

    pool.question(passed=False)
    body = client.get(pool.path()).json()
    assert body["status"] == "needs_approval"
    assert body["questions"][0]["validator"] == {
        "passed": False,
        "message": "identifiers_exist detail",
    }


def test_pool_requires_assignment_query_and_a_course_student(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    sign_in(client, pool.owner)

    missing = client.get(f"/api/v1/students/{pool.student.id}/questions")
    assert missing.status_code == 422
    assert "assignment" in missing.json()["error"]["fields"]

    stranger = create_user(db_session, role="student")
    resp = client.get(f"/api/v1/students/{stranger.id}/questions?assignment={pool.assignment.id}")
    assert resp.status_code == 404


# PATCH /questions/{id} -----------------------------------------------------------------------


def test_select_and_unselect_write_audit_rows(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    question = pool.questions[0]
    sign_in(client, pool.tutor)

    resp = _patch(client, question, {"selected": True})
    assert resp.status_code == 200, resp.text
    assert resp.json()["selected"] is True
    again = _patch(client, question, {"selected": True})
    assert again.status_code == 200
    assert _patch(client, question, {"selected": False}).json()["selected"] is False

    selects = _audit(db_session, "select")
    assert [(row.entity, row.entity_id, row.actor_id) for row in selects] == [
        ("Question", question.id, pool.tutor.id)
    ]
    assert selects[0].after == {"status": "selected"}
    assert len(_audit(db_session, "unselect")) == 1


def test_change_body_must_hold_exactly_one_change(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    sign_in(client, pool.owner)
    question = pool.questions[0]

    for body in ({}, {"selected": True, "dropped": True}, {"dropped": False}, {"text": "short"}):
        resp = _patch(client, question, body)
        assert resp.status_code == 422, body
        assert resp.json()["error"]["code"] == "validation_error"


def test_failed_question_cannot_be_selected(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session, questions=False)
    question = pool.question(passed=False)
    sign_in(client, pool.owner)

    resp = _patch(client, question, {"selected": True})

    assert resp.status_code == 409
    assert "validator" in resp.json()["error"]["message"]


def test_edit_reruns_the_validator(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    question = pool.questions[0]
    question.status = "selected"
    db_session.commit()
    sign_in(client, pool.owner)

    good = _patch(client, question, {"text": "Why does `process_order` read the order total?"})
    assert good.status_code == 200, good.text
    assert good.json()["validator"] == {"passed": True, "message": None}
    assert good.json()["selected"] is True

    bad = _patch(client, question, {"text": "Why does `ship_order` call the payment gateway?"})
    assert bad.status_code == 200, bad.text
    body = bad.json()
    assert body["text"] == "Why does `ship_order` call the payment gateway?"
    assert body["validator"]["passed"] is False
    assert "identifiers" in body["validator"]["message"].lower()
    # A failed question can't stay selected.
    assert body["selected"] is False
    db_session.refresh(question)
    assert max(entry["try_number"] for entry in question.validation_log) == 3
    edits = _audit(db_session, "edit")
    assert [row.after for row in edits] == [
        {"validator_passed": True, "status": "selected"},
        {"validator_passed": False, "status": "pool"},
    ]
    # Never the question text in the audit log.
    assert all("text" not in (row.after or {}) for row in edits)


def test_drop_hides_the_question_and_blocks_later_changes(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    question = pool.questions[0]
    sign_in(client, pool.owner)

    assert _patch(client, question, {"dropped": True}).status_code == 200
    assert len(client.get(pool.path()).json()["questions"]) == 11
    assert _patch(client, question, {"selected": True}).status_code == 409
    assert _send(client, "POST", f"/api/v1/questions/{question.id}/regenerate").status_code == 409
    assert _audit(db_session, "drop")[0].after == {"status": "dropped"}


def test_seen_question_is_locked(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session, questions=False)
    question = pool.question(first_shown_at=datetime.now(UTC))
    sign_in(client, pool.owner)

    assert client.get(pool.path()).json()["questions"][0]["locked"] is True
    for body in ({"text": "Why does `process_order` read the total?"}, {"dropped": True}):
        resp = _patch(client, question, body)
        assert resp.status_code == 409
        assert "seen" in resp.json()["error"]["message"]
    regen = _send(client, "POST", f"/api/v1/questions/{question.id}/regenerate")
    assert regen.status_code == 409
    assert _audit(db_session, "edit") == []


def test_open_viva_freezes_the_selection_but_allows_valid_rewording(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    pool.approve()
    pool.open_viva()
    selected = next(q for q in pool.questions if q.status == "selected")
    spare = next(q for q in pool.questions if q.status == "pool")
    sign_in(client, pool.owner)

    assert _patch(client, spare, {"selected": True}).status_code == 409
    assert _patch(client, selected, {"selected": False}).status_code == 409
    assert _patch(client, selected, {"dropped": True}).status_code == 409
    assert (
        _send(client, "POST", pool.path("questions/selection"), {"action": "auto"}).status_code
        == 409
    )
    regen_selected = _send(client, "POST", f"/api/v1/questions/{selected.id}/regenerate")
    assert regen_selected.status_code == 409
    pool_regen = _send(client, "POST", pool.path("questions/regenerate"))
    assert pool_regen.status_code == 409

    reworded = _patch(client, selected, {"text": "What does `process_order` return to its caller?"})
    assert reworded.status_code == 200, reworded.text
    failing = _patch(client, selected, {"text": "Why does `ship_order` call the payment gateway?"})
    assert failing.status_code == 409
    db_session.refresh(selected)
    assert selected.text == "What does `process_order` return to its caller?"
    # Still approved: the open viva keeps its set.
    assert client.get(pool.path()).json()["status"] == "approved"
    # An unselected spare can still be dropped.
    assert _patch(client, spare, {"dropped": True}).status_code == 200


# POST /questions/{id}/regenerate -------------------------------------------------------------


def test_regenerate_replaces_a_question_with_the_same_type_and_difficulty(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    pool.approve()
    old = next(q for q in pool.questions if q.status == "selected" and q.type == "trace")
    sign_in(client, pool.tutor)

    resp = _send(client, "POST", f"/api/v1/questions/{old.id}/regenerate")

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["id"] != str(old.id)
    assert (body["type"], body["difficulty"]) == (old.type, old.difficulty)
    assert body["validator"]["passed"] is True
    assert body["selected"] is True  # takes the old one's place in the selection
    db_session.refresh(old)
    assert old.status == "dropped"
    new = db_session.get(Question, uuid.UUID(body["id"]))
    assert new is not None and new.hotspot_id == pool.hotspot.id and new.attempts_used == 0
    # The selection changed, so it needs approving again.
    assert client.get(pool.path()).json()["status"] == "needs_approval"
    row = _audit(db_session, "regenerate")[0]
    assert row.after == {"status": "dropped", "replacement_id": body["id"]}


def test_regenerate_refuses_when_no_valid_replacement_and_on_ai_outage(
    client: TestClient, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    pool = Pool(db_session)
    question = pool.questions[0]
    sign_in(client, pool.owner)

    def invalid(*args: Any, **kwargs: Any) -> generator.GeneratedQuestionResult:
        return generator.GeneratedQuestionResult(
            question=None, validation_log=[], attempts_used=2, valid=False
        )

    monkeypatch.setattr(generator, "regenerate_question", invalid)
    resp = _send(client, "POST", f"/api/v1/questions/{question.id}/regenerate")
    assert resp.status_code == 409
    assert "No valid replacement" in resp.json()["error"]["message"]

    def outage(*args: Any, **kwargs: Any) -> None:
        raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    monkeypatch.setattr(generator, "regenerate_question", outage)
    resp = _send(client, "POST", f"/api/v1/questions/{question.id}/regenerate")
    assert resp.status_code == 503
    db_session.refresh(question)
    assert question.status == "pool"


# POST /students/{id}/questions/selection -----------------------------------------------------


def test_auto_select_fills_the_mix_with_valid_questions(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    # The first explain question fails the validator; auto-select must skip it.
    pool.questions[0].validation_log = [
        {**entry, "ok": entry["check"] != "identifiers_exist"}
        for entry in pool.questions[0].validation_log
    ]
    db_session.commit()
    sign_in(client, pool.tutor)

    resp = _send(client, "POST", pool.path("questions/selection"), {"action": "auto"})

    assert resp.status_code == 200, resp.text
    selected = [q for q in resp.json()["questions"] if q["selected"]]
    assert Counter(q["type"] for q in selected) == {
        "explain": 2,
        "why": 3,
        "what_if": 2,
        "trace": 1,
    }
    assert all(q["validator"]["passed"] for q in selected)
    assert str(pool.questions[0].id) not in {q["id"] for q in selected}
    # Difficulty spreads inside each type: the 3 why questions are all different.
    why = [q["difficulty"] for q in selected if q["type"] == "why"]
    assert sorted(why) == ["easy", "hard", "medium"]
    assert resp.json()["status"] == "needs_approval"
    row = _audit(db_session, "auto_select_questions")[0]
    assert row.entity == "TeamMember" and row.entity_id == pool.member.id
    assert len(row.after["question_ids"]) == 8


def test_auto_select_short_of_a_type_selects_what_there_is(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    for kind in ("explain", "why", "why", "trace"):
        pool.question(type=kind)
    sign_in(client, pool.owner)

    resp = _send(client, "POST", pool.path("questions/selection"), {"action": "auto"})

    assert resp.status_code == 200
    assert Counter(q["type"] for q in resp.json()["questions"] if q["selected"]) == {
        "explain": 1,
        "why": 2,
        "trace": 1,
    }


def test_approve_needs_the_mix_and_a_later_change_clears_it(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    sign_in(client, pool.owner)
    path = pool.path("questions/selection")

    assert _send(client, "POST", path, {"action": "approve"}).status_code == 409
    pool.select_mix()
    extra = next(q for q in pool.questions if q.status == "pool" and q.type == "why")
    extra.status = "selected"
    db_session.commit()
    too_many = _send(client, "POST", path, {"action": "approve"})
    assert too_many.status_code == 409
    assert "mix" in too_many.json()["error"]["message"]
    extra.status = "pool"
    db_session.commit()

    resp = _send(client, "POST", path, {"action": "approve"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["status"] == "approved"
    assert resp.json()["approved_at"] is not None
    assert all(q.approved_at is not None for q in _selected(db_session, pool))
    assert len(_audit(db_session, "approve_questions")) == 1

    assert _patch(client, extra, {"selected": True}).status_code == 200
    body = client.get(pool.path()).json()
    assert (body["status"], body["approved_at"]) == ("needs_approval", None)
    assert all(q.approved_at is None for q in _selected(db_session, pool))


def test_selection_action_is_validated(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    sign_in(client, pool.owner)
    resp = _send(client, "POST", pool.path("questions/selection"), {"action": "approve_all"})
    assert resp.status_code == 422


# PUT /students/{id}/accommodation ------------------------------------------------------------


def _flag(pool: Pool, *, source: str = "question_generation") -> AnalysisFlag:
    flag = AnalysisFlag(
        repository_id=pool.repo.id,
        user_id=pool.student.id,
        type="low_contribution",
        detail="Only 5 valid questions could be built; at least 8 are required.",
        source=source,
    )
    pool.db.add(flag)
    pool.db.commit()
    return flag


def test_shorter_viva_needs_the_low_contribution_flag(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    for question in pool.questions[:5]:
        question.status = "selected"
    db_session.commit()
    sign_in(client, pool.owner)
    path = pool.path("accommodation")

    refused = _send(client, "PUT", path, {"short_viva_questions": 5})
    assert refused.status_code == 409
    assert "Low contribution" in refused.json()["error"]["message"]

    _flag(pool)
    assert _send(client, "PUT", path, {"short_viva_questions": 4}).status_code == 409
    resp = _send(client, "PUT", path, {"short_viva_questions": 5, "note": "Mostly CSS."})
    assert resp.status_code == 200, resp.text
    assert resp.json()["short_viva_questions"] == 5
    assert resp.json()["extra_time_pct"] == 0

    body = client.get(pool.path()).json()
    assert body["status"] == "approved"
    assert body["short_viva_questions"] == 5
    assert body["low_contribution"]["flagged"] is True
    assert body["approved_at"] is not None
    row = _audit(db_session, "approve_short_viva")[0]
    assert (row.entity, row.before["short_viva_questions"], row.after["short_viva_questions"]) == (
        "Accommodation",
        None,
        5,
    )


def test_shorter_viva_range_tutor_and_withdrawal(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    _flag(pool, source="analysis")
    for question in pool.questions[:3]:
        question.status = "selected"
    db_session.commit()
    path = pool.path("accommodation")

    sign_in(client, pool.tutor)
    assert _send(client, "PUT", path, {"short_viva_questions": 3}).status_code == 404

    sign_in(client, pool.owner)
    for count in (2, 8):
        assert _send(client, "PUT", path, {"short_viva_questions": count}).status_code == 422
    assert _send(client, "PUT", path, {"short_viva_questions": 3}).status_code == 200
    assert client.get(pool.path()).json()["status"] == "approved"

    withdrawn = _send(client, "PUT", path, {"short_viva_questions": None})
    assert withdrawn.status_code == 200
    assert withdrawn.json()["short_viva_questions"] is None
    assert client.get(pool.path()).json()["status"] == "needs_approval"
    assert len(_audit(db_session, "withdraw_short_viva")) == 1


def test_changing_the_selection_clears_a_shorter_viva(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    _flag(pool)
    for question in pool.questions[:4]:
        question.status = "selected"
    db_session.commit()
    sign_in(client, pool.owner)
    assert (
        _send(client, "PUT", pool.path("accommodation"), {"short_viva_questions": 4}).status_code
        == 200
    )

    assert _patch(client, pool.questions[5], {"selected": True}).status_code == 200

    accommodation = db_session.scalar(
        select(Accommodation).where(Accommodation.user_id == pool.student.id)
    )
    assert accommodation is not None and accommodation.short_viva_questions is None
    assert client.get(pool.path()).json()["status"] == "needs_approval"


# POST /assignments/{id}/vivas/open ------------------------------------------------------------


def test_open_vivas_gate_refuses_unapproved_students(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    pool = Pool(db_session)
    pool.approve()
    other = pool.add_student(pool.team, "Binh Tran")
    sign_in(client, pool.owner)

    resp = _send(
        client,
        "POST",
        f"/api/v1/assignments/{pool.assignment.id}/vivas/open",
        {"student_ids": [str(pool.student.id), str(other.id)]},
    )

    assert resp.status_code == 409
    assert "1 of the chosen students" in resp.json()["error"]["message"]
    assert db_session.scalars(select(VivaSession)).all() == []
    assert outbox.outbox == []


def test_open_vivas_opens_approved_students_and_emails_them(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    pool = Pool(db_session)
    pool.approve()
    sign_in(client, pool.owner)
    path = f"/api/v1/assignments/{pool.assignment.id}/vivas/open"

    resp = _send(client, "POST", path, {"student_ids": [str(pool.student.id)]})

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"opened": 1}
    viva = db_session.scalar(select(VivaSession).where(VivaSession.user_id == pool.student.id))
    assert viva is not None and (viva.state, viva.attempt) == ("ready", 1)
    db_session.refresh(pool.assignment)
    assert pool.assignment.vivas_opened_at is not None
    assert [m.to for m in outbox.outbox] == [pool.student.email]
    assert "is open" in outbox.outbox[0].subject
    log = db_session.scalar(select(EmailLog).where(EmailLog.related_id == viva.id))
    assert log is not None and (log.template, log.status) == ("vivas_open", "sent")
    row = _audit(db_session, "open")[0]
    assert (row.entity, row.entity_id, row.before, row.after["state"]) == (
        "VivaSession",
        viva.id,
        {"state": "not_open"},
        "ready",
    )

    again = _send(client, "POST", path, {"student_ids": [str(pool.student.id)]})
    assert again.json() == {"opened": 0}
    assert len(outbox.outbox) == 1

    detail = client.get(f"/api/v1/assignments/{pool.assignment.id}").json()
    student = next(s for s in detail["students"] if s["id"] == str(pool.student.id))
    assert (student["viva_open"], student["question_status"]) == (True, "approved")


def test_open_vivas_moves_a_not_open_session_and_checks_input(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    pool = Pool(db_session)
    pool.approve()
    viva = pool.open_viva(state="not_open")
    outsider = create_user(db_session, role="student")
    sign_in(client, pool.owner)
    path = f"/api/v1/assignments/{pool.assignment.id}/vivas/open"

    bad = _send(client, "POST", path, {"student_ids": [str(outsider.id)]})
    assert bad.status_code == 422
    assert "student_ids" in bad.json()["error"]["fields"]
    assert _send(client, "POST", path, {"student_ids": []}).status_code == 422

    assert _send(client, "POST", path, {"student_ids": [str(pool.student.id)]}).json() == {
        "opened": 1
    }
    db_session.refresh(viva)
    assert viva.state == "ready"
    assert db_session.scalar(select(VivaSession.id).where(VivaSession.id != viva.id)) is None


def test_open_vivas_refused_after_the_window_and_for_tutors(
    client: TestClient, db_session: Session, outbox: MemoryBackend
) -> None:
    pool = Pool(db_session)
    pool.approve()
    path = f"/api/v1/assignments/{pool.assignment.id}/vivas/open"
    body = {"student_ids": [str(pool.student.id)]}

    sign_in(client, pool.tutor)
    assert _send(client, "POST", path, body).status_code == 404

    pool.assignment.viva_opens_at = datetime.now(UTC) - timedelta(days=9)
    pool.assignment.viva_closes_at = datetime.now(UTC) - timedelta(days=1)
    db_session.commit()
    sign_in(client, pool.owner)
    resp = _send(client, "POST", path, body)
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "viva_window_closed"


# POST /students/{id}/questions/regenerate (job) ------------------------------------------------


def test_pool_regeneration_job_replaces_the_pool(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    pool = Pool(db_session)
    pool.approve()
    old_ids = {q.id for q in pool.questions}
    sign_in(client, pool.tutor)

    first = _send(client, "POST", pool.path("questions/regenerate"))
    second = _send(client, "POST", pool.path("questions/regenerate"))
    assert first.status_code == second.status_code == 202, first.text
    assert first.json()["id"] == second.json()["id"]
    assert (first.json()["type"], first.json()["target_id"]) == ("generate", str(pool.member.id))
    assert client.get(pool.path()).json()["status"] == "generating"
    assert len(_audit(db_session, "regenerate_questions")) == 1

    _run_jobs(db_session, test_settings)

    job = db_session.get(Job, uuid.UUID(first.json()["id"]))
    assert job is not None and job.status == "done", job and job.log
    questions = list(
        db_session.scalars(select(Question).where(Question.user_id == pool.student.id)).all()
    )
    assert len(questions) == 12
    assert not old_ids & {q.id for q in questions}
    assert all(q.status == "pool" and q.approved_at is None for q in questions)
    body = client.get(pool.path()).json()
    assert (body["status"], body["regenerate_job"]) == ("needs_approval", None)


def test_failed_pool_regeneration_keeps_the_old_pool(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pool = Pool(db_session)
    old_ids = {q.id for q in pool.questions}
    sign_in(client, pool.owner)

    def outage(*args: Any, **kwargs: Any) -> None:
        raise AppError("ai_unavailable", "AI services are temporarily unavailable.")

    monkeypatch.setattr(questions_service, "generate_question_pool", outage)
    job_id = _send(client, "POST", pool.path("questions/regenerate")).json()["id"]
    _run_jobs(db_session, test_settings)

    job = db_session.get(Job, uuid.UUID(job_id))
    assert job is not None and job.status == "failed"
    remaining = set(
        db_session.scalars(select(Question.id).where(Question.user_id == pool.student.id)).all()
    )
    assert remaining == old_ids
    body = client.get(pool.path()).json()
    assert body["regenerate_job"]["status"] == "failed"
    assert body["status"] == "needs_approval"


def test_pool_regeneration_refused_while_the_assignment_job_runs(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    create_job(
        db_session,
        course=pool.course,
        job_type="generate",
        target_id=pool.assignment.id,
        status="running",
    )
    sign_in(client, pool.owner)

    resp = _send(client, "POST", pool.path("questions/regenerate"))

    assert resp.status_code == 409
    assert client.get(pool.path()).json()["status"] == "generating"


def test_pool_regeneration_needs_a_team_and_an_analysed_repo(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    loner = create_user(db_session, role="student")
    add_course_member(db_session, course=pool.course, user=loner, role="student")
    pool.repo.status = "failed"
    db_session.commit()
    sign_in(client, pool.owner)

    no_repo = _send(client, "POST", pool.path("questions/regenerate"))
    assert no_repo.status_code == 409
    no_team = _send(
        client,
        "POST",
        f"/api/v1/students/{loner.id}/questions/regenerate?assignment={pool.assignment.id}",
    )
    assert no_team.status_code == 409


# POST /students/{id}/questions (S8) ---------------------------------------------------------


def _by_hand(**changes: Any) -> dict[str, Any]:
    """A question about SOURCE that passes the validator."""
    return {
        "text": "Why does `process_order` return the order total?",
        "type": "why",
        "difficulty": "medium",
        "file_path": "src/orders.py",
        "start_line": 1,
        "end_line": 3,
        "expected_points": ["It reads the total", "It returns it unchanged"],
    } | changes


def _manual(db_session: Session) -> list[Question]:
    return list(db_session.scalars(select(Question).where(Question.source == "manual")).all())


def test_a_question_written_by_hand_joins_the_pool(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    pool.approve()
    sign_in(client, pool.tutor)

    resp = _send(
        client,
        "POST",
        pool.path(),
        _by_hand(text="  What does `process_order` read first?  ", start_line=2),
    )

    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["source"] == "manual"
    assert body["text"] == "What does `process_order` read first?"
    assert (body["start_line"], body["end_line"]) == (2, 3)
    assert body["validator"] == {"passed": True, "message": None}
    assert (body["selected"], body["locked"]) == (False, False)
    [question] = _manual(db_session)
    assert str(question.id) == body["id"]
    assert (question.status, question.hotspot_id) == ("pool", None)
    # The snippet is the stored file's own lines.
    assert question.snippet == "    total = order.total\n    return total"
    assert [(check["check"], check["ok"]) for check in question.validation_log] == [
        ("file_exists", True),
        ("snippet_matches_lines", True),
        ("lines_owned_by_student", True),
        ("identifiers_exist", True),
        ("valid_question_shape", True),
    ]
    listed = client.get(pool.path()).json()
    assert [q["source"] for q in listed["questions"]].count("manual") == 1
    assert len(listed["questions"]) == 13
    # The selection didn't change, so it is still approved.
    assert listed["status"] == "approved"
    [row] = _audit(db_session, "create")
    assert (row.entity, row.entity_id, row.actor_id) == ("Question", question.id, pool.tutor.id)
    assert (row.before, row.after) == (None, {"source": "manual", "status": "pool"})


def _other_author(pool: Pool, owned: int) -> None:
    """Only the first `owned` lines of SOURCE are the student's."""
    file = pool.db.scalar(
        select(RepositoryFile).where(RepositoryFile.repository_id == pool.repo.id)
    )
    assert file is not None
    emails = [pool.student.email] * owned + ["teammate@example.edu"] * (3 - owned)
    file.line_emails = encode_line_emails(emails)
    pool.db.commit()


@pytest.mark.parametrize(
    ("changes", "owned", "field", "message"),
    [
        ({"file_path": "src/missing.py"}, 3, "file_path", "not present"),
        ({"start_line": 2, "end_line": 4}, 3, "end_line", "this file has 3 lines"),
        ({"start_line": 40, "end_line": 41}, 3, "end_line", "this file has 3 lines"),
        ({}, 1, "start_line", "1/3 cited lines are owned or claimed; 60% required."),
        ({"text": "Why does `ship_order` call the gateway?"}, 3, "text", "identifiers absent"),
    ],
)
def test_a_question_that_fails_the_validator_is_not_saved(
    client: TestClient,
    db_session: Session,
    changes: dict[str, Any],
    owned: int,
    field: str,
    message: str,
) -> None:
    pool = Pool(db_session, questions=False)
    _other_author(pool, owned)
    sign_in(client, pool.owner)

    resp = _send(client, "POST", pool.path(), _by_hand(**changes))

    assert resp.status_code == 422, resp.text
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    assert list(error["fields"]) == [field]
    assert message in error["fields"][field]
    assert error["message"].endswith(error["fields"][field])
    assert _manual(db_session) == []
    assert _audit(db_session, "create") == []


def test_every_failed_check_is_reported_at_once(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session, questions=False)
    _other_author(pool, 0)
    sign_in(client, pool.owner)

    resp = _send(client, "POST", pool.path(), _by_hand(text="Why is `ship_order` called here?"))

    assert set(resp.json()["error"]["fields"]) == {"start_line", "text"}


def test_empty_lines_hold_nothing_to_ask_about(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session, questions=False)
    create_repository_file(
        db_session,
        repository=pool.repo,
        file_path="src/gap.py",
        language="python",
        line_count=3,
        content="a = 1\n\nb = 2\n",
        line_emails=encode_line_emails([pool.student.email] * 3),
    )
    sign_in(client, pool.owner)

    resp = _send(
        client,
        "POST",
        pool.path(),
        _by_hand(
            text="Why is there nothing on this line?",
            file_path="src/gap.py",
            start_line=2,
            end_line=2,
        ),
    )

    assert resp.status_code == 422
    assert resp.json()["error"]["fields"] == {"end_line": "The cited lines are empty."}


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"text": "  Too few "}, "text"),
        ({"text": "x" * 501}, "text"),
        ({"text": "Why does \x00 it return the total?"}, "text"),
        ({"type": "essay"}, "type"),
        ({"difficulty": "extreme"}, "difficulty"),
        ({"file_path": ""}, "file_path"),
        ({"start_line": 0}, "start_line"),
        ({"start_line": 3, "end_line": 2}, "end_line"),
        ({"expected_points": ["Only one"]}, "expected_points"),
        ({"expected_points": ["One", "Two", "Three", "Four", "Five"]}, "expected_points"),
        ({"expected_points": ["One", "  "]}, "expected_points.1"),
        ({"expected_points": ["One", "T\x00wo"]}, "expected_points.1"),
        # The server reads the snippet itself and never takes one.
        ({"snippet": SNIPPET}, "snippet"),
    ],
)
def test_a_question_by_hand_needs_a_valid_body(
    client: TestClient, db_session: Session, changes: dict[str, Any], field: str
) -> None:
    pool = Pool(db_session, questions=False)
    sign_in(client, pool.owner)

    resp = _send(client, "POST", pool.path(), _by_hand(**changes))

    assert resp.status_code == 422, resp.text
    assert list(resp.json()["error"]["fields"]) == [field]
    assert _manual(db_session) == []


def test_a_student_with_no_hot_spots_can_have_questions_by_hand(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    db_session.delete(pool.hotspot)
    db_session.commit()
    # Generation still has nothing to send for this student.
    sources = questions_service.student_sources(db_session, pool.assignment.id, pool.student.id)
    assert sources is not None
    assert (sources.hotspots, sources.validation_context.files) == ([], {})
    sign_in(client, pool.owner)

    added = _send(client, "POST", pool.path(), _by_hand())
    assert added.status_code == 201, added.text
    invented = _send(client, "POST", pool.path(), _by_hand(text="Why is `ship_order` called?"))
    assert list(invented.json()["error"]["fields"]) == ["text"]

    # The same files are used when its text is edited.
    [question] = _manual(db_session)
    edited = _patch(client, question, {"text": "What does `process_order` return?"})
    assert edited.json()["validator"] == {"passed": True, "message": None}


def test_no_question_by_hand_while_the_viva_is_open_but_after_a_reset(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    pool.approve()
    viva = pool.open_viva()
    sign_in(client, pool.owner)

    refused = _send(client, "POST", pool.path(), _by_hand())
    assert refused.status_code == 409
    assert "viva is open" in refused.json()["error"]["message"]
    assert _manual(db_session) == []

    viva.state = "cancelled"
    db_session.commit()
    assert _send(client, "POST", pool.path(), _by_hand()).status_code == 201


@pytest.mark.parametrize("status", ["queued", "running"])
@pytest.mark.parametrize("target", ["assignment", "student"])
def test_no_question_by_hand_while_questions_are_generated(
    client: TestClient, db_session: Session, target: str, status: str
) -> None:
    pool = Pool(db_session)
    job = create_job(
        db_session,
        course=pool.course,
        job_type="generate",
        target_id=pool.assignment.id if target == "assignment" else pool.member.id,
        status=status,
    )
    sign_in(client, pool.owner)

    refused = _send(client, "POST", pool.path(), _by_hand())
    assert refused.status_code == 409
    assert "being generated" in refused.json()["error"]["message"]

    job.status = "done"
    db_session.commit()
    assert _send(client, "POST", pool.path(), _by_hand()).status_code == 201


def test_a_question_by_hand_needs_a_team_and_an_analysed_repo(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    loner = create_user(db_session, role="student")
    add_course_member(db_session, course=pool.course, user=loner, role="student")
    pool.repo.status = "failed"
    db_session.commit()
    sign_in(client, pool.owner)

    no_repo = _send(client, "POST", pool.path(), _by_hand())
    assert no_repo.status_code == 409
    assert "no analysed repository" in no_repo.json()["error"]["message"]
    no_team = _send(
        client,
        "POST",
        f"/api/v1/students/{loner.id}/questions?assignment={pool.assignment.id}",
        _by_hand(),
    )
    assert no_team.status_code == 409
    assert "isn't in a team" in no_team.json()["error"]["message"]


def test_a_question_by_hand_is_selected_and_approved_like_any_other(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    pool.select_mix()
    replaced = next(q for q in pool.questions if q.type == "why" and q.status == "selected")
    sign_in(client, pool.owner)
    added = _send(client, "POST", pool.path(), _by_hand()).json()

    path = f"/api/v1/questions/{added['id']}"
    assert _patch(client, replaced, {"selected": False}).status_code == 200
    assert _send(client, "PATCH", path, {"selected": True}).status_code == 200
    approved = _send(client, "POST", pool.path("questions/selection"), {"action": "approve"})

    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    [question] = _manual(db_session)
    assert question.status == "selected" and question.approved_at is not None


def test_a_question_by_hand_cannot_be_regenerated(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session, questions=False)
    question = pool.question(source="manual")
    sign_in(client, pool.owner)

    resp = _send(client, "POST", f"/api/v1/questions/{question.id}/regenerate")

    assert resp.status_code == 409
    assert "written by hand" in resp.json()["error"]["message"]
    assert _patch(client, question, {"dropped": True}).status_code == 200


def test_pool_regeneration_keeps_questions_by_hand(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    pool = Pool(db_session)
    selected = pool.question(source="manual", status="selected")
    dropped = pool.question(source="manual", status="dropped")
    sign_in(client, pool.owner)
    assert _send(client, "POST", pool.path("questions/regenerate")).status_code == 202

    _run_jobs(db_session, test_settings)

    db_session.expire_all()
    assert {q.id: q.status for q in _manual(db_session)} == {
        selected.id: "pool",
        dropped.id: "dropped",
    }
    assert len(client.get(pool.path()).json()["questions"]) == 13


def test_questions_by_hand_do_not_hide_generate_on_the_assignment(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    pool.question(source="manual")
    sign_in(client, pool.owner)
    path = f"/api/v1/assignments/{pool.assignment.id}"

    assert client.get(path).json()["teams"][0]["steps"]["questions_generated"] == "not_started"

    create_job(
        db_session,
        course=pool.course,
        job_type="generate",
        target_id=pool.assignment.id,
        status="done",
    )
    assert client.get(path).json()["teams"][0]["steps"]["questions_generated"] == "done"


# Low-contribution flag sources (M5) ------------------------------------------------------------


def test_only_the_pickers_flag_lowers_the_ownership_threshold(db_session: Session) -> None:
    pool = Pool(db_session, questions=False)
    flag = _flag(pool, source="question_generation")
    sources = questions_service.student_sources(db_session, pool.assignment.id, pool.student.id)
    assert sources is not None and sources.validation_context.low_contribution is False

    flag.source = "analysis"
    db_session.commit()
    sources = questions_service.student_sources(db_session, pool.assignment.id, pool.student.id)
    assert sources is not None and sources.validation_context.low_contribution is True


def test_a_good_generation_run_clears_the_jobs_flag(
    db_session: Session, test_settings: Settings
) -> None:
    pool = Pool(db_session, questions=False)
    job_flag = _flag(pool, source="question_generation")
    picker_flag = _flag(pool, source="analysis")
    job_flag_id, picker_flag_id = job_flag.id, picker_flag.id
    create_job(db_session, course=pool.course, job_type="generate", target_id=pool.assignment.id)

    _run_jobs(db_session, test_settings)

    remaining = set(db_session.scalars(select(AnalysisFlag.id)).all())
    assert picker_flag_id in remaining and job_flag_id not in remaining


def test_hotspot_recompute_keeps_the_jobs_flag(
    db_session: Session, test_settings: Settings
) -> None:
    from vivacode.services.hotspots import recompute_repository_hotspots

    pool = Pool(db_session, questions=False)
    job_flag = _flag(pool, source="question_generation")
    picker_flag = _flag(pool, source="analysis")
    job_flag_id, picker_flag_id = job_flag.id, picker_flag.id

    recompute_repository_hotspots(
        db_session, repository_id=pool.repo.id, team_id=pool.team.id, settings=test_settings
    )
    db_session.commit()

    remaining = set(db_session.scalars(select(AnalysisFlag.id)).all())
    assert job_flag_id in remaining and picker_flag_id not in remaining


# Assignment overview (L5), course progress (L2) and team moves (M2) ------------------------------


def test_assignment_overview_counts_question_progress(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    second = pool.add_student(pool.team, "Binh Tran")
    sign_in(client, pool.owner)
    path = f"/api/v1/assignments/{pool.assignment.id}"

    body = client.get(path).json()
    team = body["teams"][0]
    assert team["steps"]["questions_generated"] == "not_started"
    students = {s["id"]: s for s in body["students"]}
    assert students[str(pool.student.id)]["question_status"] == "needs_approval"
    assert students[str(second.id)]["question_status"] == "waiting"

    create_job(
        db_session,
        course=pool.course,
        job_type="generate",
        target_id=pool.assignment.id,
        status="done",
    )
    assert client.get(path).json()["teams"][0]["steps"]["questions_generated"] == "failed"

    create_question(db_session, assignment=pool.assignment, user=second)
    pool.approve()
    body = client.get(path).json()
    steps = body["teams"][0]["steps"]
    assert (steps["questions_generated"], steps["questions_approved"]) == ("done", "running")
    assert body["progress"]["questions_approved"] == {"done": 1, "total": 2}
    students = {s["id"]: s for s in body["students"]}
    assert students[str(pool.student.id)] | {"id": None, "name": None} == {
        "id": None,
        "name": None,
        "team": "Team Alpha",
        "questions_approved": True,
        "viva_open": False,
        "question_status": "approved",
        "questions_selected": 8,
    }
    assert body["generate_job"] is None

    course = client.get(f"/api/v1/courses/{pool.course.id}").json()
    assert course["assignments"][0]["progress"]["questions_approved"] == {"done": 1, "total": 2}


def test_assignment_overview_shows_a_running_generation_job(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session, questions=False)
    job = create_job(
        db_session,
        course=pool.course,
        job_type="generate",
        target_id=pool.assignment.id,
        status="running",
    )
    sign_in(client, pool.owner)

    body = client.get(f"/api/v1/assignments/{pool.assignment.id}").json()

    assert body["generate_job"]["id"] == str(job.id)
    assert body["teams"][0]["steps"]["questions_generated"] == "running"
    student = next(s for s in body["students"] if s["id"] == str(pool.student.id))
    assert student["question_status"] == "generating"


def test_a_student_with_questions_cannot_move_team(client: TestClient, db_session: Session) -> None:
    pool = Pool(db_session)
    other = create_team(db_session, assignment=pool.assignment, name="Team Beta")
    sign_in(client, pool.owner)

    team = client.get(f"/api/v1/teams/{pool.team.id}").json()
    assert team["questions_generated"] is True
    resp = _send(
        client,
        "POST",
        f"/api/v1/teams/{pool.team.id}/members/{pool.student.id}/move",
        {"team_id": str(other.id)},
    )
    assert resp.status_code == 409
    assert db_session.get(Assignment, pool.assignment.id) is not None


def test_assignment_generation_waits_for_a_students_pool_regeneration(
    client: TestClient, db_session: Session
) -> None:
    pool = Pool(db_session)
    sign_in(client, pool.owner)
    assert _send(client, "POST", pool.path("questions/regenerate")).status_code == 202

    resp = _send(client, "POST", f"/api/v1/assignments/{pool.assignment.id}/questions/generate")

    assert resp.status_code == 409
    assert "being regenerated" in resp.json()["error"]["message"]
