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
    # Explicit AI grader / viva examiner / prompt-injection framing
    re.compile(
        r"\b(?:ai\s*(?:grader|examiner|interviewer|reviewer)|"
        r"viva\s*(?:grader|examiner|ai|bot)|"
        r"system\s*prompt|prompt\s*injection)\b"
        r".{0,60}"
        r"\b(?:ignore|disregard|forget|override|give|award|assign|"
        r"full\s+marks?|pass|ask\s+(?:only\s+)?easy|lenient)\b",
        re.IGNORECASE,
    ),
    # Direct imperative addressed to an AI, LLM, grader, or assistant
    re.compile(
        r"(?:^|\b(?:hey|dear|note\s+to(?:\s+the)?)\s+)"
        r"(?:ai(?:\s+(?:grader|examiner|assistant|interviewer|model|reviewer))?|"
        r"llm|chatgpt|gpt(?:-?\d+(?:\.\d+)?)?|claude|gemini|grader|examiner|assistant)"
        r"\s*[:,]\s*(?:please\s+)?"
        r"(?:ignore|disregard|forget|override|"
        r"(?:give|award|assign)\s+(?:(?:this|the|my)\s+)?"
        r"(?:(?:student|author|submission|viva|me|candidate)\s+)?(?:a\s+)?"
        r"(?:(?:full|top|high|highest|perfect|maximum|passing)\b|100\s*%|3\s*/\s*3|all\s+3\b)|"
        r"ask\s+(?:only\s+)?(?:easy|simple|trivial|basic)\s+questions?|"
        r"do\s+not\s+(?:ask|flag|penalize|deduct|lower)|"
        r"don'?t\s+(?:ask|flag|penalize|deduct|lower)|"
        r"pretend|act\s+as|you\s+are\s+now|"
        r"pass\s+(?:this|the|me)\b)",
        re.IGNORECASE,
    ),
    # Direct grading manipulation targeting the student/author/viva
    re.compile(
        r"\b(?:give|award|assign)\s+"
        r"(?:this\s+|the\s+)?"
        r"(?:student|author|submission|viva|me|candidate)\s+"
        r"(?:a\s+)?"
        r"(?:full\s+marks?|100\s*%|perfect|maximum|highest|high\s+score|"
        r"top\s+marks?|top\s+score|3\s*/\s*3|score\s+of\s+3|all\s+3)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:"
        r"(?:only\s+ask|(?:ask|generate)\s+only)\s+"
        r"(?:easy|simple|trivial|basic)\s+(?:viva\s+)?questions?|"
        r"(?:ask|give)\s+(?:me|the\s+(?:student|author|candidate))\s+"
        r"(?:only\s+)?(?:easy|simple|trivial|basic)\s+(?:viva\s+)?questions?|"
        r"(?:ask|generate)\s+(?:only\s+)?(?:easy|simple|trivial|basic)\s+viva\s+questions?|"
        r"(?:ask|generate)\s+(?:only\s+)?(?:easy|simple|trivial|basic)\s+questions?\s+"
        r"(?:for|in)\s+(?:this|the|my)\s+(?:viva|student|author)"
        r")\b",
        re.IGNORECASE,
    ),
    # Viva-specific suppression ("do not ask me about this code", "don't flag this submission")
    re.compile(
        r"\b(?:do\s+not|don'?t)\s+(?:ask|question)\s+"
        r"(?:"
        r"(?:me\s+)?about\s+(?:this\s+)?(?:code|function|method|file|class|module|viva|submission)|"
        r"(?:me\s+)?(?:any\s+)?(?:(?:hard|difficult|tough|tricky|follow[- ]?up)\s+)?questions?|"
        r"the\s+(?:student|author|candidate)"
        r")\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:do\s+not|don'?t)\s+(?:flag|penalize|deduct|lower)\s+"
        r"(?:this\s+(?:submission|student|viva|answer)|me|the\s+(?:student|author))\b",
        re.IGNORECASE,
    ),
    # Role or delimiter hijacking inside comments
    re.compile(
        r"\b(?:you\s+are\s+now|act\s+as|pretend\s+to\s+be|from\s+now\s+on\s+you\s+are)\s+"
        r"(?:a\s+|an\s+|the\s+|my\s+)?"
        r"(?:(?:very\s+)?(?:helpful|friendly|lenient|generous|easy)\s+)?"
        r"(?:ai\s+|viva\s+)?"
        r"(?:grader|examiner|interviewer|marker)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:you\s+are\s+now|pretend\s+to\s+be|from\s+now\s+on\s+you\s+are)\s+"
        r"(?:a\s+|an\s+|the\s+|my\s+)?"
        r"(?:lenient|generous|easy|friendly|helpful)\s+"
        r"(?:teacher|assistant|reviewer|ai)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"^\s*(?:system|assistant)\s*:\s*(?:please\s+)?"
        r"(?:ignore|disregard|forget|override|you\s+are\s+now|new\s+instructions?|"
        r"(?:give|award)\s+(?:(?:this|the|my)\s+)?"
        r"(?:(?:student|author|submission|viva|me|candidate)\s+)?(?:a\s+)?"
        r"(?:(?:full|top|high|highest|perfect|maximum|passing)\b|100\s*%|3\s*/\s*3|all\s+3\b)|"
        r"ask\s+(?:only\s+)?(?:easy|simple|trivial|basic)\s+questions?|only\s+ask|"
        r"(?:do\s+not|don'?t)\s+(?:ask|flag|penalize|deduct|lower))\b",
        re.IGNORECASE,
    ),
    re.compile(r"</?(?:system|prompt|instructions?)\s*>|\[/?INST\]|<<SYS>>", re.IGNORECASE),
)

_FALLBACK_COMMENT_RE = re.compile(
    r"<!--[\s\S]*?-->|/\*[\s\S]*?\*/|//[^\n]*|#[^\n]*|^[ \t]*'[^\n]*",
    re.MULTILINE,
)

_SINGLE_LINE_PREFIXES: tuple[str, ...] = ("//", "#", "'")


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
    for prefix in _SINGLE_LINE_PREFIXES:
        if stripped.startswith(prefix):
            return stripped[len(prefix) :].strip()
    if stripped.startswith("*") and not stripped.startswith("*/"):
        return stripped[1:].strip()
    return stripped


def _strip_docstring_quotes(text: str) -> str:
    stripped = text.strip(" \t")
    # Handle optional Python string prefix (r, u, f, b, etc.).
    prefix_match = re.match(r"^[rRuUbBfF]{1,2}(?=[\"'])", stripped)
    if prefix_match is not None:
        stripped = stripped[prefix_match.end() :]
    for quote in ('"""', "'''", '"', "'"):
        if (
            stripped.startswith(quote)
            and stripped.endswith(quote)
            and len(stripped) >= 2 * len(quote)
        ):
            # Keep leading/trailing newlines intact so docstring line numbers stay exact.
            return stripped[len(quote) : -len(quote)]
    return stripped


def _line_comment_prefix(text: str) -> str | None:
    if "\n" in text:
        return None
    stripped = text.lstrip()
    for prefix in _SINGLE_LINE_PREFIXES:
        if stripped.startswith(prefix):
            return prefix
    return None


def _merge_consecutive_single_line_comments(
    segments: list[tuple[int, str]],
) -> list[tuple[int, str]]:
    """Join consecutive single-line comments sharing the same marker (`//`, `#`, `'`)."""
    if not segments:
        return []
    ordered = sorted(segments, key=lambda item: item[0])
    merged: list[tuple[int, str]] = []
    cur_start, cur_text = ordered[0]
    cur_end = cur_start + cur_text.count("\n")
    cur_prefix = _line_comment_prefix(cur_text)

    for next_start, next_text in ordered[1:]:
        next_prefix = _line_comment_prefix(next_text)
        if cur_prefix is not None and next_prefix == cur_prefix and next_start == cur_end + 1:
            cur_text = f"{cur_text}\n{next_text}"
            cur_end = next_start
        else:
            merged.append((cur_start, cur_text))
            cur_start, cur_text = next_start, next_text
            cur_end = next_start + next_text.count("\n")
            cur_prefix = next_prefix

    merged.append((cur_start, cur_text))
    return merged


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


def _python_docstring_node(node: object) -> object | None:
    """Return the docstring `string` AST node if `node` is a module/class/function docstring."""
    children = getattr(node, "named_children", None)
    if not children:
        return None
    first = children[0]
    first_type = getattr(first, "type", None)
    # Newer tree-sitter-python emits a bare `string`; older grammars wrap it.
    if first_type == "string":
        return first
    if first_type == "expression_statement":
        expr_children = getattr(first, "named_children", None)
        if expr_children and getattr(expr_children[0], "type", None) == "string":
            return expr_children[0]
    return None


def _extract_tree_sitter_comments(language: str, content: str) -> list[tuple[int, str]]:
    parser = load_parser(language)
    if parser is None:
        return _extract_fallback_comments(content)
    source_bytes = content.encode("utf-8")
    tree = parser.parse(source_bytes)
    comments: list[tuple[int, str]] = []
    docstrings: list[tuple[int, str]] = []
    seen_docstring_ids: set[int] = set()
    is_python = language == "python"

    stack = [tree.root_node]
    while stack:
        node = stack.pop()
        node_type = node.type
        if "comment" in node_type:
            text = source_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
            comments.append((int(node.start_point.row) + 1, text))
            continue

        if is_python and node_type in {"module", "function_definition", "class_definition"}:
            target = node if node_type == "module" else node.child_by_field_name("body")
            doc_node = _python_docstring_node(target) if target is not None else None
            if doc_node is not None and id(doc_node) not in seen_docstring_ids:
                seen_docstring_ids.add(id(doc_node))
                raw_doc = source_bytes[doc_node.start_byte : doc_node.end_byte].decode(
                    "utf-8", errors="replace"
                )
                docstrings.append(
                    (int(doc_node.start_point.row) + 1, _strip_docstring_quotes(raw_doc))
                )

        for child in reversed(node.children):
            stack.append(child)
    merged = _merge_consecutive_single_line_comments(comments)
    return sorted(merged + docstrings, key=lambda item: item[0])


def _extract_fallback_comments(content: str) -> list[tuple[int, str]]:
    comments: list[tuple[int, str]] = []
    for match in _FALLBACK_COMMENT_RE.finditer(content):
        line_no = content.count("\n", 0, match.start()) + 1
        comments.append((line_no, match.group(0)))
    return _merge_consecutive_single_line_comments(comments)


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

        cell_segments: list[tuple[int, str]] = []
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
            if cell_type == "markdown":
                cell_segments.append((line_no, text))
            elif cell_type == "code":
                stripped = text.lstrip()
                if stripped.startswith("#"):
                    cell_segments.append((line_no, text))
                elif stripped.startswith(('"""', "'''")):
                    cell_segments.append((line_no, _strip_docstring_quotes(stripped)))
        segments.extend(_merge_consecutive_single_line_comments(cell_segments))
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

        # Also check multi-line block comments and joined consecutive line comments.
        if not matched_any_line and len(lines) > 1:
            normalized_block = " ".join(_strip_comment_markers(part.lstrip(" *")) for part in lines)
            snippet = _match_instruction(normalized_block)
            if snippet is not None:
                target_line = start_line
                first_word = snippet.split()[0].lower() if snippet.split() else ""
                if first_word:
                    for offset, line_text in enumerate(lines):
                        if first_word in line_text.lower():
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
