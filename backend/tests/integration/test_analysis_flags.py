"""Integration tests for M4 commit checks, comment checks, and flags (PBI-30)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    cleanup_committed_records,
    create_git_alias,
    create_job,
    create_repository,
    create_team,
    create_user,
    csrf_headers,
    setup_committed_repo,
    sign_in,
)
from tests.fixtures.build_repos import BuiltRepo
from tests.integration.test_hotspots import _create_app_for_committed_test

from vivacode.analysis.github_api import GitHubClient
from vivacode.config import Settings
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    CommitCheck,
    Course,
    Job,
    User,
    VivaSession,
)
from vivacode.services.authorship import recompute_repository_integrity_flags
from vivacode.services.repositories import make_import_job_handler


def test_import_even_split_persists_commit_checks_and_flags_and_serves_api(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["even_split"]
    binh_email = "binh.tran@example.test"
    binh_noreply = "9000000001+fixture-binh@users.noreply.github.com"
    chi_email = "chi.le@example.test"

    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", binh_email), ("Chi Le", chi_email)],
            commit_ref_kind="hash",
            commit_ref=fixture.commits["c5"],
            deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        )
        binh_id = setup.student_ids[binh_email]
        chi_id = setup.student_ids[chi_email]

        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
        with session_factory() as s:
            course = s.get(Course, setup.course_id)
            assert course is not None
            tutor = create_user(s, role="tutor")
            add_course_member(s, course=course, user=tutor, role="tutor")
            outsider = create_user(s, role="lecturer")
            tracker["users"].extend([tutor.id, outsider.id])
            tutor_id, outsider_id = tutor.id, outsider.id

        handler = make_import_job_handler(
            test_settings, _clone_source_resolver=lambda _r: fixture.path
        )
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        with session_factory() as s:
            checks = list(
                s.scalars(select(CommitCheck).where(CommitCheck.repository_id == setup.repo_id))
            )
            by_sha = {c.commit_sha: c for c in checks}
            assert len(checks) == 5
            assert by_sha[fixture.commits["c5"]].mismatch is True
            assert by_sha[fixture.commits["c5"]].file_path == "README.md"
            assert by_sha[fixture.commits["c1"]].mismatch is False
            assert by_sha[fixture.commits["c1"]].file_path is not None

        app = _create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, setup.lecturer_id)
                tutor_user = s.get(User, tutor_id)
                student_user = s.get(User, chi_id)
                outsider_user = s.get(User, outsider_id)
                assert lecturer and tutor_user and student_user and outsider_user

            # Lecturer and tutor can read flags; student and outsider get 404.
            for allowed in (lecturer, tutor_user):
                sign_in(client, allowed)
                resp = client.get(f"/api/v1/repositories/{setup.repo_id}/flags")
                assert resp.status_code == 200
                flags = resp.json()
                assert sorted(f["type"] for f in flags) == [
                    "commit_mismatch",
                    "instruction_comment",
                ]
                mismatch = next(f for f in flags if f["type"] == "commit_mismatch")
                comment = next(f for f in flags if f["type"] == "instruction_comment")
                assert mismatch["user_id"] == str(chi_id)
                assert mismatch["file_path"] == "README.md"
                assert comment["user_id"] == str(chi_id)
                assert comment["file_path"] == "src/main/java/shop/Payment.java"
                assert comment["line"] == 23

            for denied in (student_user, outsider_user):
                sign_in(client, denied)
                assert client.get(f"/api/v1/repositories/{setup.repo_id}/flags").status_code == 404

            # Mapping Chi's email to Binh makes author & committer the same user -> mismatch clears.
            sign_in(client, lecturer)
            authors = client.get(f"/api/v1/repositories/{setup.repo_id}/authors").json()
            chi_alias = next(a for a in authors if a["email"] == chi_email)
            noreply_alias = next(a for a in authors if a["email"] == binh_noreply)
            remap = client.put(
                f"/api/v1/repositories/{setup.repo_id}/authors",
                json={
                    "authors": [
                        {"id": chi_alias["id"], "user_id": str(binh_id), "ignored": False},
                        {"id": noreply_alias["id"], "user_id": str(binh_id), "ignored": False},
                    ]
                },
                headers=csrf_headers(client),
            )
            assert remap.status_code == 200
            remapped_flags = client.get(f"/api/v1/repositories/{setup.repo_id}/flags").json()
            assert "commit_mismatch" not in {f["type"] for f in remapped_flags}
            remapped_comment = next(f for f in remapped_flags if f["type"] == "instruction_comment")
            assert remapped_comment["user_id"] == str(binh_id)

            # Mapping Chi's email back to Chi restores commit_mismatch WITH its stored file_path.
            restore = client.put(
                f"/api/v1/repositories/{setup.repo_id}/authors",
                json={
                    "authors": [
                        {"id": chi_alias["id"], "user_id": str(chi_id), "ignored": False},
                        {"id": noreply_alias["id"], "user_id": str(binh_id), "ignored": False},
                    ]
                },
                headers=csrf_headers(client),
            )
            assert restore.status_code == 200
            restored_flags = client.get(f"/api/v1/repositories/{setup.repo_id}/flags").json()
            restored_mismatch = next(f for f in restored_flags if f["type"] == "commit_mismatch")
            assert restored_mismatch["user_id"] == str(chi_id)
            assert restored_mismatch["file_path"] == "README.md"

            # L4 delete all course data clears CommitCheck rows too.
            del_resp = client.delete(
                f"/api/v1/courses/{setup.course_id}/data",
                headers=csrf_headers(client),
            )
            assert del_resp.status_code == 204
            with session_factory() as s:
                assert (
                    s.scalars(
                        select(CommitCheck).where(CommitCheck.repository_id == setup.repo_id)
                    ).all()
                    == []
                )


def test_recompute_flags_check_without_file_path_keeps_flag_file_after_remap_and_back(
    db_session: Session,
) -> None:
    """A repository imported before CommitCheck.file_path existed has its file only on the flag."""
    team = create_team(db_session)
    repo = create_repository(db_session, team=team)
    binh = create_user(db_session, role="student")
    chi = create_user(db_session, role="student")
    create_git_alias(db_session, team=team, user=binh, git_email="binh@example.test")
    chi_alias = create_git_alias(db_session, team=team, user=chi, git_email="chi@example.test")
    check = CommitCheck(
        repository_id=repo.id,
        commit_sha="a" * 40,
        file_path=None,
        author_email="chi@example.test",
        committer_email="binh@example.test",
        committed_at=datetime(2026, 10, 1, 10, 0, tzinfo=UTC),
        mismatch=True,
    )
    flag = AnalysisFlag(
        repository_id=repo.id,
        user_id=chi.id,
        type="commit_mismatch",
        file_path="src/Order.java",
        detail="Commit aaaaaaa has different Git author and committer addresses.",
    )
    db_session.add_all([check, flag])

    def remap_chi_email(user: User) -> list[AnalysisFlag]:
        chi_alias.user_id = user.id
        db_session.flush()
        recompute_repository_integrity_flags(
            db_session,
            repository_id=repo.id,
            team_id=team.id,
            deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        )
        db_session.flush()
        return list(
            db_session.scalars(select(AnalysisFlag).where(AnalysisFlag.repository_id == repo.id))
        )

    assert remap_chi_email(binh) == []
    assert check.file_path == "src/Order.java"

    restored = remap_chi_email(chi)
    assert [(f.type, f.user_id, f.file_path) for f in restored] == [
        ("commit_mismatch", chi.id, "src/Order.java")
    ]


def test_import_squashed_merge_labels_c3_without_commit_mismatch(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["squashed_merge"]
    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[
                ("Giang Ho", "giang.ho@example.test"),
                ("Hoa Dang", "hoa.dang@example.test"),
                ("Khanh Bui", "khanh.bui@example.test"),
            ],
            commit_ref_kind="hash",
            commit_ref=fixture.commits["c4"],
            deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
        handler = make_import_job_handler(
            test_settings, _clone_source_resolver=lambda _r: fixture.path
        )
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        with session_factory() as s:
            c3 = s.scalar(
                select(CommitCheck).where(
                    CommitCheck.repository_id == setup.repo_id,
                    CommitCheck.commit_sha == fixture.commits["c3"],
                )
            )
            assert c3 is not None
            assert c3.squash_merge is True
            assert c3.mismatch is False
            mismatches = s.scalars(
                select(AnalysisFlag).where(
                    AnalysisFlag.repository_id == setup.repo_id,
                    AnalysisFlag.type == "commit_mismatch",
                )
            ).all()
            assert mismatches == []


def test_import_with_github_metadata_flags_late_push_and_review_shows_repo_flags(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["single_author"]
    deadline = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    c1_sha = fixture.commits["c1"]
    pushed_late = deadline + timedelta(days=1)

    def gh_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": c1_sha,
                        "author": {"login": "student-a"},
                        "committer": {"login": "student-a"},
                    }
                ],
            )
        if request.url.path.endswith("/events"):
            # Real PushEvent payload without `commits`.
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "PushEvent",
                        "actor": {"login": "other-account"},
                        "created_at": pushed_late.isoformat().replace("+00:00", "Z"),
                        "payload": {"before": "0" * 40, "head": c1_sha},
                    }
                ],
            )
        return httpx.Response(200, json=[])

    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("An Nguyen", "an.nguyen@example.test")],
            commit_ref_kind="hash",
            commit_ref=fixture.commits["c1"],
            deadline=deadline,
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

        def client_factory(_token: str | None) -> GitHubClient:
            return GitHubClient(client=httpx.Client(transport=httpx.MockTransport(gh_handler)))

        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: fixture.path,
            _github_client_factory=client_factory,
        )
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        with session_factory() as s:
            c1 = s.scalar(
                select(CommitCheck).where(
                    CommitCheck.repository_id == setup.repo_id,
                    CommitCheck.commit_sha == c1_sha,
                )
            )
            assert c1 is not None
            assert c1.pusher_login == "other-account"
            assert c1.pushed_at == pushed_late
            assert c1.mismatch is True

            # Add a repo-level flag (user_id=None, file_path=None) and verify L11 includes it.
            s.add(
                AnalysisFlag(
                    repository_id=setup.repo_id,
                    user_id=None,
                    type="late_push",
                    file_path=None,
                    line=None,
                    detail="Team-wide late push.",
                )
            )
            assignment = s.get(Assignment, setup.assignment_id)
            assert assignment is not None
            viva = VivaSession(
                assignment_id=assignment.id,
                user_id=setup.student_ids["an.nguyen@example.test"],
                state="reviewed",
                attempt=1,
            )
            s.add(viva)
            s.commit()
            viva_id = viva.id

        app = _create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, setup.lecturer_id)
                assert lecturer is not None
                sign_in(client, lecturer)

            flags = client.get(f"/api/v1/repositories/{setup.repo_id}/flags").json()
            assert "late_push" in {f["type"] for f in flags}
            assert "commit_mismatch" in {f["type"] for f in flags}

            review_resp = client.get(f"/api/v1/vivas/{viva_id}/review")
            assert review_resp.status_code == 200, review_resp.text
            descriptions = {f["description"] for f in review_resp.json()["flags"]}
            assert "Team-wide late push." in descriptions


def test_reimport_preserves_saved_push_evidence_and_logs_incomplete_check(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["single_author"]
    deadline = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    c1_sha = fixture.commits["c1"]
    pushed_late = deadline + timedelta(days=2)

    def ok_gh(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {"sha": c1_sha, "author": {"login": "alice"}, "committer": {"login": "alice"}}
                ],
            )
        if request.url.path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    {
                        "merge_commit_sha": c1_sha,
                        "user": {"login": "bob"},
                        "merged_at": pushed_late.isoformat().replace("+00:00", "Z"),
                    }
                ],
            )
        return httpx.Response(200, json=[])

    def failing_gh(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "GitHub down"})

    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("An Nguyen", "an.nguyen@example.test")],
            commit_ref_kind="hash",
            commit_ref=c1_sha,
            deadline=deadline,
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

        # First import saves pushed_at, pusher_login, and pr_author_login.
        first_handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: fixture.path,
            _github_client_factory=lambda _t: GitHubClient(
                client=httpx.Client(transport=httpx.MockTransport(ok_gh))
            ),
        )
        worker1 = JobWorker(session_factory=session_factory, handlers={"import": first_handler})
        assert worker1.run_once() is True

        # Second import hits GitHub 500: saved evidence must survive and job log notes incomplete.
        with session_factory() as s:
            course = s.get(Course, setup.course_id)
            assert course is not None
            job2 = create_job(s, course=course, job_type="import", target_id=setup.repo_id)
            job2_id = job2.id

        second_handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: fixture.path,
            _github_client_factory=lambda _t: GitHubClient(
                client=httpx.Client(transport=httpx.MockTransport(failing_gh))
            ),
        )
        worker2 = JobWorker(session_factory=session_factory, handlers={"import": second_handler})
        assert worker2.run_once() is True

        with session_factory() as s:
            c1 = s.scalar(
                select(CommitCheck).where(
                    CommitCheck.repository_id == setup.repo_id,
                    CommitCheck.commit_sha == c1_sha,
                )
            )
            assert c1 is not None
            assert c1.pushed_at == pushed_late
            assert c1.pusher_login == "bob"
            assert c1.pr_author_login == "bob"
            assert c1.mismatch is True

            job2_after = s.get(Job, job2_id)
            assert job2_after is not None
            assert "incomplete" in job2_after.log.lower()

            flag_types = {
                f.type
                for f in s.scalars(
                    select(AnalysisFlag).where(AnalysisFlag.repository_id == setup.repo_id)
                )
            }
            assert {"late_push", "commit_mismatch"}.issubset(flag_types)


def _git_run(
    args: list[str], cwd: Path, *, author: str, email: str, committer: str, cemail: str, when: str
) -> str:
    env = {
        "GIT_AUTHOR_NAME": author,
        "GIT_AUTHOR_EMAIL": email,
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_NAME": committer,
        "GIT_COMMITTER_EMAIL": cemail,
        "GIT_COMMITTER_DATE": when,
        "HOME": str(cwd),
    }
    subprocess.run(["git", *args], cwd=cwd, env=env, check=True)
    if args and args[0] in {"commit", "merge"}:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=cwd, text=True).strip()
    return ""


def test_combined_truncated_history_branch_pr_merge_and_l7_save_has_no_false_flags(
    db_engine: Engine,
    test_settings: Settings,
    tmp_path: Path,
) -> None:
    deadline = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    repo_dir = tmp_path / "combined_repo"
    repo_dir.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)

    alice_email = "alice@example.test"
    bob_email = "bob@example.test"
    noreply = "noreply@github.com"

    (repo_dir / "app.py").write_text("def base():\n    return 1\n", encoding="utf-8")
    _git_run(
        ["add", "app.py"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="Alice",
        cemail=alice_email,
        when="2026-10-10T10:00:00+00:00",
    )
    old1 = _git_run(
        ["commit", "-q", "-m", "old1"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="Alice",
        cemail=alice_email,
        when="2026-10-10T10:00:00+00:00",
    )

    (repo_dir / "app.py").write_text("def base():\n    return 2\n", encoding="utf-8")
    _git_run(
        ["add", "app.py"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="Alice",
        cemail=alice_email,
        when="2026-10-11T10:00:00+00:00",
    )
    old2 = _git_run(
        ["commit", "-q", "-m", "old2"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="Alice",
        cemail=alice_email,
        when="2026-10-11T10:00:00+00:00",
    )

    subprocess.run(["git", "checkout", "-q", "-b", "feat/bob"], cwd=repo_dir, check=True)
    (repo_dir / "bob.py").write_text("def bob_fn():\n    return 3\n", encoding="utf-8")
    _git_run(
        ["add", "bob.py"],
        repo_dir,
        author="Bob",
        email=bob_email,
        committer="Bob",
        cemail=bob_email,
        when="2026-10-15T10:00:00+00:00",
    )
    bob_c = _git_run(
        ["commit", "-q", "-m", "bob feature"],
        repo_dir,
        author="Bob",
        email=bob_email,
        committer="Bob",
        cemail=bob_email,
        when="2026-10-15T10:00:00+00:00",
    )

    subprocess.run(["git", "checkout", "-q", "main"], cwd=repo_dir, check=True)
    merge_c = _git_run(
        ["merge", "-q", "--no-ff", "feat/bob", "-m", "Merge pull request #1 from bob"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="GitHub",
        cemail=noreply,
        when="2026-10-16T10:00:00+00:00",
    )

    (repo_dir / "README.md").write_text("# Demo\n", encoding="utf-8")
    _git_run(
        ["add", "README.md"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="GitHub",
        cemail=noreply,
        when="2026-10-17T10:00:00+00:00",
    )
    web_c = _git_run(
        ["commit", "-q", "-m", "Update README on web"],
        repo_dir,
        author="Alice",
        email=alice_email,
        committer="GitHub",
        cemail=noreply,
        when="2026-10-17T10:00:00+00:00",
    )

    merged_at_iso = "2026-10-16T10:00:00Z"
    late_branch_iso = "2026-10-22T10:00:00Z"

    def gh_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            return httpx.Response(
                200,
                json=[
                    {"sha": old1, "author": {"login": "alice"}, "committer": {"login": "alice"}},
                    {"sha": old2, "author": {"login": "alice"}, "committer": {"login": "alice"}},
                    {"sha": bob_c, "author": {"login": "bob"}, "committer": {"login": "bob"}},
                    {
                        "sha": merge_c,
                        "author": {"login": "alice"},
                        "committer": {"login": "web-flow"},
                    },
                    {
                        "sha": web_c,
                        "author": {"login": "alice"},
                        "committer": {"login": "web-flow"},
                    },
                ],
            )
        if request.url.path.endswith("/pulls"):
            return httpx.Response(
                200,
                json=[
                    {
                        "merge_commit_sha": merge_c,
                        "user": {"login": "bob"},
                        "merged_at": merged_at_iso,
                    }
                ],
            )
        if request.url.path.endswith("/activity"):
            return httpx.Response(
                200,
                json=[
                    {
                        "activity_type": "pr_merge",
                        "before": old2,
                        "after": merge_c,
                        "actor": {"login": "alice"},
                        "timestamp": merged_at_iso,
                    },
                    {
                        "activity_type": "push",
                        "before": merge_c,
                        "after": web_c,
                        "actor": {"login": "alice"},
                        "timestamp": "2026-10-17T10:00:00Z",
                    },
                    {
                        "activity_type": "branch_creation",
                        "before": "0" * 40,
                        "after": web_c,
                        "actor": {"login": "bob"},
                        "timestamp": late_branch_iso,
                    },
                ],
            )
        return httpx.Response(200, json=[])

    def failing_gh(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"message": "down"})

    with cleanup_committed_records(db_engine) as tracker:
        setup = setup_committed_repo(
            db_engine,
            tracker,
            students=[("Alice", alice_email), ("Bob", bob_email)],
            commit_ref_kind="hash",
            commit_ref=web_c,
            deadline=deadline,
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)

        handler = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: repo_dir,
            _github_client_factory=lambda _t: GitHubClient(
                client=httpx.Client(transport=httpx.MockTransport(gh_handler))
            ),
        )
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        with session_factory() as s:
            checks = {
                c.commit_sha: c
                for c in s.scalars(
                    select(CommitCheck).where(CommitCheck.repository_id == setup.repo_id)
                )
            }
            assert checks[merge_c].verified_github_web is True
            assert checks[merge_c].github_merge is True
            assert checks[web_c].verified_github_web is True
            assert checks[web_c].github_merge is False
            assert checks[old1].pushed_at is None
            assert checks[bob_c].pushed_at is None
            assert checks[bob_c].pusher_login != "alice"
            assert not any(c.mismatch for c in checks.values())

        app = _create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, setup.lecturer_id)
                assert lecturer is not None
                sign_in(client, lecturer)

            flags = client.get(f"/api/v1/repositories/{setup.repo_id}/flags").json()
            assert [f for f in flags if f["type"] in {"commit_mismatch", "late_push"}] == []

            # Saving author mappings on L7 must not introduce false mismatch flags.
            authors = client.get(f"/api/v1/repositories/{setup.repo_id}/authors").json()
            alice_alias = next(a for a in authors if a["email"] == alice_email)
            bob_alias = next(a for a in authors if a["email"] == bob_email)
            remap = client.put(
                f"/api/v1/repositories/{setup.repo_id}/authors",
                json={
                    "authors": [
                        {
                            "id": alice_alias["id"],
                            "user_id": str(setup.student_ids[alice_email]),
                            "ignored": False,
                        },
                        {
                            "id": bob_alias["id"],
                            "user_id": str(setup.student_ids[bob_email]),
                            "ignored": False,
                        },
                    ]
                },
                headers=csrf_headers(client),
            )
            assert remap.status_code == 200
            after_flags = client.get(f"/api/v1/repositories/{setup.repo_id}/flags").json()
            assert [f for f in after_flags if f["type"] in {"commit_mismatch", "late_push"}] == []

        # A re-import when GitHub is down must keep verified_github_web and zero false flags.
        with session_factory() as s:
            course = s.get(Course, setup.course_id)
            assert course is not None
            create_job(s, course=course, job_type="import", target_id=setup.repo_id)

        handler2 = make_import_job_handler(
            test_settings,
            _clone_source_resolver=lambda _r: repo_dir,
            _github_client_factory=lambda _t: GitHubClient(
                client=httpx.Client(transport=httpx.MockTransport(failing_gh))
            ),
        )
        worker2 = JobWorker(session_factory=session_factory, handlers={"import": handler2})
        assert worker2.run_once() is True

        with session_factory() as s:
            checks2 = {
                c.commit_sha: c
                for c in s.scalars(
                    select(CommitCheck).where(CommitCheck.repository_id == setup.repo_id)
                )
            }
            assert checks2[web_c].verified_github_web is True
            assert not any(c.mismatch for c in checks2.values())
