"""Integration tests for Repository model, routes, token encryption, and stub import job."""

import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    create_assignment,
    create_course,
    create_repository,
    create_team,
    create_user,
    csrf_headers,
    sign_in,
)

from vivacode.config import Settings
from vivacode.jobs.worker import JobWorker
from vivacode.models import Course, Job, Repository, User
from vivacode.services.crypto import decrypt_token
from vivacode.services.repositories import run_import_job_stub


@contextmanager
def _cleanup_committed_records(engine: Engine) -> Generator[dict[str, list[uuid.UUID]], None, None]:
    tracker: dict[str, list[uuid.UUID]] = {"courses": [], "users": []}
    try:
        yield tracker
    finally:
        with sessionmaker(bind=engine, expire_on_commit=False)() as cleanup:
            if tracker["courses"]:
                cleanup.execute(delete(Job).where(Job.course_id.in_(tracker["courses"])))
                cleanup.execute(delete(Course).where(Course.id.in_(tracker["courses"])))
            if tracker["users"]:
                cleanup.execute(delete(User).where(User.id.in_(tracker["users"])))
            cleanup.commit()


def test_repository_model_enforces_constraints_and_cascades(db_session: Session) -> None:
    team = create_team(db_session)

    invalid_rows = [
        Repository(team_id=team.id, url="http://github.com/org/repo"),
        Repository(team_id=team.id, url="https://gitlab.com/org/repo"),
        Repository(team_id=team.id, url="https://github.com/org/repo", commit_ref_kind="invalid"),
        Repository(
            team_id=team.id,
            url="https://github.com/org/repo",
            commit_ref_kind="before_deadline",
            commit_ref="main",
        ),
        Repository(
            team_id=team.id,
            url="https://github.com/org/repo",
            commit_ref_kind="branch",
            commit_ref=None,
        ),
        Repository(
            team_id=team.id,
            url="https://github.com/org/repo",
            commit_ref_kind="branch",
            commit_ref="   ",
        ),
        Repository(team_id=team.id, url="https://github.com/org/repo", status="unknown"),
    ]
    for bad in invalid_rows:
        with db_session.begin_nested():
            db_session.add(bad)
            with pytest.raises(IntegrityError):
                db_session.flush()

    repo = create_repository(db_session, team=team)
    repo_id = repo.id

    with db_session.begin_nested():
        db_session.add(Repository(team_id=team.id, url="https://github.com/org/second"))
        with pytest.raises(IntegrityError):
            db_session.flush()

    db_session.delete(team)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(Repository, repo_id) is None


def test_save_repository_creates_encrypted_repo_and_queues_import_job(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    raw_token = "github_pat_exampleReadOnlyToken001"
    response = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/shop-app/",
            "token": raw_token,
            "commit": {"kind": "branch", "value": "main"},
            "template_commit": "0123456789abcdef0123456789abcdef01234567",
            "exclude_patterns": ["vendor/", "vendor/", "generated/"],
        },
        headers=csrf_headers(client),
    )

    assert response.status_code == 202, response.text
    job_body = response.json()
    assert job_body["type"] == "import"
    assert job_body["status"] == "queued"
    assert job_body["steps"] == ["cloning", "mapping", "picking_hot_spots"]
    assert raw_token not in response.text

    repo = db_session.scalar(select(Repository).where(Repository.team_id == team.id))
    assert repo is not None
    assert uuid.UUID(job_body["target_id"]) == repo.id
    assert repo.url == "https://github.com/example-org/shop-app"
    assert repo.access_token_encrypted is not None
    assert repo.access_token_encrypted != raw_token
    assert (
        decrypt_token(
            repo.access_token_encrypted,
            test_settings.token_encryption_key.get_secret_value(),
        )
        == raw_token
    )
    assert repo.commit_ref_kind == "branch"
    assert repo.commit_ref == "main"
    assert repo.template_commit_sha == "0123456789abcdef0123456789abcdef01234567"
    assert repo.exclude_patterns == ["vendor/", "generated/"]
    assert repo.status == "pending"

    job_row = db_session.get(Job, uuid.UUID(job_body["id"]))
    assert job_row is not None
    assert job_row.course_id == course.id
    assert job_row.target_id == repo.id


def test_save_repository_token_omitted_keeps_and_empty_clears_and_new_replaces(
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    key = test_settings.token_encryption_key.get_secret_value()
    first_token = "ghp_firstToken123"
    r1 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "token": first_token,
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert r1.status_code == 202
    repo = db_session.scalar(select(Repository).where(Repository.team_id == team.id))
    assert repo is not None
    repo_id = repo.id
    saved_ciphertext = repo.access_token_encrypted
    assert saved_ciphertext is not None

    # Omitting `token` preserves the encrypted token in the database.
    r2 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "commit": {"kind": "tag", "value": "v1.0"},
            "template_commit": None,
            "exclude_patterns": ["docs/"],
        },
        headers=csrf_headers(client),
    )
    assert r2.status_code == 202
    db_session.expire_all()
    repo = db_session.get(Repository, repo_id)
    assert repo is not None
    assert repo.access_token_encrypted == saved_ciphertext
    assert decrypt_token(repo.access_token_encrypted, key) == first_token
    assert repo.commit_ref_kind == "tag"
    assert repo.commit_ref == "v1.0"

    # Sending `token: ""` clears the saved token back to public.
    r3 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "token": "",
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert r3.status_code == 202
    db_session.expire_all()
    repo = db_session.get(Repository, repo_id)
    assert repo is not None
    assert repo.access_token_encrypted is None

    get_resp = client.get(f"/api/v1/repositories/{repo_id}")
    assert get_resp.status_code == 200
    assert get_resp.json()["has_token"] is False

    # Sending a new token stores the new encrypted token.
    second_token = "ghp_secondToken456"
    r4 = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://github.com/example-org/repo",
            "token": second_token,
            "commit": {"kind": "before_deadline", "value": None},
            "template_commit": None,
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert r4.status_code == 202
    db_session.expire_all()
    repo = db_session.get(Repository, repo_id)
    assert repo is not None and repo.access_token_encrypted is not None
    assert decrypt_token(repo.access_token_encrypted, key) == second_token


def test_save_repository_validation_errors_match_frontend_field_keys(
    client: TestClient,
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    sign_in(client, lecturer)

    bad_commit = client.post(
        f"/api/v1/teams/{team.id}/repository",
        json={
            "url": "https://gitlab.com/not-github/repo",
            "token": "   ",
            "commit": {"kind": "hash", "value": "bad"},
            "template_commit": "xyz",
            "exclude_patterns": [],
        },
        headers=csrf_headers(client),
    )
    assert bad_commit.status_code == 422
    body = bad_commit.json()
    assert body["error"]["code"] == "validation_error"
    fields = body["error"]["fields"]
    assert "url" in fields
    assert "token" in fields
    assert "commit.value" in fields
    assert "template_commit" in fields


def test_get_repository_detail_returns_safe_shape_and_enforces_404_boundaries(
    client: TestClient,
    db_session: Session,
) -> None:
    owner = create_user(db_session, role="lecturer")
    co_owner = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    student = create_user(db_session, role="student")
    outsider = create_user(db_session, role="lecturer")

    course = create_course(db_session, owner=owner)
    add_course_member(db_session, course=course, user=co_owner, role="lecturer")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    add_course_member(db_session, course=course, user=student, role="student")

    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    committed_at = datetime(2026, 11, 20, 12, 30, tzinfo=UTC)
    analysed_at = datetime(2026, 11, 20, 12, 35, tzinfo=UTC)
    repo = create_repository(
        db_session,
        team=team,
        url="https://github.com/example-org/shop-app",
        access_token_encrypted="fernet-ciphertext-never-returned",
        commit_ref_kind="hash",
        commit_ref="0123456",
        commit_sha="0123456789abcdef0123456789abcdef01234567",
        commit_committed_at=committed_at,
        template_commit_sha="fedcba9876543210fedcba9876543210fedcba98",
        status="analysed",
        analysed_at=analysed_at,
        exclude_patterns=["vendor/"],
        vivaignore_patterns=["docs/"],
    )

    for staff_user in (owner, co_owner, tutor):
        sign_in(client, staff_user)
        resp = client.get(f"/api/v1/repositories/{repo.id}")
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["id"] == str(repo.id)
        assert data["team_id"] == str(team.id)
        assert data["url"] == "https://github.com/example-org/shop-app"
        assert data["has_token"] is True
        assert data["commit"] == {"kind": "hash", "value": "0123456"}
        assert data["assessed"]["sha"] == "0123456789abcdef0123456789abcdef01234567"
        assert data["template_commit"] == "fedcba9876543210fedcba9876543210fedcba98"
        assert data["exclude_patterns"] == ["vendor/"]
        assert data["vivaignore"] == ["docs/"]
        assert data["status"] == "analysed"
        assert data["error"] is None
        assert "access_token_encrypted" not in data
        assert "fernet-ciphertext-never-returned" not in resp.text

    for denied_user in (student, outsider):
        sign_in(client, denied_user)
        denied = client.get(f"/api/v1/repositories/{repo.id}")
        assert denied.status_code == 404
        assert denied.json()["error"]["code"] == "not_found"

    sign_in(client, owner)
    missing = client.get(f"/api/v1/repositories/{uuid.uuid4()}")
    assert missing.status_code == 404


def test_stub_import_job_handler_runs_through_three_steps_and_marks_analysed(
    db_engine: Engine,
) -> None:
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
    with _cleanup_committed_records(db_engine) as tracker:
        with session_factory() as s:
            owner = create_user(s, role="lecturer")
            tracker["users"].append(owner.id)
            course = create_course(s, owner=owner)
            tracker["courses"].append(course.id)
            assignment = create_assignment(s, course=course)
            team = create_team(s, assignment=assignment)
            repo = create_repository(s, team=team, status="pending", error="Old failure")
            job = Job(
                type="import",
                target_id=repo.id,
                course_id=course.id,
                status="queued",
                progress=0,
                attempts=0,
            )
            s.add(job)
            s.commit()
            repo_id = repo.id
            job_id = job.id

        worker = JobWorker(
            session_factory=session_factory,
            handlers={"import": run_import_job_stub},
        )
        assert worker.run_once() is True

        with session_factory() as s:
            finished_job = s.get(Job, job_id)
            updated_repo = s.get(Repository, repo_id)
            assert finished_job is not None
            assert finished_job.status == "done"
            assert finished_job.progress == 100
            assert finished_job.current_step == "picking_hot_spots"
            assert updated_repo is not None
            assert updated_repo.status == "analysed"
            assert updated_repo.analysed_at is not None
            assert updated_repo.error is None
