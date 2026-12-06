"""Safe Git repository cloning and file inspection context manager (M3, PBI-08)."""

from __future__ import annotations

import base64
import codecs
import os
import re
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from vivacode.analysis.excludes import (
    BINARY_SNIFF_BYTES,
    compile_exclude_patterns,
    is_binary_chunk,
    is_excluded,
    is_lfs_pointer,
    parse_vivaignore,
)

MAX_SOURCE_LINES = 50_000
MAX_SOURCE_FILE_BYTES = 2 * 1024 * 1024
MAX_VIVAIGNORE_BYTES = 64 * 1024
READ_CHUNK_BYTES = 65_536
CLONE_TIMEOUT_SECONDS = 120
GIT_CMD_TIMEOUT_SECONDS = 30

GITHUB_HTTPS_URL_RE = re.compile(
    r"^https://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?$",
    re.IGNORECASE,
)
COMMIT_HASH_RE = re.compile(r"^[0-9a-f]{7,40}$", re.IGNORECASE)
FULL_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

SkipReason = Literal["excluded", "submodule", "symlink", "lfs", "binary", "too_large"]


@dataclass(frozen=True, slots=True)
class SourceFile:
    """A countable source file in the inspected checkout."""

    path: str
    line_count: int


@dataclass(frozen=True, slots=True)
class SkippedFile:
    """A tracked repository entry skipped during inspection."""

    path: str
    reason: SkipReason


@dataclass(frozen=True, slots=True)
class ImportCheckout:
    """Live full-history checkout and inspection metadata yielded by the context manager."""

    path: Path
    commit_sha: str
    committed_at: datetime
    template_commit_sha: str | None
    vivaignore_patterns: list[str]
    source_files: list[SourceFile]
    skipped_files: list[SkippedFile]
    total_lines: int


class ImportAnalysisError(Exception):
    """Domain failure during repository cloning or inspection with a user-safe message."""

    def __init__(self, user_message: str, technical_detail: str | None = None) -> None:
        super().__init__(user_message)
        self.user_message = user_message
        self.technical_detail = technical_detail


def _build_git_env(
    *,
    access_token: str | None = None,
    allow_protocol: str = "https",
) -> dict[str, str]:
    """Build a sanitized environment for git subprocesses."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_ALLOW_PROTOCOL"] = allow_protocol
    env["LC_ALL"] = "C"

    if access_token:
        credentials = f"x-access-token:{access_token}".encode()
        encoded = base64.b64encode(credentials).decode("ascii")
        env["GIT_CONFIG_COUNT"] = "1"
        env["GIT_CONFIG_KEY_0"] = "http.extraHeader"
        env["GIT_CONFIG_VALUE_0"] = f"AUTHORIZATION: basic {encoded}"

    return env


def _run_git(
    args: Sequence[str],
    *,
    cwd: Path | None = None,
    timeout: int = GIT_CMD_TIMEOUT_SECONDS,
    access_token: str | None = None,
    allow_protocol: str = "https",
    text: bool = True,
) -> subprocess.CompletedProcess[Any]:
    """Run a hardened git command without shell expansion or hooks/symlinks."""
    cmd = [
        "git",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "core.symlinks=false",
        "-c",
        "credential.helper=",
        *args,
    ]
    env = _build_git_env(access_token=access_token, allow_protocol=allow_protocol)
    try:
        return subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            shell=False,
            capture_output=True,
            timeout=timeout,
            check=False,
            text=text,
            encoding="utf-8" if text else None,
            errors="replace" if text else None,
        )
    except subprocess.TimeoutExpired as exc:
        raise ImportAnalysisError(
            "The repository operation timed out. Please try again.",
            technical_detail="git_timeout",
        ) from exc
    except OSError as exc:
        raise ImportAnalysisError(
            "Could not run Git to inspect this repository.",
            technical_detail="git_os_error",
        ) from exc


def _validate_production_url(url: str) -> str:
    cleaned = url.strip()
    match = GITHUB_HTTPS_URL_RE.match(cleaned)
    if not match:
        raise ImportAnalysisError(
            "Enter a valid https://github.com/owner/repo URL.",
            technical_detail="invalid_url",
        )
    owner, repo = match.group(1), match.group(2)
    if owner in {".", ".."} or repo in {".", ".."}:
        raise ImportAnalysisError(
            "Enter a valid https://github.com/owner/repo URL.",
            technical_detail="invalid_url",
        )
    path_part = cleaned.split("://", 1)[1].split("/", 1)[1].rstrip("/")
    return f"https://github.com/{path_part}"


def _classify_clone_failure(stderr: str) -> ImportAnalysisError:
    """Map git clone stderr to a safe error without echoing URLs or tokens."""
    lower = stderr.lower()
    if any(
        marker in lower
        for marker in (
            "authentication failed",
            "could not read username",
            "terminal prompts disabled",
            "repository not found",
            "access denied",
            "403",
            "401",
            "404",
        )
    ):
        return ImportAnalysisError(
            "Could not access this repository. Check the URL and access token.",
            technical_detail="git_clone_auth_or_not_found",
        )
    if any(
        marker in lower
        for marker in (
            "could not resolve host",
            "unable to access",
            "connection refused",
            "timed out",
            "failed to connect",
        )
    ):
        return ImportAnalysisError(
            "Could not connect to GitHub to clone this repository. Please try again.",
            technical_detail="git_clone_network_error",
        )
    return ImportAnalysisError(
        "Could not clone this repository. Check the URL and try again.",
        technical_detail="git_clone_failed",
    )


def _validate_ref_text(ref: str | None, *, kind: str) -> str:
    if ref is None:
        raise ImportAnalysisError(
            f"The chosen {kind} was not found in this repository.",
            technical_detail=f"{kind}_missing",
        )
    cleaned = ref.strip()
    if (
        not cleaned
        or len(cleaned) > 255
        or cleaned.startswith("-")
        or any(ch.isspace() or ord(ch) < 32 for ch in cleaned)
    ):
        raise ImportAnalysisError(
            f"The chosen {kind} was not found in this repository.",
            technical_detail=f"{kind}_invalid",
        )
    return cleaned


def _resolve_default_branch_ref(repo_dir: Path) -> str:
    sym = _run_git(["symbolic-ref", "--quiet", "refs/remotes/origin/HEAD"], cwd=repo_dir)
    if sym.returncode == 0 and sym.stdout.strip():
        return sym.stdout.strip()

    head_check = _run_git(["rev-parse", "--verify", "--quiet", "HEAD"], cwd=repo_dir)
    if head_check.returncode == 0 and head_check.stdout.strip():
        return "HEAD"

    refs = _run_git(
        ["for-each-ref", "--format=%(refname)", "--count=1", "refs/remotes/origin/"],
        cwd=repo_dir,
    )
    if refs.returncode == 0 and refs.stdout.strip():
        return refs.stdout.strip().splitlines()[0]

    raise ImportAnalysisError(
        "This repository is empty.",
        technical_detail="no_default_branch",
    )


def _verify_commit(repo_dir: Path, ref_spec: str) -> str | None:
    proc = _run_git(["rev-parse", "--verify", "--quiet", ref_spec], cwd=repo_dir)
    if proc.returncode != 0:
        return None
    sha = proc.stdout.strip().lower()
    if not FULL_SHA_RE.match(sha):
        return None
    return sha


def _resolve_commit_sha(
    repo_dir: Path,
    commit_ref_kind: str,
    commit_ref: str | None,
    deadline: datetime,
) -> str:
    if commit_ref_kind == "before_deadline":
        default_ref = _resolve_default_branch_ref(repo_dir)
        deadline_utc = deadline.astimezone(UTC).isoformat()
        proc = _run_git(
            ["rev-list", "-n", "1", f"--before={deadline_utc}", default_ref],
            cwd=repo_dir,
        )
        sha = proc.stdout.strip().lower() if proc.returncode == 0 else ""
        if not FULL_SHA_RE.match(sha):
            raise ImportAnalysisError(
                "No commit was found before the assignment deadline.",
                technical_detail="no_commit_before_deadline",
            )
        return sha

    if commit_ref_kind == "branch":
        branch = _validate_ref_text(commit_ref, kind="branch")
        sha = _verify_commit(
            repo_dir, f"refs/remotes/origin/{branch}^{{commit}}"
        ) or _verify_commit(repo_dir, f"refs/heads/{branch}^{{commit}}")
        if sha is None:
            raise ImportAnalysisError(
                "The chosen branch was not found in this repository.",
                technical_detail="branch_not_found",
            )
        return sha

    if commit_ref_kind == "tag":
        tag = _validate_ref_text(commit_ref, kind="tag")
        sha = _verify_commit(repo_dir, f"refs/tags/{tag}^{{commit}}")
        if sha is None:
            raise ImportAnalysisError(
                "The chosen tag was not found in this repository.",
                technical_detail="tag_not_found",
            )
        return sha

    if commit_ref_kind == "hash":
        raw_hash = _validate_ref_text(commit_ref, kind="commit")
        if not COMMIT_HASH_RE.match(raw_hash):
            raise ImportAnalysisError(
                "The chosen commit was not found in this repository.",
                technical_detail="commit_invalid_hash",
            )
        sha = _verify_commit(repo_dir, f"{raw_hash.lower()}^{{commit}}")
        if sha is None:
            raise ImportAnalysisError(
                "The chosen commit was not found in this repository.",
                technical_detail="commit_not_found",
            )
        return sha

    raise ImportAnalysisError(
        "Unsupported commit selection.",
        technical_detail="unsupported_commit_kind",
    )


def _read_committed_at(repo_dir: Path, commit_sha: str) -> datetime:
    proc = _run_git(["show", "-s", "--format=%cI", commit_sha], cwd=repo_dir)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise ImportAnalysisError(
            "Could not read commit metadata.",
            technical_detail="commit_timestamp_failed",
        )
    return datetime.fromisoformat(proc.stdout.strip()).astimezone(UTC)


@dataclass(frozen=True, slots=True)
class _TreeEntry:
    mode: str
    obj_type: str
    size: int | None
    path: str


def _parse_ls_tree(raw: bytes) -> list[_TreeEntry]:
    entries: list[_TreeEntry] = []
    for record in raw.split(b"\x00"):
        if not record:
            continue
        header_bytes, path_bytes = record.split(b"\t", 1)
        fields = header_bytes.decode("ascii").split()
        mode, obj_type, _obj_sha, size_str = fields
        size = None if size_str == "-" else int(size_str)
        rel_path = path_bytes.decode("utf-8", errors="surrogateescape")
        entries.append(_TreeEntry(mode=mode, obj_type=obj_type, size=size, path=rel_path))
    return entries


def _safe_checkout_file(repo_root: Path, rel_path: str) -> Path | None:
    """Resolve `rel_path` inside `repo_root`, returning None for symlinks or escapes."""
    candidate = repo_root / rel_path
    if candidate.is_symlink():
        return None
    try:
        resolved = candidate.resolve()
    except OSError:
        return None
    if not resolved.is_relative_to(repo_root):
        return None
    if not resolved.is_file():
        return None
    return resolved


def _read_vivaignore(repo_root: Path, entries: Sequence[_TreeEntry]) -> list[str]:
    for entry in entries:
        if entry.path != ".vivaignore":
            continue
        if entry.mode not in {"100644", "100755"}:
            return []
        if entry.size is not None and entry.size > MAX_VIVAIGNORE_BYTES:
            return []
        target = _safe_checkout_file(repo_root, ".vivaignore")
        if target is None:
            return []
        raw = target.read_bytes()[:MAX_VIVAIGNORE_BYTES]
        return parse_vivaignore(raw.decode("utf-8", errors="replace"))
    return []


def _inspect_text_file(
    file_path: Path,
    *,
    file_size: int | None,
    remaining_line_budget: int,
) -> tuple[Literal["lfs", "binary", "too_many_lines", "ok"], int]:
    """Sniff 8 KB for LFS/binary, then stream chunks for UTF-8 and line count."""
    with file_path.open("rb") as fh:
        head = fh.read(BINARY_SNIFF_BYTES)
        if is_lfs_pointer(head, file_size=file_size):
            return "lfs", 0
        if not head:
            return "ok", 0

        decoder = codecs.getincrementaldecoder("utf-8")()
        if is_binary_chunk(head, decoder=decoder, final=False):
            return "binary", 0

        line_count = head.count(b"\n")
        if line_count > remaining_line_budget:
            return "too_many_lines", line_count

        last_byte = head[-1:]
        while True:
            chunk = fh.read(READ_CHUNK_BYTES)
            if not chunk:
                break
            if is_binary_chunk(chunk, decoder=decoder, final=False):
                return "binary", 0
            line_count += chunk.count(b"\n")
            if line_count > remaining_line_budget:
                return "too_many_lines", line_count
            last_byte = chunk[-1:]

        if is_binary_chunk(b"", decoder=decoder, final=True):
            return "binary", 0

        if last_byte != b"\n":
            line_count += 1
        if line_count > remaining_line_budget:
            return "too_many_lines", line_count

    return "ok", line_count


def _handle_remove_readonly(
    func: Callable[[str], Any],
    path: str,
    _exc: BaseException,
) -> None:
    os.chmod(path, stat.S_IWRITE)
    func(path)


def _cleanup_temp_dir(tmp_dir: Path) -> None:
    if tmp_dir.exists():
        shutil.rmtree(tmp_dir, onexc=_handle_remove_readonly)


@contextmanager
def import_and_inspect_repo(
    *,
    url: str,
    commit_ref_kind: str,
    commit_ref: str | None,
    deadline: datetime,
    template_commit: str | None = None,
    assignment_exclude_patterns: Sequence[str] = (),
    team_exclude_patterns: Sequence[str] = (),
    access_token: str | None = None,
    clone_source: Path | str | None = None,
    max_source_lines: int = MAX_SOURCE_LINES,
    max_source_file_bytes: int = MAX_SOURCE_FILE_BYTES,
) -> Iterator[ImportCheckout]:
    """Clone a repo into a temp dir, validate and inspect it, yield checkout, and clean up."""
    if clone_source is None:
        target = _validate_production_url(url)
        allow_protocol = "https"
        token_for_clone = access_token
    else:
        target = str(Path(clone_source).resolve())
        allow_protocol = "file"
        token_for_clone = None

    tmp_dir = Path(tempfile.mkdtemp(prefix="vivacode-import-"))
    try:
        repo_dir = tmp_dir / "repo"
        clone_proc = _run_git(
            ["clone", "--no-checkout", "--no-recurse-submodules", "--", target, str(repo_dir)],
            timeout=CLONE_TIMEOUT_SECONDS,
            access_token=token_for_clone,
            allow_protocol=allow_protocol,
        )
        if clone_proc.returncode != 0:
            raise _classify_clone_failure(clone_proc.stderr)

        any_commits = _run_git(["rev-list", "--all", "--max-count=1"], cwd=repo_dir)
        if any_commits.returncode != 0 or not any_commits.stdout.strip():
            raise ImportAnalysisError(
                "This repository is empty.",
                technical_detail="empty_repository",
            )

        commit_sha = _resolve_commit_sha(repo_dir, commit_ref_kind, commit_ref, deadline)

        checkout_proc = _run_git(
            ["checkout", "--detach", "--no-recurse-submodules", commit_sha],
            cwd=repo_dir,
        )
        if checkout_proc.returncode != 0:
            raise ImportAnalysisError(
                "Could not check out the chosen commit.",
                technical_detail="checkout_failed",
            )

        committed_at = _read_committed_at(repo_dir, commit_sha)

        template_commit_sha: str | None = None
        if template_commit:
            resolved_template = _verify_commit(repo_dir, f"{template_commit.lower()}^{{commit}}")
            if resolved_template is None:
                raise ImportAnalysisError(
                    "The template commit was not found in this repository.",
                    technical_detail="template_commit_not_found",
                )
            template_commit_sha = resolved_template

        ls_proc = _run_git(["ls-tree", "-r", "-l", "-z", commit_sha], cwd=repo_dir, text=False)
        if ls_proc.returncode != 0:
            raise ImportAnalysisError(
                "Could not list files in the chosen commit.",
                technical_detail="ls_tree_failed",
            )

        entries = _parse_ls_tree(ls_proc.stdout)
        repo_root = repo_dir.resolve()
        vivaignore_patterns = _read_vivaignore(repo_root, entries)
        compiled_patterns = compile_exclude_patterns(
            assignment_exclude_patterns,
            team_exclude_patterns,
            vivaignore_patterns,
        )

        source_files: list[SourceFile] = []
        skipped_files: list[SkippedFile] = []
        total_lines = 0

        for entry in entries:
            if entry.mode == "160000":
                skipped_files.append(SkippedFile(path=entry.path, reason="submodule"))
                continue
            if entry.mode == "120000":
                skipped_files.append(SkippedFile(path=entry.path, reason="symlink"))
                continue
            if entry.path == ".vivaignore" or is_excluded(entry.path, compiled_patterns):
                skipped_files.append(SkippedFile(path=entry.path, reason="excluded"))
                continue
            if entry.size is not None and entry.size > max_source_file_bytes:
                skipped_files.append(SkippedFile(path=entry.path, reason="too_large"))
                continue

            safe_path = _safe_checkout_file(repo_root, entry.path)
            if safe_path is None:
                skipped_files.append(SkippedFile(path=entry.path, reason="symlink"))
                continue

            status, line_count = _inspect_text_file(
                safe_path,
                file_size=entry.size,
                remaining_line_budget=max_source_lines - total_lines,
            )
            if status == "lfs":
                skipped_files.append(SkippedFile(path=entry.path, reason="lfs"))
                continue
            if status == "binary":
                skipped_files.append(SkippedFile(path=entry.path, reason="binary"))
                continue
            if status == "too_many_lines":
                raise ImportAnalysisError(
                    "This repository has more than 50,000 lines of code and cannot be imported.",
                    technical_detail="repo_too_large",
                )

            source_files.append(SourceFile(path=entry.path, line_count=line_count))
            total_lines += line_count

        if not source_files or total_lines == 0:
            raise ImportAnalysisError(
                "No analysable source code was found in this repository.",
                technical_detail="no_source_code",
            )

        yield ImportCheckout(
            path=repo_root,
            commit_sha=commit_sha,
            committed_at=committed_at,
            template_commit_sha=template_commit_sha,
            vivaignore_patterns=vivaignore_patterns,
            source_files=source_files,
            skipped_files=skipped_files,
            total_lines=total_lines,
        )
    finally:
        _cleanup_temp_dir(tmp_dir)
