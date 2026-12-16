"""Exclude pattern matching, .vivaignore parsing, and LFS/binary file detection (M3, PBI-08)."""

from __future__ import annotations

import codecs
import re
from collections.abc import Sequence
from fnmatch import fnmatchcase
from functools import lru_cache

LFS_POINTER_HEADER = b"version https://git-lfs.github.com/spec/v1"
LFS_MAX_POINTER_BYTES = 1024
BINARY_SNIFF_BYTES = 8192


def _normalize_pattern(raw: str) -> str:
    cleaned = raw.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned.lstrip("/")


def _normalize_rel_path(rel_path: str) -> str:
    normalized = rel_path.strip().replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    return normalized.lstrip("/")


def parse_vivaignore(text: str) -> list[str]:
    """Parse a .vivaignore file into normalized, deduplicated patterns."""
    patterns: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        normalized = _normalize_pattern(stripped)
        if not normalized:
            continue
        if normalized not in seen:
            seen.add(normalized)
            patterns.append(normalized)
    return patterns


def compile_exclude_patterns(
    assignment_patterns: Sequence[str],
    team_patterns: Sequence[str],
    vivaignore_patterns: Sequence[str],
) -> tuple[str, ...]:
    """Combine assignment, team, and .vivaignore exclude patterns in order."""
    combined: list[str] = []
    seen: set[str] = set()
    for group in (assignment_patterns, team_patterns, vivaignore_patterns):
        for raw in group:
            stripped = raw.strip()
            if not stripped or stripped.startswith("#"):
                continue
            normalized = _normalize_pattern(stripped)
            if not normalized:
                continue
            if normalized not in seen:
                seen.add(normalized)
                combined.append(normalized)
    return tuple(combined)


@lru_cache(maxsize=512)
def _compile_glob_regex(pattern: str) -> re.Pattern[str]:
    """Compile a POSIX glob pattern supporting `**`, `*`, and `?` into a regex."""
    regex_parts: list[str] = ["^"]
    i = 0
    n = len(pattern)
    while i < n:
        ch = pattern[i]
        if ch == "*":
            if i + 1 < n and pattern[i + 1] == "*":
                has_leading_slash = i > 0 and pattern[i - 1] == "/"
                has_trailing_slash = i + 2 < n and pattern[i + 2] == "/"
                if has_trailing_slash and (i == 0 or has_leading_slash):
                    regex_parts.append("(?:.+/)?")
                    i += 3
                elif has_leading_slash and i + 2 == n:
                    regex_parts.append(".*")
                    i += 2
                else:
                    regex_parts.append(".*")
                    i += 2
            else:
                regex_parts.append("[^/]*")
                i += 1
        elif ch == "?":
            regex_parts.append("[^/]")
            i += 1
        else:
            regex_parts.append(re.escape(ch))
            i += 1
    regex_parts.append("$")
    return re.compile("".join(regex_parts))


def is_excluded(rel_path: str, patterns: Sequence[str]) -> bool:
    """Return True if a POSIX relative path matches any compiled exclude pattern."""
    normalized = _normalize_rel_path(rel_path)
    if not normalized:
        return False

    parts = normalized.split("/")
    dirs = parts[:-1]
    filename = parts[-1]

    for pattern in patterns:
        if pattern.endswith("/"):
            dir_pat = pattern.rstrip("/")
            if not dir_pat:
                continue
            if "/" not in dir_pat:
                if any(fnmatchcase(segment, dir_pat) for segment in dirs):
                    return True
            else:
                if normalized.startswith(dir_pat + "/") or (
                    _compile_glob_regex(dir_pat + "/**").fullmatch(normalized) is not None
                ):
                    return True
        elif "/" not in pattern and "**" not in pattern:
            if fnmatchcase(filename, pattern) or fnmatchcase(normalized, pattern):
                return True
        else:
            if _compile_glob_regex(pattern).fullmatch(normalized) is not None:
                return True

    return False


def is_lfs_pointer(head_bytes: bytes, file_size: int | None = None) -> bool:
    """Return True when the file head matches a Git LFS pointer specification."""
    if file_size is not None and file_size > LFS_MAX_POINTER_BYTES:
        return False
    if len(head_bytes) > LFS_MAX_POINTER_BYTES:
        return False
    has_header = head_bytes.startswith(LFS_POINTER_HEADER + b"\n") or head_bytes.startswith(
        LFS_POINTER_HEADER + b"\r\n"
    )
    return has_header and b"oid sha256:" in head_bytes


def is_binary_chunk(
    chunk: bytes,
    *,
    decoder: codecs.IncrementalDecoder | None = None,
    final: bool = True,
) -> bool:
    """Return True if a byte chunk contains NUL bytes or invalid UTF-8 sequences."""
    if b"\x00" in chunk:
        return True
    try:
        if decoder is None:
            chunk.decode("utf-8")
        else:
            decoder.decode(chunk, final=final)
    except UnicodeDecodeError:
        return True
    return False


def is_binary_content(file_bytes: bytes) -> bool:
    """Return True if `file_bytes` appears to be binary based on its first 8 KB."""
    head = file_bytes[:BINARY_SNIFF_BYTES]
    decoder = codecs.getincrementaldecoder("utf-8")()
    return is_binary_chunk(head, decoder=decoder, final=len(file_bytes) <= BINARY_SNIFF_BYTES)
