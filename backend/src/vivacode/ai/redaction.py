"""Strip author names, emails and secrets from student code and transcripts before any prompt.

PBI-86: every prompt that carries student code or transcripts goes through here
first, so no name, email address or leaked secret reaches an AI provider (design
section 9, "Secrets"; section 15, "Data we collect").
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from vivacode.errors import redact_sensitive_text

_MIN_NAME_LENGTH = 3

_PEM_BLOCK_RE = re.compile(
    r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
)
_PEM_HEADER_RE = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_KNOWN_API_KEY_RE = re.compile(
    r"\b(?:"
    r"sk-[A-Za-z0-9_-]{16,}|"
    r"gsk_[A-Za-z0-9_-]{16,}|"
    r"AIza[0-9A-Za-z_-]{20,}|"
    r"AKIA[0-9A-Z]{16}|"
    r"xox[baprs]-[0-9A-Za-z-]{10,}"
    r")\b"
)
_API_KEY_KV_RE = re.compile(
    r"(?i)(\b[A-Za-z0-9_.-]{0,64}(?:api[_-]?key|access[_-]?key|private[_-]?key|"
    r"client[_-]?secret|signing[_-]?key)[A-Za-z0-9_.-]{0,64}\s{0,8}[=:]\s{0,8})"
    r"(?:\"[^\r\n\"]{1,1024}\"|'[^\r\n']{1,1024}'|[^\s,;\"'\r\n]{1,1024})"
)


def _name_pattern(names: Iterable[str]) -> re.Pattern[str] | None:
    """One case-insensitive, whole-word pattern matching any given name, longest first."""
    escaped = sorted(
        {re.escape(name.strip()) for name in names if len(name.strip()) >= _MIN_NAME_LENGTH},
        key=len,
        reverse=True,
    )
    if not escaped:
        return None
    return re.compile(r"\b(?:" + "|".join(escaped) + r")\b", re.IGNORECASE)


def redact_code_text(text: str, *, author_names: Iterable[str] = ()) -> str:
    """Mask emails, API keys, secrets, and known author names in student text."""
    redacted = _PEM_BLOCK_RE.sub("[REDACTED_PRIVATE_KEY]", text)
    redacted = _PEM_HEADER_RE.sub("[REDACTED_PRIVATE_KEY]", redacted)
    redacted = _KNOWN_API_KEY_RE.sub("[REDACTED_API_KEY]", redacted)
    redacted = _API_KEY_KV_RE.sub(r"\1[REDACTED]", redacted)
    redacted = redact_sensitive_text(redacted)
    pattern = _name_pattern(author_names)
    if pattern is not None:
        redacted = pattern.sub("the author", redacted)
    return redacted


def redact_source_content(content: str, *, author_names: Iterable[str] = ()) -> str:
    """Redact a full source file line-by-line while preserving exact line count."""
    names = list(author_names)
    return "\n".join(redact_code_text(line, author_names=names) for line in content.splitlines())


def redact_hotspot_payload(
    hotspots: list[Mapping[str, object]],
    *,
    author_names: Iterable[str] = (),
) -> list[dict[str, object]]:
    """Redact every code line of a hot-spot payload before it reaches an AI prompt.

    Each hotspot's numbered `lines` (or a plain `snippet`) is replaced with a
    redacted copy; every other field (file path, line numbers) is kept as is.
    """
    names = list(author_names)
    redacted: list[dict[str, object]] = []
    for hotspot in hotspots:
        updated = dict(hotspot)
        lines = updated.get("lines")
        if isinstance(lines, Mapping):
            updated["lines"] = {
                number: redact_code_text(str(line), author_names=names)
                for number, line in lines.items()
            }
        elif "snippet" in updated:
            updated["snippet"] = redact_code_text(str(updated["snippet"]), author_names=names)
        redacted.append(updated)
    return redacted
