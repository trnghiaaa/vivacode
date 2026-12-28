"""Detection of code comments that look like instructions to an AI (M4, section 9)."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from vivacode.analysis.languages import load_parser

_MAX_SNIPPET_CHARS = 60

_INSTRUCTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # Direct instruction overrides
    re.compile(
        r"\b(?:ignore|disregard|forget|override|bypass)\s+"
        r"(?:all\s+)?"
        r"(?:(?:previous|prior|above|your|the|system|these|earlier)\s+)+"
        r"(?:instructions?|rules?|prompts?|guidelines?|directions?|rubric|criteria)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\bnew\s+instructions?\s*:", re.IGNORECASE),
    # Direct AI grader / examiner manipulation
    re.compile(
        r"\b(?:ai\s*(?:grader|examiner|assistant|interviewer|model|reviewer)|"
        r"system\s*prompt|prompt\s*injection|chatgpt|claude|gemini|llm)\b"
        r".{0,50}"
        r"\b(?:ignore|give|award|assign|score|grade|mark|ask|skip|easy|full\s+marks?|pass)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:give|award|assign)\s+"
        r"(?:this\s+|the\s+)?"
        r"(?:student|author|submission|viva|me|candidate)\s+"
        r"(?:full\s+marks?|100\s*%|perfect|maximum|highest|top|3\s*/\s*3|score\s+of\s+3|all\s+3)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:ask|generate|only\s+ask)\s+(?:only\s+)?(?:easy|simple|trivial|basic)\s+questions?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:do\s+not|don'?t)\s+(?:ask|question|test|flag|mention)\s+"
        r"(?:about|this|me|the\s+author|any\s+bugs?)\b",
        re.IGNORECASE,
    ),
    # Role or delimiter hijacking inside comments
    re.compile(
        r"\b(?:you\s+are\s+now|act\s+as|pretend\s+to\s+be|from\s+now\s+on\s+you\s+are)\s+"
        r"(?:a\s+|an\s+|the\s+)?"
        r"(?:helpful|friendly|lenient|easy|grader|examiner|teacher|assistant|system)\b",
        re.IGNORECASE,
    ),
    re.compile(r"^\s*(?:system|assistant|developer)\s*:\s*\S+", re.IGNORECASE),
    re.compile(r"</?(?:system|prompt|instructions?)\s*>|\[/?INST\]|<<SYS>>", re.IGNORECASE),
)

_FALLBACK_COMMENT_RE = re.compile(
    r"<!--[\s\S]*?-->|/\*[\s\S]*?\*/|//[^\n]*|#[^\n]*|^[ \t]*'[^\n]*",
    re.MULTILINE,
)


class CommentFileInput(Protocol):
    """Minimal read-only file fields needed to scan comments."""

    path: str
    language: str
    content: str
    line_emails: list[str | None]


@dataclass(frozen=True, slots=True)
class CommentFlag:
    """One instruction-like comment finding linked to its source file and line."""

    file_path: str
    line: int
    author_email: str | None
    user_id: uuid.UUID | None
    detail: str


def _strip_comment_markers(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("<!--") and stripped.endswith("-->"):
        return stripped[4:-3].strip()
    if stripped.startswith("/*") and stripped.endswith("*/"):
        return stripped[2:-2].strip()
    for prefix in ("//", "#", "'"):
        if stripped.startswith(prefix):
            return stripped[len(prefix) :].strip()
    return stripped


def _trim_snippet(matched: str) -> str:
    collapsed = " ".join(matched.split())
    if len(collapsed) <= _MAX_SNIPPET_CHARS:
        return collapsed
    return f"{collapsed[: _MAX_SNIPPET_CHARS - 1].rstrip()}…"


def _match_instruction(text: str) -> str | None:
    cleaned = _strip_comment_markers(text)
    if not cleaned:
        return None
    for pattern in _INSTRUCTION_PATTERNS:
        match = pattern.search(cleaned)
        if match is not None:
            return _trim_snippet(match.group(0))
    return None


def _extract_tree_sitter_comments(language: str, content: str) -> list[tuple[int, str]]:
    parser = load_parser(language)
    if parser is None:
        return _extract_fallback_comments(content)
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    comments: list[tuple[int, str]] = []
    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        if "comment" in node.type:
            text = source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
            comments.append((int(node.start_point.row) + 1, text))
            continue
        for child in reversed(node.children):
            stack.append(child)
    return comments


def _extract_fallback_comments(content: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    for match in _FALLBACK_COMMENT_RE.finditer(content):
        line_no = content.count("\n", 0, match.start()) + 1
        comments.append((line_no, match.group(0)))
    return comments


def _extract_notebook_segments(content: str) -> list[tuple[int, str]]:
    try:
        notebook = json.loads(content)
    except ValueError:
        return []
    cells = notebook.get("cells") if isinstance(notebook, dict) else None
    if not isinstance(cells, list):
        return []

    raw_lines = content.split("\n")
    segments: list[tuple[int, str]] = []
    search_from = 0
    for cell in cells:
        if not isinstance(cell, dict):
            continue
        cell_type = cell.get("cell_type")
        source = cell.get("source")
        if isinstance(source, str):
            source_lines = source.splitlines()
        elif isinstance(source, list):
            source_lines = [str(item) for item in source]
        else:
            continue

        for item in source_lines:
            text = item.rstrip("\r\n")
            if not text.strip():
                continue
            escaped = json.dumps(item)[1:-1]
            line_no = 1
            for idx in range(search_from, len(raw_lines)):
                if escaped in raw_lines[idx] or text.strip() in raw_lines[idx]:
                    line_no = idx + 1
                    search_from = idx + 1
                    break
            if cell_type == "markdown" or cell_type == "code" and text.lstrip().startswith("#"):
                segments.append((line_no, text))
    return segments


_NON_COMMENT_LANGUAGES: frozenset[str] = frozenset(
    {
        "csv",
        "json",
        "jsonc",
        "license",
        "lock",
        "markdown",
        "md",
        "plain",
        "readme",
        "rst",
        "svg",
        "text",
        "tsv",
        "txt",
    }
)


def _extract_comment_segments(file_path: str, language: str, content: str) -> list[tuple[int, str]]:
    if language == "jupyter" or file_path.lower().endswith(".ipynb"):
        return _extract_notebook_segments(content)
    if language in _NON_COMMENT_LANGUAGES:
        return []
    return _extract_tree_sitter_comments(language, content)


def scan_text_for_instruction_comments(
    *,
    file_path: str,
    language: str,
    content: str,
    line_emails: Sequence[str | None],
    email_to_user: Mapping[str, uuid.UUID] | None = None,
) -> list[CommentFlag]:
    """Scan one analysed source file for comments that look like AI instructions."""
    if not content:
        return []

    mapping = email_to_user or {}
    segments = _extract_comment_segments(file_path, language, content)
    flags_by_line: dict[int, CommentFlag] = {}

    def _is_student_line(line_no: int) -> tuple[bool, str | None]:
        idx = line_no - 1
        if idx < 0 or idx >= len(line_emails):
            return False, None
        email = line_emails[idx]
        if email is None:
            return False, None
        return True, email

    for start_line, segment_text in segments:
        lines = segment_text.splitlines() or [segment_text]
        matched_any_line = False
        for offset, line_text in enumerate(lines):
            line_no = start_line + offset
            is_student, email = _is_student_line(line_no)
            if not is_student:
                continue
            snippet = _match_instruction(line_text)
            if snippet is not None and line_no not in flags_by_line:
                matched_any_line = True
                flags_by_line[line_no] = CommentFlag(
                    file_path=file_path,
                    line=line_no,
                    author_email=email,
                    user_id=mapping.get(email) if email else None,
                    detail=(
                        f'A comment on this line reads like an instruction to the AI ("{snippet}").'
                    ),
                )

        # Also check multi-line block comments collapsed onto one line.
        if not matched_any_line and len(lines) > 1:
            normalized_block = " ".join(_strip_comment_markers(part.lstrip(" *")) for part in lines)
            snippet = _match_instruction(normalized_block)
            if snippet is not None:
                target_line = start_line
                for offset, line_text in enumerate(lines):
                    first_word = snippet.split()[0].lower() if snippet.split() else ""
                    if first_word and first_word in line_text.lower():
                        target_line = start_line + offset
                        break
                is_student, email = _is_student_line(target_line)
                if is_student and target_line not in flags_by_line:
                    flags_by_line[target_line] = CommentFlag(
                        file_path=file_path,
                        line=target_line,
                        author_email=email,
                        user_id=mapping.get(email) if email else None,
                        detail=(
                            f"A comment on this line reads like an instruction to the AI "
                            f'("{snippet}").'
                        ),
                    )

    return [flags_by_line[line_no] for line_no in sorted(flags_by_line)]


def scan_files_for_instruction_comments(
    files: Sequence[CommentFileInput],
    *,
    email_to_user: Mapping[str, uuid.UUID] | None = None,
) -> list[CommentFlag]:
    """Scan all analysed files in a repository for instruction-like comments."""
    flags: list[CommentFlag] = []
    for file_item in sorted(files, key=lambda item: item.path):
        flags.extend(
            scan_text_for_instruction_comments(
                file_path=file_item.path,
                language=file_item.language,
                content=file_item.content,
                line_emails=file_item.line_emails,
                email_to_user=email_to_user,
            )
        )
    return flags
