"""Unit tests for the batched GitHub API client (M4, PBI-30)."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

import httpx
import pytest

from vivacode.analysis.github_api import (
    MAX_USER_LOOKUPS,
    GitHubClient,
    GitHubUserLookup,
    parse_github_repo,
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://github.com/org-name/repo.name", ("org-name", "repo.name")),
        ("https://github.com/org/repo.git", ("org", "repo")),
        ("https://github.com/org/repo/", ("org", "repo")),
        ("http://github.com/org/repo", None),
        ("https://gitlab.com/org/repo", None),
        ("not-a-url", None),
    ],
)
def test_parse_github_repo(url: str, expected: tuple[str, str] | None) -> None:
    assert parse_github_repo(url) == expected


def test_fetch_repo_metadata_batches_real_push_events_and_branch_creation() -> None:
    seen_auth: list[str | None] = []
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_auth.append(request.headers.get("Authorization"))
        seen_paths.append(request.url.path)
        if request.url.path == "/repos/acme/shop/commits":
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "AAA111",
                        "author": {"login": "alice"},
                        "committer": {"login": "web-flow"},
                    },
                    {
                        "sha": "bbb222",
                        "author": {"login": "bob"},
                        "committer": {"login": "bob"},
                    },
                    {"sha": "", "author": None, "committer": None},
                ],
            )
        if request.url.path == "/repos/acme/shop/pulls":
            return httpx.Response(
                200,
                json=[
                    {
                        "merge_commit_sha": "aaa111",
                        "user": {"login": "alice"},
                        "merged_at": "2026-10-05T12:00:00Z",
                    },
                    {
                        "merge_commit_sha": "eee555",
                        "user": {"login": "carol"},
                        "merged_at": None,
                    },
                    {"merge_commit_sha": None, "user": {"login": "carol"}},
                ],
            )
        if request.url.path == "/repos/acme/shop/events":
            # Real GitHub PushEvent payload has only `before` and `head`, no `commits` array.
            return httpx.Response(
                200,
                json=[
                    {
                        "type": "IssueCommentEvent",
                        "actor": {"login": "carol"},
                        "created_at": "2026-10-05T09:00:00Z",
                    },
                    {
                        "type": "PushEvent",
                        "actor": {"login": "lead"},
                        "created_at": "2026-10-05T15:00:00Z",
                        "payload": {"before": "aaa111", "head": "bbb222"},
                    },
                    {
                        "type": "PushEvent",
                        "actor": {"login": "bob"},
                        "created_at": "2026-10-05T14:00:00Z",
                        "payload": {"before": "0" * 40, "head": "bbb222"},
                    },
                ],
            )
        if request.url.path == "/repos/acme/shop/activity":
            return httpx.Response(
                200,
                json=[
                    {
                        "activity_type": "branch_creation",
                        "before": "0" * 40,
                        "after": "ccc333",
                        "actor": {"login": "carol"},
                        "timestamp": "2026-10-05T10:00:00Z",
                    },
                    {
                        "activity_type": "push",
                        "before": "ccc333",
                        "after": "ddd444",
                        "actor": {"login": "dana"},
                        "timestamp": "2026-10-06T08:30:00Z",
                    },
                    {
                        "activity_type": "force_push",
                        "before": "deadbeef",
                        "after": "fff666",
                        "actor": {"login": "eve"},
                        "timestamp": "2026-10-07T08:30:00Z",
                    },
                    {
                        "activity_type": "pr_merge",
                        "before": "ddd444",
                        "after": "111999",
                        "actor": {"login": "lead"},
                        "timestamp": "2026-10-08T08:30:00Z",
                    },
                ],
            )
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        meta = GitHubClient(token="ghp_secret_token", client=http_client).fetch_repo_metadata(
            "acme", "shop", "aaa111"
        )

    assert meta.partial is False
    assert meta.has_data() is True
    assert all(header == "Bearer ghp_secret_token" for header in seen_auth)
    assert seen_paths == [
        "/repos/acme/shop/commits",
        "/repos/acme/shop/pulls",
        "/repos/acme/shop/events",
        "/repos/acme/shop/activity",
    ]
    assert meta.commits["aaa111"].author_login == "alice"
    assert meta.commits["aaa111"].committer_login == "web-flow"
    assert meta.pulls_by_merge_sha["aaa111"].author_login == "alice"
    assert meta.pulls_by_merge_sha["aaa111"].merged_at == datetime(2026, 10, 5, 12, 0, tzinfo=UTC)
    assert "eee555" not in meta.pulls_by_merge_sha
    # Earlier push timestamp wins for bbb222.
    assert meta.pushes_by_sha["bbb222"].pusher_login == "bob"
    assert meta.pushes_by_sha["bbb222"].pushed_at == datetime(2026, 10, 5, 14, 0, tzinfo=UTC)
    # Activity types are preserved on push ranges.
    assert meta.pushes_by_sha["ccc333"].pusher_login == "carol"
    assert meta.pushes_by_sha["ddd444"].pusher_login == "dana"
    assert any(
        r.before_sha is None and r.after_sha == "ccc333" and r.activity_type == "branch_creation"
        for r in meta.push_ranges
    )
    assert any(
        r.before_sha == "aaa111" and r.after_sha == "bbb222" and r.activity_type == "push"
        for r in meta.push_ranges
    )
    assert any(
        r.before_sha == "deadbeef" and r.after_sha == "fff666" and r.activity_type == "force_push"
        for r in meta.push_ranges
    )
    assert any(
        r.before_sha == "ddd444" and r.after_sha == "111999" and r.activity_type == "pr_merge"
        for r in meta.push_ranges
    )


def test_fetch_repo_metadata_follows_redirects_for_renamed_repos() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.startswith("/repos/old-org/old-repo/"):
            new_path = request.url.path.replace("/repos/old-org/old-repo/", "/repos/new-org/new/")
            return httpx.Response(301, headers={"Location": f"https://api.github.com{new_path}"})
        if request.url.path == "/repos/new-org/new/commits":
            return httpx.Response(
                200,
                json=[{"sha": "abc123", "author": {"login": "alice"}}],
            )
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        meta = GitHubClient(client=http_client).fetch_repo_metadata("old-org", "old-repo", "abc123")

    assert meta.partial is False
    assert meta.commits["abc123"].author_login == "alice"


def test_fetch_repo_metadata_marks_partial_when_page_limit_is_reached() -> None:
    pages_called: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params.get("page", "1")
        pages_called.append(f"{request.url.path}?page={page}")
        if request.url.path.endswith("/commits"):
            start = 0 if page == "1" else 100
            return httpx.Response(
                200,
                json=[
                    {"sha": f"sha{i:03d}", "author": {"login": "a"}}
                    for i in range(start, start + 100)
                ],
            )
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        meta = GitHubClient(max_pages=2, client=http_client).fetch_repo_metadata(
            "acme", "shop", "head"
        )

    assert len(meta.commits) == 200
    assert meta.partial is True
    assert "/repos/acme/shop/commits?page=1" in pages_called
    assert "/repos/acme/shop/commits?page=2" in pages_called


@pytest.mark.parametrize("status_code", [401, 403, 429, 500])
def test_fetch_repo_metadata_degrades_gracefully_on_http_errors(
    status_code: int, caplog: pytest.LogCaptureFixture
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/activity"):
            return httpx.Response(404)
        return httpx.Response(status_code, json={"message": "error"})

    with (
        caplog.at_level(logging.WARNING),
        httpx.Client(transport=httpx.MockTransport(handler)) as http_client,
    ):
        meta = GitHubClient(token="secret-should-not-log", client=http_client).fetch_repo_metadata(
            "private-org", "secret-repo", "abc123"
        )

    assert meta.partial is True
    assert meta.has_data() is False
    assert "secret-should-not-log" not in caplog.text
    assert "private-org" not in caplog.text
    assert "secret-repo" not in caplog.text


def test_fetch_repo_metadata_parses_author_id_and_bot_flag() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/repos/acme/shop/commits":
            return httpx.Response(
                200,
                json=[
                    {
                        "sha": "aaa111",
                        "author": {"login": "fixture-alice", "id": 9001001, "type": "User"},
                        "committer": {"login": "fixture-alice", "id": 9001001, "type": "User"},
                    },
                    {
                        "sha": "bbb222",
                        "author": {"login": "dependabot[bot]", "id": 49699333, "type": "Bot"},
                        "committer": {"login": "web-flow", "id": 19864447, "type": "User"},
                    },
                    {
                        "sha": "ccc333",
                        "author": {"login": "some-helper", "id": True, "type": "User"},
                        "committer": None,
                    },
                ],
            )
        return httpx.Response(200, json=[])

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        meta = GitHubClient(client=http_client).fetch_repo_metadata("acme", "shop", "aaa111")

    assert meta.commits["aaa111"].author_id == 9001001
    assert meta.commits["aaa111"].author_is_bot is False
    assert meta.commits["bbb222"].author_id == 49699333
    assert meta.commits["bbb222"].author_is_bot is True
    assert meta.commits["ccc333"].author_id is None
    assert meta.commits["ccc333"].author_is_bot is False


def test_fetch_users_uses_id_and_login_endpoints_deduplicates_and_caps() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        if request.url.path == "/user/9000000001":
            return httpx.Response(
                200,
                json={
                    "id": 9000000001,
                    "login": "fixture-binh-new",
                    "email": "Binh.Public@Example.Test",
                    "name": "Binh Tran",
                    "type": "User",
                },
            )
        if request.url.path == "/users/fixture-legacy":
            return httpx.Response(
                200,
                json={
                    "id": 9000000002,
                    "login": "fixture-legacy-renamed",
                    "email": None,
                    "name": "Legacy Student",
                    "type": "User",
                },
            )
        if request.url.path == "/user/9000000003":
            # Must NOT fall back to /users/{login} on 404 when a numeric ID was supplied.
            return httpx.Response(404, json={"message": "Not Found"})
        return httpx.Response(
            200,
            json={"id": 999, "login": "bot-user", "type": "Bot", "email": None},
        )

    lookups = [
        GitHubUserLookup(github_id=9000000001, login="fixture-binh-old"),
        GitHubUserLookup(github_id=9000000001, login="fixture-binh-dup"),
        GitHubUserLookup(github_id=None, login="fixture-legacy"),
        GitHubUserLookup(github_id=None, login="FIXTURE-LEGACY"),
        GitHubUserLookup(github_id=9000000003, login="fixture-victim"),
        GitHubUserLookup(github_id=None, login="bad/login"),
        GitHubUserLookup(github_id=None, login=None),
    ]

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        batch = GitHubClient(token="ghp_secret", client=http_client).fetch_users(lookups)

    assert batch.partial is False
    assert seen_paths == ["/user/9000000001", "/users/fixture-legacy", "/user/9000000003"]
    assert batch.by_id[9000000001].login == "fixture-binh-new"
    assert batch.by_id[9000000001].email == "binh.public@example.test"
    assert batch.by_id[9000000001].is_bot is False
    assert batch.by_login["fixture-legacy"].login == "fixture-legacy-renamed"
    assert batch.by_login["fixture-legacy-renamed"].login == "fixture-legacy-renamed"
    assert batch.by_login["fixture-legacy"].database_id == 9000000002
    assert batch.by_login["fixture-legacy"].email is None
    assert 9000000003 not in batch.by_id
    assert "fixture-victim" not in batch.by_login


def test_fetch_users_caps_requests_and_marks_partial() -> None:
    seen_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_paths.append(request.url.path)
        uid = int(request.url.path.rsplit("/", 1)[1])
        return httpx.Response(200, json={"id": uid, "login": f"fixture-u{uid}", "type": "User"})

    lookups = [GitHubUserLookup(github_id=9000 + i) for i in range(MAX_USER_LOOKUPS + 5)]
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        batch = GitHubClient(client=http_client).fetch_users(lookups)

    assert len(seen_paths) == MAX_USER_LOOKUPS
    assert batch.partial is True


@pytest.mark.parametrize("status_code", [401, 403, 429])
def test_fetch_users_stops_early_on_auth_or_rate_limit_without_logging_pii(
    status_code: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(status_code, json={"message": "limit"})

    lookups = [
        GitHubUserLookup(github_id=None, login="fixture-secret-login"),
        GitHubUserLookup(github_id=9000000099, login="fixture-second"),
    ]
    with (
        caplog.at_level(logging.WARNING),
        httpx.Client(transport=httpx.MockTransport(handler)) as http_client,
    ):
        batch = GitHubClient(token="ghp_top_secret", client=http_client).fetch_users(lookups)

    assert calls == 1
    assert batch.partial is True
    assert batch.by_id == {}
    assert batch.by_login == {}
    assert "fixture-secret-login" not in caplog.text
    assert "ghp_top_secret" not in caplog.text


def test_fetch_users_handles_timeout_bad_json_and_non_dict_payload() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/user/1":
            raise httpx.ReadTimeout("timed out")
        if request.url.path == "/user/2":
            return httpx.Response(200, text="not-json")
        if request.url.path == "/user/3":
            return httpx.Response(200, json=["unexpected"])
        return httpx.Response(500)

    lookups = [GitHubUserLookup(github_id=i) for i in (1, 2, 3, 4)]
    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        batch = GitHubClient(client=http_client).fetch_users(lookups)

    assert batch.partial is True
    assert batch.by_id == {}
    assert batch.by_login == {}


def test_fetch_repo_metadata_handles_timeout_and_bad_json() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/commits"):
            raise httpx.ReadTimeout("timed out")
        if request.url.path.endswith("/pulls"):
            return httpx.Response(200, text="not-json")
        if request.url.path.endswith("/events"):
            return httpx.Response(200, json={"unexpected": "dict"})
        return httpx.Response(422)

    with httpx.Client(transport=httpx.MockTransport(handler)) as http_client:
        meta = GitHubClient(client=http_client).fetch_repo_metadata("acme", "shop", "abc123")

    assert meta.partial is True
    assert meta.commits == {}
    assert meta.pulls_by_merge_sha == {}
    assert meta.pushes_by_sha == {}
