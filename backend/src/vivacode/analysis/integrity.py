"""Pure-domain commit authorship integrity and late-push checks (M4, PBI-30)."""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from vivacode.analysis.clone import ImportAnalysisError, _run_git
from vivacode.analysis.github_api import GitHubClient, GitHubPushRange, GitHubRepoMetadata

GITHUB_COMMITTER_EMAILS: frozenset[str] = frozenset({"noreply@github.com"})
GITHUB_BOT_LOGINS: frozenset[str] = frozenset({"web-flow"})

IntegrityFlagType = Literal["commit_mismatch", "late_push"]
MismatchReason = Literal["author_committer", "github_account"]

_LOG_MARKER = "COMMIT\x1f"
_LOG_FORMAT = "COMMIT%x1f%H%x1f%ae%x1f%ce%x1f%aI%x1f%cI%x1f%P"


def _to_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _parse_iso_utc(raw: str) -> datetime:
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    return _to_utc(datetime.fromisoformat(normalized))


def _format_utc(value: datetime) -> str:
    return _to_utc(value).strftime("%Y-%m-%d %H:%M UTC")


@dataclass(frozen=True, slots=True)
class LocalCommit:
    """One commit read from local Git history."""

    sha: str
    author_email: str
    committer_email: str
    authored_at: datetime
    committed_at: datetime
    parent_shas: tuple[str, ...]
    touched_files: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvaluatedCommit:
    """Result of checking one commit against local Git rules and GitHub metadata."""

    sha: str
    author_email: str
    committer_email: str
    committed_at: datetime
    github_author_login: str | None
    pr_author_login: str | None
    pusher_login: str | None
    pushed_at: datetime | None
    squash_merge: bool
    mismatch: bool
    late_push: bool
    mismatch_reason: MismatchReason | None
    file_path: str | None
    verified_github_web: bool = False
    github_merge: bool = False


@dataclass(frozen=True, slots=True)
class CommitCheckSnapshot:
    """Stored CommitCheck fields needed to recompute flags after author remapping."""

    commit_sha: str
    author_email: str
    committer_email: str
    committed_at: datetime
    github_author_login: str | None
    pr_author_login: str | None
    pusher_login: str | None
    pushed_at: datetime | None
    squash_merge: bool
    verified_github_web: bool = False
    github_merge: bool = False
    file_path: str | None = None


@dataclass(frozen=True, slots=True)
class IntegrityFlag:
    """A commit_mismatch or late_push flag ready to save as AnalysisFlag."""

    type: IntegrityFlagType
    commit_sha: str
    author_email: str
    user_id: uuid.UUID | None
    file_path: str | None
    detail: str


def _collect_new_ancestors(
    start_sha: str,
    parents_by_sha: Mapping[str, tuple[str, ...]],
    stop_at: set[str],
) -> set[str]:
    """Return ancestors of `start_sha` present in `parents_by_sha` that are not in `stop_at`."""
    if start_sha not in parents_by_sha or start_sha in stop_at:
        return set()
    visited: set[str] = set()
    stack = [start_sha]
    while stack:
        sha = stack.pop()
        if sha in visited or sha in stop_at or sha not in parents_by_sha:
            continue
        visited.add(sha)
        for parent in parents_by_sha[sha]:
            if parent not in visited and parent not in stop_at and parent in parents_by_sha:
                stack.append(parent)
    return visited


def expand_push_ranges(commits: Sequence[LocalCommit], github: GitHubRepoMetadata) -> None:
    """Assign push timestamps and actors to newly introduced commits using in-memory history.

    Walks GitHub push events and merged PRs from oldest to newest while tracking commits
    already known to be on GitHub, so:
    - `branch_creation` never restamps older history from before the event window;
    - `pr_merge` stamps only the merge commit itself, never attributing inner PR commits to
      the person who clicked merge;
    - `force_push` with a missing `before_sha` stamps every commit not already on GitHub;
    - zero Git subprocesses are spawned per push.
    """
    if not github.push_ranges and not github.pulls_by_merge_sha:
        return

    parents_by_sha: dict[str, tuple[str, ...]] = {c.sha: c.parent_shas for c in commits}
    if not parents_by_sha:
        return

    pr_merge_shas: set[str] = set(github.pulls_by_merge_sha) | {
        rng.after_sha for rng in github.push_ranges if rng.activity_type == "pr_merge"
    }

    # Tuple layout: (sort_key, kind, rng_or_none, merge_sha_or_none, is_pr_merge)
    timeline: list[
        tuple[
            tuple[bool, datetime, int, int],
            str,
            GitHubPushRange | None,
            str | None,
            bool,
        ]
    ] = []
    max_utc = datetime.max.replace(tzinfo=UTC)

    for idx, rng in enumerate(github.push_ranges):
        is_pr_merge = (rng.activity_type == "pr_merge") or (rng.after_sha in pr_merge_shas)
        if is_pr_merge:
            priority = 3
        elif rng.activity_type in ("push", "force_push"):
            priority = 1
        else:
            priority = 2
        event_time = _to_utc(rng.pushed_at) if rng.pushed_at is not None else max_utc
        timeline.append(
            ((rng.pushed_at is None, event_time, priority, idx), "range", rng, None, is_pr_merge)
        )

    offset = len(github.push_ranges)
    for idx, pull in enumerate(github.pulls_by_merge_sha.values()):
        if pull.merged_at is None:
            continue
        event_time = _to_utc(pull.merged_at)
        timeline.append(
            ((False, event_time, 4, offset + idx), "pull", None, pull.merge_commit_sha, True)
        )

    timeline.sort(key=lambda entry: entry[0])

    # Pass 1: seed commits that were already on GitHub before our earliest event window.
    pre_window_known: set[str] = set()
    earlier_after_shas: set[str] = set()
    earlier_bounded_introduced: set[str] = set()

    for _, kind, rng, merge_sha, is_pr_merge in timeline:
        if kind == "pull":
            if merge_sha is not None and merge_sha in parents_by_sha:
                earlier_after_shas.add(merge_sha)
            continue
        assert rng is not None
        if (
            rng.before_sha is not None
            and rng.before_sha in parents_by_sha
            and rng.before_sha not in earlier_after_shas
            and rng.before_sha not in earlier_bounded_introduced
            and rng.before_sha not in pre_window_known
        ):
            pre_window_known.update(
                _collect_new_ancestors(
                    rng.before_sha,
                    parents_by_sha,
                    pre_window_known | earlier_bounded_introduced,
                )
            )
        if rng.after_sha in parents_by_sha:
            earlier_after_shas.add(rng.after_sha)
            if not is_pr_merge and rng.before_sha is not None and rng.before_sha in parents_by_sha:
                stop = pre_window_known | earlier_bounded_introduced | {rng.before_sha}
                earlier_bounded_introduced.update(
                    _collect_new_ancestors(rng.after_sha, parents_by_sha, stop)
                )

    # Pass 2: walk oldest-to-newest and stamp only newly introduced commits.
    if github.push_ranges:
        github.pushes_by_sha.clear()
    known_on_github: set[str] = set(pre_window_known)

    for _, kind, rng, merge_sha, is_pr_merge in timeline:
        if kind == "pull":
            if merge_sha is not None and merge_sha in parents_by_sha:
                known_on_github.update(
                    _collect_new_ancestors(merge_sha, parents_by_sha, known_on_github)
                )
            continue
        assert rng is not None
        if rng.before_sha is not None and rng.before_sha in parents_by_sha:
            known_on_github.update(
                _collect_new_ancestors(rng.before_sha, parents_by_sha, known_on_github)
            )
        if rng.after_sha not in parents_by_sha:
            continue

        if is_pr_merge:
            if rng.after_sha not in known_on_github:
                GitHubClient._record_push(
                    github.pushes_by_sha, rng.after_sha, rng.pusher_login, rng.pushed_at
                )
            known_on_github.update(
                _collect_new_ancestors(rng.after_sha, parents_by_sha, known_on_github)
            )
            continue

        new_shas = _collect_new_ancestors(rng.after_sha, parents_by_sha, known_on_github)
        for sha in new_shas:
            GitHubClient._record_push(github.pushes_by_sha, sha, rng.pusher_login, rng.pushed_at)
        known_on_github.update(new_shas)


def read_repo_commits(
    repo_dir: Path,
    commit_sha: str,
    *,
    template_commits: set[str] | None = None,
) -> list[LocalCommit]:
    """Read commits reachable from `commit_sha`, skipping any starter template commits."""
    proc = _run_git(
        ["-c", "core.quotePath=false", "log", f"--format={_LOG_FORMAT}", "--name-only", commit_sha],
        cwd=repo_dir,
    )
    if proc.returncode != 0:
        raise ImportAnalysisError(
            "Could not read repository commit history.",
            technical_detail="commit_log_failed",
        )

    excluded = {sha.lower() for sha in (template_commits or set())}
    commits: list[LocalCommit] = []

    header: tuple[str, str, str, datetime, datetime, tuple[str, ...]] | None = None
    files: list[str] = []

    def _flush() -> None:
        nonlocal header, files
        if header is None:
            return
        sha, author_email, committer_email, authored_at, committed_at, parents = header
        if sha not in excluded:
            commits.append(
                LocalCommit(
                    sha=sha,
                    author_email=author_email,
                    committer_email=committer_email,
                    authored_at=authored_at,
                    committed_at=committed_at,
                    parent_shas=parents,
                    touched_files=tuple(files),
                )
            )
        header = None
        files = []

    for raw_line in proc.stdout.splitlines():
        if raw_line.startswith(_LOG_MARKER):
            _flush()
            parts = raw_line[len(_LOG_MARKER) :].split("\x1f")
            if len(parts) < 6:
                continue
            sha = parts[0].strip().lower()
            author_email = parts[1].strip().lower()
            committer_email = parts[2].strip().lower()
            authored_at = _parse_iso_utc(parts[3])
            committed_at = _parse_iso_utc(parts[4])
            parents = tuple(p.lower() for p in parts[5].split() if p)
            header = (sha, author_email, committer_email, authored_at, committed_at, parents)
        elif header is not None:
            cleaned = raw_line.strip().replace("\\", "/")
            if cleaned:
                files.append(cleaned)

    _flush()
    return commits


def evaluate_mismatch(
    *,
    author_email: str,
    committer_email: str,
    squash_merge: bool,
    is_github_merge: bool,
    github_author_login: str | None,
    pr_author_login: str | None,
    pusher_login: str | None,
    email_to_user: Mapping[str, uuid.UUID],
    is_verified_github_web_commit: bool = False,
) -> tuple[bool, MismatchReason | None]:
    """Return `(mismatch, reason)` for one commit, treating squash merges as non-mismatched."""
    if squash_merge or is_github_merge:
        return False, None

    if author_email != committer_email:
        author_uid = email_to_user.get(author_email)
        committer_uid = email_to_user.get(committer_email)
        same_student = author_uid is not None and author_uid == committer_uid
        if not same_student and not is_verified_github_web_commit:
            return True, "author_committer"

    if github_author_login:
        comparator = pr_author_login if pr_author_login else pusher_login
        if (
            comparator
            and comparator.lower() not in GITHUB_BOT_LOGINS
            and comparator.lower() != github_author_login.lower()
        ):
            return True, "github_account"

    return False, None


def _mismatch_detail(sha: str, reason: MismatchReason | None) -> str:
    short_sha = sha[:7]
    if reason == "github_account":
        return (
            f"Commit {short_sha} was pushed or opened by a different GitHub account "
            "than its author."
        )
    return f"Commit {short_sha} has different Git author and committer addresses."


def _late_push_detail(sha: str, committed_at: datetime, pushed_at: datetime) -> str:
    return (
        f"Commit {sha[:7]} is dated {_format_utc(committed_at)} (before the deadline) "
        f"but was pushed at {_format_utc(pushed_at)} (after the deadline)."
    )


def _pick_file_path(
    touched_files: Sequence[str],
    analysed_paths: set[str] | None,
) -> str | None:
    if not touched_files:
        return None
    if analysed_paths is None:
        return touched_files[0]
    for path in touched_files:
        if path in analysed_paths:
            return path
    return None


def evaluate_commits(
    commits: Sequence[LocalCommit],
    *,
    deadline: datetime,
    github: GitHubRepoMetadata | None = None,
    email_to_user: Mapping[str, uuid.UUID] | None = None,
    analysed_paths: set[str] | None = None,
) -> tuple[list[EvaluatedCommit], list[IntegrityFlag]]:
    """Evaluate local commits against deadline and optional GitHub metadata."""
    deadline_utc = _to_utc(deadline)
    mapping = email_to_user or {}
    has_github_data = github is not None and github.has_data()
    evaluated: list[EvaluatedCommit] = []
    flags: list[IntegrityFlag] = []

    for commit in commits:
        effective_committed_at = _to_utc(min(commit.authored_at, commit.committed_at))
        gh_commit = github.commits.get(commit.sha) if github else None
        gh_pull = github.pulls_by_merge_sha.get(commit.sha) if github else None
        gh_push = github.pushes_by_sha.get(commit.sha) if github else None

        github_author_login = gh_commit.author_login if gh_commit else None
        pr_author_login = gh_pull.author_login if gh_pull else None
        gh_committer_login = gh_commit.committer_login if gh_commit else None

        pusher_login = (
            (gh_push.pusher_login if gh_push and gh_push.pusher_login else None)
            or pr_author_login
            or (
                gh_committer_login
                if gh_committer_login and gh_committer_login.lower() not in GITHUB_BOT_LOGINS
                else None
            )
        )
        pushed_at = (gh_push.pushed_at if gh_push and gh_push.pushed_at else None) or (
            gh_pull.merged_at if gh_pull else None
        )

        is_github_committer = commit.committer_email in GITHUB_COMMITTER_EMAILS
        is_merge_commit = len(commit.parent_shas) >= 2
        is_verified_github_web_commit = (
            gh_commit is not None
            and gh_commit.committer_login is not None
            and gh_commit.committer_login.lower() in GITHUB_BOT_LOGINS
        )

        if has_github_data:
            # Do not trust a spoofed noreply@github.com committer email when GitHub data
            # is available: require a matching merged PR to label a squash merge.
            squash_merge = (
                gh_pull is not None
                and not is_merge_commit
                and (
                    github_author_login is None
                    or (
                        pr_author_login is not None
                        and pr_author_login.lower() == github_author_login.lower()
                    )
                )
            )
            is_github_merge = is_merge_commit and (
                gh_pull is not None or is_verified_github_web_commit
            )
        else:
            squash_merge = is_github_committer and not is_merge_commit
            is_github_merge = is_github_committer and is_merge_commit

        mismatch, mismatch_reason = evaluate_mismatch(
            author_email=commit.author_email,
            committer_email=commit.committer_email,
            squash_merge=squash_merge,
            is_github_merge=is_github_merge,
            github_author_login=github_author_login,
            pr_author_login=pr_author_login,
            pusher_login=pusher_login,
            email_to_user=mapping,
            is_verified_github_web_commit=is_verified_github_web_commit,
        )

        late_push = (
            pushed_at is not None
            and effective_committed_at <= deadline_utc
            and _to_utc(pushed_at) > deadline_utc
        )
        file_path = _pick_file_path(commit.touched_files, analysed_paths)
        user_id = mapping.get(commit.author_email)

        evaluated.append(
            EvaluatedCommit(
                sha=commit.sha,
                author_email=commit.author_email,
                committer_email=commit.committer_email,
                committed_at=effective_committed_at,
                github_author_login=github_author_login,
                pr_author_login=pr_author_login,
                pusher_login=pusher_login,
                pushed_at=_to_utc(pushed_at) if pushed_at is not None else None,
                squash_merge=squash_merge,
                mismatch=mismatch,
                late_push=late_push,
                mismatch_reason=mismatch_reason,
                file_path=file_path,
                verified_github_web=is_verified_github_web_commit,
                github_merge=is_github_merge,
            )
        )

        if mismatch:
            flags.append(
                IntegrityFlag(
                    type="commit_mismatch",
                    commit_sha=commit.sha,
                    author_email=commit.author_email,
                    user_id=user_id,
                    file_path=file_path,
                    detail=_mismatch_detail(commit.sha, mismatch_reason),
                )
            )
        if late_push and pushed_at is not None:
            flags.append(
                IntegrityFlag(
                    type="late_push",
                    commit_sha=commit.sha,
                    author_email=commit.author_email,
                    user_id=user_id,
                    file_path=file_path,
                    detail=_late_push_detail(commit.sha, effective_committed_at, pushed_at),
                )
            )

    return evaluated, flags


def flags_from_commit_checks(
    checks: Sequence[CommitCheckSnapshot],
    *,
    deadline: datetime,
    email_to_user: Mapping[str, uuid.UUID],
    existing_file_paths: Mapping[str, str | None] | None = None,
) -> tuple[dict[str, bool], list[IntegrityFlag]]:
    """Recompute mismatch booleans and integrity flags purely from stored CommitCheck rows."""
    deadline_utc = _to_utc(deadline)
    file_paths = existing_file_paths or {}
    mismatches: dict[str, bool] = {}
    flags: list[IntegrityFlag] = []

    for check in checks:
        mismatch, mismatch_reason = evaluate_mismatch(
            author_email=check.author_email,
            committer_email=check.committer_email,
            squash_merge=check.squash_merge,
            is_github_merge=check.github_merge,
            github_author_login=check.github_author_login,
            pr_author_login=check.pr_author_login,
            pusher_login=check.pusher_login,
            email_to_user=email_to_user,
            is_verified_github_web_commit=check.verified_github_web,
        )
        mismatches[check.commit_sha] = mismatch
        committed_at = _to_utc(check.committed_at)
        user_id = email_to_user.get(check.author_email)
        file_path = (
            check.file_path
            if check.file_path is not None
            else (file_paths.get(check.commit_sha) or file_paths.get(check.commit_sha[:7]))
        )

        if mismatch:
            flags.append(
                IntegrityFlag(
                    type="commit_mismatch",
                    commit_sha=check.commit_sha,
                    author_email=check.author_email,
                    user_id=user_id,
                    file_path=file_path,
                    detail=_mismatch_detail(check.commit_sha, mismatch_reason),
                )
            )
        if (
            check.pushed_at is not None
            and committed_at <= deadline_utc
            and _to_utc(check.pushed_at) > deadline_utc
        ):
            flags.append(
                IntegrityFlag(
                    type="late_push",
                    commit_sha=check.commit_sha,
                    author_email=check.author_email,
                    user_id=user_id,
                    file_path=file_path,
                    detail=_late_push_detail(check.commit_sha, committed_at, check.pushed_at),
                )
            )

    return mismatches, flags
