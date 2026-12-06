import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_git_alias,
    create_job,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.config import Settings
from vivacode.models import (
    Assignment,
    AuditLog,
    Course,
    GitAlias,
    Job,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.services.crypto import encrypt_token


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, f"/api/v1{path}", json=body, headers=csrf_headers(client))


class _Setup:
    """A course with an owner, one assignment and two teams."""

    def __init__(self, db_session: Session) -> None:
        self.db = db_session
        self.owner = create_user(db_session, role="lecturer")
        self.course: Course = create_course(db_session, owner=self.owner)
        self.assignment: Assignment = create_assignment(db_session, course=self.course)
        self.team: Team = create_team(db_session, assignment=self.assignment, name="Team A")
        self.other: Team = create_team(db_session, assignment=self.assignment, name="Team B")

    def student(self, name: str = "Student", number: str = "s1") -> User:
        user = create_user(self.db, role="student", display_name=name, password=None)
        add_course_member(
            self.db, course=self.course, user=user, role="student", student_number=number
        )
        return user

    def member(self, team: Team, name: str = "Student") -> User:
        user = self.student(name)
        add_team_member(self.db, team=team, user=user)
        return user


def _start_viva(db_session: Session, assignment: Assignment, user: User) -> VivaSession:
    viva = create_viva_session(db_session, assignment=assignment, user=user, state="recording")
    viva.started_at = datetime.now(UTC)
    db_session.commit()
    return viva


# Detail ----------------------------------------------------------------------------------


def test_get_team_members_available_students_and_other_teams(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    create_team(db_session, assignment=s.assignment, name="Team C")
    bao = s.member(s.team, "Bao")
    an = s.member(s.team, "An")
    s.member(s.other, "In Team B")
    free = s.student("Free", "s9")
    other_assignment = create_assignment(db_session, course=s.course)
    add_team_member(
        db_session, team=create_team(db_session, assignment=other_assignment), user=free
    )
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=s.course, user=tutor, role="tutor")
    sign_in(client, tutor)

    resp = client.get(f"/api/v1/teams/{s.team.id}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["my_role"] == "tutor"
    assert body["course"] == {"id": str(s.course.id), "code": s.course.code}
    assert body["assignment"]["id"] == str(s.assignment.id)
    assert "node_modules/" in body["assignment"]["exclude_patterns"]
    assert [(m["id"], m["name"]) for m in body["members"]] == [
        (str(an.id), "An"),
        (str(bao.id), "Bao"),
    ]
    assert [(m["id"], m["student_id"]) for m in body["available"]] == [(str(free.id), "s9")]
    assert [t["name"] for t in body["other_teams"]] == ["Team B", "Team C"]
    assert (body["repository"], body["import_job"]) == (None, None)
    assert (body["questions_generated"], body["viva_started"]) == (False, False)


def test_get_team_viva_started_once_a_member_starts(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    member = s.member(s.team)
    _start_viva(db_session, s.assignment, member)
    sign_in(client, s.owner)

    assert client.get(f"/api/v1/teams/{s.team.id}").json()["viva_started"] is True


def test_get_team_returns_repository_without_token_and_latest_import_job(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    s = _Setup(db_session)
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=s.course, user=tutor, role="tutor")
    plaintext_token = "github_pat_secret_12345"
    encrypted = encrypt_token(
        plaintext_token,
        test_settings.token_encryption_key.get_secret_value(),
    )
    committed_at = datetime(2026, 11, 10, 16, 41, tzinfo=UTC)
    analysed_at = datetime(2026, 11, 10, 16, 45, tzinfo=UTC)
    repo = create_repository(
        db_session,
        team=s.team,
        url="https://github.com/org/team-a",
        access_token_encrypted=encrypted,
        commit_ref_kind="before_deadline",
        commit_ref=None,
        commit_sha="a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
        commit_committed_at=committed_at,
        template_commit_sha="0123456789abcdef0123456789abcdef01234567",
        status="analysed",
        analysed_at=analysed_at,
        exclude_patterns=["vendor/"],
        vivaignore_patterns=["docs/"],
    )
    base_time = datetime(2026, 11, 10, 16, 42, tzinfo=UTC)
    create_job(
        db_session,
        course=s.course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        progress=20,
        current_step="cloning",
        error="Temporary network error.",
        attempts=0,
        created_at=base_time,
    )
    # Same created_at tie-break: higher attempts wins.
    create_job(
        db_session,
        course=s.course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        progress=50,
        current_step="mapping",
        error="Retry failed.",
        attempts=1,
        created_at=base_time,
    )
    # Fresh re-import later resets attempts=0 and wins by created_at.
    newest_job = create_job(
        db_session,
        course=s.course,
        job_type="import",
        target_id=repo.id,
        status="done",
        progress=100,
        current_step="picking_hot_spots",
        attempts=0,
        created_at=base_time + timedelta(minutes=2),
    )

    for staff in (s.owner, tutor):
        sign_in(client, staff)
        resp = client.get(f"/api/v1/teams/{s.team.id}")
        assert resp.status_code == 200
        assert plaintext_token not in resp.text
        assert encrypted not in resp.text
        body = resp.json()
        assert body["repository"] == {
            "id": str(repo.id),
            "url": "https://github.com/org/team-a",
            "has_token": True,
            "commit": {"kind": "before_deadline", "value": None},
            "assessed": {
                "sha": "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4e5f6a1b2",
                "committed_at": "2026-11-10T16:41:00Z",
            },
            "template_commit": "0123456789abcdef0123456789abcdef01234567",
            "exclude_patterns": ["vendor/"],
            "vivaignore": ["docs/"],
            "imported_at": "2026-11-10T16:45:00Z",
        }
        assert body["import_job"] == {
            "id": str(newest_job.id),
            "type": "import",
            "target_id": str(repo.id),
            "status": "done",
            "progress": 100,
            "current_step": "picking_hot_spots",
            "steps": ["cloning", "mapping", "picking_hot_spots"],
            "error": None,
        }


def test_get_team_import_job_follows_failed_retry_done_lifecycle(
    client: TestClient,
    db_session: Session,
) -> None:
    s = _Setup(db_session)
    repo = create_repository(db_session, team=s.team, status="failed", error="Clone failed.")
    failed_job = create_job(
        db_session,
        course=s.course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        progress=10,
        current_step="cloning",
        error="Clone failed.",
        attempts=0,
    )
    sign_in(client, s.owner)

    initial = client.get(f"/api/v1/teams/{s.team.id}")
    assert initial.status_code == 200
    assert initial.json()["import_job"]["id"] == str(failed_job.id)
    assert initial.json()["import_job"]["status"] == "failed"

    retry_resp = _send(client, "POST", f"/jobs/{failed_job.id}/retry")
    assert retry_resp.status_code == 202
    retried_id = uuid.UUID(retry_resp.json()["id"])
    assert retried_id != failed_job.id

    queued_view = client.get(f"/api/v1/teams/{s.team.id}")
    assert queued_view.status_code == 200
    assert queued_view.json()["import_job"]["id"] == str(retried_id)
    assert queued_view.json()["import_job"]["status"] == "queued"

    retried_row = db_session.get(Job, retried_id)
    assert retried_row is not None
    retried_row.status = "done"
    retried_row.progress = 100
    retried_row.current_step = "picking_hot_spots"
    repo.status = "analysed"
    repo.analysed_at = datetime.now(UTC)
    db_session.commit()

    done_view = client.get(f"/api/v1/teams/{s.team.id}")
    assert done_view.status_code == 200
    assert done_view.json()["import_job"]["id"] == str(retried_id)
    assert done_view.json()["import_job"]["status"] == "done"
    assert done_view.json()["repository"]["imported_at"] is not None


def test_team_routes_another_course_returns_not_found(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    elsewhere = _Setup(db_session)
    member = elsewhere.member(elsewhere.team)
    sign_in(client, s.owner)
    base = f"/teams/{elsewhere.team.id}"

    responses = [
        client.get(f"/api/v1{base}"),
        client.get(f"/api/v1/teams/{uuid.uuid4()}"),
        _send(client, "POST", f"{base}/members", {"user_id": str(elsewhere.student().id)}),
        _send(client, "DELETE", f"{base}/members/{member.id}"),
        _send(
            client, "POST", f"{base}/members/{member.id}/move", {"team_id": str(elsewhere.other.id)}
        ),
    ]

    assert [r.status_code for r in responses] == [404] * 5


def test_team_tutor_cannot_change_members(client: TestClient, db_session: Session) -> None:
    s = _Setup(db_session)
    member = s.member(s.team)
    free = s.student()
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=s.course, user=tutor, role="tutor")
    sign_in(client, tutor)
    base = f"/teams/{s.team.id}/members"

    responses = [
        _send(client, "POST", base, {"user_id": str(free.id)}),
        _send(client, "DELETE", f"{base}/{member.id}"),
        _send(client, "POST", f"{base}/{member.id}/move", {"team_id": str(s.other.id)}),
    ]

    assert [r.status_code for r in responses] == [404] * 3


# Add and remove --------------------------------------------------------------------------


def test_add_member_places_course_student_in_team(client: TestClient, db_session: Session) -> None:
    s = _Setup(db_session)
    student = s.student()
    sign_in(client, s.owner)

    resp = _send(client, "POST", f"/teams/{s.team.id}/members", {"user_id": str(student.id)})

    assert resp.status_code == 204
    row = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student.id))
    assert row is not None
    assert (row.team_id, row.assignment_id) == (s.team.id, s.assignment.id)


def test_add_member_already_in_a_team_returns_conflict(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.other)
    sign_in(client, s.owner)

    resp = _send(client, "POST", f"/teams/{s.team.id}/members", {"user_id": str(student.id)})

    assert resp.status_code == 409
    assert resp.json()["error"]["message"] == "This student is already in Team B."


def test_add_member_not_a_course_student_returns_not_found(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=s.course, user=tutor, role="tutor")
    outsider = create_user(db_session, role="student")
    sign_in(client, s.owner)
    path = f"/teams/{s.team.id}/members"

    responses = [
        _send(client, "POST", path, {"user_id": str(tutor.id)}),
        _send(client, "POST", path, {"user_id": str(outsider.id)}),
        _send(client, "POST", path, {"user_id": str(uuid.uuid4())}),
    ]

    assert [r.status_code for r in responses] == [404] * 3


def test_remove_member_cancels_open_viva_for_this_assignment_and_writes_audit(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team)
    open_viva = create_viva_session(
        db_session, assignment=s.assignment, user=student, state="mic_check"
    )
    other_assignment = create_assignment(db_session, course=s.course)
    other_viva = create_viva_session(
        db_session, assignment=other_assignment, user=student, state="consent"
    )
    sign_in(client, s.owner)

    resp = _send(client, "DELETE", f"/teams/{s.team.id}/members/{student.id}")

    assert resp.status_code == 204
    db_session.expire_all()
    assert db_session.scalar(select(TeamMember).where(TeamMember.user_id == student.id)) is None
    assert db_session.get(VivaSession, open_viva.id).state == "cancelled"  # type: ignore[union-attr]
    assert db_session.get(VivaSession, other_viva.id).state == "consent"  # type: ignore[union-attr]
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.course_id == s.course.id).order_by(AuditLog.entity)
    ).all()
    assert [(a.entity, a.action) for a in audit] == [
        ("TeamMember", "remove"),
        ("VivaSession", "cancel"),
    ]
    assert audit[1].after == {"state": "cancelled", "reason": "removed_from_team"}
    assert audit[1].before == {"state": "mic_check"}


def test_remove_member_not_in_team_returns_not_found(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    in_other_team = s.member(s.other)
    sign_in(client, s.owner)

    resp = _send(client, "DELETE", f"/teams/{s.team.id}/members/{in_other_team.id}")

    assert resp.status_code == 404


# Move ------------------------------------------------------------------------------------


def test_move_member_moves_team_and_mapped_git_emails(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team)
    teammate = s.member(s.team, "Teammate")
    own_alias = create_git_alias(db_session, team=s.team, user=student, git_email="me@laptop.dev")
    clash = create_git_alias(db_session, team=s.team, user=student, git_email="me@uni.edu")
    target_same = create_git_alias(db_session, team=s.other, git_email="me@uni.edu", ignored=True)
    teammate_alias = create_git_alias(db_session, team=s.team, user=teammate)
    unmapped = create_git_alias(db_session, team=s.team)
    sign_in(client, s.owner)

    resp = _send(
        client,
        "POST",
        f"/teams/{s.team.id}/members/{student.id}/move",
        {"team_id": str(s.other.id)},
    )

    assert resp.status_code == 204
    db_session.expire_all()
    row = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student.id))
    assert row is not None and row.team_id == s.other.id
    aliases = {
        a.git_email: (a.team_id, a.user_id, a.ignored)
        for a in db_session.scalars(select(GitAlias).where(GitAlias.user_id == student.id))
    }
    assert aliases == {
        "me@laptop.dev": (s.other.id, student.id, False),
        "me@uni.edu": (s.other.id, student.id, False),
    }
    assert db_session.get(GitAlias, own_alias.id) is not None
    assert db_session.get(GitAlias, clash.id) is None
    assert db_session.get(GitAlias, target_same.id) is not None
    assert db_session.get(GitAlias, teammate_alias.id).team_id == s.team.id  # type: ignore[union-attr]
    assert db_session.get(GitAlias, unmapped.id).team_id == s.team.id  # type: ignore[union-attr]
    audit = db_session.scalars(select(AuditLog).where(AuditLog.course_id == s.course.id)).all()
    assert [(a.entity, a.action, a.before, a.after) for a in audit] == [
        (
            "TeamMember",
            "move",
            {"team_id": str(s.team.id)},
            {"team_id": str(s.other.id), "git_aliases": 2},
        )
    ]


def test_move_member_after_viva_started_returns_conflict(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team)
    _start_viva(db_session, s.assignment, student)
    sign_in(client, s.owner)

    resp = _send(
        client,
        "POST",
        f"/teams/{s.team.id}/members/{student.id}/move",
        {"team_id": str(s.other.id)},
    )

    assert resp.status_code == 409
    row = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student.id))
    assert row is not None and row.team_id == s.team.id


def test_move_member_to_same_team_or_another_assignment_is_refused(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team)
    elsewhere = create_team(db_session, assignment=create_assignment(db_session, course=s.course))
    sign_in(client, s.owner)
    path = f"/teams/{s.team.id}/members/{student.id}/move"

    same = _send(client, "POST", path, {"team_id": str(s.team.id)})
    other_assignment = _send(client, "POST", path, {"team_id": str(elsewhere.id)})
    not_member = _send(
        client,
        "POST",
        f"/teams/{s.other.id}/members/{student.id}/move",
        {"team_id": str(s.team.id)},
    )

    assert same.status_code == 422
    assert same.json()["error"]["fields"] == {"team_id": "The student is already in this team."}
    assert other_assignment.status_code == 404
    assert not_member.status_code == 404
