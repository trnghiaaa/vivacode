"""Git blame authorship extraction, template exclusion, and share calculation (M4, PBI-15)."""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any

from vivacode.analysis.clone import ImportAnalysisError, ImportCheckout, SkipReason, _run_git
from vivacode.analysis.functions import ExtractedUnit, extract_units, normalize_source_lines

OWNERSHIP_THRESHOLD = Decimal("0.6000")
_SHARE_QUANT = Decimal("0.0001")
_ZERO_SHARE = Decimal("0.0000")

MAP_SKIP_REASONS: frozenset[SkipReason] = frozenset({"lfs", "submodule", "binary", "too_large"})


@dataclass(frozen=True, slots=True)
class AnalysedFile:
    """An analysed source file with normalized text, per-line emails, and extracted units."""

    path: str
    language: str
    best_effort: bool
    line_count: int
    content: str
    line_emails: list[str | None]
    units: list[ExtractedUnit]


@dataclass(frozen=True, slots=True)
class SkippedMapFile:
    """A skipped file shown on the authorship map (never used for hot spots)."""

    path: str
    reason: SkipReason


@dataclass(frozen=True, slots=True)
class DiscoveredAuthor:
    """A Git author identity aggregated across the assessed commit's history."""

    email: str
    name: str
    commits: int
    lines: int


@dataclass(frozen=True, slots=True)
class CheckoutAnalysis:
    """Complete authorship mapping result produced from an ImportCheckout."""

    files: list[AnalysedFile]
    skipped_files: list[SkippedMapFile]
    authors: list[DiscoveredAuthor]
    blame_seconds: float = 0.0
    extract_seconds: float = 0.0


def read_template_commits(repo_dir: Path, template_commit_sha: str | None) -> set[str]:
    """Return every commit SHA reachable from `template_commit_sha` (inclusive)."""
    if not template_commit_sha:
        return set()
    proc = _run_git(["rev-list", template_commit_sha], cwd=repo_dir)
    if proc.returncode != 0:
        raise ImportAnalysisError(
            "Could not inspect starter template commits.",
            technical_detail="template_rev_list_failed",
        )
    return {line.strip().lower() for line in proc.stdout.splitlines() if line.strip()}


def parse_blame_porcelain(
    stdout: str,
    *,
    template_commits: set[str] | None = None,
) -> tuple[list[str | None], dict[str, str]]:
    """Parse `git blame --line-porcelain` output into per-line emails and author names.

    Lines belonging to any commit in `template_commits` get `None` (belong to nobody).
    """
    excluded = template_commits or set()
    line_emails: list[str | None] = []
    names_by_email: dict[str, str] = {}
    commit_authors: dict[str, tuple[str, str]] = {}

    current_sha = ""
    current_name = ""
    current_email = ""

    for raw_line in stdout.split("\n"):
        if not raw_line and not current_sha:
            continue
        if raw_line.startswith("\t"):
            if current_sha and current_sha in excluded:
                line_emails.append(None)
            elif current_email:
                line_emails.append(current_email)
                if current_email not in names_by_email and current_name:
                    names_by_email[current_email] = current_name
            else:
                line_emails.append(None)
            current_sha = ""
            current_name = ""
            current_email = ""
            continue

        if not current_sha:
            first_token = raw_line.split(" ", 1)[0].lstrip("^").lower()
            current_sha = first_token
            cached = commit_authors.get(current_sha)
            if cached is not None:
                current_name, current_email = cached
            continue

        if raw_line.startswith("author "):
            current_name = raw_line[len("author ") :].strip()
            if current_sha:
                commit_authors[current_sha] = (current_name, current_email)
        elif raw_line.startswith("author-mail "):
            mail = raw_line[len("author-mail ") :].strip()
            if mail.startswith("<") and mail.endswith(">"):
                mail = mail[1:-1]
            current_email = mail.strip().lower()
            if current_sha:
                commit_authors[current_sha] = (current_name, current_email)

    return line_emails, names_by_email


def blame_file(
    repo_dir: Path,
    commit_sha: str,
    rel_path: str,
    *,
    template_commits: set[str],
    expected_lines: int,
) -> tuple[list[str | None], dict[str, str]]:
    """Run `git blame -w -M -C --line-porcelain` for one file and validate line count."""
    if expected_lines == 0:
        return [], {}
    proc = _run_git(
        ["blame", "-w", "-M", "-C", "--line-porcelain", commit_sha, "--", rel_path],
        cwd=repo_dir,
        timeout=60,
    )
    if proc.returncode != 0:
        raise ImportAnalysisError(
            "Could not run Git authorship analysis on this repository.",
            technical_detail="git_blame_failed",
        )
    line_emails, names_by_email = parse_blame_porcelain(
        proc.stdout,
        template_commits=template_commits,
    )
    if len(line_emails) != expected_lines:
        raise ImportAnalysisError(
            "Could not align Git authorship data with source file lines.",
            technical_detail="git_blame_line_mismatch",
        )
    return line_emails, names_by_email


def read_commit_author_counts(
    repo_dir: Path,
    commit_sha: str,
    *,
    template_commits: set[str],
) -> dict[str, tuple[str, int]]:
    """Count non-template commits per lowercased author email at `commit_sha`."""
    proc = _run_git(["log", "--format=%H%x00%ae%x00%an", commit_sha], cwd=repo_dir, timeout=60)
    if proc.returncode != 0:
        raise ImportAnalysisError(
            "Could not read Git commit history for this repository.",
            technical_detail="git_log_failed",
        )

    counts: dict[str, int] = {}
    latest_names: dict[str, str] = {}
    for line in proc.stdout.split("\n"):
        if not line:
            continue
        parts = line.split("\x00", 2)
        if len(parts) != 3:
            continue
        sha, raw_email, raw_name = parts
        if sha.strip().lower() in template_commits:
            continue
        email = raw_email.strip().lower()
        if not email:
            continue
        counts[email] = counts.get(email, 0) + 1
        if email not in latest_names and raw_name.strip():
            latest_names[email] = raw_name.strip()

    return {email: (latest_names.get(email, email), count) for email, count in counts.items()}


def encode_line_emails(line_emails: Sequence[str | None]) -> dict[str, Any]:
    """Encode per-line emails into a compact JSONB-friendly table + index list."""
    unique_emails = sorted({email for email in line_emails if email is not None})
    index_by_email = {email: idx for idx, email in enumerate(unique_emails)}
    indices = [index_by_email[email] if email is not None else None for email in line_emails]
    return {"emails": unique_emails, "lines": indices}


def decode_line_emails(blob: Mapping[str, Any] | None) -> list[str | None]:
    """Decode compact `RepositoryFile.line_emails` JSONB back into per-line emails."""
    if not blob:
        return []
    raw_emails = blob.get("emails")
    raw_lines = blob.get("lines")
    if not isinstance(raw_emails, list) or not isinstance(raw_lines, list):
        return []
    emails = [str(item) for item in raw_emails]
    result: list[str | None] = []
    for entry in raw_lines:
        if isinstance(entry, int) and 0 <= entry < len(emails):
            result.append(emails[entry])
        else:
            result.append(None)
    return result


def compute_unit_shares(
    start_line: int,
    end_line: int,
    line_emails: Sequence[str | None],
    email_to_user: Mapping[str, uuid.UUID],
) -> list[tuple[uuid.UUID, int, Decimal]]:
    """Compute `(user_id, lines, share)` rows for one FunctionUnit over non-template lines."""
    if start_line < 1 or end_line < start_line:
        return []
    segment = line_emails[start_line - 1 : end_line]
    countable = sum(1 for email in segment if email is not None)
    if countable == 0:
        return []

    user_counts: Counter[uuid.UUID] = Counter()
    for email in segment:
        if email is None:
            continue
        user_id = email_to_user.get(email)
        if user_id is not None:
            user_counts[user_id] += 1

    countable_dec = Decimal(countable)
    shares: list[tuple[uuid.UUID, int, Decimal]] = []
    for user_id, line_count in user_counts.most_common():
        raw_share = (Decimal(line_count) / countable_dec).quantize(
            _SHARE_QUANT,
            rounding=ROUND_HALF_UP,
        )
        bounded_share = min(Decimal("1.0000"), max(_ZERO_SHARE, raw_share))
        shares.append((user_id, line_count, bounded_share))
    return shares


def analyze_checkout(checkout: ImportCheckout) -> CheckoutAnalysis:
    """Run git blame, function extraction, and author aggregation on a live ImportCheckout."""
    blame_seconds = 0.0
    extract_seconds = 0.0

    blame_started = time.perf_counter()
    template_commits = read_template_commits(checkout.path, checkout.template_commit_sha)
    commit_authors = read_commit_author_counts(
        checkout.path,
        checkout.commit_sha,
        template_commits=template_commits,
    )
    blame_seconds += time.perf_counter() - blame_started

    analysed_files: list[AnalysedFile] = []
    line_counts_by_email: Counter[str] = Counter()
    blame_names_by_email: dict[str, str] = {}

    for source_file in checkout.source_files:
        disk_path = checkout.path / source_file.path
        raw_text = disk_path.read_text(encoding="utf-8", errors="replace")
        normalized_text, lines = normalize_source_lines(raw_text)

        file_blame_started = time.perf_counter()
        line_emails, file_blame_names = blame_file(
            checkout.path,
            checkout.commit_sha,
            source_file.path,
            template_commits=template_commits,
            expected_lines=len(lines),
        )
        blame_seconds += time.perf_counter() - file_blame_started
        for email in line_emails:
            if email is not None:
                line_counts_by_email[email] += 1
        for email, name in file_blame_names.items():
            blame_names_by_email.setdefault(email, name)

        extract_started = time.perf_counter()
        classification, units = extract_units(source_file.path, normalized_text)
        extract_seconds += time.perf_counter() - extract_started
        analysed_files.append(
            AnalysedFile(
                path=source_file.path,
                language=classification.language,
                best_effort=classification.best_effort,
                line_count=len(lines),
                content=normalized_text,
                line_emails=line_emails,
                units=units,
            )
        )

    skipped_map_files = [
        SkippedMapFile(path=skipped.path, reason=skipped.reason)
        for skipped in checkout.skipped_files
        if skipped.reason in MAP_SKIP_REASONS
    ]

    all_emails = set(commit_authors.keys()) | set(line_counts_by_email.keys())
    discovered_authors: list[DiscoveredAuthor] = []
    for email in sorted(all_emails):
        commit_name, commit_count = commit_authors.get(email, ("", 0))
        resolved_name = commit_name or blame_names_by_email.get(email) or email
        discovered_authors.append(
            DiscoveredAuthor(
                email=email,
                name=resolved_name,
                commits=commit_count,
                lines=line_counts_by_email.get(email, 0),
            )
        )
    discovered_authors.sort(key=lambda a: (-a.lines, -a.commits, a.email))

    return CheckoutAnalysis(
        files=analysed_files,
        skipped_files=skipped_map_files,
        authors=discovered_authors,
        blame_seconds=blame_seconds,
        extract_seconds=extract_seconds,
    )
