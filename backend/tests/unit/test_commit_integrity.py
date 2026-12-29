"""Unit tests for commit authorship integrity and late-push detection (M4, PBI-30)."""

from __future__ import annotations

import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from tests.fixtures.build_repos import BuiltRepo

from vivacode.analysis.github_api import (
    GitHubCommitInfo,
    GitHubPullInfo,
    GitHubPushInfo,
    GitHubPushRange,
    GitHubRepoMetadata,
)
from vivacode.analysis.integrity import (
    CommitCheckSnapshot,
    LocalCommit,
    evaluate_commits,
    expand_push_ranges,
    flags_from_commit_checks,
    read_repo_commits,
)


def _commit(
    sha: str,
    *,
    author: str = "alice@example.test",
    committer: str = "alice@example.test",
    authored_at: datetime | None = None,
    committed_at: datetime | None = None,
    parents: tuple[str, ...] = ("0" * 40,),
    files: tuple[str, ...] = ("src/App.java",),
) -> LocalCommit:
    when = authored_at or datetime(2026, 10, 5, 10, 0, tzinfo=UTC)
    return LocalCommit(
        sha=sha,
        author_email=author,
        committer_email=committer,
        authored_at=when,
        committed_at=committed_at or when,
        parent_shas=parents,
        touched_files=files,
    )


def _git_commit(
    repo_dir: Path,
    filename: str,
    content: str,
    *,
    author_name: str = "Student",
    author_email: str = "student@example.test",
    when: str = "2026-10-05T10:00:00+00:00",
    message: str = "update",
) -> str:
    file_path = repo_dir / filename
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")
    env = {
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_AUTHOR_DATE": when,
        "GIT_COMMITTER_NAME": author_name,
        "GIT_COMMITTER_EMAIL": author_email,
        "GIT_COMMITTER_DATE": when,
        "HOME": str(repo_dir),
    }
    subprocess.run(["git", "add", filename], cwd=repo_dir, env=env, check=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo_dir, env=env, check=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo_dir, text=True).strip()


def _init_repo(repo_dir: Path) -> None:
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo_dir, check=True)


def test_even_split_fixture_flags_forged_author_c5(fixture_repos: dict[str, BuiltRepo]) -> None:
    repo = fixture_repos["even_split"]
    commits = read_repo_commits(repo.path, repo.commits["c5"])
    assert len(commits) == 5

    chi_id = uuid.uuid4()
    binh_id = uuid.uuid4()
    deadline = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    evaluated, flags = evaluate_commits(
        commits,
        deadline=deadline,
        email_to_user={"chi.le@example.test": chi_id, "binh.tran@example.test": binh_id},
    )

    by_sha = {item.sha: item for item in evaluated}
    c5 = by_sha[repo.commits["c5"]]
    assert c5.mismatch is True
    assert c5.squash_merge is False
    assert c5.author_email == "chi.le@example.test"
    assert c5.committer_email == "binh.tran@example.test"

    assert len(flags) == 1
    assert flags[0].type == "commit_mismatch"
    assert flags[0].user_id == chi_id
    assert flags[0].file_path == "README.md"


def test_squashed_merge_fixture_labels_c3_without_flagging(
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    repo = fixture_repos["squashed_merge"]
    commits = read_repo_commits(repo.path, repo.commits["c4"])
    deadline = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    evaluated, flags = evaluate_commits(commits, deadline=deadline)

    by_sha = {item.sha: item for item in evaluated}
    assert by_sha[repo.commits["c3"]].squash_merge is True
    assert by_sha[repo.commits["c3"]].mismatch is False
    assert flags == []


def test_spoofed_noreply_committer_is_flagged_when_github_data_present() -> None:
    """Author Chi + spoofed committer noreply@github.com + pusher Binh with no PR -> flagged."""
    sha = "1" * 40
    meta = GitHubRepoMetadata(
        commits={sha: GitHubCommitInfo(sha=sha, author_login="chi", committer_login="binh")},
        pushes_by_sha={
            sha: GitHubPushInfo(
                sha=sha,
                pusher_login="binh",
                pushed_at=datetime(2026, 10, 5, 11, 0, tzinfo=UTC),
            )
        },
    )
    c = _commit(sha, author="chi@example.test", committer="noreply@github.com")
    evaluated, flags = evaluate_commits(
        [c],
        deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        github=meta,
    )
    assert evaluated[0].squash_merge is False
    assert evaluated[0].mismatch is True
    assert [f.type for f in flags] == ["commit_mismatch"]


def test_expand_push_ranges_flags_all_five_commits_and_new_branch_pushes(tmp_path: Path) -> None:
    repo_dir = tmp_path / "multi_push"
    repo_dir.mkdir()
    _init_repo(repo_dir)
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    late_push_time = deadline + timedelta(hours=3)
    on_time_push = deadline - timedelta(hours=1)

    base = _git_commit(repo_dir, "a.js", "const a = 0;\n", when="2026-10-01T10:00:00+00:00")
    shas = [
        _git_commit(repo_dir, "a.js", f"const a = {i};\n", when=f"2026-10-09T1{i}:00:00+00:00")
        for i in range(1, 6)
    ]

    # Case A: 5 back-dated commits pushed late together via before..head (no `commits` list).
    meta = GitHubRepoMetadata(
        push_ranges=[
            GitHubPushRange(
                before_sha=base,
                after_sha=shas[-1],
                pusher_login="alice",
                pushed_at=late_push_time,
            )
        ]
    )
    expand_push_ranges(repo_dir, meta)
    local_commits = read_repo_commits(repo_dir, shas[-1])
    evaluated, flags = evaluate_commits(local_commits, deadline=deadline, github=meta)
    late_shas = {c.sha for c in evaluated if c.late_push}
    assert late_shas == set(shas)
    assert base not in late_shas
    assert len([f for f in flags if f.type == "late_push"]) == 5

    # Case B: branch_creation (before_sha=None) stamps every commit on the new branch.
    meta_branch = GitHubRepoMetadata(
        push_ranges=[
            GitHubPushRange(
                before_sha=None,
                after_sha=shas[-1],
                pusher_login="alice",
                pushed_at=late_push_time,
            )
        ]
    )
    expand_push_ranges(repo_dir, meta_branch)
    _, branch_flags = evaluate_commits(local_commits, deadline=deadline, github=meta_branch)
    assert len([f for f in branch_flags if f.type == "late_push"]) == 6

    # Case C: pushed on time on a branch, fast-forwarded to main after deadline -> NOT late.
    meta_ff = GitHubRepoMetadata(
        push_ranges=[
            GitHubPushRange(
                before_sha=base,
                after_sha=shas[-1],
                pusher_login="alice",
                pushed_at=late_push_time,
            ),
            GitHubPushRange(
                before_sha=None,
                after_sha=shas[-1],
                pusher_login="alice",
                pushed_at=on_time_push,
            ),
        ]
    )
    expand_push_ranges(repo_dir, meta_ff)
    _, ff_flags = evaluate_commits(local_commits, deadline=deadline, github=meta_ff)
    assert [f for f in ff_flags if f.type == "late_push"] == []


def test_read_repo_commits_preserves_vietnamese_filenames(tmp_path: Path) -> None:
    repo_dir = tmp_path / "vn_repo"
    repo_dir.mkdir()
    _init_repo(repo_dir)
    vn_path = "src/Giỏ_hàng.js"
    sha = _git_commit(repo_dir, vn_path, "export function total() { return 0; }\n")

    commits = read_repo_commits(repo_dir, sha)
    assert len(commits) == 1
    assert commits[0].touched_files == (vn_path,)

    evaluated, _ = evaluate_commits(
        commits,
        deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        analysed_paths={vn_path},
    )
    assert evaluated[0].file_path == vn_path


def test_template_commits_are_skipped(fixture_repos: dict[str, BuiltRepo]) -> None:
    repo = fixture_repos["even_split"]
    commits = read_repo_commits(
        repo.path,
        repo.commits["c5"],
        template_commits={repo.commits["c1"]},
    )
    shas = {c.sha for c in commits}
    assert repo.commits["c1"] not in shas
    assert repo.commits["c5"] in shas


def test_same_student_dual_emails_are_not_mismatched() -> None:
    student_id = uuid.uuid4()
    c = _commit(
        "a" * 40,
        author="alice@uni.edu",
        committer="12345+alice@users.noreply.github.com",
    )
    evaluated, flags = evaluate_commits(
        [c],
        deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        email_to_user={
            "alice@uni.edu": student_id,
            "12345+alice@users.noreply.github.com": student_id,
        },
    )
    assert evaluated[0].mismatch is False
    assert flags == []


def test_pr_author_matching_github_author_is_squash_merge_not_flagged() -> None:
    sha = "b" * 40
    meta = GitHubRepoMetadata(
        commits={sha: GitHubCommitInfo(sha=sha, author_login="alice", committer_login="teamlead")},
        pulls_by_merge_sha={
            sha: GitHubPullInfo(
                merge_commit_sha=sha,
                author_login="alice",
                merged_at=datetime(2026, 10, 5, 11, 0, tzinfo=UTC),
            )
        },
        pushes_by_sha={
            sha: GitHubPushInfo(
                sha=sha,
                pusher_login="teamlead",
                pushed_at=datetime(2026, 10, 5, 11, 0, tzinfo=UTC),
            )
        },
    )
    c = _commit(sha, author="alice@example.test", committer="teamlead@example.test")
    evaluated, flags = evaluate_commits(
        [c],
        deadline=datetime(2026, 10, 20, 0, 0, tzinfo=UTC),
        github=meta,
    )
    assert evaluated[0].squash_merge is True
    assert evaluated[0].mismatch is False
    assert evaluated[0].pr_author_login == "alice"
    assert evaluated[0].pusher_login == "teamlead"
    assert flags == []


def test_github_pusher_mismatch_and_late_push_are_flagged() -> None:
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    sha = "c" * 40
    alice_id = uuid.uuid4()
    meta = GitHubRepoMetadata(
        commits={sha: GitHubCommitInfo(sha=sha, author_login="alice", committer_login="alice")},
        pushes_by_sha={
            sha: GitHubPushInfo(
                sha=sha,
                pusher_login="bob",
                pushed_at=deadline + timedelta(hours=2),
            )
        },
    )
    c = _commit(
        sha,
        author="alice@example.test",
        committer="alice@example.test",
        authored_at=deadline - timedelta(hours=3),
        committed_at=deadline - timedelta(hours=3),
        files=("ignored.bin", "src/Cart.java"),
    )
    evaluated, flags = evaluate_commits(
        [c],
        deadline=deadline,
        github=meta,
        email_to_user={"alice@example.test": alice_id},
        analysed_paths={"src/Cart.java"},
    )
    assert evaluated[0].mismatch is True
    assert evaluated[0].late_push is True
    assert evaluated[0].file_path == "src/Cart.java"
    assert {f.type for f in flags} == {"commit_mismatch", "late_push"}
    assert all(f.user_id == alice_id for f in flags)
    assert all(f.file_path == "src/Cart.java" for f in flags)
    assert "different GitHub account" in next(
        f.detail for f in flags if f.type == "commit_mismatch"
    )
    assert "after the deadline" in next(f.detail for f in flags if f.type == "late_push")


def test_commit_dated_after_deadline_is_not_late_push() -> None:
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    sha = "d" * 40
    meta = GitHubRepoMetadata(
        pushes_by_sha={
            sha: GitHubPushInfo(
                sha=sha, pusher_login="alice", pushed_at=deadline + timedelta(hours=2)
            )
        }
    )
    c = _commit(
        sha,
        authored_at=deadline + timedelta(hours=1),
        committed_at=deadline + timedelta(hours=1),
    )
    evaluated, flags = evaluate_commits([c], deadline=deadline, github=meta)
    assert evaluated[0].late_push is False
    assert flags == []


@pytest.mark.parametrize("same_owner", [False, True])
def test_flags_from_commit_checks_updates_mismatch_on_remap(same_owner: bool) -> None:
    alice_id = uuid.uuid4()
    bob_id = alice_id if same_owner else uuid.uuid4()
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    snapshot = CommitCheckSnapshot(
        commit_sha="e" * 40,
        author_email="alice@uni.edu",
        committer_email="alice.alt@uni.edu",
        committed_at=deadline - timedelta(hours=5),
        github_author_login=None,
        pr_author_login=None,
        pusher_login=None,
        pushed_at=deadline + timedelta(hours=1),
        squash_merge=False,
    )
    mismatches, flags = flags_from_commit_checks(
        [snapshot],
        deadline=deadline,
        email_to_user={"alice@uni.edu": alice_id, "alice.alt@uni.edu": bob_id},
        existing_file_paths={"eeeeeee": "src/Order.java"},
    )
    assert mismatches["e" * 40] is (not same_owner)
    flag_types = {f.type for f in flags}
    assert "late_push" in flag_types
    assert ("commit_mismatch" in flag_types) is (not same_owner)
    assert all(f.file_path == "src/Order.java" for f in flags)


def test_flags_from_commit_checks_preserves_pr_author_mismatch() -> None:
    alice_id = uuid.uuid4()
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    snapshot = CommitCheckSnapshot(
        commit_sha="f" * 40,
        author_email="alice@uni.edu",
        committer_email="alice@uni.edu",
        committed_at=deadline - timedelta(hours=5),
        github_author_login="alice",
        pr_author_login="bob",
        pusher_login="alice",
        pushed_at=deadline - timedelta(hours=4),
        squash_merge=False,
    )
    mismatches, flags = flags_from_commit_checks(
        [snapshot],
        deadline=deadline,
        email_to_user={"alice@uni.edu": alice_id},
    )
    assert mismatches["f" * 40] is True
    assert [f.type for f in flags] == ["commit_mismatch"]
    assert "different GitHub account" in flags[0].detail
