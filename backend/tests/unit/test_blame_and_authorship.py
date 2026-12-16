"""Unit tests for git blame parsing, template exclusion, shares, and all 5 fixtures (M4)."""

from __future__ import annotations

import uuid
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from tests.fixtures.build_repos import BuiltRepo, git

from vivacode.analysis.blame import (
    OWNERSHIP_THRESHOLD,
    analyze_checkout,
    compute_unit_shares,
    decode_line_emails,
    encode_line_emails,
    parse_blame_porcelain,
)
from vivacode.analysis.clone import import_and_inspect_repo

FIXTURES = ["even_split", "late_large_commit", "moved_code", "single_author", "squashed_merge"]


def test_parse_blame_porcelain_excludes_template_commits_and_encodes_round_trip() -> None:
    sha_template = "a" * 40
    sha_student = "b" * 40
    porcelain = (
        f"{sha_template} 1 1 1\n"
        "author Template Bot\n"
        "author-mail <template@example.edu>\n"
        "\tpackage shop;\n"
        f"{sha_student} 2 2 1\n"
        "author An Nguyen\n"
        "author-mail <An.Nguyen@Example.EDU>\n"
        "\tpublic class Cart {}\n"
    )
    line_emails, names = parse_blame_porcelain(porcelain, template_commits={sha_template})
    assert line_emails == [None, "an.nguyen@example.edu"]
    assert names == {"an.nguyen@example.edu": "An Nguyen"}

    encoded = encode_line_emails(line_emails)
    assert encoded == {"emails": ["an.nguyen@example.edu"], "lines": [None, 0]}
    assert decode_line_emails(encoded) == line_emails


def test_compute_unit_shares_counts_all_non_template_lines_and_60_percent_boundary() -> None:
    u_a = uuid.uuid4()
    u_b = uuid.uuid4()
    email_map = {"a@example.edu": u_a, "b@example.edu": u_b}

    # 10 lines: 2 template (None), 4 unmapped/ignored, 4 owned by A -> 4 / 8 = 0.5000 (shared).
    lines = [
        None,
        None,
        "a@example.edu",
        "a@example.edu",
        "a@example.edu",
        "a@example.edu",
        "unmapped@example.edu",
        "bot@example.edu",
        "unmapped@example.edu",
        "unmapped@example.edu",
    ]
    shares = compute_unit_shares(1, 10, lines, email_map)
    assert shares == [(u_a, 4, Decimal("0.5000"))]
    assert shares[0][2] < OWNERSHIP_THRESHOLD

    # 3 of 5 non-template lines = exactly 0.6000 -> owned.
    exact_60 = ["a@example.edu"] * 3 + ["b@example.edu"] * 2
    owned_shares = compute_unit_shares(1, 5, exact_60, email_map)
    assert dict((u, (cnt, sh)) for u, cnt, sh in owned_shares) == {
        u_a: (3, Decimal("0.6000")),
        u_b: (2, Decimal("0.4000")),
    }
    assert owned_shares[0][2] >= OWNERSHIP_THRESHOLD


def test_compute_unit_shares_keeps_ignored_emails_in_denominator() -> None:
    """D1: ignored/unmapped emails stay in the denominator; only template lines are excluded."""
    u_a = uuid.uuid4()
    email_map = {"a@example.edu": u_a}

    ignored_lines = ["ignored-bot@example.edu"] * 9 + ["a@example.edu"]
    assert compute_unit_shares(1, 10, ignored_lines, email_map) == [(u_a, 1, Decimal("0.1000"))]

    template_lines: list[str | None] = [None] * 9 + ["a@example.edu"]
    assert compute_unit_shares(1, 10, template_lines, email_map) == [(u_a, 1, Decimal("1.0000"))]


def test_analyze_checkout_excludes_template_commit_and_keeps_skipped_files(tmp_path: Path) -> None:
    src = tmp_path / "src"
    src.mkdir()
    git(src, "init")
    git(src, "config", "user.name", "Template Author")
    git(src, "config", "user.email", "template@example.edu")
    (src / "App.java").write_text(
        "public class App {\n    int base() {\n        return 1;\n    }\n}\n",
        encoding="utf-8",
    )
    (src / "logo.bin").write_bytes(b"\x00\x01\x02PNG")
    git(src, "add", ".")
    git(src, "commit", "-m", "Template commit")
    template_sha = git(src, "rev-parse", "HEAD").strip()

    git(src, "config", "user.name", "Student One")
    git(src, "config", "user.email", "student1@example.edu")
    (src / "App.java").write_text(
        "public class App {\n"
        "    int base() {\n"
        "        return 1;\n"
        "    }\n"
        "    int feature() {\n"
        "        return 42;\n"
        "    }\n"
        "}\n",
        encoding="utf-8",
    )
    git(src, "add", "App.java")
    git(src, "commit", "-m", "Add feature")

    with import_and_inspect_repo(
        url="https://github.com/example-org/template-test",
        commit_ref_kind="before_deadline",
        commit_ref=None,
        deadline=datetime.now(UTC),
        template_commit=template_sha,
        clone_source=src,
    ) as checkout:
        analysis = analyze_checkout(checkout)

    assert [(s.path, s.reason) for s in analysis.skipped_files] == [("logo.bin", "binary")]
    assert len(analysis.files) == 1
    app_file = analysis.files[0]
    assert app_file.path == "App.java"
    # Lines 1..4 + line 8 come from template_sha -> None; lines 5..7 come from student1.
    assert app_file.line_emails == [
        None,
        None,
        None,
        None,
        "student1@example.edu",
        "student1@example.edu",
        "student1@example.edu",
        None,
    ]
    assert [(a.email, a.commits, a.lines) for a in analysis.authors] == [
        ("student1@example.edu", 1, 3)
    ]


@pytest.mark.parametrize("name", FIXTURES)
def test_analyze_checkout_matches_fixture_expected_yaml(
    fixture_repos: dict[str, BuiltRepo],
    name: str,
) -> None:
    repo = fixture_repos[name]
    expected = repo.expected

    email_to_key = {
        email.lower(): student_key
        for student_key, emails in expected["authors"].items()
        for email in emails
    }
    key_to_uuid = {
        student_key: uuid.uuid5(uuid.NAMESPACE_DNS, f"{name}.{student_key}")
        for student_key in expected["authors"]
    }
    uuid_to_key = {uid: key for key, uid in key_to_uuid.items()}
    email_to_uuid = {email: key_to_uuid[key] for email, key in email_to_key.items()}

    commit_kind = expected.get("commit_ref", "hash")
    commit_ref = (
        None if commit_kind == "before_deadline" else repo.commits[expected["assessed_commit"]]
    )
    deadline = (
        datetime.fromisoformat(expected["deadline"])
        if "deadline" in expected
        else datetime.now(UTC)
    )

    with import_and_inspect_repo(
        url=f"https://github.com/example-org/{name}",
        commit_ref_kind=commit_kind,
        commit_ref=commit_ref,
        deadline=deadline,
        clone_source=repo.path,
    ) as checkout:
        analysis = analyze_checkout(checkout)

    files_by_path = {f.path: f for f in analysis.files}
    assert sorted(files_by_path) == sorted(expected["files"])

    for path, expected_counts in expected["files"].items():
        actual_counts = dict(
            Counter(
                email_to_key[email]
                for email in files_by_path[path].line_emails
                if email is not None
            )
        )
        assert actual_counts == expected_counts, path

    # Non-test functions in expected.yaml must match extracted units on every field.
    test_files = set(expected.get("test_files", []))
    expected_funcs = {
        (fn["file"], fn["name"]): fn for fn in expected["functions"] if fn["file"] not in test_files
    }
    actual_funcs = {
        (unit.file_path, unit.name): unit
        for f in analysis.files
        if f.path not in test_files
        for unit in f.units
        if unit.kind == "function"
    }
    assert sorted(actual_funcs) == sorted(expected_funcs)

    for key, exp_fn in expected_funcs.items():
        unit = actual_funcs[key]
        assert unit.kind == exp_fn["kind"], key
        assert unit.start_line == exp_fn["start_line"], key
        assert unit.end_line == exp_fn["end_line"], key
        assert unit.best_effort is False, key

        shares = compute_unit_shares(
            unit.start_line,
            unit.end_line,
            files_by_path[unit.file_path].line_emails,
            email_to_uuid,
        )
        actual_lines = {uuid_to_key[uid]: count for uid, count, _ in shares}
        assert actual_lines == exp_fn["lines"], key

        owned = [uuid_to_key[uid] for uid, _, share in shares if share >= OWNERSHIP_THRESHOLD]
        assert len(owned) <= 1
        actual_owner = owned[0] if owned else None
        assert actual_owner == exp_fn["owner"], key

    # Notebook cells and fallback blocks in single_author.
    for other in expected.get("other_units", []):
        file_obj = files_by_path[other["file"]]
        matching_units = [u for u in file_obj.units if u.kind == other["kind"]]
        if "count" in other:
            assert len(matching_units) == other["count"], other["file"]
        if "min_count" in other:
            assert other["min_count"] <= len(matching_units) <= other["max_count"], other["file"]
        if "best_effort" in other:
            assert all(u.best_effort is other["best_effort"] for u in matching_units)
        for u in matching_units:
            shares = compute_unit_shares(
                u.start_line, u.end_line, file_obj.line_emails, email_to_uuid
            )
            owned = [uuid_to_key[uid] for uid, _, share in shares if share >= OWNERSHIP_THRESHOLD]
            assert owned == [other["owner"]]
