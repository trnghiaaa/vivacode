"""Batched read-only GitHub API client for commit integrity checks (M4, PBI-30).

Fetches commit logins, closed pull requests, push events, and repository activity
in bounded batches so imports never make one API request per commit and never fail
when GitHub is unreachable or rate-limited.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

import httpx

from vivacode.analysis.clone import GITHUB_HTTPS_URL_RE

logger = logging.getLogger(__name__)

DEFAULT_GITHUB_API_BASE_URL = "https://api.github.com"
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_PAGES = 5
MAX_ACTIVITY_PAGES = 3
MAX_USER_LOOKUPS = 20
PAGE_SIZE = 100
_ZERO_SHA = "0" * 40
_GITHUB_LOGIN_PATH_RE = re.compile(r"^[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?$")
_PUSH_ACTIVITY_TYPES: frozenset[str] = frozenset(
    {"push", "force_push", "pr_merge", "branch_creation"}
)
PushActivityType = Literal["push", "force_push", "pr_merge", "branch_creation"]


def parse_github_repo(url: str) -> tuple[str, str] | None:
    """Return `(owner, repo)` for a GitHub HTTPS URL, or `None` if it does not match."""
    match = GITHUB_HTTPS_URL_RE.match(url.strip())
    if match is None:
        return None
    return match.group(1), match.group(2)


def _normalize_sha(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip().lower()
    if not cleaned or cleaned == _ZERO_SHA:
        return None
    return cleaned


def _parse_iso_utc(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    normalized = raw.strip()
    if normalized.endswith("Z"):
        normalized = f"{normalized[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _login_from(obj: Any) -> str | None:
    if isinstance(obj, dict):
        login = obj.get("login")
        if isinstance(login, str) and login.strip():
            return login.strip()
    return None


def _positive_int(raw: Any) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw if raw > 0 else None


def _is_bot_user(obj: Any) -> bool:
    if not isinstance(obj, dict):
        return False
    user_type = obj.get("type")
    if isinstance(user_type, str) and user_type.strip().lower() == "bot":
        return True
    login = _login_from(obj)
    if login is None:
        return False
    lowered = login.lower()
    return lowered == "web-flow" or lowered.endswith("[bot]")


@dataclass(frozen=True, slots=True)
class GitHubCommitInfo:
    """GitHub-resolved account logins for one commit SHA."""

    sha: str
    author_login: str | None = None
    committer_login: str | None = None
    author_id: int | None = None
    author_is_bot: bool = False


@dataclass(frozen=True, slots=True)
class GitHubUserLookup:
    """One deduplicated GitHub user profile lookup target."""

    github_id: int | None = None
    login: str | None = None


@dataclass(frozen=True, slots=True)
class GitHubUserInfo:
    """Public GitHub account profile fields returned by the REST API."""

    login: str
    database_id: int | None = None
    email: str | None = None
    name: str | None = None
    is_bot: bool = False


@dataclass(slots=True)
class GitHubUserBatch:
    """Batch result for GitHub user profile lookups."""

    by_id: dict[int, GitHubUserInfo] = field(default_factory=dict)
    by_login: dict[str, GitHubUserInfo] = field(default_factory=dict)
    partial: bool = False


@dataclass(frozen=True, slots=True)
class GitHubPullInfo:
    """Closed pull request metadata linked by its merge commit SHA."""

    merge_commit_sha: str
    author_login: str | None = None
    merged_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class GitHubPushInfo:
    """Earliest recorded push actor and timestamp for one commit SHA."""

    sha: str
    pusher_login: str | None = None
    pushed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class GitHubPushRange:
    """One push or branch creation range `(before_sha, after_sha]` from GitHub."""

    before_sha: str | None
    after_sha: str
    pusher_login: str | None = None
    pushed_at: datetime | None = None
    activity_type: PushActivityType = "push"


@dataclass(slots=True)
class GitHubRepoMetadata:
    """Batched GitHub metadata used by the authorship integrity checker."""

    commits: dict[str, GitHubCommitInfo] = field(default_factory=dict)
    pulls_by_merge_sha: dict[str, GitHubPullInfo] = field(default_factory=dict)
    pushes_by_sha: dict[str, GitHubPushInfo] = field(default_factory=dict)
    push_ranges: list[GitHubPushRange] = field(default_factory=list)
    partial: bool = False

    def has_data(self) -> bool:
        """Return True when at least one GitHub record was retrieved."""
        return bool(
            self.commits or self.pulls_by_merge_sha or self.pushes_by_sha or self.push_ranges
        )


class GitHubClient:
    """Minimal batched GitHub REST client that degrades gracefully on errors."""

    def __init__(
        self,
        *,
        token: str | None = None,
        base_url: str = DEFAULT_GITHUB_API_BASE_URL,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        max_pages: int = DEFAULT_MAX_PAGES,
        client: httpx.Client | None = None,
    ) -> None:
        self._token = token.strip() if token else None
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout
        self._max_pages = max(1, max_pages)
        self._injected_client = client

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        return headers

    def _get_json_list(
        self,
        client: httpx.Client,
        path: str,
        params: dict[str, str | int],
        *,
        ignore_statuses: frozenset[int] = frozenset(),
    ) -> tuple[list[dict[str, Any]] | None, bool]:
        """Fetch one JSON list page. Returns `(items, had_error)`."""
        url = f"{self._base_url}{path}"
        try:
            response = client.get(
                url,
                params=params,
                headers=self._headers(),
                timeout=self._timeout,
                follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            logger.warning("GitHub API request failed error_type=%s", type(exc).__name__)
            return None, True

        if response.status_code in ignore_statuses:
            return None, False

        if response.status_code >= 400:
            logger.warning("GitHub API returned status=%s", response.status_code)
            return None, True

        try:
            payload = response.json()
        except ValueError:
            logger.warning("GitHub API returned invalid JSON")
            return None, True

        if not isinstance(payload, list):
            logger.warning("GitHub API returned unexpected payload type")
            return None, True

        return [item for item in payload if isinstance(item, dict)], False

    def _get_json_object(
        self,
        client: httpx.Client,
        path: str,
        *,
        ignore_statuses: frozenset[int] = frozenset(),
    ) -> tuple[dict[str, Any] | None, int | None, bool]:
        """Fetch one JSON object. Returns `(payload, status_code, had_error)`."""
        url = f"{self._base_url}{path}"
        try:
            response = client.get(
                url,
                headers=self._headers(),
                timeout=self._timeout,
                follow_redirects=True,
            )
        except httpx.HTTPError as exc:
            logger.warning("GitHub API request failed error_type=%s", type(exc).__name__)
            return None, None, True

        status = response.status_code
        if status in ignore_statuses:
            return None, status, False

        if status >= 400:
            logger.warning("GitHub API returned status=%s", status)
            return None, status, True

        try:
            payload = response.json()
        except ValueError:
            logger.warning("GitHub API returned invalid JSON")
            return None, status, True

        if not isinstance(payload, dict):
            logger.warning("GitHub API returned unexpected payload type")
            return None, status, True

        return payload, status, False

    @staticmethod
    def _record_push(
        pushes: dict[str, GitHubPushInfo],
        sha: str,
        pusher_login: str | None,
        pushed_at: datetime | None,
    ) -> None:
        normalized_sha = _normalize_sha(sha)
        if not normalized_sha:
            return
        existing = pushes.get(normalized_sha)
        if existing is None:
            pushes[normalized_sha] = GitHubPushInfo(
                sha=normalized_sha,
                pusher_login=pusher_login,
                pushed_at=pushed_at,
            )
            return
        # Keep the earliest known push timestamp so a later push event never masks an on-time one.
        if pushed_at is not None and (existing.pushed_at is None or pushed_at < existing.pushed_at):
            pushes[normalized_sha] = GitHubPushInfo(
                sha=normalized_sha,
                pusher_login=pusher_login or existing.pusher_login,
                pushed_at=pushed_at,
            )
        elif existing.pusher_login is None and pusher_login is not None:
            pushes[normalized_sha] = GitHubPushInfo(
                sha=normalized_sha,
                pusher_login=pusher_login,
                pushed_at=existing.pushed_at,
            )

    def _fetch_commits(
        self,
        client: httpx.Client,
        owner: str,
        repo: str,
        commit_sha: str,
        meta: GitHubRepoMetadata,
    ) -> None:
        path = f"/repos/{owner}/{repo}/commits"
        for page in range(1, self._max_pages + 1):
            items, failed = self._get_json_list(
                client,
                path,
                {"sha": commit_sha, "per_page": PAGE_SIZE, "page": page},
            )
            if failed:
                meta.partial = True
                return
            if not items:
                return
            for item in items:
                normalized_sha = _normalize_sha(item.get("sha"))
                if not normalized_sha:
                    continue
                author_obj = item.get("author")
                author_id = (
                    _positive_int(author_obj.get("id")) if isinstance(author_obj, dict) else None
                )
                meta.commits[normalized_sha] = GitHubCommitInfo(
                    sha=normalized_sha,
                    author_login=_login_from(author_obj),
                    committer_login=_login_from(item.get("committer")),
                    author_id=author_id,
                    author_is_bot=_is_bot_user(author_obj),
                )
            if len(items) < PAGE_SIZE:
                return
        meta.partial = True

    def _fetch_pulls(
        self,
        client: httpx.Client,
        owner: str,
        repo: str,
        meta: GitHubRepoMetadata,
    ) -> None:
        path = f"/repos/{owner}/{repo}/pulls"
        for page in range(1, self._max_pages + 1):
            items, failed = self._get_json_list(
                client,
                path,
                {
                    "state": "closed",
                    "sort": "updated",
                    "direction": "desc",
                    "per_page": PAGE_SIZE,
                    "page": page,
                },
            )
            if failed:
                meta.partial = True
                return
            if not items:
                return
            for item in items:
                merged_at = _parse_iso_utc(item.get("merged_at"))
                if merged_at is None:
                    continue
                normalized_sha = _normalize_sha(item.get("merge_commit_sha"))
                if not normalized_sha:
                    continue
                meta.pulls_by_merge_sha[normalized_sha] = GitHubPullInfo(
                    merge_commit_sha=normalized_sha,
                    author_login=_login_from(item.get("user")),
                    merged_at=merged_at,
                )
            if len(items) < PAGE_SIZE:
                return
        meta.partial = True

    def _fetch_events(
        self,
        client: httpx.Client,
        owner: str,
        repo: str,
        meta: GitHubRepoMetadata,
    ) -> None:
        path = f"/repos/{owner}/{repo}/events"
        pages = min(self._max_pages, MAX_ACTIVITY_PAGES)
        for page in range(1, pages + 1):
            items, failed = self._get_json_list(
                client,
                path,
                {"per_page": PAGE_SIZE, "page": page},
                ignore_statuses=frozenset({422}),
            )
            if failed:
                meta.partial = True
                return
            if not items:
                return
            for item in items:
                if item.get("type") != "PushEvent":
                    continue
                pusher = _login_from(item.get("actor"))
                pushed_at = _parse_iso_utc(item.get("created_at"))
                payload = item.get("payload")
                if not isinstance(payload, dict):
                    continue
                head_sha = _normalize_sha(payload.get("head"))
                before_sha = _normalize_sha(payload.get("before"))
                if head_sha:
                    self._record_push(meta.pushes_by_sha, head_sha, pusher, pushed_at)
                    meta.push_ranges.append(
                        GitHubPushRange(
                            before_sha=before_sha,
                            after_sha=head_sha,
                            pusher_login=pusher,
                            pushed_at=pushed_at,
                            activity_type="branch_creation" if before_sha is None else "push",
                        )
                    )
                commits = payload.get("commits")
                if isinstance(commits, list):
                    for commit_item in commits:
                        if isinstance(commit_item, dict):
                            c_sha = _normalize_sha(commit_item.get("sha"))
                            if c_sha:
                                self._record_push(meta.pushes_by_sha, c_sha, pusher, pushed_at)
            if len(items) < PAGE_SIZE:
                return
        meta.partial = True

    def _fetch_activity(
        self,
        client: httpx.Client,
        owner: str,
        repo: str,
        meta: GitHubRepoMetadata,
    ) -> None:
        path = f"/repos/{owner}/{repo}/activity"
        pages = min(self._max_pages, MAX_ACTIVITY_PAGES)
        for page in range(1, pages + 1):
            items, failed = self._get_json_list(
                client,
                path,
                {"per_page": PAGE_SIZE, "page": page},
                ignore_statuses=frozenset({404, 422}),
            )
            if failed:
                meta.partial = True
                return
            if not items:
                return
            for item in items:
                activity_type = item.get("activity_type")
                if activity_type not in _PUSH_ACTIVITY_TYPES:
                    continue
                after_sha = _normalize_sha(item.get("after"))
                if not after_sha:
                    continue
                before_sha = _normalize_sha(item.get("before"))
                actor = _login_from(item.get("actor"))
                timestamp = _parse_iso_utc(item.get("timestamp"))
                self._record_push(meta.pushes_by_sha, after_sha, actor, timestamp)
                meta.push_ranges.append(
                    GitHubPushRange(
                        before_sha=before_sha,
                        after_sha=after_sha,
                        pusher_login=actor,
                        pushed_at=timestamp,
                        activity_type=activity_type,  # type: ignore[arg-type]
                    )
                )
            if len(items) < PAGE_SIZE:
                return
        meta.partial = True

    def fetch_repo_metadata(self, owner: str, repo: str, commit_sha: str) -> GitHubRepoMetadata:
        """Fetch batched commits, closed PRs, push events, and activity for a repository."""
        meta = GitHubRepoMetadata()
        if self._injected_client is not None:
            self._fetch_all(self._injected_client, owner, repo, commit_sha, meta)
            return meta

        with httpx.Client(follow_redirects=True) as client:
            self._fetch_all(client, owner, repo, commit_sha, meta)
        return meta

    def _fetch_all(
        self,
        client: httpx.Client,
        owner: str,
        repo: str,
        commit_sha: str,
        meta: GitHubRepoMetadata,
    ) -> None:
        self._fetch_commits(client, owner, repo, commit_sha, meta)
        self._fetch_pulls(client, owner, repo, meta)
        self._fetch_events(client, owner, repo, meta)
        self._fetch_activity(client, owner, repo, meta)

    def fetch_users(
        self,
        lookups: Sequence[GitHubUserLookup],
        *,
        max_lookups: int = MAX_USER_LOOKUPS,
    ) -> GitHubUserBatch:
        """Fetch public GitHub user profiles for unresolved noreply accounts.

        Deduplicates requests and caps total calls at `max_lookups`. Never falls back
        from `/user/{id}` to `/users/{login}` on 404 so a forged wrong-ID noreply email
        cannot resolve to a different account.
        """
        batch = GitHubUserBatch()
        limit = max(0, max_lookups)
        deduped: list[GitHubUserLookup] = []
        seen: set[tuple[str, int | str]] = set()

        for lookup in lookups:
            github_id = _positive_int(lookup.github_id)
            raw_login = lookup.login.strip() if isinstance(lookup.login, str) else ""
            if github_id is not None:
                key: tuple[str, int | str] = ("id", github_id)
                normalized = GitHubUserLookup(github_id=github_id, login=None)
            elif raw_login and _GITHUB_LOGIN_PATH_RE.match(raw_login):
                key = ("login", raw_login.lower())
                normalized = GitHubUserLookup(github_id=None, login=raw_login)
            else:
                continue
            if key in seen:
                continue
            seen.add(key)
            deduped.append(normalized)

        if len(deduped) > limit:
            batch.partial = True
            deduped = deduped[:limit]

        if not deduped:
            return batch

        if self._injected_client is not None:
            self._fetch_users_with_client(self._injected_client, deduped, batch)
            return batch

        with httpx.Client(follow_redirects=True) as client:
            self._fetch_users_with_client(client, deduped, batch)
        return batch

    def _fetch_users_with_client(
        self,
        client: httpx.Client,
        lookups: Sequence[GitHubUserLookup],
        batch: GitHubUserBatch,
    ) -> None:
        for lookup in lookups:
            if lookup.github_id is not None:
                path = f"/user/{lookup.github_id}"
            elif lookup.login is not None:
                path = f"/users/{lookup.login}"
            else:
                continue

            payload, status, failed = self._get_json_object(
                client,
                path,
                ignore_statuses=frozenset({404}),
            )
            if failed:
                batch.partial = True
                if status in (401, 403, 429):
                    return
                continue
            if payload is None:
                continue

            login = _login_from(payload)
            if login is None:
                continue
            raw_email = payload.get("email")
            email = raw_email.strip().lower() if isinstance(raw_email, str) else ""
            raw_name = payload.get("name")
            name = raw_name.strip() if isinstance(raw_name, str) else ""
            database_id = _positive_int(payload.get("id"))
            info = GitHubUserInfo(
                login=login,
                database_id=database_id,
                email=email or None,
                name=name or None,
                is_bot=_is_bot_user(payload),
            )
            batch.by_login[info.login.lower()] = info
            if lookup.login is not None:
                batch.by_login[lookup.login.lower()] = info
            if database_id is not None:
                batch.by_id[database_id] = info
