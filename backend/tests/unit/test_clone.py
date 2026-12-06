"""Unit tests for safe Git cloning, commit resolution, streaming inspection, and cleanup."""

from __future__ import annotations

import base64
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
from tests.fixtures.build_repos import BuiltRepo

from vivacode.analysis import clone as clone_mod
from vivacode.analysis.clone import (
    ImportAnalysisError,
    _build_git_env,
    _classify_clone_failure,
    _run_git,
    import_and_inspect_repo,
)
from vivacode.analysis.excludes import BINARY_SNIFF_BYTES
from vivacode.schemas.assignments import DEFAULT_EXCLUDE_PATTERNS


def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_TERMINAL_PROMPT="0",
        LC_ALL="C",
        TZ="UTC",
    )
    proc = subprocess.run(
        [
            "git",
            "-c",
            "core.autocrlf=false",
            "-c",
            "core.eol=lf",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "tag.gpgsign=false",
            "-c",
            "init.defaultBranch=main",
            "-c",
            "user.name=Test Author",
            "-c",
            "user.email=test@example.edu",
            *args,
        ],
        cwd=repo,
        env=env,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    return proc.stdout


def _init_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init")
    return path


def _commit_all(
    repo: Path, message: str = "commit", *, date: str | None = None, stage: bool = True
) -> str:
    if stage:
        _git(repo, "add", "-A")
    args = ["commit", "-m", message]
    if date is not None:
        args.extend(["--date", date])
    _git(repo, *args)
    return _git(repo, "rev-parse", "HEAD").strip()


def test_import_fixture_single_author_tag_branch_hash_and_full_history(
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    built = fixture_repos["single_author"]
    tag_sha = built.commits["c4"]
    template_sha = built.commits["c1"]
    deadline = datetime(2026, 12, 1, 0, 0, tzinfo=UTC)

    checkout_dir: Path | None = None
    with import_and_inspect_repo(
        url="https://github.com/example-org/single-author",
        commit_ref_kind="tag",
        commit_ref="v1.0",
        deadline=deadline,
        template_commit=template_sha[:10],
        assignment_exclude_patterns=DEFAULT_EXCLUDE_PATTERNS,
        clone_source=built.path,
    ) as checkout:
        checkout_dir = checkout.path
        assert checkout.path.exists()
        assert checkout.commit_sha == tag_sha
        assert checkout.committed_at.tzinfo == UTC
        assert checkout.template_commit_sha == template_sha
        assert checkout.total_lines > 0
        assert any(f.path == "src/main/java/library/Book.java" for f in checkout.source_files)

        # Full history is preserved so PBI-15 can run git blame without shallow errors.
        count_proc = subprocess.run(
            ["git", "rev-list", "--count", "HEAD"],
            cwd=checkout.path,
            check=True,
            capture_output=True,
            text=True,
        )
        assert int(count_proc.stdout.strip()) >= 2

        blame_proc = subprocess.run(
            ["git", "blame", "--line-porcelain", "src/main/java/library/Library.java"],
            cwd=checkout.path,
            check=True,
            capture_output=True,
            text=True,
        )
        assert "author An Nguyen" in blame_proc.stdout

    assert checkout_dir is not None
    assert not checkout_dir.exists()

    # Branch and short hash selection both resolve to HEAD.
    with import_and_inspect_repo(
        url="https://github.com/example-org/single-author",
        commit_ref_kind="branch",
        commit_ref="main",
        deadline=deadline,
        clone_source=built.path,
    ) as branch_checkout:
        assert branch_checkout.commit_sha == built.head

    with import_and_inspect_repo(
        url="https://github.com/example-org/single-author",
        commit_ref_kind="hash",
        commit_ref=built.head[:8],
        deadline=deadline,
        clone_source=built.path,
    ) as hash_checkout:
        assert hash_checkout.commit_sha == built.head


def test_import_fixture_late_large_commit_resolves_before_deadline(
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    built = fixture_repos["late_large_commit"]
    deadline = datetime.fromisoformat(built.script["deadline"].replace("Z", "+00:00"))

    with import_and_inspect_repo(
        url="https://github.com/example-org/late-large-commit",
        commit_ref_kind="before_deadline",
        commit_ref=None,
        deadline=deadline,
        assignment_exclude_patterns=DEFAULT_EXCLUDE_PATTERNS,
        clone_source=built.path,
    ) as checkout:
        # c6 is after the deadline, so before_deadline must pick c5.
        assert checkout.commit_sha == built.commits["c5"]
        assert checkout.committed_at <= deadline


def test_import_skips_excludes_vivaignore_lfs_binary_submodule_symlink_and_oversized(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _init_repo(tmp_path / "mixed-repo")
    (repo / ".vivaignore").write_text("# comment\nignored_dir/\n*.gen.py\n", encoding="utf-8")
    (repo / "src").mkdir()
    (repo / "src" / "main.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    (repo / "ignored_dir").mkdir()
    (repo / "ignored_dir" / "skip.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "src" / "model.gen.py").write_text("x = 2\n", encoding="utf-8")
    (repo / "node_modules" / "pkg").mkdir(parents=True)
    (repo / "node_modules" / "pkg" / "index.js").write_text("export {};\n", encoding="utf-8")
    (repo / "assets").mkdir()
    (repo / "assets" / "logo.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00")
    (repo / "assets" / "weights.bin").write_text(
        "version https://git-lfs.github.com/spec/v1\n"
        "oid sha256:4d7a214614ab2935c943f9e0ff69d22eadbb8f32b1258daaa5e2ca24d17e2393\n"
        "size 123456\n",
        encoding="utf-8",
    )
    (repo / "big.txt").write_text("x" * 250, encoding="utf-8")

    # Stage working tree files first, then add 120000 symlink and 160000 submodule entries.
    _git(repo, "add", "-A")
    sym_proc = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=repo,
        input=b"src/main.py",
        check=True,
        capture_output=True,
    )
    sym_sha = sym_proc.stdout.decode("ascii").strip()
    _git(repo, "update-index", "--add", "--cacheinfo", f"120000,{sym_sha},link.py")
    _git(
        repo,
        "update-index",
        "--add",
        "--cacheinfo",
        "160000,0123456789abcdef0123456789abcdef01234567,deps/sub",
    )
    _commit_all(repo, "initial", stage=False)

    opened_paths: list[str] = []
    real_inspect = clone_mod._inspect_text_file

    def _tracking_inspect(
        file_path: Path,
        *,
        file_size: int | None,
        remaining_line_budget: int,
    ) -> tuple[str, int]:
        opened_paths.append(file_path.name)
        return real_inspect(  # type: ignore[return-value]
            file_path,
            file_size=file_size,
            remaining_line_budget=remaining_line_budget,
        )

    monkeypatch.setattr(clone_mod, "_inspect_text_file", _tracking_inspect)

    with import_and_inspect_repo(
        url="https://github.com/example-org/mixed-repo",
        commit_ref_kind="branch",
        commit_ref="main",
        deadline=datetime(2027, 1, 1, tzinfo=UTC),
        assignment_exclude_patterns=DEFAULT_EXCLUDE_PATTERNS,
        clone_source=repo,
        max_source_file_bytes=200,
    ) as checkout:
        assert checkout.vivaignore_patterns == ["ignored_dir/", "*.gen.py"]
        assert [s.path for s in checkout.source_files] == ["src/main.py"]
        assert checkout.total_lines == 2

        reasons = {s.path: s.reason for s in checkout.skipped_files}
        assert reasons["ignored_dir/skip.py"] == "excluded"
        assert reasons["src/model.gen.py"] == "excluded"
        assert reasons["node_modules/pkg/index.js"] == "excluded"
        assert reasons["assets/logo.png"] == "binary"
        assert reasons["assets/weights.bin"] == "lfs"
        assert reasons["link.py"] == "symlink"
        assert reasons["deps/sub"] == "submodule"
        assert reasons["big.txt"] == "too_large"
        # Oversized blob was skipped from ls-tree metadata before opening the file.
        assert "big.txt" not in opened_paths


def test_import_reads_only_8kb_head_for_binary_and_cleans_up_temp_dir_on_exception(
    tmp_path: Path,
) -> None:
    repo = _init_repo(tmp_path / "cleanup-repo")
    (repo / "app.py").write_text("print('ok')\n", encoding="utf-8")
    # Put a binary file > 8 KB with NUL at byte 0 to ensure immediate stop at head.
    (repo / "blob.dat").write_bytes(b"\x00" + b"A" * (BINARY_SNIFF_BYTES * 2))
    _commit_all(repo, "init")

    captured_dir: Path | None = None
    with (
        pytest.raises(RuntimeError, match="boom"),
        import_and_inspect_repo(
            url="https://github.com/example-org/cleanup-repo",
            commit_ref_kind="branch",
            commit_ref="main",
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            clone_source=repo,
        ) as checkout,
    ):
        captured_dir = checkout.path
        assert captured_dir.exists()
        assert any(s.path == "blob.dat" and s.reason == "binary" for s in checkout.skipped_files)
        raise RuntimeError("boom")

    assert captured_dir is not None
    assert not captured_dir.exists()


def test_import_plain_errors_for_empty_missing_refs_template_no_source_and_too_many_lines(
    tmp_path: Path,
) -> None:
    empty_repo = _init_repo(tmp_path / "empty-repo")
    with (
        pytest.raises(ImportAnalysisError, match="empty"),
        import_and_inspect_repo(
            url="https://github.com/example-org/empty",
            commit_ref_kind="before_deadline",
            commit_ref=None,
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            clone_source=empty_repo,
        ),
    ):
        pass

    repo = _init_repo(tmp_path / "refs-repo")
    (repo / "main.py").write_text("a = 1\nb = 2\nc = 3\n", encoding="utf-8")
    _commit_all(repo, "init", date="2026-10-01T12:00:00Z")

    for kind, ref, deadline, msg in (
        ("before_deadline", None, datetime(2026, 9, 1, tzinfo=UTC), "before the assignment"),
        ("branch", "does-not-exist", datetime(2027, 1, 1, tzinfo=UTC), "branch was not found"),
        ("tag", "v9.9", datetime(2027, 1, 1, tzinfo=UTC), "tag was not found"),
        ("hash", "deadbeef", datetime(2027, 1, 1, tzinfo=UTC), "commit was not found"),
    ):
        with (
            pytest.raises(ImportAnalysisError, match=msg),
            import_and_inspect_repo(
                url="https://github.com/example-org/refs",
                commit_ref_kind=kind,
                commit_ref=ref,
                deadline=deadline,
                clone_source=repo,
            ),
        ):
            pass

    with (
        pytest.raises(ImportAnalysisError, match="template commit"),
        import_and_inspect_repo(
            url="https://github.com/example-org/refs",
            commit_ref_kind="branch",
            commit_ref="main",
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            template_commit="deadbeef",
            clone_source=repo,
        ),
    ):
        pass

    with (
        pytest.raises(ImportAnalysisError, match="50,000 lines"),
        import_and_inspect_repo(
            url="https://github.com/example-org/refs",
            commit_ref_kind="branch",
            commit_ref="main",
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            clone_source=repo,
            max_source_lines=2,
        ),
    ):
        pass

    bin_only_repo = _init_repo(tmp_path / "binary-only")
    (bin_only_repo / "raw.bin").write_bytes(b"\x00\x01\x02\x03")
    _commit_all(bin_only_repo, "bin")

    with (
        pytest.raises(ImportAnalysisError, match="No analysable source code"),
        import_and_inspect_repo(
            url="https://github.com/example-org/bin",
            commit_ref_kind="branch",
            commit_ref="main",
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            clone_source=bin_only_repo,
        ),
    ):
        pass


def test_import_ignores_symlinked_vivaignore(tmp_path: Path) -> None:
    repo = _init_repo(tmp_path / "symlink-vivaignore")
    (repo / "src.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "secret.txt").write_text("*.py\n", encoding="utf-8")
    _git(repo, "add", "-A")
    sym_proc = subprocess.run(
        ["git", "hash-object", "-w", "--stdin"],
        cwd=repo,
        input=b"secret.txt",
        check=True,
        capture_output=True,
    )
    sym_sha = sym_proc.stdout.decode("ascii").strip()
    _git(repo, "update-index", "--add", "--cacheinfo", f"120000,{sym_sha},.vivaignore")
    _commit_all(repo, "sym-vivaignore", stage=False)

    with import_and_inspect_repo(
        url="https://github.com/example-org/sym",
        commit_ref_kind="branch",
        commit_ref="main",
        deadline=datetime(2027, 1, 1, tzinfo=UTC),
        clone_source=repo,
    ) as checkout:
        assert checkout.vivaignore_patterns == []
        assert any(
            s.path == ".vivaignore" and s.reason == "symlink" for s in checkout.skipped_files
        )
        assert any(s.path == "src.py" for s in checkout.source_files)


def test_git_security_env_flags_protocol_and_error_redaction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    env = _build_git_env(access_token="ghp_SuperSecretToken999")
    assert env["GIT_LFS_SKIP_SMUDGE"] == "1"
    assert env["GIT_TERMINAL_PROMPT"] == "0"
    assert env["GIT_ALLOW_PROTOCOL"] == "https"
    assert env["GIT_CONFIG_COUNT"] == "1"
    assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
    expected_basic = base64.b64encode(b"x-access-token:ghp_SuperSecretToken999").decode("ascii")
    assert env["GIT_CONFIG_VALUE_0"] == f"AUTHORIZATION: basic {expected_basic}"

    recorded_cmds: list[list[str]] = []

    def _fake_run(cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        recorded_cmds.append(cmd)
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=128,
            stdout="",
            stderr=(
                "fatal: Authentication failed for "
                "'https://x-access-token:ghp_SuperSecretToken999@github.com/org/private-repo.git/'"
            ),
        )

    monkeypatch.setattr(clone_mod.subprocess, "run", _fake_run)

    with (
        pytest.raises(ImportAnalysisError) as exc_info,
        import_and_inspect_repo(
            url="https://github.com/org/private-repo",
            commit_ref_kind="branch",
            commit_ref="main",
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
            access_token="ghp_SuperSecretToken999",
        ),
    ):
        pass

    assert recorded_cmds
    cmd = recorded_cmds[0]
    assert "-c" in cmd
    assert "core.hooksPath=/dev/null" in cmd
    assert "core.symlinks=false" in cmd
    assert "credential.helper=" in cmd
    assert "--no-recurse-submodules" in cmd
    assert "ghp_SuperSecretToken999" not in " ".join(cmd)

    err = exc_info.value
    assert "ghp_SuperSecretToken999" not in err.user_message
    assert "github.com/org/private-repo" not in err.user_message
    assert "ghp_SuperSecretToken999" not in (err.technical_detail or "")
    assert "github.com/org/private-repo" not in (err.technical_detail or "")

    # Production URL validation rejects file:// and http:// before spawning git.
    with (
        pytest.raises(ImportAnalysisError, match="valid https://github.com"),
        import_and_inspect_repo(
            url="file:///tmp/local-repo",
            commit_ref_kind="branch",
            commit_ref="main",
            deadline=datetime(2027, 1, 1, tzinfo=UTC),
        ),
    ):
        pass

    # Network and generic clone failures remain user-safe too.
    net_err = _classify_clone_failure(
        "fatal: unable to access 'https://github.com/a/b': Could not resolve host"
    )
    assert "github.com/a/b" not in net_err.user_message
    assert net_err.technical_detail == "git_clone_network_error"

    # _run_git handles TimeoutExpired cleanly.
    def _timeout_run(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.TimeoutExpired(cmd=["git"], timeout=30)

    monkeypatch.setattr(clone_mod.subprocess, "run", _timeout_run)
    with pytest.raises(ImportAnalysisError, match="timed out"):
        _run_git(["status"])
