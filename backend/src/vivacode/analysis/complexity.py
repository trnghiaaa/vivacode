"""Cyclomatic complexity, single-pass churn, late-commit detection, and static filters (M5)."""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

import lizard

from vivacode.analysis.blame import CheckoutAnalysis
from vivacode.analysis.clone import ImportAnalysisError, ImportCheckout, _run_git
from vivacode.analysis.functions import ExtractedUnit

logger = logging.getLogger(__name__)

MIN_HOTSPOT_LINES = 5
CHURN_GIT_TIMEOUT_SECONDS = 60
LATE_COMMIT_GIT_TIMEOUT_SECONDS = 30
LATE_COMMIT_WINDOW = timedelta(hours=48)
LATE_LARGE_COMMIT_MIN_LINES = 100

_TEST_DIR_SEGMENTS: frozenset[str] = frozenset({"test", "tests", "__tests__", "spec", "specs"})
_TEST_FILE_RE = re.compile(
    r"^(?:test_.*|.*(?:_test|_spec|\.test|\.spec)\.[^.]+|.*(?:Test|Tests|Spec|Specs)\.[^.]+)$"
)
_GETTER_NAME_RE = re.compile(r"^(?:get|is)[A-Z_][A-Za-z0-9_]*$")
_SIMPLE_RETURN_RE = re.compile(
    r"^return\s+(?:this\.)?[A-Za-z_][A-Za-z0-9_]*(?:\.(?:size|length)\(\)|\.length)?;?$"
)
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")

_LIZARD_EXTENSIONS: dict[str, str] = {
    "c": ".c",
    "c_sharp": ".cs",
    "cpp": ".cpp",
    "erlang": ".erl",
    "fortran": ".f90",
    "gdscript": ".gd",
    "go": ".go",
    "java": ".java",
    "javascript": ".js",
    "kotlin": ".kt",
    "lua": ".lua",
    "objective_c": ".m",
    "perl": ".pl",
    "php": ".php",
    "python": ".py",
    "ruby": ".rb",
    "rust": ".rs",
    "scala": ".scala",
    "solidity": ".sol",
    "swift": ".swift",
    "tsx": ".tsx",
    "typescript": ".ts",
    "zig": ".zig",
}


UnitKey = tuple[str, str, int, int]


@dataclass(frozen=True, slots=True)
class UnitMetrics:
    """Computed complexity, churn, and late-commit metrics for one FunctionUnit."""

    complexity: int | None
    churn: int
    late_commit: bool


@dataclass(slots=True)
class MetricsTimings:
    """Elapsed seconds and fallback status for `measure_checkout_metrics()`."""

    complexity_seconds: float = 0.0
    history_seconds: float = 0.0
    history_skipped: bool = False


def unit_key(unit: ExtractedUnit) -> UnitKey:
    """Return the stable `(file_path, name, start_line, end_line)` key for an ExtractedUnit."""
    return (unit.file_path, unit.name, unit.start_line, unit.end_line)


def is_test_file(rel_path: str) -> bool:
    """Return True when `rel_path` has a whole test directory segment or test filename."""
    parts = [part for part in rel_path.replace("\\", "/").split("/") if part]
    if not parts:
        return False
    if any(segment.lower() in _TEST_DIR_SEGMENTS for segment in parts[:-1]):
        return True
    return bool(_TEST_FILE_RE.match(parts[-1]))


def is_simple_getter(unit: ExtractedUnit, source_lines: Sequence[str]) -> bool:
    """Return True for zero-argument single-return accessor functions (e.g. `getId()`)."""
    if unit.kind != "function":
        return False
    if unit.start_line < 1 or unit.end_line > len(source_lines):
        return False
    body = source_lines[unit.start_line - 1 : unit.end_line]
    if len(body) < 2 or len(body) > 5:
        return False
    signature = body[0].strip()
    if "()" not in signature:
        return False
    if not _GETTER_NAME_RE.match(unit.name) and not signature.startswith("get "):
        return False
    inner = [line.strip() for line in body[1:-1] if line.strip() and line.strip() not in {"{", "}"}]
    return len(inner) == 1 and bool(_SIMPLE_RETURN_RE.match(inner[0]))


def is_statically_eligible(unit: ExtractedUnit, source_lines: Sequence[str]) -> bool:
    """Return True if a unit passes M5 static filters (non-test, >=5 lines, not simple getter)."""
    if is_test_file(unit.file_path):
        return False
    if (unit.end_line - unit.start_line + 1) < MIN_HOTSPOT_LINES:
        return False
    return not is_simple_getter(unit, source_lines)


def _match_lizard_complexity(
    unit: ExtractedUnit,
    lizard_functions: Sequence[object],
    *,
    line_offset: int = 0,
) -> int | None:
    best_score: tuple[int, int] | None = None
    best_cc: int | None = None
    for fn in lizard_functions:
        fn_start = int(getattr(fn, "start_line", 0)) + line_offset
        fn_end = int(getattr(fn, "end_line", 0)) + line_offset
        overlap = min(unit.end_line, fn_end) - max(unit.start_line, fn_start) + 1
        if overlap <= 0:
            continue
        fn_name = str(getattr(fn, "name", ""))
        name_match = int(
            fn_name == unit.name
            or fn_name.endswith(f"::{unit.name}")
            or fn_name.endswith(f".{unit.name}")
        )
        score = (name_match, overlap)
        if best_score is None or score > best_score:
            best_score = score
            cc = int(getattr(fn, "cyclomatic_complexity", 0))
            best_cc = max(1, cc)
    return best_cc


def measure_file_complexity(
    *,
    file_path: str,
    content: str,
    source_lines: Sequence[str],
    units: Sequence[ExtractedUnit],
) -> dict[UnitKey, int | None]:
    """Compute lizard cyclomatic complexity per eligible `function` unit in one file."""
    results: dict[UnitKey, int | None] = {}
    if not units:
        return results

    is_html = PurePosixPath(file_path).suffix.lower() in {".html", ".htm"}
    if is_html:
        for unit in units:
            if unit.kind != "function" or unit.language not in _LIZARD_EXTENSIONS:
                results[unit_key(unit)] = None
                continue
            ext = _LIZARD_EXTENSIONS[unit.language]
            snippet = "\n".join(source_lines[unit.start_line - 1 : unit.end_line])
            try:
                analysis = lizard.analyze_file.analyze_source_code(f"inline{ext}", snippet)
                results[unit_key(unit)] = _match_lizard_complexity(
                    unit,
                    analysis.function_list,
                    line_offset=unit.start_line - 1,
                )
            except Exception:
                logger.warning("Lizard complexity failed for %s:%s", file_path, unit.name)
                results[unit_key(unit)] = None
        return results

    function_langs = {
        unit.language
        for unit in units
        if unit.kind == "function" and unit.language in _LIZARD_EXTENSIONS
    }
    if not function_langs:
        return {unit_key(unit): None for unit in units}

    # Analyse once per supported language in the file (usually just one).
    lizard_by_lang: dict[str, list[object]] = {}
    for lang in sorted(function_langs):
        ext = _LIZARD_EXTENSIONS[lang]
        try:
            analysis = lizard.analyze_file.analyze_source_code(f"source{ext}", content)
            lizard_by_lang[lang] = list(analysis.function_list)
        except Exception:
            logger.warning("Lizard complexity failed for %s (%s)", file_path, lang)
            lizard_by_lang[lang] = []

    for unit in units:
        if unit.kind != "function" or unit.language not in lizard_by_lang:
            results[unit_key(unit)] = None
            continue
        results[unit_key(unit)] = _match_lizard_complexity(
            unit,
            lizard_by_lang[unit.language],
        )
    return results


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def find_late_large_commits(
    repo_dir: Path,
    commit_sha: str,
    *,
    deadline: datetime | None,
    template_commits: set[str] | None = None,
) -> set[str]:
    """Return commit SHAs within `[deadline - 48h, deadline]` having >= 100 changed lines."""
    if deadline is None:
        return set()
    deadline_utc = _normalize_utc(deadline)
    window_start = deadline_utc - LATE_COMMIT_WINDOW
    excluded = template_commits or set()

    try:
        proc = _run_git(
            ["log", "--format=__COMMIT__%H%x00%aI", "--numstat", commit_sha],
            cwd=repo_dir,
            timeout=LATE_COMMIT_GIT_TIMEOUT_SECONDS,
        )
    except ImportAnalysisError:
        logger.warning("Git log --numstat failed or timed out while checking late commits.")
        return set()

    if proc.returncode != 0:
        logger.warning("Git log --numstat exited with status %s.", proc.returncode)
        return set()

    late_large: set[str] = set()
    current_sha: str | None = None
    current_in_window = False
    current_lines = 0

    def _flush() -> None:
        if current_sha and current_in_window and current_lines >= LATE_LARGE_COMMIT_MIN_LINES:
            late_large.add(current_sha)

    for raw_line in proc.stdout.splitlines():
        if raw_line.startswith("__COMMIT__"):
            _flush()
            header = raw_line[len("__COMMIT__") :]
            sha_part, _, date_part = header.partition("\x00")
            sha = sha_part.strip().lower()
            current_sha = None if not sha or sha in excluded else sha
            current_lines = 0
            current_in_window = False
            if current_sha is not None and date_part:
                try:
                    authored = _normalize_utc(datetime.fromisoformat(date_part.strip()))
                    current_in_window = window_start <= authored <= deadline_utc
                except ValueError:
                    current_in_window = False
            continue

        if current_sha is None or not current_in_window or not raw_line.strip():
            continue

        parts = raw_line.split("\t", 2)
        if len(parts) < 2:
            continue
        added_raw, deleted_raw = parts[0].strip(), parts[1].strip()
        if added_raw == "-" or deleted_raw == "-":
            continue
        try:
            current_lines += int(added_raw) + int(deleted_raw)
        except ValueError:
            continue

    _flush()
    return late_large


@dataclass
class _TrackedSpan:
    key: UnitKey
    start: int
    end: int
    commits: set[str]
    alive: bool = True


def _map_pos_backwards(
    pos: int, hunks: Sequence[tuple[int, int, int, int]], *, is_start: bool
) -> int:
    shift = 0
    for old_s, old_c, new_s, new_c in hunks:
        if new_c == 0:
            if new_s < pos:
                shift += old_c
            else:
                break
            continue

        new_e = new_s + new_c - 1
        if new_e < pos:
            shift += old_c - new_c
        elif new_s <= pos <= new_e:
            if old_c == 0:
                return old_s + 1 if is_start else old_s
            return old_s if is_start else old_s + old_c - 1
        else:
            break
    return pos + shift


def _apply_hunks_backwards(
    spans: Sequence[_TrackedSpan],
    commit_sha: str,
    hunks: Sequence[tuple[int, int, int, int]],
) -> None:
    if not hunks:
        return
    for span in spans:
        if not span.alive:
            continue

        touched = False
        for _, _, new_s, new_c in hunks:
            if new_c == 0:
                if span.start <= new_s < span.end:
                    touched = True
                    break
            elif new_s <= span.end and (new_s + new_c - 1) >= span.start:
                touched = True
                break

        if touched:
            span.commits.add(commit_sha)

        next_start = _map_pos_backwards(span.start, hunks, is_start=True)
        next_end = _map_pos_backwards(span.end, hunks, is_start=False)
        if next_end < next_start:
            span.alive = False
        else:
            span.start = max(1, next_start)
            span.end = max(span.start, next_end)


def collect_unit_commit_history(
    repo_dir: Path,
    commit_sha: str,
    units: Sequence[ExtractedUnit],
    *,
    template_commits: set[str] | None = None,
) -> dict[UnitKey, set[str]] | None:
    """Track non-template commits touching each unit via one `git log --no-renames -U0 -p` pass.

    Returns `None` if git fails or times out so callers can fall back to `churn = 0`.
    """
    if not units:
        return {}

    excluded = template_commits or set()
    by_file: dict[str, list[_TrackedSpan]] = defaultdict(list)
    for unit in units:
        by_file[unit.file_path].append(
            _TrackedSpan(
                key=unit_key(unit),
                start=unit.start_line,
                end=unit.end_line,
                commits=set(),
            )
        )

    paths = sorted(by_file.keys())
    try:
        proc = _run_git(
            [
                "-c",
                "core.quotePath=false",
                "log",
                "--format=__COMMIT__%H",
                "--no-renames",
                "-U0",
                "-p",
                commit_sha,
                "--",
                *paths,
            ],
            cwd=repo_dir,
            timeout=CHURN_GIT_TIMEOUT_SECONDS,
        )
    except ImportAnalysisError:
        logger.warning("Single-pass churn git log failed or timed out; storing churn=0.")
        return None

    if proc.returncode != 0:
        logger.warning(
            "Single-pass churn git log exited with status %s; storing churn=0.",
            proc.returncode,
        )
        return None

    current_commit = ""
    current_file: str | None = None
    file_hunks: list[tuple[int, int, int, int]] = []

    def _flush_file() -> None:
        nonlocal current_file, file_hunks
        if (
            current_commit
            and current_commit not in excluded
            and current_file
            and current_file in by_file
            and file_hunks
        ):
            _apply_hunks_backwards(by_file[current_file], current_commit, file_hunks)
        current_file = None
        file_hunks = []

    for line in proc.stdout.splitlines():
        if line.startswith("__COMMIT__"):
            _flush_file()
            current_commit = line[len("__COMMIT__") :].strip().lower()
        elif line.startswith("diff --git "):
            _flush_file()
        elif line.startswith("+++ b/"):
            current_file = line[len("+++ b/") :].strip()
        elif line.startswith("+++ /dev/null"):
            current_file = None
        elif line.startswith("@@ ") and current_file is not None:
            match = _HUNK_RE.match(line)
            if match:
                old_s = int(match.group(1))
                old_c = int(match.group(2)) if match.group(2) is not None else 1
                new_s = int(match.group(3))
                new_c = int(match.group(4)) if match.group(4) is not None else 1
                file_hunks.append((old_s, old_c, new_s, new_c))
    _flush_file()

    return {span.key: span.commits for spans in by_file.values() for span in spans}


def measure_checkout_metrics(
    checkout: ImportCheckout,
    analysis: CheckoutAnalysis,
    *,
    deadline: datetime | None,
    template_commits: set[str] | None = None,
    timings: MetricsTimings | None = None,
) -> dict[UnitKey, UnitMetrics]:
    """Compute complexity, churn, and late_commit for all statically-eligible units.

    Units skipped by static filters (test files, <5 lines, simple getters) get
    `complexity=None, churn=0, late_commit=False`. Any failure in lizard or git
    logs a warning and degrades safely instead of failing the import.
    """
    eligible_units: list[ExtractedUnit] = []
    complexity_by_key: dict[UnitKey, int | None] = {}

    complexity_started = time.perf_counter()
    for analysed in analysis.files:
        if not analysed.units:
            continue
        source_lines = analysed.content.split("\n") if analysed.content else []
        file_eligible = [
            unit for unit in analysed.units if is_statically_eligible(unit, source_lines)
        ]
        if not file_eligible:
            continue
        eligible_units.extend(file_eligible)
        complexity_by_key.update(
            measure_file_complexity(
                file_path=analysed.path,
                content=analysed.content,
                source_lines=source_lines,
                units=file_eligible,
            )
        )
    complexity_seconds = time.perf_counter() - complexity_started

    history_started = time.perf_counter()
    commits_by_key = collect_unit_commit_history(
        checkout.path,
        checkout.commit_sha,
        eligible_units,
        template_commits=template_commits,
    )
    history_skipped = commits_by_key is None
    if commits_by_key is None:
        late_large_commits: set[str] = set()
        commits_by_key = {}
    else:
        late_large_commits = find_late_large_commits(
            checkout.path,
            checkout.commit_sha,
            deadline=deadline,
            template_commits=template_commits,
        )
    history_seconds = time.perf_counter() - history_started

    if timings is not None:
        timings.complexity_seconds = complexity_seconds
        timings.history_seconds = history_seconds
        timings.history_skipped = history_skipped

    metrics: dict[UnitKey, UnitMetrics] = {}
    for unit in eligible_units:
        key = unit_key(unit)
        touched_commits = commits_by_key.get(key, set())
        metrics[key] = UnitMetrics(
            complexity=complexity_by_key.get(key),
            churn=len(touched_commits),
            late_commit=bool(touched_commits & late_large_commits),
        )
    return metrics
