"""The fixture repos as the question generator and the validator see them.

Builds a fixture repo (backend/tests/fixtures/repos), runs the app's own import
and authorship analysis on it, and returns one student's hot spots and
validation context: the same data `student_sources()` reads from the database, with
names, emails and secrets removed the same way.
The hot spots are the ones `expected.yaml` says the picker must choose.
"""

from __future__ import annotations

import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache
from pathlib import Path
from typing import Any

BACKEND = Path(__file__).resolve().parents[1] / "backend"
sys.path[:0] = [str(BACKEND), str(BACKEND / "src")]

from tests.fixtures.build_repos import build_repo
from vivacode.ai.redaction import redact_hotspot_payload, redact_source_content
from vivacode.analysis.blame import analyze_checkout
from vivacode.analysis.clone import import_and_inspect_repo
from vivacode.analysis.comments import (
    CommentFlag,
    scan_files_for_instruction_comments,
)
from vivacode.questions.validator import (
    QuestionValidationContext,
    SourceFile,
)


@dataclass(frozen=True)
class StudentCode:
    hotspots: list[dict[str, Any]]
    context: QuestionValidationContext
    author_names: tuple[str, ...]
    comment_flags: tuple[CommentFlag, ...]

    def lines(self, file_path: str, start: int, end: int) -> str:
        """The code on these lines, for cases that quote it exactly."""
        return "\n".join(
            self.context.files[file_path].content.splitlines()[start - 1 : end]
        )


@cache
def student_code(fixture: str, student: str) -> StudentCode:
    with tempfile.TemporaryDirectory(
        prefix="vivacode-promptfoo-", ignore_cleanup_errors=True
    ) as folder:
        built = build_repo(fixture, Path(folder))
        with import_and_inspect_repo(
            url=f"https://github.com/vivacode-fixtures/{fixture}",
            commit_ref_kind="hash",
            commit_ref=built.commits[built.expected["assessed_commit"]],
            deadline=datetime.now(UTC),
            clone_source=built.path,
        ) as checkout:
            analysis = analyze_checkout(checkout)

    author_names = tuple(
        value for author in analysis.authors for value in (author.name, author.email)
    )
    files = {
        file.path: SourceFile(
            content=redact_source_content(file.content, author_names=author_names),
            line_emails=tuple(file.line_emails),
        )
        for file in analysis.files
    }
    units = {}
    for file in analysis.files:
        for unit in file.units:
            # expected.yaml calls a fallback block `path#block`, whatever its name.
            name = "block" if unit.kind == "block" else unit.name
            units.setdefault(f"{file.path}#{name}", (file, unit))

    hotspots = []
    for ref in built.expected["hotspots"][student]["required"]:
        file, unit = units[ref]
        lines = file.content.splitlines()
        hotspots.append(
            {
                "file_path": file.path,
                "name": unit.name,
                "start_line": unit.start_line,
                "end_line": unit.end_line,
                "lines": {
                    str(number): lines[number - 1]
                    for number in range(unit.start_line, unit.end_line + 1)
                },
            }
        )
    low_contribution = any(
        flag["type"] == "low_contribution" and flag.get("user") == student
        for flag in built.expected.get("analysis_flags") or []
    )
    return StudentCode(
        hotspots=redact_hotspot_payload(hotspots, author_names=author_names),
        context=QuestionValidationContext(
            files=files,
            student_emails=frozenset(built.expected["authors"][student]),
            claimed_ranges={},
            low_contribution=low_contribution,
        ),
        author_names=author_names,
        comment_flags=tuple(scan_files_for_instruction_comments(analysis.files)),
    )
