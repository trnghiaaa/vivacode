import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_authorship,
    create_course,
    create_function_unit,
    create_git_alias,
    create_job,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.config import Settings
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    AuditLog,
    Authorship,
    Course,
    FunctionUnit,
    GitAlias,
    HotSpot,
    Job,
    Repository,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.services import courses as course_service
from vivacode.services import teams as team_service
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
            "retries_left": 3,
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
    # Unmapped target alias with the same email gets mapped to the moved student.
    target_same = create_git_alias(db_session, team=s.other, git_email="me@uni.edu", ignored=False)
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
            {"team_id": str(s.team.id), "user_id": str(student.id)},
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


def _seed_analysed_repo_with_unit(
    db_session: Session,
    *,
    team: Team,
    file_path: str,
    unit_name: str,
    email: str,
    user: User | None,
    ignored: bool = False,
) -> tuple[Repository, GitAlias, FunctionUnit]:
    now = datetime.now(UTC)
    repo = create_repository(
        db_session,
        team=team,
        commit_sha="b" * 40,
        commit_committed_at=now - timedelta(hours=1),
        status="analysed",
        analysed_at=now,
    )
    alias = create_git_alias(
        db_session,
        team=team,
        user=user,
        git_email=email,
        git_name="Author",
        ignored=ignored,
    )
    code = "public class App {\n" + "\n".join("    int x = 1;" for _ in range(10)) + "\n}\n"
    create_repository_file(
        db_session,
        repository=repo,
        file_path=file_path,
        language="java",
        line_count=12,
        content=code,
        line_emails={"emails": [email], "lines": [0] * 12},
    )
    unit = create_function_unit(
        db_session,
        repository=repo,
        file_path=file_path,
        name=unit_name,
        start_line=2,
        end_line=11,
        complexity=3,
        churn=2,
    )
    if user is not None and not ignored:
        create_authorship(db_session, function_unit=unit, user=user, lines=10, share="1.0000")
        db_session.add(
            HotSpot(
                function_id=unit.id,
                user_id=user.id,
                score=0.5,
                rank=1,
                signals={
                    "complexity": 3,
                    "lines": 10,
                    "churn": 2,
                    "late_commit": False,
                    "shared": False,
                    "ownership": 1.0,
                },
                late_commit=False,
            )
        )
    db_session.flush()
    return repo, alias, unit


def test_remove_member_unmaps_audits_and_recomputes_analysed_repository(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team, "Student One")
    teammate = s.member(s.team, "Student Two")
    repo, alias, unit = _seed_analysed_repo_with_unit(
        db_session,
        team=s.team,
        file_path="src/App.java",
        unit_name="work",
        email="s1@example.edu",
        user=student,
    )
    sign_in(client, s.owner)

    resp = _send(client, "DELETE", f"/teams/{s.team.id}/members/{student.id}")

    assert resp.status_code == 204
    db_session.expire_all()
    refreshed_alias = db_session.get(GitAlias, alias.id)
    assert refreshed_alias is not None
    assert refreshed_alias.user_id is None
    assert refreshed_alias.ignored is False

    # Authorship and HotSpot for removed student are cleared; teammate gets low_contribution.
    assert (
        db_session.scalars(select(Authorship).where(Authorship.function_id == unit.id)).all() == []
    )
    assert db_session.scalars(select(HotSpot).where(HotSpot.function_id == unit.id)).all() == []
    flags = db_session.scalars(
        select(AnalysisFlag).where(AnalysisFlag.repository_id == repo.id)
    ).all()
    assert [(f.type, f.user_id) for f in flags] == [("low_contribution", teammate.id)]

    alias_audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.course_id == s.course.id,
            AuditLog.entity == "GitAlias",
            AuditLog.entity_id == alias.id,
        )
    ).one()
    assert alias_audit.action == "unmap_author"
    assert alias_audit.before == {"user_id": str(student.id), "ignored": False}
    assert alias_audit.after == {
        "user_id": None,
        "ignored": False,
        "reason": "team member removed",
    }
    assert "s1@example.edu" not in str(alias_audit.after)


def test_remove_and_move_member_refuse_when_import_job_is_active(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team)
    source_alias = create_git_alias(
        db_session, team=s.team, user=student, git_email="src@example.edu"
    )
    target_alias = create_git_alias(
        db_session, team=s.other, user=None, git_email="src@example.edu"
    )
    repo = create_repository(db_session, team=s.team, status="importing")
    create_job(db_session, course=s.course, job_type="import", target_id=repo.id, status="running")
    sign_in(client, s.owner)

    rm_resp = _send(client, "DELETE", f"/teams/{s.team.id}/members/{student.id}")
    mv_resp = _send(
        client,
        "POST",
        f"/teams/{s.team.id}/members/{student.id}/move",
        {"team_id": str(s.other.id)},
    )
    assert rm_resp.status_code == 409
    assert mv_resp.status_code == 409

    db_session.expire_all()
    member_row = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student.id))
    assert member_row is not None and member_row.team_id == s.team.id
    refreshed_src = db_session.get(GitAlias, source_alias.id)
    refreshed_dst = db_session.get(GitAlias, target_alias.id)
    assert refreshed_src is not None
    assert (refreshed_src.team_id, refreshed_src.user_id) == (s.team.id, student.id)
    assert refreshed_dst is not None
    assert (refreshed_dst.team_id, refreshed_dst.user_id) == (s.other.id, None)

    # Also refuses when only the target team has an active queued job (and remove on queued).
    s2 = _Setup(db_session)
    student2 = s2.member(s2.team)
    target_student = s2.member(s2.other, "Target Student")
    source_alias2 = create_git_alias(
        db_session, team=s2.team, user=student2, git_email="s2@example.edu"
    )
    target_alias2 = create_git_alias(
        db_session, team=s2.other, user=None, git_email="s2@example.edu"
    )
    target_repo = create_repository(db_session, team=s2.other, status="pending")
    create_job(
        db_session, course=s2.course, job_type="import", target_id=target_repo.id, status="queued"
    )
    sign_in(client, s2.owner)
    mv_target_resp = _send(
        client,
        "POST",
        f"/teams/{s2.team.id}/members/{student2.id}/move",
        {"team_id": str(s2.other.id)},
    )
    rm_queued_resp = _send(client, "DELETE", f"/teams/{s2.other.id}/members/{target_student.id}")
    assert mv_target_resp.status_code == 409
    assert rm_queued_resp.status_code == 409

    db_session.expire_all()
    m2 = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student2.id))
    mt = db_session.scalar(select(TeamMember).where(TeamMember.user_id == target_student.id))
    assert m2 is not None and m2.team_id == s2.team.id
    assert mt is not None and mt.team_id == s2.other.id
    refreshed_src2 = db_session.get(GitAlias, source_alias2.id)
    refreshed_dst2 = db_session.get(GitAlias, target_alias2.id)
    assert refreshed_src2 is not None
    assert (refreshed_src2.team_id, refreshed_src2.user_id) == (s2.team.id, student2.id)
    assert refreshed_dst2 is not None
    assert (refreshed_dst2.team_id, refreshed_dst2.user_id) == (s2.other.id, None)


def test_remove_and_move_member_succeed_when_import_job_is_done_or_failed(
    client: TestClient, db_session: Session
) -> None:
    for job_status in ("done", "failed"):
        repo_status = "analysed" if job_status == "done" else "failed"

        s_rm = _Setup(db_session)
        rm_student = s_rm.member(s_rm.team)
        rm_repo = create_repository(db_session, team=s_rm.team, status=repo_status)
        create_job(
            db_session,
            course=s_rm.course,
            job_type="import",
            target_id=rm_repo.id,
            status=job_status,
        )
        sign_in(client, s_rm.owner)
        rm_resp = _send(client, "DELETE", f"/teams/{s_rm.team.id}/members/{rm_student.id}")
        assert rm_resp.status_code == 204
        db_session.expire_all()
        assert (
            db_session.scalar(select(TeamMember).where(TeamMember.user_id == rm_student.id)) is None
        )

        s_mv = _Setup(db_session)
        mv_student = s_mv.member(s_mv.team)
        src_repo = create_repository(db_session, team=s_mv.team, status=repo_status)
        dst_repo = create_repository(db_session, team=s_mv.other, status=repo_status)
        create_job(
            db_session,
            course=s_mv.course,
            job_type="import",
            target_id=src_repo.id,
            status=job_status,
        )
        create_job(
            db_session,
            course=s_mv.course,
            job_type="import",
            target_id=dst_repo.id,
            status=job_status,
        )
        sign_in(client, s_mv.owner)
        mv_resp = _send(
            client,
            "POST",
            f"/teams/{s_mv.team.id}/members/{mv_student.id}/move",
            {"team_id": str(s_mv.other.id)},
        )
        assert mv_resp.status_code == 204
        db_session.expire_all()
        moved_row = db_session.scalar(select(TeamMember).where(TeamMember.user_id == mv_student.id))
        assert moved_row is not None and moved_row.team_id == s_mv.other.id


def test_move_member_recomputes_both_repos_and_never_overwrites_target_manual_choices(
    client: TestClient, db_session: Session
) -> None:
    s = _Setup(db_session)
    student = s.member(s.team, "Moving Student")
    target_peer = s.member(s.other, "Target Peer")

    source_repo, ignored_clash, source_unit = _seed_analysed_repo_with_unit(
        db_session,
        team=s.team,
        file_path="src/Source.java",
        unit_name="sourceWork",
        email="ignored-at-target@example.edu",
        user=student,
    )
    mapped_clash = create_git_alias(
        db_session,
        team=s.team,
        user=student,
        git_email="mapped-at-target@example.edu",
        git_name="Mapped Elsewhere",
    )
    target_repo, target_ignored, _ = _seed_analysed_repo_with_unit(
        db_session,
        team=s.other,
        file_path="src/Target.java",
        unit_name="targetWork",
        email="ignored-at-target@example.edu",
        user=None,
        ignored=True,
    )
    target_mapped = create_git_alias(
        db_session,
        team=s.other,
        user=target_peer,
        git_email="mapped-at-target@example.edu",
        git_name="Peer Email",
    )
    # Also give moving student an unmapped email on target_repo's file so move creates a HotSpot.
    moved_alias = create_git_alias(
        db_session,
        team=s.team,
        user=student,
        git_email="moving-own@example.edu",
        git_name="Moving Own",
    )
    sign_in(client, s.owner)

    resp = _send(
        client,
        "POST",
        f"/teams/{s.team.id}/members/{student.id}/move",
        {"team_id": str(s.other.id)},
    )
    assert resp.status_code == 204
    db_session.expire_all()

    # Lecturer's manual choices on the target team stay untouched.
    refreshed_target_ignored = db_session.get(GitAlias, target_ignored.id)
    refreshed_target_mapped = db_session.get(GitAlias, target_mapped.id)
    assert refreshed_target_ignored is not None
    assert refreshed_target_ignored.ignored is True
    assert refreshed_target_ignored.user_id is None
    assert refreshed_target_mapped is not None
    assert refreshed_target_mapped.user_id == target_peer.id

    # Clashing source aliases were unmapped on source team and audited.
    refreshed_ignored_clash = db_session.get(GitAlias, ignored_clash.id)
    refreshed_mapped_clash = db_session.get(GitAlias, mapped_clash.id)
    assert refreshed_ignored_clash is not None and refreshed_ignored_clash.user_id is None
    assert refreshed_mapped_clash is not None and refreshed_mapped_clash.user_id is None

    # Non-clashing alias moved to target team.
    refreshed_moved = db_session.get(GitAlias, moved_alias.id)
    assert refreshed_moved is not None and refreshed_moved.team_id == s.other.id

    # Both analysed repos recomputed: source HotSpot cleared, target flagged low_contribution.
    assert (
        db_session.scalars(select(HotSpot).where(HotSpot.function_id == source_unit.id)).all() == []
    )
    assert (
        db_session.scalars(select(Authorship).where(Authorship.function_id == source_unit.id)).all()
        == []
    )
    target_flags = db_session.scalars(
        select(AnalysisFlag).where(AnalysisFlag.repository_id == target_repo.id)
    ).all()
    assert {f.user_id for f in target_flags if f.type == "low_contribution"} == {
        student.id,
        target_peer.id,
    }
    assert source_repo.analysed_at is not None

    unmap_audits = db_session.scalars(
        select(AuditLog).where(
            AuditLog.course_id == s.course.id,
            AuditLog.entity == "GitAlias",
            AuditLog.action == "unmap_author",
        )
    ).all()
    assert len(unmap_audits) == 2
    assert all(
        a.after == {"user_id": None, "ignored": False, "reason": "team member moved"}
        for a in unmap_audits
    )


def test_team_and_course_remove_member_do_not_deadlock_with_assignment_first_locks(
    db_engine: Engine, test_settings: Settings
) -> None:
    """Prove teams.remove_member() and courses.remove_member() lock Assignment BEFORE
    Repository / TeamMember so overlapping csv_import.import_teams() never deadlocks."""
    assert (db_engine.url.database or "").endswith("_test")
    session_factory = sessionmaker(
        bind=db_engine,
        autoflush=False,
        autocommit=False,
        expire_on_commit=False,
    )

    try:
        with session_factory() as setup_session:
            s = _Setup(setup_session)
            repo = create_repository(setup_session, team=s.team)
            s1 = s.student("Student 1", "s1")
            s2 = s.student("Student 2", "s2")
            add_team_member(setup_session, team=s.team, user=s1)
            add_team_member(setup_session, team=s.team, user=s2)
            v1 = _start_viva(setup_session, s.assignment, s1)
            v2 = _start_viva(setup_session, s.assignment, s2)
            lecturer_id = s.owner.id
            course_id = s.course.id
            assignment_id = s.assignment.id
            team_id = s.team.id
            repo_id = repo.id
            s1_id = s1.id
            s2_id = s2.id
            v1_id = v1.id
            v2_id = v2.id

        # 1. teams.remove_member() overlapping Assignment -> Repository lock (import_teams order).
        assignment_locked = threading.Event()
        errors: list[BaseException] = []

        def _hold_assignment_then_repo() -> None:
            with session_factory() as sess:
                try:
                    sess.execute(
                        select(Assignment.id)
                        .where(Assignment.id == assignment_id)
                        .with_for_update()
                    )
                    assignment_locked.set()
                    time.sleep(0.15)
                    sess.execute(
                        select(Repository.id).where(Repository.id == repo_id).with_for_update()
                    )
                    sess.commit()
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        def _run_team_remove() -> None:
            assignment_locked.wait(timeout=10.0)
            with session_factory() as sess:
                try:
                    lec = sess.get(User, lecturer_id)
                    assert lec is not None
                    team_service.remove_member(sess, lec, team_id, s1_id, test_settings)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t1 = threading.Thread(target=_hold_assignment_then_repo)
        t2 = threading.Thread(target=_run_team_remove)
        t1.start()
        t2.start()
        t1.join(timeout=15.0)
        t2.join(timeout=15.0)
        assert not t1.is_alive() and not t2.is_alive()
        assert errors == []

        # 2. courses.remove_member() overlapping Assignment -> TeamMember lock (import_teams order).
        assignment_locked2 = threading.Event()

        def _hold_assignment_then_team_member() -> None:
            with session_factory() as sess:
                try:
                    sess.execute(
                        select(Assignment.id)
                        .where(Assignment.id == assignment_id)
                        .with_for_update()
                    )
                    assignment_locked2.set()
                    time.sleep(0.15)
                    sess.execute(
                        select(TeamMember.id)
                        .where(
                            TeamMember.user_id == s2_id,
                            TeamMember.assignment_id == assignment_id,
                        )
                        .with_for_update()
                    )
                    sess.commit()
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        def _run_course_remove() -> None:
            assignment_locked2.wait(timeout=10.0)
            with session_factory() as sess:
                try:
                    lec = sess.get(User, lecturer_id)
                    assert lec is not None
                    course_service.remove_member(sess, lec, course_id, s2_id)
                except BaseException as exc:  # pragma: no cover
                    errors.append(exc)

        t3 = threading.Thread(target=_hold_assignment_then_team_member)
        t4 = threading.Thread(target=_run_course_remove)
        t3.start()
        t4.start()
        t3.join(timeout=15.0)
        t4.join(timeout=15.0)
        assert not t3.is_alive() and not t4.is_alive()
        assert errors == []

        with session_factory() as verify_session:
            v1_row = verify_session.get(VivaSession, v1_id)
            v2_row = verify_session.get(VivaSession, v2_id)
            assert v1_row is not None and v1_row.state == "cancelled"
            assert v2_row is not None and v2_row.state == "cancelled"
    finally:
        assert (db_engine.url.database or "").endswith("_test")
        with session_factory() as cleanup_session:
            cleanup_session.execute(text('TRUNCATE TABLE "user" CASCADE'))
            cleanup_session.commit()
