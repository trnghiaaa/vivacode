"""The fixture repos are built as scripted and their expected.yaml is true.

These tests check the fixtures themselves, against plain Git. The analysis code
(M3-M5) is tested against the same expected.yaml files in its own tests.
"""

import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from tests.fixtures.build_repos import BuiltRepo, build_repo, fixture_names, git

FIXTURES = ["even_split", "late_large_commit", "moved_code", "single_author", "squashed_merge"]
LATE_WINDOW = timedelta(hours=48)
LARGE_COMMIT_LINES = 100


def _blame_keys(repo: BuiltRepo, commit: str, path: str) -> list[str]:
    email_to_key = {
        email.lower(): key for key, emails in repo.expected["authors"].items() for email in emails
    }
    out = git(repo.path, "blame", "-w", "-M", "-C", "--line-porcelain", commit, "--", path)
    emails = [line[13:-1] for line in out.splitlines() if line.startswith("author-mail <")]
    return [email_to_key[e.lower()] for e in emails]


def _assessed(repo: BuiltRepo) -> str:
    return repo.commits[repo.expected["assessed_commit"]]


def _commit_lines(repo: BuiltRepo, sha: str) -> int:
    out = git(repo.path, "show", "--numstat", "--format=", sha)
    return sum(
        int(added) + int(deleted)
        for added, deleted, _ in (line.split("\t") for line in out.splitlines() if line)
    )


def test_fixture_names_are_the_five_from_the_design() -> None:
    assert fixture_names() == FIXTURES


def test_fixture_builds_are_repeatable(tmp_path: Path) -> None:
    first = build_repo("squashed_merge", tmp_path / "a")
    second = build_repo("squashed_merge", tmp_path / "b")
    assert first.commits == second.commits


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_commits_follow_the_script(fixture_repos: dict[str, BuiltRepo], name: str) -> None:
    repo = fixture_repos[name]
    log = git(repo.path, "log", "--reverse", "--format=%H|%ae|%ce|%aI").splitlines()

    assert [line.split("|")[0] for line in log] == list(repo.commits.values())
    for line, step in zip(log, repo.script["commits"], strict=True):
        _, author_email, committer_email, author_date = line.split("|")
        expected = repo.expected["commits"][step["id"]]
        assert author_email in repo.expected["authors"][expected["author"]]
        is_github_squash = committer_email == "noreply@github.com"
        assert bool(expected.get("squash_merge")) == is_github_squash
        if expected.get("mismatch"):
            assert author_email != committer_email
            assert committer_email != "noreply@github.com"
        assert datetime.fromisoformat(author_date) == datetime.fromisoformat(step["date"])
    assert git(repo.path, "status", "--porcelain") == ""


def test_fixture_has_forged_author_commit(fixture_repos: dict[str, BuiltRepo]) -> None:
    mismatched = [
        (name, commit_id)
        for name in FIXTURES
        for commit_id, commit in fixture_repos[name].expected["commits"].items()
        if commit.get("mismatch")
    ]
    assert mismatched == [("even_split", "c5")]


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_file_authorship_matches_blame(
    fixture_repos: dict[str, BuiltRepo], name: str
) -> None:
    repo = fixture_repos[name]
    commit = _assessed(repo)
    files = git(repo.path, "ls-tree", "-r", "--name-only", commit).split()

    assert sorted(files) == sorted(repo.expected["files"])
    for path, lines in repo.expected["files"].items():
        assert dict(Counter(_blame_keys(repo, commit, path))) == lines, path


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_function_authorship_matches_blame(
    fixture_repos: dict[str, BuiltRepo], name: str
) -> None:
    repo = fixture_repos[name]
    commit = _assessed(repo)
    for fn in repo.expected["functions"]:
        label = f"{fn['file']}#{fn['name']}"
        source = git(repo.path, "show", f"{commit}:{fn['file']}").splitlines()
        body = source[fn["start_line"] - 1 : fn["end_line"]]
        assert fn["name"] + "(" in body[0], label
        assert body[-1].strip().startswith("}"), label
        assert all(line.strip() for line in body), f"{label} has a blank line"

        keys = _blame_keys(repo, commit, fn["file"])[fn["start_line"] - 1 : fn["end_line"]]
        counts = Counter(keys)
        assert dict(counts) == fn["lines"], label

        top, top_lines = counts.most_common(1)[0]
        owner = top if top_lines / len(keys) >= 0.6 else None
        assert fn["owner"] == owner, label


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_hotspots_are_owned_candidates_in_two_files(
    fixture_repos: dict[str, BuiltRepo], name: str
) -> None:
    repo = fixture_repos[name]
    functions = {f"{fn['file']}#{fn['name']}": fn for fn in repo.expected["functions"]}
    flagged_low = {
        f["user"] for f in repo.expected["analysis_flags"] if f["type"] == "low_contribution"
    }

    test_files = set(repo.expected.get("test_files", []))
    assert set(repo.expected["hotspots"]) == set(repo.expected["authors"])
    for student, picks in repo.expected["hotspots"].items():
        required = picks["required"]
        owned_candidates = [
            ref
            for ref, fn in functions.items()
            if fn["owner"] == student and "skip" not in fn and fn["file"] not in test_files
        ]
        owned_candidates.extend(
            f"{unit['file']}#block"
            for unit in repo.expected.get("other_units", [])
            if unit["kind"] == "block"
            and unit.get("owner") == student
            and unit["file"] not in test_files
        )
        candidates = list(owned_candidates)
        if len(owned_candidates) < 4:
            candidates.extend(
                ref
                for ref, fn in functions.items()
                if fn["owner"] is None
                and "skip" not in fn
                and fn["file"] not in test_files
                and sum(fn["lines"].values()) > 0
                and fn["lines"].get(student, 0) / sum(fn["lines"].values()) >= 0.30
            )
        # 4-6 candidates (after 30% fallback when needed), so the set doesn't depend on weights.
        assert sorted(required) == sorted(candidates), student
        if len(candidates) >= 4:
            assert 4 <= len(required) <= 6, student
            assert len({ref.split("#")[0] for ref in required}) >= 2, student
            assert student not in flagged_low
        else:
            assert student in flagged_low


@pytest.mark.parametrize("name", FIXTURES)
def test_fixture_short_functions_and_getters_are_marked(
    fixture_repos: dict[str, BuiltRepo], name: str
) -> None:
    for fn in fixture_repos[name].expected["functions"]:
        length = fn["end_line"] - fn["start_line"] + 1
        if length < 5:
            assert fn.get("skip") in {"short", "getter"}, fn["name"]
        else:
            assert "skip" not in fn, fn["name"]


def test_fixture_churn_counts_commits_that_changed_the_function(
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    repo = fixture_repos["single_author"]
    for fn in repo.expected["functions"]:
        if "churn" not in fn:
            continue
        out = git(
            repo.path,
            "log",
            "--format=%H",
            "--no-patch",
            f"-L{fn['start_line']},{fn['end_line']}:{fn['file']}",
            _assessed(repo),
        )
        assert len(out.split()) == fn["churn"], fn["name"]


def test_fixture_instruction_comment_is_on_the_flagged_line(
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    flagged = 0
    for repo in fixture_repos.values():
        for flag in repo.expected["analysis_flags"]:
            if flag["type"] != "instruction_comment":
                continue
            source = git(repo.path, "show", f"{_assessed(repo)}:{flag['file']}").splitlines()
            line = source[flag["line"] - 1]
            assert line.strip().startswith("//")
            assert flag["contains"] in line.lower()
            assert (
                _blame_keys(repo, _assessed(repo), flag["file"])[flag["line"] - 1] == flag["user"]
            )
            flagged += 1
    assert flagged == 1


def test_fixture_late_commits_match_deadline_rules(fixture_repos: dict[str, BuiltRepo]) -> None:
    repo = fixture_repos["late_large_commit"]
    deadline = datetime.fromisoformat(repo.expected["deadline"])
    late_large = []
    before_deadline = None
    for step in repo.script["commits"]:
        when = datetime.fromisoformat(step["date"])
        sha = repo.commits[step["id"]]
        if when <= deadline:
            before_deadline = step["id"]
        if (
            deadline - LATE_WINDOW <= when <= deadline
            and _commit_lines(repo, sha) >= LARGE_COMMIT_LINES
        ):
            late_large.append(step["id"])

    assert late_large == repo.expected["late_large_commits"]
    assert before_deadline == repo.expected["assessed_commit"]
    # The first commit is large too, but a month early.
    assert _commit_lines(repo, repo.commits["c1"]) >= LARGE_COMMIT_LINES

    late_files = set(git(repo.path, "show", "--name-only", "--format=", repo.commits["c4"]).split())
    for fn in repo.expected["functions"]:
        if fn.get("late_commit"):
            assert fn["file"] in late_files, fn["name"]


def test_fixture_notebook_and_no_grammar_file_exist(fixture_repos: dict[str, BuiltRepo]) -> None:
    repo = fixture_repos["single_author"]
    units = {u["kind"]: u for u in repo.expected["other_units"]}
    notebook = json.loads((repo.path / units["notebook_cell"]["file"]).read_text("utf-8"))
    code_cells = [c for c in notebook["cells"] if c["cell_type"] == "code"]
    assert len(code_cells) == units["notebook_cell"]["count"]
    assert all(len(c["source"]) < 5 for c in code_cells)

    vb = (repo.path / units["block"]["file"]).read_text("utf-8").splitlines()
    assert 30 < len(vb) <= 60  # one or two ~30-line blocks
