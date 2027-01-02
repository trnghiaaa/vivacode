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
    local_commits = read_repo_commits(repo_dir, shas[-1])
    expand_push_ranges(local_commits, meta)
    evaluated, flags = evaluate_commits(local_commits, deadline=deadline, github=meta)
    late_shas = {c.sha for c in evaluated if c.late_push}
    assert late_shas == set(shas)
    assert base not in late_shas
    assert len([f for f in flags if f.type == "late_push"]) == 5

    # Case B: branch_creation (before_sha=None) with no prior history stamps every commit.
    meta_branch = GitHubRepoMetadata(
        push_ranges=[
            GitHubPushRange(
                before_sha=None,
                after_sha=shas[-1],
                pusher_login="alice",
                pushed_at=late_push_time,
                activity_type="branch_creation",
            )
        ]
    )
    expand_push_ranges(local_commits, meta_branch)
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
                activity_type="push",
            ),
            GitHubPushRange(
                before_sha=None,
                after_sha=shas[-1],
                pusher_login="alice",
                pushed_at=on_time_push,
                activity_type="branch_creation",
            ),
        ]
    )
    expand_push_ranges(local_commits, meta_ff)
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


def test_flags_from_commit_checks_uses_stored_file_path_without_existing_flags() -> None:
    alice_id = uuid.uuid4()
    bob_id = uuid.uuid4()
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    stored = CommitCheckSnapshot(
        commit_sha="1" * 40,
        author_email="alice@uni.edu",
        committer_email="bob@uni.edu",
        committed_at=deadline - timedelta(hours=5),
        github_author_login=None,
        pr_author_login=None,
        pusher_login=None,
        pushed_at=deadline + timedelta(hours=1),
        squash_merge=False,
        file_path="src/Order.java",
    )
    legacy = CommitCheckSnapshot(
        commit_sha="2" * 40,
        author_email="alice@uni.edu",
        committer_email="bob@uni.edu",
        committed_at=deadline - timedelta(hours=5),
        github_author_login=None,
        pr_author_login=None,
        pusher_login=None,
        pushed_at=None,
        squash_merge=False,
        file_path=None,
    )

    _, flags = flags_from_commit_checks(
        [stored, legacy],
        deadline=deadline,
        email_to_user={"alice@uni.edu": alice_id, "bob@uni.edu": bob_id},
        existing_file_paths={"2222222": "src/Legacy.java"},
    )

    stored_flags = [f for f in flags if f.commit_sha == stored.commit_sha]
    legacy_flags = [f for f in flags if f.commit_sha == legacy.commit_sha]
    assert {f.type for f in stored_flags} == {"commit_mismatch", "late_push"}
    assert all(f.file_path == "src/Order.java" for f in stored_flags)
    assert [f.type for f in legacy_flags] == ["commit_mismatch"]
    assert legacy_flags[0].file_path == "src/Legacy.java"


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


def test_branch_creation_does_not_restamp_old_history() -> None:
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    c1 = _commit("1" * 40, parents=(), authored_at=deadline - timedelta(days=5))
    c2 = _commit("2" * 40, parents=(c1.sha,), authored_at=deadline - timedelta(days=4))
    c3 = _commit("3" * 40, parents=(c2.sha,), authored_at=deadline - timedelta(days=3))
    c4 = _commit(
        "4" * 40,
        author="bob@example.test",
        committer="bob@example.test",
        parents=(c3.sha,),
        authored_at=deadline - timedelta(hours=2),
    )

    meta = GitHubRepoMetadata(
        commits={
            c1.sha: GitHubCommitInfo(sha=c1.sha, author_login="alice", committer_login="alice"),
            c2.sha: GitHubCommitInfo(sha=c2.sha, author_login="alice", committer_login="alice"),
            c3.sha: GitHubCommitInfo(sha=c3.sha, author_login="alice", committer_login="alice"),
            c4.sha: GitHubCommitInfo(sha=c4.sha, author_login="bob", committer_login="bob"),
        },
        pulls_by_merge_sha={
            c3.sha: GitHubPullInfo(
                merge_commit_sha=c3.sha,
                author_login="alice",
                merged_at=deadline - timedelta(days=2),
            )
        },
        push_ranges=[
            GitHubPushRange(
                before_sha=None,
                after_sha=c3.sha,
                pusher_login="bob",
                pushed_at=deadline + timedelta(days=1),
                activity_type="branch_creation",
            ),
            GitHubPushRange(
                before_sha=None,
                after_sha=c4.sha,
                pusher_login="bob",
                pushed_at=deadline + timedelta(days=1, hours=1),
                activity_type="branch_creation",
            ),
        ],
    )
    expand_push_ranges([c1, c2, c3, c4], meta)
    evaluated, flags = evaluate_commits([c1, c2, c3, c4], deadline=deadline, github=meta)
    by_sha = {item.sha: item for item in evaluated}

    for old_sha in (c1.sha, c2.sha, c3.sha):
        assert by_sha[old_sha].pushed_at is None or old_sha == c3.sha
        assert by_sha[old_sha].late_push is False
        assert by_sha[old_sha].mismatch is False
    assert c1.sha not in meta.pushes_by_sha
    assert c2.sha not in meta.pushes_by_sha
    assert by_sha[c1.sha].pusher_login != "bob"
    assert by_sha[c2.sha].pusher_login != "bob"
    assert by_sha[c4.sha].pusher_login == "bob"
    assert by_sha[c4.sha].late_push is True
    assert [(f.type, f.commit_sha) for f in flags] == [("late_push", c4.sha)]


def test_pr_merge_stamps_only_merge_commit_not_inner_pr_commits() -> None:
    deadline = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    base = _commit("0" * 39 + "1", parents=(), authored_at=deadline - timedelta(days=10))
    student_commits: list[LocalCommit] = []
    prev = base.sha
    for idx in range(1, 6):
        c = _commit(
            f"{idx}" * 40,
            author="alice@example.test",
            committer="alice@example.test",
            parents=(prev,),
            authored_at=deadline - timedelta(days=5 - idx),
        )
        student_commits.append(c)
        prev = c.sha
    merge = _commit(
        "9" * 40,
        author="lead@example.test",
        committer="noreply@github.com",
        parents=(base.sha, prev),
        authored_at=deadline - timedelta(hours=1),
    )

    commits_meta = {
        base.sha: GitHubCommitInfo(sha=base.sha, author_login="alice", committer_login="alice"),
        merge.sha: GitHubCommitInfo(sha=merge.sha, author_login="lead", committer_login="web-flow"),
    }
    for c in student_commits:
        commits_meta[c.sha] = GitHubCommitInfo(
            sha=c.sha, author_login="alice", committer_login="alice"
        )

    meta = GitHubRepoMetadata(
        commits=commits_meta,
        pulls_by_merge_sha={
            merge.sha: GitHubPullInfo(
                merge_commit_sha=merge.sha,
                author_login="alice",
                merged_at=deadline - timedelta(hours=1),
            )
        },
        push_ranges=[
            GitHubPushRange(
                before_sha=base.sha,
                after_sha=merge.sha,
                pusher_login="lead",
                pushed_at=deadline - timedelta(hours=1),
                activity_type="pr_merge",
            ),
            # Matching PushEvent GitHub also emits on merge must not stamp inner commits either.
            GitHubPushRange(
                before_sha=base.sha,
                after_sha=merge.sha,
                pusher_login="lead",
                pushed_at=deadline - timedelta(hours=1),
                activity_type="push",
            ),
        ],
    )
    all_commits = [base, *student_commits, merge]
    expand_push_ranges(all_commits, meta)
    evaluated, flags = evaluate_commits(all_commits, deadline=deadline, github=meta)
    by_sha = {item.sha: item for item in evaluated}

    for c in student_commits:
        assert c.sha not in meta.pushes_by_sha
        assert by_sha[c.sha].pusher_login != "lead"
        assert by_sha[c.sha].pushed_at is None
        assert by_sha[c.sha].mismatch is False
    assert by_sha[merge.sha].github_merge is True
    assert by_sha[merge.sha].verified_github_web is True
    assert by_sha[merge.sha].mismatch is False
    assert flags == []


def test_force_push_with_missing_before_flags_all_five_new_commits() -> None:
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    base = _commit("a" * 40, parents=(), authored_at=deadline - timedelta(days=5))
    late_commits: list[LocalCommit] = []
    prev = base.sha
    for idx in range(1, 6):
        c = _commit(
            f"{idx}" * 40,
            parents=(prev,),
            authored_at=deadline - timedelta(hours=6 - idx),
        )
        late_commits.append(c)
        prev = c.sha

    meta = GitHubRepoMetadata(
        push_ranges=[
            GitHubPushRange(
                before_sha=None,
                after_sha=base.sha,
                pusher_login="alice",
                pushed_at=deadline - timedelta(days=4),
                activity_type="branch_creation",
            ),
            GitHubPushRange(
                before_sha="deadbeef" * 5,
                after_sha=late_commits[-1].sha,
                pusher_login="alice",
                pushed_at=deadline + timedelta(hours=3),
                activity_type="force_push",
            ),
        ]
    )
    all_commits = [base, *late_commits]
    expand_push_ranges(all_commits, meta)
    evaluated, flags = evaluate_commits(all_commits, deadline=deadline, github=meta)
    late_shas = {item.sha for item in evaluated if item.late_push}
    assert late_shas == {c.sha for c in late_commits}
    assert base.sha not in late_shas
    assert len([f for f in flags if f.type == "late_push"]) == 5


def test_expand_push_ranges_runs_without_spawning_git(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail_git(*_args: object, **_kwargs: object) -> object:
        raise AssertionError("expand_push_ranges must not invoke git")

    monkeypatch.setattr("vivacode.analysis.integrity._run_git", fail_git)

    base = _commit("a" * 40, parents=())
    tip = _commit("b" * 40, parents=(base.sha,))
    meta = GitHubRepoMetadata(
        push_ranges=[
            GitHubPushRange(
                before_sha=base.sha,
                after_sha=tip.sha,
                pusher_login="alice",
                pushed_at=datetime(2026, 10, 5, 12, 0, tzinfo=UTC),
                activity_type="push",
            )
        ]
    )
    expand_push_ranges([base, tip], meta)
    assert tip.sha in meta.pushes_by_sha


def test_combined_truncated_history_branch_merge_and_remap_raises_no_false_flags() -> None:
    deadline = datetime(2026, 10, 10, 17, 0, tzinfo=UTC)
    alice_id = uuid.uuid4()
    bob_id = uuid.uuid4()

    old1 = _commit("1" * 40, parents=(), authored_at=deadline - timedelta(days=10))
    old2 = _commit("2" * 40, parents=(old1.sha,), authored_at=deadline - timedelta(days=8))
    pr_c = _commit(
        "3" * 40,
        author="bob@example.test",
        committer="bob@example.test",
        parents=(old2.sha,),
        authored_at=deadline - timedelta(days=3),
    )
    merge_c = _commit(
        "4" * 40,
        author="alice@example.test",
        committer="noreply@github.com",
        parents=(old2.sha, pr_c.sha),
        authored_at=deadline - timedelta(days=2),
    )
    web_c = _commit(
        "5" * 40,
        author="alice@example.test",
        committer="noreply@github.com",
        parents=(merge_c.sha,),
        authored_at=deadline - timedelta(days=1),
    )

    meta = GitHubRepoMetadata(
        commits={
            old1.sha: GitHubCommitInfo(sha=old1.sha, author_login="alice", committer_login="alice"),
            old2.sha: GitHubCommitInfo(sha=old2.sha, author_login="alice", committer_login="alice"),
            pr_c.sha: GitHubCommitInfo(sha=pr_c.sha, author_login="bob", committer_login="bob"),
            merge_c.sha: GitHubCommitInfo(
                sha=merge_c.sha, author_login="alice", committer_login="web-flow"
            ),
            web_c.sha: GitHubCommitInfo(
                sha=web_c.sha, author_login="alice", committer_login="web-flow"
            ),
        },
        pulls_by_merge_sha={
            merge_c.sha: GitHubPullInfo(
                merge_commit_sha=merge_c.sha,
                author_login="bob",
                merged_at=deadline - timedelta(days=2),
            )
        },
        push_ranges=[
            GitHubPushRange(
                before_sha=old2.sha,
                after_sha=merge_c.sha,
                pusher_login="alice",
                pushed_at=deadline - timedelta(days=2),
                activity_type="pr_merge",
            ),
            GitHubPushRange(
                before_sha=merge_c.sha,
                after_sha=web_c.sha,
                pusher_login="alice",
                pushed_at=deadline - timedelta(days=1),
                activity_type="push",
            ),
            # Teammate creates a branch after the deadline pointing at existing history.
            GitHubPushRange(
                before_sha=None,
                after_sha=web_c.sha,
                pusher_login="bob",
                pushed_at=deadline + timedelta(days=2),
                activity_type="branch_creation",
            ),
        ],
    )

    all_commits = [old1, old2, pr_c, merge_c, web_c]
    expand_push_ranges(all_commits, meta)
    evaluated, import_flags = evaluate_commits(
        all_commits,
        deadline=deadline,
        github=meta,
        email_to_user={"alice@example.test": alice_id, "bob@example.test": bob_id},
    )
    assert import_flags == []

    snapshots = [
        CommitCheckSnapshot(
            commit_sha=c.sha,
            author_email=c.author_email,
            committer_email=c.committer_email,
            committed_at=c.committed_at,
            github_author_login=c.github_author_login,
            pr_author_login=c.pr_author_login,
            pusher_login=c.pusher_login,
            pushed_at=c.pushed_at,
            squash_merge=c.squash_merge,
            verified_github_web=c.verified_github_web,
            github_merge=c.github_merge,
        )
        for c in evaluated
    ]
    mismatches, remap_flags = flags_from_commit_checks(
        snapshots,
        deadline=deadline,
        email_to_user={"alice@example.test": alice_id, "bob@example.test": bob_id},
    )
    assert not any(mismatches.values())
    assert remap_flags == []
