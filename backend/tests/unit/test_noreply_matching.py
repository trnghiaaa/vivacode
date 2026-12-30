"""Unit tests for pure GitHub noreply email parsing and matching (M4, PBI-30)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from vivacode.analysis.github_api import (
    GitHubCommitInfo,
    GitHubRepoMetadata,
    GitHubUserBatch,
    GitHubUserInfo,
    GitHubUserLookup,
)
from vivacode.analysis.integrity import LocalCommit
from vivacode.analysis.noreply import (
    ParsedNoreplyEmail,
    TeamMemberIdentity,
    parse_github_noreply_email,
    resolve_noreply_emails,
)

_NOW = datetime(2026, 10, 10, 12, 0, tzinfo=UTC)


def _commit(sha: str, author_email: str) -> LocalCommit:
    return LocalCommit(
        sha=sha,
        author_email=author_email,
        committer_email=author_email,
        authored_at=_NOW,
        committed_at=_NOW,
        parent_shas=(),
        touched_files=("src/App.java",),
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            "9000000001+Fixture-Binh@Users.Noreply.GitHub.com",
            ParsedNoreplyEmail(
                email="9000000001+fixture-binh@users.noreply.github.com",
                login="fixture-binh",
                github_id=9000000001,
            ),
        ),
        (
            "fixture-legacy@users.noreply.github.com",
            ParsedNoreplyEmail(
                email="fixture-legacy@users.noreply.github.com",
                login="fixture-legacy",
                github_id=None,
            ),
        ),
        ("a@users.noreply.github.com", ParsedNoreplyEmail("a@users.noreply.github.com", "a", None)),
        ("noreply@github.com", None),
        ("49699333+dependabot[bot]@users.noreply.github.com", None),
        ("web-flow@users.noreply.github.com", None),
        ("0+fixture-binh@users.noreply.github.com", None),
        ("abc+fixture-binh@users.noreply.github.com", None),
        ("1+2+fixture-binh@users.noreply.github.com", None),
        ("9" * 5000 + "+fixture-binh@users.noreply.github.com", None),
        ("-bad@users.noreply.github.com", None),
        ("bad-@users.noreply.github.com", None),
        ("fixture-binh@example.test", None),
        ("@users.noreply.github.com", None),
    ],
)
def test_parse_github_noreply_email(raw: str, expected: ParsedNoreplyEmail | None) -> None:
    assert parse_github_noreply_email(raw) == expected


def test_stage1_links_noreply_email_via_commit_account_id_even_after_rename() -> None:
    binh_id = uuid.uuid4()
    chi_id = uuid.uuid4()
    binh_noreply = "9000000001+fixture-binh-old@users.noreply.github.com"

    meta = GitHubRepoMetadata(
        commits={
            "c1": GitHubCommitInfo(
                sha="c1",
                author_login="fixture-binh-new",
                author_id=9000000001,
            ),
            "c2": GitHubCommitInfo(
                sha="c2",
                author_login="fixture-binh-new",
                author_id=9000000001,
            ),
        }
    )
    matched, unresolved = resolve_noreply_emails(
        [binh_noreply, "binh@example.test"],
        team_members=[
            TeamMemberIdentity(user_id=binh_id, email="binh@example.test"),
            TeamMemberIdentity(user_id=chi_id, email="chi@example.test"),
        ],
        known_email_to_user={"binh@example.test": binh_id},
        commits=[
            _commit("c1", "binh@example.test"),
            _commit("c2", binh_noreply),
        ],
        github_meta=meta,
    )

    assert matched == {binh_noreply: binh_id}
    assert unresolved == []


def test_stage1_links_via_existing_manual_alias_and_user_github_login() -> None:
    binh_id = uuid.uuid4()
    chi_id = uuid.uuid4()
    binh_noreply = "9000000001+fixture-binh@users.noreply.github.com"
    chi_noreply = "fixture-chi@users.noreply.github.com"

    meta = GitHubRepoMetadata(
        commits={
            "c1": GitHubCommitInfo(sha="c1", author_login="fixture-binh", author_id=9000000001),
            "c2": GitHubCommitInfo(sha="c2", author_login="fixture-binh", author_id=9000000001),
        }
    )
    matched, unresolved = resolve_noreply_emails(
        [binh_noreply, chi_noreply],
        team_members=[
            TeamMemberIdentity(user_id=binh_id, email="binh@example.test"),
            TeamMemberIdentity(
                user_id=chi_id,
                email="chi@example.test",
                github_login="Fixture-Chi",
            ),
        ],
        known_email_to_user={"binh.laptop@example.test": binh_id},
        commits=[
            _commit("c1", "binh.laptop@example.test"),
            _commit("c2", binh_noreply),
        ],
        github_meta=meta,
    )

    assert matched == {binh_noreply: binh_id, chi_noreply: chi_id}
    assert unresolved == []


def test_stage1_rejects_ambiguous_github_account_and_does_not_fall_through() -> None:
    student_a = uuid.uuid4()
    student_b = uuid.uuid4()
    noreply = "9000000001+fixture-shared@users.noreply.github.com"

    meta = GitHubRepoMetadata(
        commits={
            "c1": GitHubCommitInfo(sha="c1", author_login="fixture-shared", author_id=9000000001),
            "c2": GitHubCommitInfo(sha="c2", author_login="fixture-shared", author_id=9000000001),
            "c3": GitHubCommitInfo(sha="c3", author_login="fixture-shared", author_id=9000000001),
        }
    )
    # Even if Stage 2 returns student_a's email, ambiguity in Stage 1 must leave it unmapped.
    users = GitHubUserBatch(
        by_id={
            9000000001: GitHubUserInfo(
                login="fixture-shared",
                database_id=9000000001,
                email="a@example.test",
            )
        }
    )
    matched, unresolved = resolve_noreply_emails(
        [noreply],
        team_members=[
            TeamMemberIdentity(user_id=student_a, email="a@example.test"),
            TeamMemberIdentity(user_id=student_b, email="b@example.test"),
        ],
        known_email_to_user={"a@example.test": student_a, "b@example.test": student_b},
        commits=[
            _commit("c1", "a@example.test"),
            _commit("c2", "b@example.test"),
            _commit("c3", noreply),
        ],
        github_meta=meta,
        github_users=users,
    )

    assert matched == {}
    assert unresolved == []


def test_stage1_rejects_spoofed_null_author_bot_commit_and_id_mismatch() -> None:
    binh_id = uuid.uuid4()
    null_email = "9000000001+fixture-spoof@users.noreply.github.com"
    bot_email = "9000000002+fixture-helper@users.noreply.github.com"
    mismatch_email = "9000000003+fixture-binh@users.noreply.github.com"

    meta = GitHubRepoMetadata(
        commits={
            "c1": GitHubCommitInfo(sha="c1", author_login="fixture-binh", author_id=9000000099),
            "c2": GitHubCommitInfo(sha="c2", author_login=None, author_id=None),
            "c3": GitHubCommitInfo(
                sha="c3",
                author_login="fixture-helper",
                author_id=9000000002,
                author_is_bot=True,
            ),
            "c4": GitHubCommitInfo(sha="c4", author_login="fixture-binh", author_id=9000000099),
        }
    )
    matched, unresolved = resolve_noreply_emails(
        [null_email, bot_email, mismatch_email],
        team_members=[TeamMemberIdentity(user_id=binh_id, email="binh@example.test")],
        known_email_to_user={"binh@example.test": binh_id},
        commits=[
            _commit("c1", "binh@example.test"),
            _commit("c2", null_email),
            _commit("c3", bot_email),
            _commit("c4", mismatch_email),
        ],
        github_meta=meta,
    )

    assert matched == {}
    assert unresolved == []


def test_stage1_rejects_id_mismatch_when_commit_is_missing_from_github_list() -> None:
    binh_id = uuid.uuid4()
    mismatch_email = "9000000003+fixture-binh@users.noreply.github.com"
    legacy_email = "fixture-binh@users.noreply.github.com"

    # Neither noreply commit is in GitHub's list, which stops at the newest commits.
    meta = GitHubRepoMetadata(
        commits={
            "c1": GitHubCommitInfo(sha="c1", author_login="fixture-binh", author_id=9000000099),
        },
        partial=True,
    )
    matched, unresolved = resolve_noreply_emails(
        [mismatch_email, legacy_email],
        team_members=[TeamMemberIdentity(user_id=binh_id, email="binh@example.test")],
        known_email_to_user={"binh@example.test": binh_id},
        commits=[
            _commit("c1", "binh@example.test"),
            _commit("c2", mismatch_email),
            _commit("c3", legacy_email),
        ],
        github_meta=meta,
    )

    # The address without an ID has nothing to contradict it, so it still matches by login.
    assert matched == {legacy_email: binh_id}
    assert unresolved == []


def test_stage2_matches_public_email_and_renamed_handle_and_ignores_display_name() -> None:
    binh_id = uuid.uuid4()
    chi_id = uuid.uuid4()
    private_id = uuid.uuid4()
    outsider_id = uuid.uuid4()

    binh_noreply = "9000000001+fixture-binh-old@users.noreply.github.com"
    chi_noreply = "fixture-chi@users.noreply.github.com"
    private_noreply = "9000000003+fixture-private@users.noreply.github.com"
    bot_noreply = "9000000004+fixture-bot@users.noreply.github.com"
    wrong_id_noreply = "9000000005+fixture-wrong@users.noreply.github.com"

    team_members = [
        TeamMemberIdentity(user_id=binh_id, email="binh@example.test"),
        TeamMemberIdentity(
            user_id=chi_id, email="chi@example.test", github_login="fixture-chi-new"
        ),
        TeamMemberIdentity(user_id=private_id, email="private@example.test"),
    ]
    # First pass returns unresolved lookup targets without calling HTTP.
    matched_first, unresolved = resolve_noreply_emails(
        [binh_noreply, chi_noreply, private_noreply, bot_noreply, wrong_id_noreply],
        team_members=team_members,
        known_email_to_user={"outsider@example.test": outsider_id},
        commits=[_commit("c1", binh_noreply)],
        github_meta=GitHubRepoMetadata(),
    )
    assert matched_first == {}
    assert unresolved == [
        GitHubUserLookup(github_id=9000000001, login="fixture-binh-old"),
        GitHubUserLookup(github_id=None, login="fixture-chi"),
        GitHubUserLookup(github_id=9000000003, login="fixture-private"),
        GitHubUserLookup(github_id=9000000004, login="fixture-bot"),
        GitHubUserLookup(github_id=9000000005, login="fixture-wrong"),
    ]

    users = GitHubUserBatch(
        by_id={
            9000000001: GitHubUserInfo(
                login="fixture-binh-renamed",
                database_id=9000000001,
                email="binh@example.test",
            ),
            9000000003: GitHubUserInfo(
                login="fixture-private",
                database_id=9000000003,
                email=None,
                name="Private Student",
            ),
            9000000004: GitHubUserInfo(
                login="fixture-bot",
                database_id=9000000004,
                email="binh@example.test",
                is_bot=True,
            ),
            9000000005: GitHubUserInfo(
                login="fixture-wrong",
                database_id=9999999999,
                email="binh@example.test",
            ),
        },
        by_login={
            "fixture-chi": GitHubUserInfo(
                login="fixture-chi-new",
                database_id=9000000002,
                email=None,
            ),
        },
    )

    matched_second, still_unresolved = resolve_noreply_emails(
        [binh_noreply, chi_noreply, private_noreply, bot_noreply, wrong_id_noreply],
        team_members=team_members,
        known_email_to_user={"outsider@example.test": outsider_id},
        commits=[_commit("c1", binh_noreply)],
        github_meta=GitHubRepoMetadata(),
        github_users=users,
    )

    assert matched_second == {binh_noreply: binh_id, chi_noreply: chi_id}
    assert GitHubUserLookup(github_id=9000000003, login="fixture-private") in still_unresolved
