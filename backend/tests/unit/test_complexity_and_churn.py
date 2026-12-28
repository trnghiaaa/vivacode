"""Unit tests for complexity, single-pass churn, late-commit detection, and static filters (M5)."""

from __future__ import annotations

import logging
import subprocess
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from tests.fixtures.build_repos import BuiltRepo, git

from vivacode.analysis import complexity as complexity_mod
from vivacode.analysis.blame import analyze_checkout, read_template_commits
from vivacode.analysis.clone import ImportAnalysisError, import_and_inspect_repo
from vivacode.analysis.complexity import (
    CHURN_GIT_TIMEOUT_SECONDS,
    is_simple_getter,
    is_statically_eligible,
    is_test_file,
    measure_checkout_metrics,
    measure_file_complexity,
    unit_key,
)
from vivacode.analysis.functions import ExtractedUnit, extract_units
from vivacode.analysis.timings import ImportTimings

FIXTURES = ["even_split", "late_large_commit", "moved_code", "single_author", "squashed_merge"]


def _commit_file(
    repo: Path,
    rel_path: str,
    content: str,
    message: str,
    *,
    when: datetime | None = None,
) -> str:
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    git(repo, "add", rel_path)
    if when is not None:
        iso = when.isoformat()
        git(
            repo,
            "-c",
            "user.name=Dev",
            "-c",
            "user.email=dev@example.test",
            "commit",
            "-m",
            message,
            "--date",
            iso,
        )
    else:
        git(repo, "commit", "-m", message)
    return git(repo, "rev-parse", "HEAD").strip()


def test_is_test_file_matches_whole_segments_and_filename_conventions() -> None:
    # Whole segments / test filenames match.
    assert is_test_file("src/test/java/App.java")
    assert is_test_file("tests/cart.test.js")
    assert is_test_file("frontend/__tests__/modal.tsx")
    assert is_test_file("spec/models/user_spec.rb")
    assert is_test_file("backend/test_api.py")
    assert is_test_file("pkg/handler_test.go")
    assert is_test_file("src/CartTests.cs")

    # Partial substrings like "latest/" or "Latest.java" must NOT match.
    assert not is_test_file("latest/App.java")
    assert not is_test_file("src/Latest.java")
    assert not is_test_file("src/contest/Entry.java")
    assert not is_test_file("src/inspector/Parser.ts")


def test_is_simple_getter_and_static_eligibility() -> None:
    lines = [
        "public class Order {",  # 1
        "    private int count;",  # 2
        "    public int getCount() {",  # 3
        "        return count;",  # 4
        "    }",  # 5
        "    public int getExpandedCount() {",  # 6
        "        // padded getter",  # 7
        "        return count;",  # 8
        "    }",  # 9
        "    public int getComputed(int scale) {",  # 10
        "        int val = count * scale;",  # 11
        "        return val;",  # 12
        "    }",  # 13
        "    public int compute() {",  # 14
        "        if (count > 0) {",  # 15
        "            return count;",  # 16
        "        }",  # 17
        "        return 0;",  # 18
        "    }",  # 19
        "}",  # 20
    ]
    _, units = extract_units("src/Order.java", "\n".join(lines) + "\n")
    by_name = {u.name: u for u in units}

    assert is_simple_getter(by_name["getCount"], lines)
    assert not is_statically_eligible(by_name["getCount"], lines)
    assert is_simple_getter(by_name["getExpandedCount"], lines) is False  # comment inside body
    assert is_simple_getter(by_name["getComputed"], lines) is False  # has parameter & logic
    assert is_statically_eligible(by_name["compute"], lines)


def test_measure_file_complexity_supports_java_inline_html_and_skips_blocks_or_errors(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    java_src = (
        "public class Calc {\n"
        "    int branch(int x) {\n"
        "        if (x > 0 && x < 10) {\n"
        "            return x;\n"
        "        }\n"
        "        return 0;\n"
        "    }\n"
        "}\n"
    )
    _, java_units = extract_units("src/Calc.java", java_src)
    java_cc = measure_file_complexity(
        file_path="src/Calc.java",
        content=java_src,
        source_lines=java_src.splitlines(),
        units=java_units,
    )
    assert java_cc[unit_key(java_units[0])] == 3

    html_src = (
        "<html><body><script>\n"
        "function pick(a, b) {\n"
        "  if (a > b) {\n"
        "    return a;\n"
        "  }\n"
        "  return b;\n"
        "}\n"
        "</script></body></html>\n"
    )
    _, html_units = extract_units("index.html", html_src)
    html_cc = measure_file_complexity(
        file_path="index.html",
        content=html_src,
        source_lines=html_src.splitlines(),
        units=html_units,
    )
    assert html_cc[unit_key(html_units[0])] == 2

    block_unit = ExtractedUnit(
        file_path="legacy/Export.vb",
        language="vb",
        kind="block",
        best_effort=True,
        name="block 1",
        start_line=1,
        end_line=30,
    )
    assert measure_file_complexity(
        file_path="legacy/Export.vb",
        content="Sub Main()\nEnd Sub\n",
        source_lines=["Sub Main()", "End Sub"],
        units=[block_unit],
    ) == {unit_key(block_unit): None}

    def _boom(*_args, **_kwargs):
        raise RuntimeError("lizard crashed")

    monkeypatch.setattr(
        "vivacode.analysis.complexity.lizard.analyze_file.analyze_source_code", _boom
    )
    with caplog.at_level(logging.WARNING):
        fallback = measure_file_complexity(
            file_path="src/Calc.java",
            content=java_src,
            source_lines=java_src.splitlines(),
            units=java_units,
        )
    assert fallback == {unit_key(java_units[0]): None}
    assert "Lizard complexity failed" in caplog.text


def test_single_pass_churn_handles_line_shifts_delete_readd_and_partial_edits(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "churn_edge"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Dev")
    git(repo, "config", "user.email", "dev@example.test")

    # c1: initial file with top() and target()
    _commit_file(
        repo,
        "App.java",
        "public class App {\n"
        "    int top(int a) {\n"
        "        int x = a + 1;\n"
        "        int y = x * 2;\n"
        "        return y;\n"
        "    }\n"
        "    int target(int n) {\n"
        "        int sum = 0;\n"
        "        sum += n;\n"
        "        sum += 1;\n"
        "        return sum;\n"
        "    }\n"
        "}\n",
        "c1 initial",
    )

    # c2: insert 4 lines INSIDE top() above target(), shifting target() down by 4 lines.
    # target() itself was NOT edited, so its churn must stay 1.
    _commit_file(
        repo,
        "App.java",
        "public class App {\n"
        "    int top(int a) {\n"
        "        int x = a + 1;\n"
        "        int p = x + 10;\n"
        "        int q = p + 20;\n"
        "        int r = q + 30;\n"
        "        int s = r + 40;\n"
        "        int y = s * 2;\n"
        "        return y;\n"
        "    }\n"
        "    int target(int n) {\n"
        "        int sum = 0;\n"
        "        sum += n;\n"
        "        sum += 1;\n"
        "        return sum;\n"
        "    }\n"
        "}\n",
        "c2 shift target down",
    )

    # c3: touch only ONE line inside target() (partial edit) while top() is untouched.
    _commit_file(
        repo,
        "App.java",
        "public class App {\n"
        "    int top(int a) {\n"
        "        int x = a + 1;\n"
        "        int p = x + 10;\n"
        "        int q = p + 20;\n"
        "        int r = q + 30;\n"
        "        int s = r + 40;\n"
        "        int y = s * 2;\n"
        "        return y;\n"
        "    }\n"
        "    int target(int n) {\n"
        "        int sum = 0;\n"
        "        sum += n;\n"
        "        sum += 2;\n"
        "        return sum;\n"
        "    }\n"
        "}\n",
        "c3 partial edit in target",
    )

    # c4: delete two lines inside target(), keep top() untouched.
    _commit_file(
        repo,
        "App.java",
        "public class App {\n"
        "    int top(int a) {\n"
        "        int x = a + 1;\n"
        "        int p = x + 10;\n"
        "        int q = p + 20;\n"
        "        int r = q + 30;\n"
        "        int s = r + 40;\n"
        "        int y = s * 2;\n"
        "        return y;\n"
        "    }\n"
        "    int target(int n) {\n"
        "        int sum = 0;\n"
        "        return sum;\n"
        "    }\n"
        "}\n",
        "c4 delete lines in target",
    )

    # c5: re-add lines inside target() AND edit top() in the same commit (multi-hunk).
    _commit_file(
        repo,
        "App.java",
        "public class App {\n"
        "    int top(int a) {\n"
        "        int x = a + 9;\n"
        "        int p = x + 10;\n"
        "        int q = p + 20;\n"
        "        int r = q + 30;\n"
        "        int s = r + 40;\n"
        "        int y = s * 2;\n"
        "        return y;\n"
        "    }\n"
        "    int target(int n) {\n"
        "        int sum = 0;\n"
        "        sum += n;\n"
        "        sum += 3;\n"
        "        return sum;\n"
        "    }\n"
        "}\n",
        "c5 re-add in target and edit top",
    )

    with import_and_inspect_repo(
        url="https://github.com/example-org/churn-edge",
        commit_ref_kind="before_deadline",
        commit_ref=None,
        deadline=datetime.now(UTC) + timedelta(days=1),
        clone_source=repo,
    ) as checkout:
        analysis = analyze_checkout(checkout)
        metrics = measure_checkout_metrics(
            checkout,
            analysis,
            deadline=datetime.now(UTC) + timedelta(days=1),
        )

    by_name = {key[1]: val for key, val in metrics.items()}
    # top(): c1, c2, c5 -> 3
    assert by_name["top"].churn == 3
    # target(): c1, c3 (partial edit after shift), c4 (delete), c5 (re-add) -> 4 (c2 excluded)
    assert by_name["target"].churn == 4


def test_churn_timeout_or_git_error_stores_zero_and_logs_warning(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    repo = tmp_path / "churn_err"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Dev")
    git(repo, "config", "user.email", "dev@example.test")
    _commit_file(
        repo,
        "App.java",
        "public class App {\n"
        "    int run(int x) {\n"
        "        if (x > 0) {\n"
        "            return x;\n"
        "        }\n"
        "        return 0;\n"
        "    }\n"
        "}\n",
        "init",
    )

    with import_and_inspect_repo(
        url="https://github.com/example-org/churn-err",
        commit_ref_kind="before_deadline",
        commit_ref=None,
        deadline=datetime.now(UTC) + timedelta(days=1),
        clone_source=repo,
    ) as checkout:
        analysis = analyze_checkout(checkout)

        from vivacode.analysis import complexity as complexity_mod

        real_run_git = complexity_mod._run_git
        seen_timeouts: list[int] = []

        def _failing_run_git(args, *, cwd=None, timeout=60, **kwargs):
            if "log" in args and "-U0" in args:
                seen_timeouts.append(timeout)
                raise ImportAnalysisError("timeout", technical_detail="git_timeout")
            return real_run_git(args, cwd=cwd, timeout=timeout, **kwargs)

        monkeypatch.setattr(complexity_mod, "_run_git", _failing_run_git)
        with caplog.at_level(logging.WARNING):
            metrics = measure_checkout_metrics(
                checkout,
                analysis,
                deadline=datetime.now(UTC) + timedelta(days=1),
            )

    assert seen_timeouts == [CHURN_GIT_TIMEOUT_SECONDS]
    assert len(metrics) == 1
    [unit_metrics] = list(metrics.values())
    assert unit_metrics.churn == 0
    assert unit_metrics.late_commit is False
    assert unit_metrics.complexity == 2
    assert "churn" in caplog.text.lower()


def test_late_commit_excludes_after_deadline_and_handles_none_deadline(tmp_path: Path) -> None:
    repo = tmp_path / "late_bounds"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Dev")
    git(repo, "config", "user.email", "dev@example.test")

    def _java_class(name: str, body: str) -> str:
        return (
            f"public class {name} {{\n"
            f"    int run(int x) {{\n"
            f"        int acc = x;\n"
            f"{body}\n"
            f"        return acc;\n"
            f"    }}\n"
            f"}}\n"
        )

    deadline = datetime(2026, 11, 20, 17, 0, tzinfo=UTC)
    early_body = "\n".join(f"        acc += {i};" for i in range(105))
    _commit_file(
        repo,
        "Early.java",
        _java_class("Early", early_body),
        "early large",
        when=deadline - timedelta(hours=49),
    )

    window_body = "\n".join(f"        acc += {i};" for i in range(105))
    _commit_file(
        repo,
        "InWindow.java",
        _java_class("InWindow", window_body),
        "in window large",
        when=deadline - timedelta(hours=2),
    )

    after_body = "\n".join(f"        acc += {i};" for i in range(105))
    after_sha = _commit_file(
        repo,
        "AfterDeadline.java",
        _java_class("AfterDeadline", after_body),
        "after deadline large",
        when=deadline + timedelta(hours=1),
    )

    with import_and_inspect_repo(
        url="https://github.com/example-org/late-bounds",
        commit_ref_kind="hash",
        commit_ref=after_sha,
        deadline=deadline,
        clone_source=repo,
    ) as checkout:
        analysis = analyze_checkout(checkout)
        with_deadline = measure_checkout_metrics(checkout, analysis, deadline=deadline)
        without_deadline = measure_checkout_metrics(checkout, analysis, deadline=None)

    by_file_with = {k[0]: v for k, v in with_deadline.items()}
    assert by_file_with["Early.java"].late_commit is False
    assert by_file_with["InWindow.java"].late_commit is True
    assert by_file_with["AfterDeadline.java"].late_commit is False

    assert all(not v.late_commit for v in without_deadline.values())


@pytest.mark.parametrize("name", FIXTURES)
def test_metrics_match_fixture_expected_yaml(
    fixture_repos: dict[str, BuiltRepo],
    name: str,
) -> None:
    repo = fixture_repos[name]
    expected = repo.expected
    commit_kind = expected.get("commit_ref", "hash")
    commit_ref = (
        None if commit_kind == "before_deadline" else repo.commits[expected["assessed_commit"]]
    )
    deadline = (
        datetime.fromisoformat(expected["deadline"])
        if "deadline" in expected
        else datetime.now(UTC) + timedelta(days=365)
    )

    with import_and_inspect_repo(
        url=f"https://github.com/example-org/{name}",
        commit_ref_kind=commit_kind,
        commit_ref=commit_ref,
        deadline=deadline,
        clone_source=repo.path,
    ) as checkout:
        analysis = analyze_checkout(checkout)
        template_commits = read_template_commits(checkout.path, checkout.template_commit_sha)
        metrics = measure_checkout_metrics(
            checkout,
            analysis,
            deadline=deadline,
            template_commits=template_commits,
        )

    by_ref = {(k[0], k[1]): v for k, v in metrics.items()}
    for fn in expected["functions"]:
        ref = (fn["file"], fn["name"])
        if fn["file"] in set(expected.get("test_files", [])) or "skip" in fn:
            assert ref not in by_ref
            continue
        assert ref in by_ref
        assert by_ref[ref].complexity is not None and by_ref[ref].complexity >= 1
        if "churn" in fn:
            assert by_ref[ref].churn == fn["churn"], ref
        if "late_commit" in fn:
            assert by_ref[ref].late_commit is fn["late_commit"], ref


def test_import_timings_failed_step_keeps_its_time() -> None:
    timings = ImportTimings()
    with timings.measure("blame"):
        pass
    first = timings.seconds["blame"]
    with pytest.raises(ImportAnalysisError), timings.measure("blame"):
        time.sleep(0.02)
        raise ImportAnalysisError("Git took too long.")

    assert timings.failed_step == "blame"
    assert timings.seconds["blame"] >= first + 0.01
    assert set(timings.seconds) == {"blame"}


def test_measure_checkout_metrics_records_timings_and_skipped_flags(
    fixture_repos: dict[str, BuiltRepo],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built = fixture_repos["single_author"]
    deadline = datetime.now(UTC) + timedelta(days=30)

    with import_and_inspect_repo(
        url="https://github.com/example-org/single-author",
        commit_ref_kind="hash",
        commit_ref=built.commits[built.expected["assessed_commit"]],
        deadline=deadline,
        clone_source=built.path,
    ) as checkout:
        ok_timings = ImportTimings()
        analysis = analyze_checkout(checkout, timings=ok_timings)
        assert set(ok_timings.seconds) == {"blame", "extract"}
        ok_metrics = measure_checkout_metrics(
            checkout, analysis, deadline=deadline, timings=ok_timings
        )
        assert set(ok_timings.seconds) == {"blame", "extract", "complexity", "history"}
        assert ok_timings.failed_step is None
        assert ok_timings.history_skipped is False
        assert ok_timings.late_commits_skipped is False

        real_run_git = complexity_mod._run_git

        def _late_commit_check_times_out(
            args: list[str], **kwargs: Any
        ) -> subprocess.CompletedProcess[str]:
            if "--numstat" in args:
                raise ImportAnalysisError("Git took too long.", technical_detail="git_timeout")
            return real_run_git(args, **kwargs)

        monkeypatch.setattr(complexity_mod, "_run_git", _late_commit_check_times_out)
        late_timings = ImportTimings()
        late_metrics = measure_checkout_metrics(
            checkout, analysis, deadline=deadline, timings=late_timings
        )
        assert late_timings.history_skipped is False
        assert late_timings.late_commits_skipped is True
        assert {k: m.churn for k, m in late_metrics.items()} == {
            k: m.churn for k, m in ok_metrics.items()
        }
        assert not any(m.late_commit for m in late_metrics.values())

        monkeypatch.setattr(complexity_mod, "collect_unit_commit_history", lambda *a, **kw: None)
        skipped_timings = ImportTimings()
        metrics = measure_checkout_metrics(
            checkout, analysis, deadline=deadline, timings=skipped_timings
        )
        assert skipped_timings.history_skipped is True
        assert skipped_timings.late_commits_skipped is True
        assert metrics and all(m.churn == 0 and m.late_commit is False for m in metrics.values())
