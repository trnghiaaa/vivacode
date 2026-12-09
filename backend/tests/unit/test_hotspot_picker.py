"""Unit tests for M5 hot-spot scoring, filtering, 30% fallback, and all 5 fixtures."""

from __future__ import annotations

import base64
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError
from tests.fixtures.build_repos import BuiltRepo

from vivacode.analysis.blame import (
    analyze_checkout,
    compute_unit_shares,
    read_template_commits,
)
from vivacode.analysis.clone import import_and_inspect_repo
from vivacode.analysis.complexity import measure_checkout_metrics, unit_key
from vivacode.analysis.hotspots import (
    HotspotUnitInput,
    HotspotWeights,
    pick_repository_hotspots,
)
from vivacode.config import Settings

FIXTURES = ["even_split", "late_large_commit", "moved_code", "single_author", "squashed_merge"]


def _make_unit(
    *,
    file_path: str = "src/App.java",
    name: str = "work",
    kind: str = "function",
    best_effort: bool = False,
    start_line: int = 1,
    lines: int = 10,
    complexity: int | None = 3,
    churn: int = 1,
    late_commit: bool = False,
    shares: dict[uuid.UUID, Decimal] | None = None,
    source_lines: list[str] | None = None,
) -> HotspotUnitInput:
    end_line = start_line + lines - 1
    body = source_lines or [f"line {i}" for i in range(1, end_line + 1)]
    return HotspotUnitInput(
        unit_id=uuid.uuid4(),
        file_path=file_path,
        language="java",
        kind=kind,
        best_effort=best_effort,
        name=name,
        start_line=start_line,
        end_line=end_line,
        complexity=complexity,
        churn=churn,
        late_commit=late_commit,
        source_lines=body,
        shares=shares or {},
    )


def test_thirty_percent_shared_fallback_and_low_contribution_rules() -> None:
    student_a = uuid.uuid4()
    student_b = uuid.uuid4()
    student_c = uuid.uuid4()

    # Student A owns 3 functions + has 44% of one shared function (total 4 -> no low_contribution).
    # Student B has 2 owned + 35% of shared_c (3 total -> low_contribution),
    # and 29% of shared_below (must be ignored), plus 35% of owned_by_c (must be ignored).
    units = [
        _make_unit(file_path="src/A1.java", name="a1", shares={student_a: Decimal("1.0000")}),
        _make_unit(file_path="src/A1.java", name="a2", shares={student_a: Decimal("0.9000")}),
        _make_unit(file_path="src/A2.java", name="a3", shares={student_a: Decimal("0.8000")}),
        _make_unit(
            file_path="src/Shared.java",
            name="shared_ab",
            shares={student_a: Decimal("0.4400"), student_b: Decimal("0.5600")},
        ),
        _make_unit(file_path="src/B1.java", name="b1", shares={student_b: Decimal("1.0000")}),
        _make_unit(file_path="src/B2.java", name="b2", shares={student_b: Decimal("0.7000")}),
        _make_unit(
            file_path="src/Shared2.java",
            name="shared_below",
            shares={student_b: Decimal("0.2900"), student_c: Decimal("0.5500")},
        ),
        _make_unit(
            file_path="src/OwnedC.java",
            name="owned_by_c",
            shares={student_b: Decimal("0.3500"), student_c: Decimal("0.6500")},
        ),
    ]

    result = pick_repository_hotspots(student_ids=[student_a, student_b], units=units)

    by_user: dict[uuid.UUID, list] = {student_a: [], student_b: []}
    for hs in result.hotspots:
        by_user[hs.user_id].append(hs)

    assert [h.name for h in by_user[student_a]]
    assert sorted(h.name for h in by_user[student_a]) == ["a1", "a2", "a3", "shared_ab"]
    shared_pick = next(h for h in by_user[student_a] if h.name == "shared_ab")
    assert shared_pick.signals["shared"] is True
    assert shared_pick.signals["ownership"] == pytest.approx(0.44)

    # Student B had >= 4? Wait: B owned b1, b2 (2) and shared_ab (56%, <60% -> shared fallback!).
    # So B got b1, b2, shared_ab = 3 candidates -> triggers low_contribution!
    assert sorted(h.name for h in by_user[student_b]) == ["b1", "b2", "shared_ab"]
    assert [f.user_id for f in result.low_contribution_flags] == [student_b]
    assert "3 suitable functions" in result.low_contribution_flags[0].detail


def test_equal_value_normalization_and_missing_complexity() -> None:
    student = uuid.uuid4()
    # All candidates have identical complexity=None, lines=10, churn=0, late_commit=False,
    # and ownership=1.0: lines scales to 1.0 (>0), churn scales to 0.0 (==0), late=0.0, own=1.0.
    # Score = (1.0 + 0.0 + 0.0 + 1.0) / 4 = 0.500.
    units = [
        _make_unit(
            file_path="src/A.java",
            name="u1",
            lines=10,
            complexity=None,
            churn=0,
            shares={student: Decimal("1.0000")},
        ),
        _make_unit(
            file_path="src/B.java",
            name="u2",
            lines=10,
            complexity=None,
            churn=0,
            shares={student: Decimal("1.0000")},
        ),
    ]
    result = pick_repository_hotspots(student_ids=[student], units=units)
    assert len(result.hotspots) == 2
    assert all(h.score == Decimal("0.500") for h in result.hotspots)
    assert all(h.signals["complexity"] is None for h in result.hotspots)


def test_two_file_diversity_swap_and_top_six_cap() -> None:
    student = uuid.uuid4()
    # 7 higher-scoring functions in Main.java, 1 lower-scoring function in Util.java.
    units = [
        _make_unit(
            file_path="src/Main.java",
            name=f"m{i}",
            lines=12 + i,
            complexity=2 + i,
            churn=1 + i,
            shares={student: Decimal("1.0000")},
        )
        for i in range(7)
    ]
    units.append(
        _make_unit(
            file_path="src/Util.java",
            name="helper",
            lines=6,
            complexity=1,
            churn=0,
            shares={student: Decimal("0.7000")},
        )
    )

    result = pick_repository_hotspots(student_ids=[student], units=units)
    assert len(result.hotspots) == 6
    assert [h.rank for h in result.hotspots] == [1, 2, 3, 4, 5, 6]
    assert {h.file_path for h in result.hotspots} == {"src/Main.java", "src/Util.java"}
    assert any(h.name == "helper" for h in result.hotspots)
    assert result.low_contribution_flags == []


def test_best_effort_blocks_and_latest_dir_allowed_while_short_and_getters_skipped() -> None:
    student = uuid.uuid4()
    units = [
        _make_unit(
            file_path="latest/Service.vb",
            name="block 1",
            kind="block",
            best_effort=True,
            lines=20,
            complexity=None,
            shares={student: Decimal("1.0000")},
        ),
        _make_unit(
            file_path="notebooks/work.ipynb",
            name="cell 1",
            kind="notebook_cell",
            best_effort=True,
            lines=6,
            complexity=None,
            shares={student: Decimal("1.0000")},
        ),
        _make_unit(
            file_path="notebooks/work.ipynb",
            name="cell 2",
            kind="notebook_cell",
            best_effort=True,
            lines=4,
            complexity=None,
            shares={student: Decimal("1.0000")},
        ),
        _make_unit(
            file_path="src/test/ServiceTest.java",
            name="testRun",
            lines=12,
            shares={student: Decimal("1.0000")},
        ),
        _make_unit(
            file_path="src/Order.java",
            name="getId",
            start_line=1,
            lines=3,
            source_lines=["public int getId() {", "    return id;", "}"],
            shares={student: Decimal("1.0000")},
        ),
    ]

    result = pick_repository_hotspots(
        student_ids=[student],
        units=units,
        weights=HotspotWeights(
            complexity=2.0, lines=1.0, churn=1.0, late_commit=1.0, ownership=1.0
        ),
    )
    assert [(h.file_path, h.name, h.best_effort) for h in result.hotspots] == [
        ("latest/Service.vb", "block 1", True),
        ("notebooks/work.ipynb", "cell 1", True),
    ]
    assert len(result.low_contribution_flags) == 1


def test_settings_rejects_negative_or_all_zero_hotspot_weights() -> None:
    common = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://u:p@127.0.0.1:5432/db",
        "session_secret": "s",
        "token_encryption_key": base64.urlsafe_b64encode(
            b"test-token-encryption-key-32byte"
        ).decode("ascii"),
        "cron_secret": "c",
    }
    with pytest.raises(ValidationError):
        Settings(**common, hotspot_weight_lines=-0.1)
    with pytest.raises(ValidationError):
        Settings(
            **common,
            hotspot_weight_complexity=0.0,
            hotspot_weight_lines=0.0,
            hotspot_weight_churn=0.0,
            hotspot_weight_late_commit=0.0,
            hotspot_weight_ownership=0.0,
        )


@pytest.mark.parametrize("name", FIXTURES)
def test_picker_matches_fixture_expected_yaml(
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

    unit_inputs: list[HotspotUnitInput] = []
    for analysed in analysis.files:
        source_lines = analysed.content.split("\n") if analysed.content else []
        for unit in analysed.units:
            shares = {
                uid: share
                for uid, _, share in compute_unit_shares(
                    unit.start_line,
                    unit.end_line,
                    analysed.line_emails,
                    email_to_uuid,
                )
            }
            unit_metrics = metrics.get(unit_key(unit))
            unit_inputs.append(
                HotspotUnitInput(
                    unit_id=None,
                    file_path=unit.file_path,
                    language=unit.language,
                    kind=unit.kind,
                    best_effort=unit.best_effort,
                    name=unit.name,
                    start_line=unit.start_line,
                    end_line=unit.end_line,
                    complexity=unit_metrics.complexity if unit_metrics else None,
                    churn=unit_metrics.churn if unit_metrics else 0,
                    late_commit=unit_metrics.late_commit if unit_metrics else False,
                    source_lines=source_lines,
                    shares=shares,
                )
            )

    result = pick_repository_hotspots(
        student_ids=list(key_to_uuid.values()),
        units=unit_inputs,
    )

    picked_by_student: dict[str, set[str]] = {key: set() for key in key_to_uuid}
    for hs in result.hotspots:
        student_key = uuid_to_key[hs.user_id]
        ref_name = "block" if hs.kind == "block" else hs.name
        picked_by_student[student_key].add(f"{hs.file_path}#{ref_name}")
        assert Decimal("0.000") <= hs.score <= Decimal("1.000")
        assert set(hs.signals) == {
            "complexity",
            "lines",
            "churn",
            "late_commit",
            "shared",
            "ownership",
        }

    for student_key, expected_picks in expected["hotspots"].items():
        assert picked_by_student[student_key] == set(expected_picks["required"]), (
            name,
            student_key,
        )

    actual_low = {uuid_to_key[flag.user_id] for flag in result.low_contribution_flags}
    expected_low = {
        flag["user"] for flag in expected["analysis_flags"] if flag["type"] == "low_contribution"
    }
    assert actual_low == expected_low, name
