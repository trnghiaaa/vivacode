"""Language detection, tree-sitter parser loading, and file classification (M4, PBI-15)."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import PurePosixPath
from typing import Any, Literal

from tree_sitter_language_pack import get_parser

AnalysisMode = Literal["grammar", "html", "notebook", "non_function", "block"]

TESTED_LANGUAGES: frozenset[str] = frozenset({"java", "javascript"})

# Markup, stylesheets, docs, and config/data files appear in the authorship map
# with per-line blame and shares, without creating synthetic 30-line blocks.
NON_FUNCTION_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".cfg",
        ".conf",
        ".css",
        ".csv",
        ".dockerignore",
        ".editorconfig",
        ".env",
        ".gitattributes",
        ".gitignore",
        ".ini",
        ".json",
        ".jsonc",
        ".less",
        ".lock",
        ".markdown",
        ".md",
        ".properties",
        ".rst",
        ".sass",
        ".scss",
        ".svg",
        ".toml",
        ".tsv",
        ".txt",
        ".xml",
        ".yaml",
        ".yml",
    }
)

NON_FUNCTION_BASENAMES: frozenset[str] = frozenset(
    {
        ".dockerignore",
        ".editorconfig",
        ".gitattributes",
        ".gitignore",
        "license",
        "makefile",
        "readme",
    }
)

EXTENSION_TO_LANGUAGE: dict[str, str] = {
    ".java": "java",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".py": "python",
    ".pyi": "python",
    ".ts": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".tsx": "tsx",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
    ".cs": "c_sharp",
    ".go": "go",
    ".rs": "rust",
    ".rb": "ruby",
    ".php": "php",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".scala": "scala",
    ".dart": "dart",
    ".lua": "lua",
    ".sh": "bash",
    ".bash": "bash",
    ".zsh": "bash",
    ".sql": "sql",
    ".r": "r",
    ".ex": "elixir",
    ".exs": "elixir",
    ".hs": "haskell",
    ".pl": "perl",
    ".pm": "perl",
    ".zig": "zig",
    ".vue": "vue",
}

HTML_EXTENSIONS: frozenset[str] = frozenset({".html", ".htm"})
NOTEBOOK_EXTENSIONS: frozenset[str] = frozenset({".ipynb"})


@dataclass(frozen=True, slots=True)
class FileClassification:
    """How an analysed source file should be parsed for function units."""

    mode: AnalysisMode
    language: str
    best_effort: bool


@lru_cache(maxsize=64)
def load_parser(language: str) -> Any | None:
    """Load and cache a tree-sitter parser for `language`, returning None if unavailable."""
    try:
        return get_parser(language)  # type: ignore[arg-type]
    except Exception:
        return None


def classify_file(rel_path: str) -> FileClassification:
    """Classify a POSIX repository-relative path into its analysis mode and language."""
    pure = PurePosixPath(rel_path)
    ext = pure.suffix.lower()
    basename = pure.name.lower()

    if ext in HTML_EXTENSIONS:
        return FileClassification(mode="html", language="html", best_effort=False)

    if ext in NOTEBOOK_EXTENSIONS:
        return FileClassification(mode="notebook", language="python", best_effort=True)

    if ext in NON_FUNCTION_EXTENSIONS or (not ext and basename in NON_FUNCTION_BASENAMES):
        lang = ext.lstrip(".") or basename
        return FileClassification(mode="non_function", language=lang, best_effort=True)

    language = EXTENSION_TO_LANGUAGE.get(ext)
    if language is not None and load_parser(language) is not None:
        return FileClassification(
            mode="grammar",
            language=language,
            best_effort=language not in TESTED_LANGUAGES,
        )

    fallback_lang = ext.lstrip(".") or "unknown"
    return FileClassification(mode="block", language=fallback_lang, best_effort=True)
