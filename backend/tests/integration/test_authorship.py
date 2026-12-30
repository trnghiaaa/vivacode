"""Integration tests for PBI-15 authorship persistence, author mapping, and L8 endpoints."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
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
    csrf_headers,
    sign_in,
)
from tests.fixtures.build_repos import BuiltRepo, git

from vivacode.analysis.github_api import GitHubClient
from vivacode.config import Settings
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    AuditLog,
    Authorship,
    Course,
    FunctionUnit,
    GitAlias,
    Job,
    Repository,
    RepositoryFile,
    Team,
    User,
)
from vivacode.services.repositories import make_import_job_handler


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


def _setup_committed_team_repo(
    db_engine: Engine,
    tracker: dict[str, list[uuid.UUID]],
    *,
    students: list[tuple[str, str]],
    url: str = "https://github.com/example-org/fixture-repo",
    commit_ref_kind: str = "before_deadline",
    commit_ref: str | None = None,
    template_commit_sha: str | None = None,
    deadline: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, dict[str, uuid.UUID]]:
    with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
        lecturer = create_user(s, role="lecturer")
        course = create_course(s, owner=lecturer)
        assignment = create_assignment(
            s,
            course=course,
            deadline=deadline or datetime.now(UTC) + timedelta(days=1),
        )
        team = create_team(s, assignment=assignment, name="Team Alpha")
        student_ids: dict[str, uuid.UUID] = {}
        for display_name, email in students:
            stu = create_user(s, role="student", display_name=display_name, email=email)
            add_course_member(s, course=course, user=stu, role="student")
            add_team_member(s, team=team, user=stu)
            student_ids[email.lower()] = stu.id
        repo = create_repository(
            s,
            team=team,
            url=url,
            commit_ref_kind=commit_ref_kind,
            commit_ref=commit_ref,
            template_commit_sha=template_commit_sha,
        )
        job = create_job(s, course=course, job_type="import", target_id=repo.id)
        tracker["courses"].append(course.id)
        tracker["users"].extend([lecturer.id, *student_ids.values()])
        _ = job
        return course.id, assignment.id, team.id, repo.id, student_ids


def test_authorship_models_enforce_constraints_and_cascades(db_session: Session) -> None:
    repo = create_repository(db_session)
    student = create_user(db_session, role="student", password=None)

    for bad_file in (
        RepositoryFile(repository_id=repo.id, file_path="a.bin", skip_reason="invalid"),
        RepositoryFile(repository_id=repo.id, file_path="a.java", line_count=-1),
    ):
        with db_session.begin_nested():
            db_session.add(bad_file)
            with pytest.raises(IntegrityError):
                db_session.flush()

    for bad_unit in (
        FunctionUnit(
            repository_id=repo.id,
            file_path="a.java",
            language="java",
            kind="bad_kind",
            name="f",
            start_line=1,
            end_line=2,
        ),
        FunctionUnit(
            repository_id=repo.id,
            file_path="a.java",
            language="java",
            kind="function",
            name="f",
            start_line=0,
            end_line=2,
        ),
        FunctionUnit(
            repository_id=repo.id,
            file_path="a.java",
            language="java",
            kind="function",
            name="f",
            start_line=5,
            end_line=4,
        ),
        FunctionUnit(
            repository_id=repo.id,
            file_path="a.java",
            language="java",
            kind="function",
            name="f",
            start_line=1,
            end_line=2,
            churn=-1,
        ),
    ):
        with db_session.begin_nested():
            db_session.add(bad_unit)
            with pytest.raises(IntegrityError):
                db_session.flush()

    rf = create_repository_file(db_session, repository=repo, file_path="src/App.java")
    fn = create_function_unit(db_session, repository=repo, file_path="src/App.java")
    auth = create_authorship(db_session, function_unit=fn, user=student, lines=3, share="0.6000")
    other_student = create_user(db_session, role="student", password=None)

    for bad_lines, bad_share in ((-1, "0.5000"), (1, "1.1000"), (1, "-0.1000")):
        with db_session.begin_nested():
            db_session.add(
                Authorship(
                    function_id=fn.id,
                    user_id=other_student.id,
                    lines=bad_lines,
                    share=bad_share,
                )
            )
            with pytest.raises(IntegrityError):
                db_session.flush()

    rf_id, fn_id, auth_id = rf.id, fn.id, auth.id
    db_session.delete(repo)
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(RepositoryFile, rf_id) is None
    assert db_session.get(FunctionUnit, fn_id) is None
    assert db_session.get(Authorship, auth_id) is None


def test_import_job_populates_authorship_auto_maps_exact_emails_and_maps_noreply_via_put(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["even_split"]
    binh_email = "binh.tran@example.test"
    binh_noreply = "9000000001+fixture-binh@users.noreply.github.com"
    chi_email = "chi.le@example.test"

    with _cleanup_committed_records(db_engine) as tracker:
        course_id, assignment_id, team_id, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", binh_email), ("Chi Le", chi_email)],
        )
        binh_id = student_ids[binh_email]
        chi_id = student_ids[chi_email]

        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: fixture.path,
        )
        worker = JobWorker(
            session_factory=sessionmaker(bind=db_engine, expire_on_commit=False),
            handlers={"import": handler},
        )
        assert worker.run_once() is True

        with sessionmaker(bind=db_engine, expire_on_commit=False)() as check:
            repo = check.get(Repository, repo_id)
            assert repo is not None and repo.status == "analysed"

            aliases = list(check.scalars(select(GitAlias).where(GitAlias.team_id == team_id)).all())
            by_email = {a.git_email: a for a in aliases}
            assert set(by_email) == {binh_email, binh_noreply, chi_email}
            assert by_email[binh_email].user_id == binh_id
            assert by_email[chi_email].user_id == chi_id
            assert by_email[binh_noreply].user_id is None
            assert by_email[binh_noreply].ignored is False

            # Auto-matching must NOT write AuditLog rows.
            assert (
                check.scalars(select(AuditLog).where(AuditLog.course_id == course_id)).all() == []
            )

            lecturer_id = tracker["users"][0]
            lecturer = check.get(User, lecturer_id)
            assert lecturer is not None

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            # Before mapping noreply email: L5 shows authors_mapped=running, unmapped_authors=1.
            asg_before = client.get(f"/api/v1/assignments/{assignment_id}")
            assert asg_before.status_code == 200
            team_pipe = asg_before.json()["teams"][0]
            assert team_pipe["steps"]["analysed"] == "done"
            assert team_pipe["steps"]["authors_mapped"] == "running"
            assert team_pipe["unmapped_authors"] == 1

            authors_resp = client.get(f"/api/v1/repositories/{repo_id}/authors")
            assert authors_resp.status_code == 200
            authors_body = authors_resp.json()
            noreply_row = next(a for a in authors_body if a["email"] == binh_noreply)
            assert noreply_row["user_id"] is None

            # Before mapping noreply, Order.cancel (from noreply commit) has 0 mapped lines.
            order_before = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "src/main/java/shop/Order.java"},
            )
            assert order_before.status_code == 200
            cancel_before = next(
                f for f in order_before.json()["functions"] if f["name"] == "cancel"
            )
            assert cancel_before["owner"] is None

            # Map noreply email to Binh via PUT /repositories/{id}/authors.
            put_payload = {
                "authors": [
                    {
                        "id": a["id"],
                        "user_id": str(binh_id) if a["email"] == binh_noreply else a["user_id"],
                        "ignored": a["ignored"],
                    }
                    for a in authors_body
                ]
            }
            put_resp = client.put(
                f"/api/v1/repositories/{repo_id}/authors",
                json=put_payload,
                headers=csrf_headers(client),
            )
            assert put_resp.status_code == 200, put_resp.text
            updated_noreply = next(a for a in put_resp.json() if a["email"] == binh_noreply)
            assert updated_noreply["user_id"] == str(binh_id)

            # L5 now shows authors_mapped=done and unmapped_authors=0.
            asg_after = client.get(f"/api/v1/assignments/{assignment_id}")
            assert asg_after.json()["teams"][0]["steps"]["authors_mapped"] == "done"
            assert asg_after.json()["teams"][0]["unmapped_authors"] == 0

            # AuditLog recorded exactly 1 map_author entry without leaking email/name.
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                audit_rows = s.scalars(
                    select(AuditLog).where(AuditLog.course_id == course_id)
                ).all()
                assert len(audit_rows) == 1
                assert audit_rows[0].entity == "GitAlias"
                assert audit_rows[0].action == "map_author"
                assert audit_rows[0].before == {"user_id": None, "ignored": False}
                assert audit_rows[0].after == {"user_id": str(binh_id), "ignored": False}

            # Overview matches even_split/expected.yaml after mapping both Binh emails.
            overview_resp = client.get(f"/api/v1/repositories/{repo_id}/authorship")
            assert overview_resp.status_code == 200
            ov = overview_resp.json()
            assert ov["commit"]["sha"] == fixture.commits["c5"]
            assert ov["totals"] == {"files": 4, "lines": 127}
            by_student = {s["user_id"]: s for s in ov["students"]}
            assert by_student[str(binh_id)] == {
                "user_id": str(binh_id),
                "lines": 66,
                "owned": 5,
                "shared": 1,
            }
            assert by_student[str(chi_id)] == {
                "user_id": str(chi_id),
                "lines": 61,
                "owned": 4,
                "shared": 1,
            }

            # File view shows code, per-line authors, and functions with Cart.total shared.
            cart_resp = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "src/main/java/shop/Cart.java"},
            )
            assert cart_resp.status_code == 200
            cart = cart_resp.json()
            assert len(cart["line_authors"]) == 49
            fn_by_name = {f["name"]: f for f in cart["functions"]}
            assert fn_by_name["addItem"]["owner"] == str(binh_id)
            assert fn_by_name["applyDiscount"]["owner"] == str(chi_id)
            assert fn_by_name["total"]["owner"] is None
            assert {p["user_id"]: p["percent"] for p in fn_by_name["total"]["shares"]} == {
                str(binh_id): 44.44,
                str(chi_id): 55.56,
            }


def create_app_for_committed_test(test_settings: Settings, db_engine: Engine):
    from vivacode.db import get_session
    from vivacode.main import create_app

    app = create_app(settings=test_settings)
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    def _session():
        with factory() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    return app


def test_import_job_handles_template_commit_skipped_files_and_reimport_preservation(
    db_engine: Engine,
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "team_repo"
    repo_dir.mkdir()
    git(repo_dir, "init")
    git(repo_dir, "config", "user.name", "Starter")
    git(repo_dir, "config", "user.email", "starter@example.edu")
    (repo_dir / "App.java").write_text(
        "public class App {\n    int base() {\n        return 0;\n    }\n}\n",
        encoding="utf-8",
    )
    (repo_dir / "diagram.bin").write_bytes(b"\x00\x01PNGDATA")
    git(repo_dir, "add", ".")
    git(repo_dir, "commit", "-m", "Starter template")
    template_sha = git(repo_dir, "rev-parse", "HEAD").strip()

    git(repo_dir, "config", "user.name", "An Nguyen")
    git(repo_dir, "config", "user.email", "an.alias@example.edu")
    (repo_dir / "App.java").write_text(
        "public class App {\n"
        "    int base() {\n"
        "        return 0;\n"
        "    }\n"
        "    int solve(int x) {\n"
        "        if (x > 0) {\n"
        "            return x * 2;\n"
        "        }\n"
        "        return 0;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "App.java")
    git(repo_dir, "commit", "-m", "Implement solve")
    c2_sha = git(repo_dir, "rev-parse", "HEAD").strip()

    with _cleanup_committed_records(db_engine) as tracker:
        _, _, team_id, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("An Nguyen", "an@example.edu")],
            commit_ref_kind="hash",
            commit_ref=c2_sha,
            template_commit_sha=template_sha,
        )
        an_id = student_ids["an@example.edu"]

        # Pre-seed a manual mapping for an.alias@example.edu to test preservation on re-import.
        with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
            team = s.get(Team, team_id)
            assert team is not None
            create_git_alias(
                s,
                team=team,
                user=s.get(User, an_id),
                git_email="an.alias@example.edu",
                git_name="An Alias",
            )

        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: repo_dir,
        )
        worker = JobWorker(
            session_factory=sessionmaker(bind=db_engine, expire_on_commit=False),
            handlers={"import": handler},
        )
        assert worker.run_once() is True

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            # Template alias must not appear in GitAliases, while manual alias stayed mapped.
            authors = client.get(f"/api/v1/repositories/{repo_id}/authors").json()
            assert len(authors) == 1
            assert authors[0]["email"] == "an.alias@example.edu"
            assert authors[0]["user_id"] == str(an_id)
            assert authors[0]["lines"] == 6

            overview = client.get(f"/api/v1/repositories/{repo_id}/authorship").json()
            assert overview["totals"] == {"files": 1, "lines": 11}
            files_by_path = {f["path"]: f for f in overview["files"]}
            assert files_by_path["diagram.bin"]["skip_reason"] == "binary"
            assert files_by_path["diagram.bin"]["lines"] == 0

            skipped_file = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "diagram.bin"},
            ).json()
            assert skipped_file == {
                "path": "diagram.bin",
                "language": None,
                "best_effort": False,
                "skip_reason": "binary",
                "code": "",
                "line_authors": [],
                "functions": [],
            }

            app_file = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "App.java"},
            ).json()
            assert app_file["line_authors"][:4] == [None, None, None, None]
            assert app_file["line_authors"][4:10] == [str(an_id)] * 6
            assert app_file["line_authors"][10] is None
            fns = {f["name"]: f for f in app_file["functions"]}
            assert fns["base"]["owner"] is None
            assert fns["base"]["shares"] == []
            assert fns["solve"]["owner"] == str(an_id)

            # Re-import failing on a bad commit preserves prior RepositoryFile & FunctionUnit rows.
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                repo = s.get(Repository, repo_id)
                assert repo is not None
                repo.commit_ref = "0" * 40
                create_job(
                    s,
                    course=s.get(Course, tracker["courses"][0]),
                    job_type="import",
                    target_id=repo_id,
                )
                s.commit()

            assert worker.run_once() is True
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                repo = s.get(Repository, repo_id)
                assert repo is not None and repo.status == "failed"
                assert (
                    len(
                        s.scalars(
                            select(FunctionUnit).where(FunctionUnit.repository_id == repo_id)
                        ).all()
                    )
                    == 2
                )


def test_authors_and_authorship_validation_conflicts_and_permissions(
    client: TestClient,
    db_session: Session,
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    student = create_user(db_session, role="student")
    outsider_student = create_user(db_session, role="student")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    add_course_member(db_session, course=course, user=student, role="student")
    add_course_member(db_session, course=course, user=outsider_student, role="student")
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    add_team_member(db_session, team=team, user=student)
    repo = create_repository(db_session, team=team, status="pending")
    alias = create_git_alias(db_session, team=team, git_email="dev@example.edu", git_name="Dev")

    other_repo = create_repository(db_session, status="analysed")
    other_team = db_session.get(Team, other_repo.team_id)
    assert other_team is not None
    other_alias = create_git_alias(
        db_session,
        team=other_team,
        git_email="other@example.edu",
    )

    sign_in(client, lecturer)

    # Never-analysed repositories return 409 conflict on GET /authorship
    # across pending, importing, and failed states (both overview and ?file=).
    for unanalysed_status in ("pending", "importing", "failed"):
        repo.status = unanalysed_status
        db_session.flush()
        for params in (None, {"file": "App.java"}):
            unanalysed = client.get(f"/api/v1/repositories/{repo.id}/authorship", params=params)
            assert unanalysed.status_code == 409
            assert unanalysed.json()["error"]["code"] == "conflict"
    repo.status = "pending"
    db_session.flush()

    # Cannot set both ignored=True and user_id -> 422.
    both_resp = client.put(
        f"/api/v1/repositories/{repo.id}/authors",
        json={"authors": [{"id": str(alias.id), "user_id": str(student.id), "ignored": True}]},
        headers=csrf_headers(client),
    )
    assert both_resp.status_code == 422
    assert both_resp.json()["error"]["code"] == "validation_error"

    # Duplicate alias id -> 422.
    dup_resp = client.put(
        f"/api/v1/repositories/{repo.id}/authors",
        json={
            "authors": [
                {"id": str(alias.id), "user_id": str(student.id), "ignored": False},
                {"id": str(alias.id), "user_id": None, "ignored": False},
            ]
        },
        headers=csrf_headers(client),
    )
    assert dup_resp.status_code == 422

    # Student from another team (not in TeamMember) -> 422.
    non_member_resp = client.put(
        f"/api/v1/repositories/{repo.id}/authors",
        json={
            "authors": [
                {"id": str(alias.id), "user_id": str(outsider_student.id), "ignored": False}
            ]
        },
        headers=csrf_headers(client),
    )
    assert non_member_resp.status_code == 422

    # Alias from another team -> 404.
    foreign_alias_resp = client.put(
        f"/api/v1/repositories/{repo.id}/authors",
        json={"authors": [{"id": str(other_alias.id), "user_id": None, "ignored": True}]},
        headers=csrf_headers(client),
    )
    assert foreign_alias_resp.status_code == 404

    # Active import job blocks PUT /authors with 409.
    active_job = create_job(
        db_session, course=course, job_type="import", target_id=repo.id, status="running"
    )
    locked_resp = client.put(
        f"/api/v1/repositories/{repo.id}/authors",
        json={"authors": [{"id": str(alias.id), "user_id": None, "ignored": True}]},
        headers=csrf_headers(client),
    )
    assert locked_resp.status_code == 409
    active_job.status = "done"

    # Missing file on analysed repo returns 404.
    repo.status = "analysed"
    repo.commit_sha = "b" * 40
    repo.commit_committed_at = datetime.now(UTC)
    repo.analysed_at = datetime.now(UTC)
    db_session.commit()
    missing_file = client.get(
        f"/api/v1/repositories/{repo.id}/authorship",
        params={"file": "nope/Missing.java"},
    )
    assert missing_file.status_code == 404

    # Tutor can read authors and authorship, but PUT /authors returns 404.
    sign_in(client, tutor)
    assert client.get(f"/api/v1/repositories/{repo.id}/authors").status_code == 200
    assert client.get(f"/api/v1/repositories/{repo.id}/authorship").status_code == 200
    assert (
        client.put(
            f"/api/v1/repositories/{repo.id}/authors",
            json={"authors": [{"id": str(alias.id), "user_id": None, "ignored": True}]},
            headers=csrf_headers(client),
        ).status_code
        == 404
    )


def test_import_job_handles_moved_code_and_squashed_merge_via_authorship_api(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    # 1) moved_code: TextUtils.java methods moved from App.java keep Dung via git blame -C.
    moved = fixture_repos["moved_code"]
    with _cleanup_committed_records(db_engine) as tracker:
        _, _, _, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("Dung Pham", "dung.pham@example.test"), ("Em Vo", "em.vo@example.test")],
        )
        dung_id = student_ids["dung.pham@example.test"]

        worker = JobWorker(
            session_factory=sessionmaker(bind=db_engine, expire_on_commit=False),
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _r: moved.path,
                )
            },
        )
        assert worker.run_once() is True

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            text_utils = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "src/main/java/notes/TextUtils.java"},
            ).json()
            assert {f["name"]: f["owner"] for f in text_utils["functions"]} == {
                "slugify": str(dung_id),
                "wordCount": str(dung_id),
            }

    # 2) squashed_merge: HTML <script> function showBanner -> Giang, CSS -> Khanh with 0 functions.
    squashed = fixture_repos["squashed_merge"]
    with _cleanup_committed_records(db_engine) as tracker:
        _, _, _, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[
                ("Giang Ho", "giang.ho@example.test"),
                ("Hoa Dang", "hoa.dang@example.test"),
                ("Khanh Bui", "khanh.bui@example.test"),
            ],
        )
        giang_id = student_ids["giang.ho@example.test"]
        khanh_id = student_ids["khanh.bui@example.test"]

        worker = JobWorker(
            session_factory=sessionmaker(bind=db_engine, expire_on_commit=False),
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _r: squashed.path,
                )
            },
        )
        assert worker.run_once() is True

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            overview = client.get(f"/api/v1/repositories/{repo_id}/authorship").json()
            by_student = {s["user_id"]: s for s in overview["students"]}
            assert by_student[str(khanh_id)] == {
                "user_id": str(khanh_id),
                "lines": 54,
                "owned": 0,
                "shared": 0,
            }

            index_html = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "index.html"},
            ).json()
            assert len(index_html["functions"]) == 1
            assert index_html["functions"][0]["name"] == "showBanner"
            assert index_html["functions"][0]["owner"] == str(giang_id)
            assert index_html["functions"][0]["start_line"] == 20
            assert index_html["functions"][0]["end_line"] == 26


def test_reimport_keeps_last_successful_authorship_readable_and_url_change_clears(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = fixture_repos["single_author"]
    session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    with _cleanup_committed_records(db_engine) as tracker:
        _, _, team_id, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("An Nguyen", "an.nguyen@example.test")],
            url="https://github.com/example-org/reimport-authorship",
        )
        an_id = student_ids["an.nguyen@example.test"]

        worker = JobWorker(
            session_factory=session_factory,
            handlers={
                "import": make_import_job_handler(
                    test_settings,
                    _clone_source_resolver=lambda _r: built.path,
                )
            },
        )
        assert worker.run_once() is True

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                repo = s.get(Repository, repo_id)
                assert repo is not None and repo.commit_sha is not None
                first_sha = repo.commit_sha
                sign_in(client, lecturer)

            first_overview = client.get(f"/api/v1/repositories/{repo_id}/authorship")
            assert first_overview.status_code == 200
            sample_file = first_overview.json()["files"][0]["path"]
            first_file = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": sample_file},
            )
            assert first_file.status_code == 200

            # 1) Active running re-import on same URL: L8 overview/file + GET /authors return 200
            #    with the previous good import, while PUT /authors is blocked with 409.
            reimport_resp = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/reimport-authorship",
                    "commit": {"kind": "before_deadline", "value": None},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert reimport_resp.status_code == 202
            reimport_job_id = uuid.UUID(reimport_resp.json()["id"])

            with session_factory() as s:
                job = s.get(Job, reimport_job_id)
                repo = s.get(Repository, repo_id)
                assert job is not None and repo is not None
                job.status = "running"
                repo.status = "importing"
                s.commit()

            running_overview = client.get(f"/api/v1/repositories/{repo_id}/authorship")
            assert running_overview.status_code == 200
            assert running_overview.json() == first_overview.json()

            running_file = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": sample_file},
            )
            assert running_file.status_code == 200
            assert running_file.json() == first_file.json()

            running_authors = client.get(f"/api/v1/repositories/{repo_id}/authors")
            assert running_authors.status_code == 200
            assert len(running_authors.json()) >= 1
            alias_id = running_authors.json()[0]["id"]

            locked_put = client.put(
                f"/api/v1/repositories/{repo_id}/authors",
                json={"authors": [{"id": alias_id, "user_id": str(an_id), "ignored": False}]},
                headers=csrf_headers(client),
            )
            assert locked_put.status_code == 409

            # 2) Mapping failure during re-import (even after clone resolves a different commit):
            #    commit_sha stays at first_sha and L8 still serves 200 with the previous data.
            target_commit = built.commits["c1"]
            assert target_commit != first_sha
            with session_factory() as s:
                job = s.get(Job, reimport_job_id)
                repo = s.get(Repository, repo_id)
                assert job is not None and repo is not None
                job.status = "queued"
                repo.status = "pending"
                repo.commit_ref_kind = "hash"
                repo.commit_ref = target_commit
                s.commit()

            def _fail_analysis(*_args: object, **_kwargs: object) -> object:
                raise RuntimeError("analysis boom")

            with monkeypatch.context() as mp:
                mp.setattr("vivacode.services.repositories.analyze_checkout", _fail_analysis)
                assert worker.run_once() is True

            with session_factory() as s:
                repo = s.get(Repository, repo_id)
                assert repo is not None
                assert repo.status == "failed"
                assert repo.commit_sha == first_sha

            failed_mapping_overview = client.get(f"/api/v1/repositories/{repo_id}/authorship")
            assert failed_mapping_overview.status_code == 200
            assert failed_mapping_overview.json() == first_overview.json()

            failed_mapping_file = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": sample_file},
            )
            assert failed_mapping_file.status_code == 200
            assert failed_mapping_file.json() == first_file.json()

            # 3) Failed re-import on a bad commit on the same URL also preserves L8 200 responses.
            bad_commit_resp = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/reimport-authorship",
                    "commit": {"kind": "hash", "value": "0" * 40},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert bad_commit_resp.status_code == 202
            assert worker.run_once() is True

            with session_factory() as s:
                repo = s.get(Repository, repo_id)
                assert repo is not None
                assert repo.status == "failed"
                assert repo.commit_sha == first_sha

            assert client.get(f"/api/v1/repositories/{repo_id}/authorship").status_code == 200
            assert (
                client.get(
                    f"/api/v1/repositories/{repo_id}/authorship",
                    params={"file": sample_file},
                ).status_code
                == 200
            )

            # 4) URL change clears analysed_at and commit_sha even while old RepositoryFile rows
            #    stay in the DB, so both overview and ?file= return 409 conflict.
            url_change_resp = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/brand-new-repo",
                    "commit": {"kind": "before_deadline", "value": None},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert url_change_resp.status_code == 202

            with session_factory() as s:
                repo = s.get(Repository, repo_id)
                assert repo is not None
                assert repo.analysed_at is None
                assert repo.commit_sha is None
                file_count = len(
                    s.scalars(
                        select(RepositoryFile).where(RepositoryFile.repository_id == repo_id)
                    ).all()
                )
                assert file_count > 0

            for params in (None, {"file": sample_file}):
                cleared = client.get(
                    f"/api/v1/repositories/{repo_id}/authorship",
                    params=params,
                )
                assert cleared.status_code == 409
                assert cleared.json()["error"]["code"] == "conflict"


def test_reimport_auto_matches_newly_joined_member_and_preserves_manual_choices(
    db_engine: Engine,
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "reimport_team_repo"
    repo_dir.mkdir()
    git(repo_dir, "init")

    git(repo_dir, "config", "user.name", "An")
    git(repo_dir, "config", "user.email", "an@example.edu")
    (repo_dir / "App.java").write_text(
        "public class App {\n"
        "    int one() {\n"
        "        int a = 1;\n"
        "        return a + 1;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "App.java")
    git(repo_dir, "commit", "-m", "Add App")

    git(repo_dir, "config", "user.name", "Binh")
    git(repo_dir, "config", "user.email", "binh@example.edu")
    (repo_dir / "Helper.java").write_text(
        "public class Helper {\n"
        "    int help() {\n"
        "        int x = 2;\n"
        "        return x * 3;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "Helper.java")
    git(repo_dir, "commit", "-m", "Add Helper")

    git(repo_dir, "config", "user.name", "Bot")
    git(repo_dir, "config", "user.email", "bot@example.edu")
    (repo_dir / "Bot.java").write_text(
        "public class Bot {\n    int run() {\n        return 0;\n    }\n}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "Bot.java")
    git(repo_dir, "commit", "-m", "Add Bot")

    git(repo_dir, "config", "user.name", "An Laptop")
    git(repo_dir, "config", "user.email", "an.laptop@example.edu")
    (repo_dir / "Extra.java").write_text(
        "public class Extra {\n"
        "    int extra() {\n"
        "        int y = 4;\n"
        "        return y + 5;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "Extra.java")
    git(repo_dir, "commit", "-m", "Add Extra")

    with _cleanup_committed_records(db_engine) as tracker:
        course_id, _, team_id, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("An Nguyen", "an@example.edu")],
            commit_ref_kind="before_deadline",
        )
        an_id = student_ids["an@example.edu"]

        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: repo_dir,
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            # First import: An auto-matched; Binh, Bot, and An Laptop are unmapped.
            authors_before = {
                a["email"]: a for a in client.get(f"/api/v1/repositories/{repo_id}/authors").json()
            }
            assert authors_before["an@example.edu"]["user_id"] == str(an_id)
            assert authors_before["binh@example.edu"]["user_id"] is None
            assert authors_before["bot@example.edu"]["user_id"] is None
            assert authors_before["an.laptop@example.edu"]["user_id"] is None

            # Lecturer ignores Bot and manually maps An Laptop -> An; leave Binh unmapped.
            put_resp = client.put(
                f"/api/v1/repositories/{repo_id}/authors",
                json={
                    "authors": [
                        {"id": authors_before["bot@example.edu"]["id"], "ignored": True},
                        {
                            "id": authors_before["an.laptop@example.edu"]["id"],
                            "user_id": str(an_id),
                        },
                    ]
                },
                headers=csrf_headers(client),
            )
            assert put_resp.status_code == 200

            with session_factory() as s:
                audit_count_before = len(
                    s.scalars(
                        select(AuditLog).where(
                            AuditLog.course_id == course_id,
                            AuditLog.entity == "GitAlias",
                        )
                    ).all()
                )
            assert audit_count_before == 2

            # Binh joins the course & team, then the lecturer triggers a re-import.
            with session_factory() as s:
                course = s.get(Course, course_id)
                team = s.get(Team, team_id)
                assert course is not None and team is not None
                binh = create_user(
                    s,
                    role="student",
                    display_name="Binh Tran",
                    email="binh@example.edu",
                )
                tracker["users"].append(binh.id)
                add_course_member(s, course=course, user=binh, role="student")
                add_team_member(s, team=team, user=binh)
                binh_id = binh.id

            reimport_resp = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/fixture-repo",
                    "commit": {"kind": "before_deadline", "value": None},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert reimport_resp.status_code == 202
            assert worker.run_once() is True

            # Binh's previously unmapped alias is auto-matched; manual choices stay intact.
            authors_after = {
                a["email"]: a for a in client.get(f"/api/v1/repositories/{repo_id}/authors").json()
            }
            assert authors_after["binh@example.edu"]["user_id"] == str(binh_id)
            assert authors_after["binh@example.edu"]["ignored"] is False
            assert authors_after["bot@example.edu"]["user_id"] is None
            assert authors_after["bot@example.edu"]["ignored"] is True
            assert authors_after["an.laptop@example.edu"]["user_id"] == str(an_id)

            # Auto-matching on re-import writes no extra AuditLog row.
            with session_factory() as s:
                audit_count_after = len(
                    s.scalars(
                        select(AuditLog).where(
                            AuditLog.course_id == course_id,
                            AuditLog.entity == "GitAlias",
                        )
                    ).all()
                )
            assert audit_count_after == audit_count_before

            # Authorship reflects Binh's newly matched ownership in Helper.java.
            helper = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "Helper.java"},
            ).json()
            assert helper["functions"][0]["owner"] == str(binh_id)


def test_import_job_auto_matches_noreply_via_stage1_commit_linkage_without_user_calls(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["even_split"]
    binh_email = "binh.tran@example.test"
    binh_noreply = "9000000001+fixture-binh@users.noreply.github.com"
    chi_email = "chi.le@example.test"
    seen_paths: list[str] = []

    def github_handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": fixture.commits["c1"],
                        "author": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                        "committer": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                    },
                    {
                        "sha": fixture.commits["c2"],
                        "author": {"login": "fixture-chi", "id": 9000000002, "type": "User"},
                        "committer": {"login": "fixture-chi", "id": 9000000002, "type": "User"},
                    },
                    {
                        "sha": fixture.commits["c3"],
                        "author": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                        "committer": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                    },
                    {
                        "sha": fixture.commits["c4"],
                        "author": {"login": "fixture-chi", "id": 9000000002, "type": "User"},
                        "committer": {"login": "fixture-chi", "id": 9000000002, "type": "User"},
                    },
                    {
                        "sha": fixture.commits["c5"],
                        # Real GitHub resolves `author` from the author email (Chi's on forged c5)
                        # and `committer` from the committer email (Binh's).
                        "author": {"login": "fixture-chi", "id": 9000000002, "type": "User"},
                        "committer": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                    },
                ],
            )
        return httpx.Response(200, json=[])

    with (
        _cleanup_committed_records(db_engine) as tracker,
        httpx.Client(transport=httpx.MockTransport(github_handler)) as http_client,
    ):
        course_id, assignment_id, team_id, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", binh_email), ("Chi Le", chi_email)],
            commit_ref_kind="hash",
            commit_ref=fixture.commits["c5"],
        )
        binh_id = student_ids[binh_email]
        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: fixture.path,
            _github_client_factory=lambda token: GitHubClient(token=token, client=http_client),
        )
        worker = JobWorker(
            session_factory=sessionmaker(bind=db_engine, expire_on_commit=False),
            handlers={"import": handler},
        )
        assert worker.run_once() is True

        # Stage 1 resolved Binh's noreply alias from the batched /commits call alone.
        assert not any(path.startswith("/user") for path in seen_paths)

        with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
            aliases = {
                a.git_email: a
                for a in s.scalars(select(GitAlias).where(GitAlias.team_id == team_id)).all()
            }
            assert aliases[binh_noreply].user_id == binh_id
            assert aliases[binh_noreply].ignored is False
            assert s.scalars(select(AuditLog).where(AuditLog.course_id == course_id)).all() == []

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            asg = client.get(f"/api/v1/assignments/{assignment_id}").json()
            assert asg["teams"][0]["steps"]["authors_mapped"] == "done"
            assert asg["teams"][0]["unmapped_authors"] == 0

            order_file = client.get(
                f"/api/v1/repositories/{repo_id}/authorship",
                params={"file": "src/main/java/shop/Order.java"},
            ).json()
            cancel_fn = next(f for f in order_file["functions"] if f["name"] == "cancel")
            assert cancel_fn["owner"] == str(binh_id)

            hotspots = client.get(f"/api/v1/repositories/{repo_id}/hotspots").json()
            binh_refs = {
                f"{h['file_path']}#{h['name']}" for h in hotspots if h["user_id"] == str(binh_id)
            }
            assert binh_refs == set(fixture.expected["hotspots"]["binh"]["required"])


def test_import_job_stage2_matches_noreply_only_student_via_user_api_and_keeps_private_unmapped(
    db_engine: Engine,
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    repo_dir = tmp_path / "stage2-repo"
    repo_dir.mkdir()
    git(repo_dir, "init", "-b", "main")
    git(repo_dir, "config", "core.autocrlf", "false")

    pub_email = "public.stu@example.test"
    pub_noreply = "9000000011+fixture-pub@users.noreply.github.com"
    priv_email = "private.stu@example.test"
    priv_noreply = "9000000012+fixture-priv@users.noreply.github.com"

    (repo_dir / "Public.java").write_text(
        "class Public {\n"
        "    int compute(int x) {\n"
        "        int y = x + 1;\n"
        "        if (y > 5) {\n"
        "            return y * 2;\n"
        "        }\n"
        "        return y;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "Public.java")
    git(
        repo_dir,
        "-c",
        "user.name=Public Student",
        "-c",
        f"user.email={pub_noreply}",
        "commit",
        "-m",
        "Add public student code",
        env={
            "GIT_AUTHOR_DATE": "2026-10-01T10:00:00+00:00",
            "GIT_COMMITTER_DATE": "2026-10-01T10:00:00+00:00",
        },
    )
    sha_pub = git(repo_dir, "rev-parse", "HEAD").strip()

    (repo_dir / "Private.java").write_text(
        "class Private {\n"
        "    int helper(int x) {\n"
        "        int y = x + 2;\n"
        "        if (y > 3) {\n"
        "            return y + 10;\n"
        "        }\n"
        "        return y;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(repo_dir, "add", "Private.java")
    git(
        repo_dir,
        "-c",
        "user.name=Private Student",
        "-c",
        f"user.email={priv_noreply}",
        "commit",
        "-m",
        "Add private student code",
        env={
            "GIT_AUTHOR_DATE": "2026-10-02T10:00:00+00:00",
            "GIT_COMMITTER_DATE": "2026-10-02T10:00:00+00:00",
        },
    )
    sha_priv = git(repo_dir, "rev-parse", "HEAD").strip()

    seen_paths: list[str] = []

    def github_handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": sha_pub,
                        "author": {"login": "fixture-pub", "id": 9000000011, "type": "User"},
                        "committer": {"login": "fixture-pub", "id": 9000000011, "type": "User"},
                    },
                    {
                        "sha": sha_priv,
                        "author": {"login": "fixture-priv", "id": 9000000012, "type": "User"},
                        "committer": {"login": "fixture-priv", "id": 9000000012, "type": "User"},
                    },
                ],
            )
        if request.url.path == "/user/9000000011":
            return httpx.Response(
                200,
                json={
                    "id": 9000000011,
                    "login": "fixture-pub",
                    "email": pub_email,
                    "name": "Public Student",
                    "type": "User",
                },
            )
        if request.url.path == "/user/9000000012":
            # Private email: even when profile name matches display_name, stay unmapped.
            return httpx.Response(
                200,
                json={
                    "id": 9000000012,
                    "login": "fixture-priv",
                    "email": None,
                    "name": "Private Student",
                    "type": "User",
                },
            )
        return httpx.Response(200, json=[])

    with (
        _cleanup_committed_records(db_engine) as tracker,
        httpx.Client(transport=httpx.MockTransport(github_handler)) as http_client,
    ):
        course_id, _, team_id, _, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("Public Student", pub_email), ("Private Student", priv_email)],
            deadline=datetime(2026, 10, 10, 0, 0, tzinfo=UTC),
        )
        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: repo_dir,
            _github_client_factory=lambda token: GitHubClient(token=token, client=http_client),
        )
        worker = JobWorker(
            session_factory=sessionmaker(bind=db_engine, expire_on_commit=False),
            handlers={"import": handler},
        )
        assert worker.run_once() is True

        assert "/user/9000000011" in seen_paths
        assert "/user/9000000012" in seen_paths

        with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
            aliases = {
                a.git_email: a
                for a in s.scalars(select(GitAlias).where(GitAlias.team_id == team_id)).all()
            }
            assert aliases[pub_noreply].user_id == student_ids[pub_email]
            assert aliases[priv_noreply].user_id is None
            assert aliases[priv_noreply].ignored is False
            assert s.scalars(select(AuditLog).where(AuditLog.course_id == course_id)).all() == []


def test_reimport_preserves_manual_ignore_and_auto_matches_after_github_recovers(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["even_split"]
    binh_email = "binh.tran@example.test"
    binh_noreply = "9000000001+fixture-binh@users.noreply.github.com"
    chi_email = "chi.le@example.test"
    github_up = False
    user_calls = 0

    def github_handler(request: httpx.Request) -> httpx.Response:
        nonlocal user_calls
        if request.url.path.startswith("/user"):
            user_calls += 1
        if not github_up:
            return httpx.Response(503, json={"message": "unavailable"})
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": fixture.commits["c1"],
                        "author": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                        "committer": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                    },
                    {
                        "sha": fixture.commits["c3"],
                        "author": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                        "committer": {"login": "fixture-binh", "id": 9000000001, "type": "User"},
                    },
                ],
            )
        return httpx.Response(200, json=[])

    with (
        _cleanup_committed_records(db_engine) as tracker,
        httpx.Client(transport=httpx.MockTransport(github_handler)) as http_client,
    ):
        _, _, team_id, repo_id, student_ids = _setup_committed_team_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", binh_email), ("Chi Le", chi_email)],
            commit_ref_kind="hash",
            commit_ref=fixture.commits["c5"],
        )
        binh_id = student_ids[binh_email]
        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: fixture.path,
            _github_client_factory=lambda token: GitHubClient(token=token, client=http_client),
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})

        # Import 1: GitHub is down -> noreply stays unmapped.
        assert worker.run_once() is True
        with session_factory() as s:
            alias = s.scalar(
                select(GitAlias).where(
                    GitAlias.team_id == team_id,
                    GitAlias.git_email == binh_noreply,
                )
            )
            assert alias is not None and alias.user_id is None and alias.ignored is False

        app = create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, tracker["users"][0])
                assert lecturer is not None
                sign_in(client, lecturer)

            # Import 2: GitHub recovers -> unmapped noreply auto-matches Binh.
            github_up = True
            resp = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/fixture-repo",
                    "commit": {"kind": "hash", "value": fixture.commits["c5"]},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert resp.status_code == 202
            assert worker.run_once() is True
            authors = {
                a["email"]: a for a in client.get(f"/api/v1/repositories/{repo_id}/authors").json()
            }
            assert authors[binh_noreply]["user_id"] == str(binh_id)

            # Lecturer manually ignores the noreply alias; Import 3 must preserve ignore
            # and skip /user lookups for it.
            put = client.put(
                f"/api/v1/repositories/{repo_id}/authors",
                json={"authors": [{"id": authors[binh_noreply]["id"], "ignored": True}]},
                headers=csrf_headers(client),
            )
            assert put.status_code == 200
            user_calls_before = user_calls
            resp2 = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/fixture-repo",
                    "commit": {"kind": "hash", "value": fixture.commits["c5"]},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert resp2.status_code == 202
            assert worker.run_once() is True
            authors_after = {
                a["email"]: a for a in client.get(f"/api/v1/repositories/{repo_id}/authors").json()
            }
            assert authors_after[binh_noreply]["user_id"] is None
            assert authors_after[binh_noreply]["ignored"] is True
            assert user_calls == user_calls_before
