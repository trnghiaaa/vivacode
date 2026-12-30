"""Pure-domain GitHub noreply email parsing and student matching (M4, PBI-30)."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from vivacode.analysis.github_api import (
    GitHubRepoMetadata,
    GitHubUserBatch,
    GitHubUserLookup,
)
from vivacode.analysis.integrity import GITHUB_BOT_LOGINS, LocalCommit

NOREPLY_DOMAIN_SUFFIX = "@users.noreply.github.com"
_GITHUB_LOGIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,37}[a-z0-9])?$")
# Capped because int() raises on more than 4,300 digits, which would fail the import.
_GITHUB_ID_RE = re.compile(r"^[0-9]{1,20}$")


@dataclass(frozen=True, slots=True)
class ParsedNoreplyEmail:
    """Parsed components of a GitHub noreply address."""

    email: str
    login: str
    github_id: int | None = None


@dataclass(frozen=True, slots=True)
class TeamMemberIdentity:
    """Minimal team member identity used for exact noreply matching."""

    user_id: uuid.UUID
    email: str
    github_login: str | None = None


def parse_github_noreply_email(email: str) -> ParsedNoreplyEmail | None:
    """Parse a valid `@users.noreply.github.com` address, or return `None`."""
    normalized = email.strip().lower()
    if not normalized.endswith(NOREPLY_DOMAIN_SUFFIX):
        return None
    local = normalized[: -len(NOREPLY_DOMAIN_SUFFIX)]
    if not local:
        return None

    github_id: int | None = None
    login = local
    if "+" in local:
        parts = local.split("+")
        if len(parts) != 2:
            return None
        id_part, login = parts
        if not _GITHUB_ID_RE.match(id_part):
            return None
        parsed_id = int(id_part)
        if parsed_id <= 0:
            return None
        github_id = parsed_id

    if login in GITHUB_BOT_LOGINS or login.endswith("[bot]"):
        return None
    if not _GITHUB_LOGIN_RE.match(login):
        return None

    return ParsedNoreplyEmail(email=normalized, login=login, github_id=github_id)


def _add_lookup(
    lookups: list[GitHubUserLookup],
    seen: set[tuple[str, int | str]],
    *,
    github_id: int | None,
    login: str,
) -> None:
    key: tuple[str, int | str] = ("id", github_id) if github_id is not None else ("login", login)
    if key in seen:
        return
    seen.add(key)
    lookups.append(GitHubUserLookup(github_id=github_id, login=login))


def _unique_user(uids: set[uuid.UUID] | None) -> uuid.UUID | None:
    if uids and len(uids) == 1:
        return next(iter(uids))
    return None


def resolve_noreply_emails(
    candidate_emails: Sequence[str],
    *,
    team_members: Sequence[TeamMemberIdentity],
    known_email_to_user: Mapping[str, uuid.UUID],
    commits: Sequence[LocalCommit] = (),
    github_meta: GitHubRepoMetadata | None = None,
    github_users: GitHubUserBatch | None = None,
) -> tuple[dict[str, uuid.UUID], list[GitHubUserLookup]]:
    """Match unmapped GitHub noreply emails using only exact, unambiguous signals.

    Stage 1 links commits sharing the same GitHub account (`author_id` or `author_login`)
    with already-mapped commit authors or `TeamMemberIdentity.github_login` (zero extra
    HTTP calls). Stage 2 matches still-unresolved noreply emails against fetched GitHub
    REST user profiles by public email or renamed handle. Never guesses from display names.

    Returns `(matched_email_to_user_id, unresolved_lookups)`.
    """
    member_ids = {member.user_id for member in team_members}
    effective_email_map: dict[str, uuid.UUID] = {
        member.email.strip().lower(): member.user_id for member in team_members
    }
    for raw_email, uid in known_email_to_user.items():
        if uid in member_ids:
            effective_email_map[raw_email.strip().lower()] = uid

    users_by_github_id: dict[int, set[uuid.UUID]] = defaultdict(set)
    users_by_github_login: dict[str, set[uuid.UUID]] = defaultdict(set)
    for member in team_members:
        if member.github_login and member.github_login.strip():
            users_by_github_login[member.github_login.strip().lower()].add(member.user_id)

    gh_commits = github_meta.commits if github_meta is not None else {}
    github_ids_by_login: dict[str, set[int]] = defaultdict(set)
    for info in gh_commits.values():
        if info.author_id is not None and info.author_login:
            github_ids_by_login[info.author_login.strip().lower()].add(info.author_id)

    commits_by_email: dict[str, list[LocalCommit]] = defaultdict(list)

    for commit in commits:
        email = commit.author_email.strip().lower()
        commits_by_email[email].append(commit)
        uid = effective_email_map.get(email)
        if uid is None:
            continue
        gh_info = gh_commits.get(commit.sha)
        if gh_info is None or gh_info.author_is_bot:
            continue
        if gh_info.author_id is not None:
            users_by_github_id[gh_info.author_id].add(uid)
        if gh_info.author_login:
            login = gh_info.author_login.strip().lower()
            if login and login not in GITHUB_BOT_LOGINS and not login.endswith("[bot]"):
                users_by_github_login[login].add(uid)

    matched: dict[str, uuid.UUID] = {}
    unresolved_lookups: list[GitHubUserLookup] = []
    seen_lookups: set[tuple[str, int | str]] = set()
    seen_emails: set[str] = set()

    for raw_email in candidate_emails:
        email = raw_email.strip().lower()
        if not email or email in seen_emails:
            continue
        seen_emails.add(email)
        if email in effective_email_map:
            continue

        parsed = parse_github_noreply_email(email)
        if parsed is None:
            continue

        observed_infos = [
            gh_commits[c.sha] for c in commits_by_email.get(email, ()) if c.sha in gh_commits
        ]
        if observed_infos:
            valid_infos = [
                info
                for info in observed_infos
                if not info.author_is_bot and (info.author_id is not None or info.author_login)
            ]
            if not valid_infos:
                # GitHub returned author=None or a bot for every commit under this address.
                continue

            resolved_ids = {info.author_id for info in valid_infos if info.author_id is not None}
            resolved_logins = {
                info.author_login.strip().lower()
                for info in valid_infos
                if info.author_login and info.author_login.strip()
            }
            if len(resolved_ids) > 1 or len(resolved_logins) > 1:
                continue

            resolved_id = next(iter(resolved_ids)) if resolved_ids else None
            resolved_login = next(iter(resolved_logins)) if resolved_logins else None
            if (
                parsed.github_id is not None
                and resolved_id is not None
                and resolved_id != parsed.github_id
            ):
                continue

            effective_id = resolved_id if resolved_id is not None else parsed.github_id
            effective_login = resolved_login or parsed.login
        else:
            effective_id = parsed.github_id
            effective_login = parsed.login

        # Stage 1: match directly via linked GitHub account ID, then login.
        if effective_id is not None and effective_id in users_by_github_id:
            uid = _unique_user(users_by_github_id[effective_id])
            if uid is not None:
                matched[email] = uid
            # Ambiguous ID mapping stops here so Stage 2 cannot guess.
            continue

        login_ids = github_ids_by_login.get(effective_login)
        if effective_id is not None and login_ids and effective_id not in login_ids:
            # GitHub shows this login under another account ID, so the address is not theirs.
            # Needed when the commit is missing from GitHub's capped list.
            continue

        if effective_login in users_by_github_login:
            uid = _unique_user(users_by_github_login[effective_login])
            if uid is not None:
                matched[email] = uid
            continue

        # Stage 2: match against fetched GitHub REST user profile (email or renamed handle).
        if github_users is not None:
            profile = (
                github_users.by_id.get(effective_id)
                if effective_id is not None
                else github_users.by_login.get(effective_login)
            )
            if profile is not None:
                if profile.is_bot:
                    continue
                if (
                    effective_id is not None
                    and profile.database_id is not None
                    and profile.database_id != effective_id
                ):
                    continue
                profile_login = profile.login.strip().lower()
                if profile_login in users_by_github_login:
                    uid = _unique_user(users_by_github_login[profile_login])
                    if uid is not None:
                        matched[email] = uid
                    continue
                if profile.email:
                    uid = effective_email_map.get(profile.email.strip().lower())
                    if uid is not None:
                        matched[email] = uid
                    continue

        _add_lookup(
            unresolved_lookups,
            seen_lookups,
            github_id=effective_id,
            login=effective_login,
        )

    return matched, unresolved_lookups
