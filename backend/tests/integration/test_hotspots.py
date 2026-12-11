"""Integration tests for M5 hot-spot persistence, recomputation, flags, and endpoints."""

from __future__ import annotations

import uuid
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_function_unit,
    create_job,
    create_repository,
    create_team,
    create_user,
    csrf_headers,
    sign_in,
)
from tests.fixtures.build_repos import BuiltRepo

from vivacode.config import Settings
from vivacode.jobs.worker import JobWorker
from vivacode.models import (
    AnalysisFlag,
    Authorship,
    Course,
    FunctionUnit,
    HotSpot,
    Job,
    Repository,
    User,
)
from vivacode.services.repositories import make_import_job_handler


@contextmanager
def _cleanup_committed_records(engine: Engine) -> Generator[dict[str, list[uuid.UUID]], None, None]:
    tracker: dict[str, list[uuid.UUID]] = {"courses": [], "users": []}
    try:
        yield tracker
    finally:
        with sessionmaker(bind=engine, expire_on_commit=False)() as cleanup:
            if tracker["courses"]:
                cleanup.execute(delete(Job).where(Job.course_id.in_(tracker["courses"])))
                cleanup.execute(delete(Course).where(Course.id.in_(tracker["courses"])))
            if tracker["users"]:
                cleanup.execute(delete(User).where(User.id.in_(tracker["users"])))
            cleanup.commit()


def _create_app_for_committed_test(test_settings: Settings, db_engine: Engine):
    from vivacode.db import get_session
    from vivacode.main import create_app

    app = create_app(settings=test_settings)
    factory = sessionmaker(bind=db_engine, expire_on_commit=False)

    def _session():
        with factory() as s:
            yield s

    app.dependency_overrides[get_session] = _session
    return app


def _setup_committed_repo(
    db_engine: Engine,
    tracker: dict[str, list[uuid.UUID]],
    *,
    students: list[tuple[str, str]],
    commit_ref_kind: str = "before_deadline",
    commit_ref: str | None = None,
    deadline: datetime | None = None,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, dict[str, uuid.UUID]]:
    with sessionmaker(bind=db_engine, expire_on_commit=False)() as s:
        lecturer = create_user(s, role="lecturer")
        course = create_course(s, owner=lecturer)
        assignment = create_assignment(
            s,
            course=course,
            deadline=deadline or (datetime.now(UTC) + timedelta(days=7)),
        )
        team = create_team(s, assignment=assignment, name="Team M5")
        student_ids: dict[str, uuid.UUID] = {}
        for display_name, email in students:
            stu = create_user(s, role="student", display_name=display_name, email=email)
            add_course_member(s, course=course, user=stu, role="student")
            add_team_member(s, team=team, user=stu)
            student_ids[email.lower()] = stu.id
            tracker["users"].append(stu.id)

        repo = create_repository(
            s,
            team=team,
            commit_ref_kind=commit_ref_kind,
            commit_ref=commit_ref,
        )
        create_job(s, course=course, job_type="import", target_id=repo.id)
        tracker["courses"].append(course.id)
        tracker["users"].append(lecturer.id)
        s.commit()
        return lecturer.id, course.id, team.id, repo.id, student_ids


def test_hotspot_and_analysis_flag_constraints_and_cascades(db_session: Session) -> None:
    user = create_user(db_session, role="student")
    repo = create_repository(db_session)
    unit = create_function_unit(db_session, repository=repo, name="fn", start_line=1, end_line=10)

    hs = HotSpot(
        function_id=unit.id,
        user_id=user.id,
        score=Decimal("0.750"),
        rank=1,
        signals={
            "complexity": 2,
            "lines": 10,
            "churn": 1,
            "late_commit": False,
            "shared": False,
            "ownership": 1.0,
        },
        late_commit=False,
    )
    db_session.add(hs)
    db_session.flush()

    # Duplicate (function_id, user_id) violates UniqueConstraint.
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            HotSpot(
                function_id=unit.id,
                user_id=user.id,
                score=Decimal("0.500"),
                rank=2,
                signals={},
            )
        )
        db_session.flush()

    # Score outside [0, 1] or rank < 1 violates CheckConstraint.
    unit2 = create_function_unit(
        db_session, repository=repo, name="fn2", start_line=12, end_line=20
    )
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            HotSpot(
                function_id=unit2.id,
                user_id=user.id,
                score=Decimal("1.500"),
                rank=1,
                signals={},
            )
        )
        db_session.flush()

    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            HotSpot(
                function_id=unit2.id,
                user_id=user.id,
                score=Decimal("0.500"),
                rank=0,
                signals={},
            )
        )
        db_session.flush()

    # AnalysisFlag invalid type or line < 1 violates CheckConstraint.
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            AnalysisFlag(repository_id=repo.id, user_id=user.id, type="bad_type", detail="Invalid")
        )
        db_session.flush()

    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.add(
            AnalysisFlag(
                repository_id=repo.id,
                user_id=user.id,
                type="instruction_comment",
                file_path="a.java",
                line=0,
                detail="Line check",
            )
        )
        db_session.flush()


@pytest.mark.parametrize(
    "fixture_name,students,expected_low_emails",
    [
        ("single_author", [("An Nguyen", "an.nguyen@example.test")], set()),
        (
            "squashed_merge",
            [
                ("Giang Ho", "giang.ho@example.test"),
                ("Hoa Dang", "hoa.dang@example.test"),
                ("Khanh Bui", "khanh.bui@example.test"),
            ],
            {"khanh.bui@example.test"},
        ),
        (
            "late_large_commit",
            [("Lan Phan", "lan.phan@example.test"), ("Minh Do", "minh.do@example.test")],
            set(),
        ),
    ],
)
def test_import_persists_metrics_hotspots_and_flags_matching_fixtures(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
    fixture_name: str,
    students: list[tuple[str, str]],
    expected_low_emails: set[str],
) -> None:
    fixture = fixture_repos[fixture_name]
    commit_kind = fixture.expected.get("commit_ref", "hash")
    commit_ref = (
        None
        if commit_kind == "before_deadline"
        else fixture.commits[fixture.expected["assessed_commit"]]
    )
    deadline = (
        datetime.fromisoformat(fixture.expected["deadline"])
        if "deadline" in fixture.expected
        else None
    )

    with _cleanup_committed_records(db_engine) as tracker:
        lecturer_id, _, _, repo_id, student_ids = _setup_committed_repo(
            db_engine,
            tracker,
            students=students,
            commit_ref_kind=commit_kind,
            commit_ref=commit_ref,
            deadline=deadline,
        )
        handler = make_import_job_handler(
            test_settings, _clone_source_resolver=lambda _r: fixture.path
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        app = _create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, lecturer_id)
                assert lecturer is not None
                sign_in(client, lecturer)

            hs_resp = client.get(f"/api/v1/repositories/{repo_id}/hotspots")
            flags_resp = client.get(f"/api/v1/repositories/{repo_id}/flags")
            assert hs_resp.status_code == 200
            assert flags_resp.status_code == 200

            hotspots = hs_resp.json()
            flags = flags_resp.json()

            # Deterministic ordering: user_id asc, rank asc.
            sort_keys = [(h["user_id"], h["rank"]) for h in hotspots]
            assert sort_keys == sorted(sort_keys)

            # Match expected.yaml hotspots per student.
            id_to_key = {}
            for skey, emails in fixture.expected["authors"].items():
                for em in emails:
                    if em.lower() in student_ids:
                        id_to_key[str(student_ids[em.lower()])] = skey

            picked_by_student: dict[str, set[str]] = {
                k: set() for k in fixture.expected["hotspots"]
            }
            for item in hotspots:
                skey = id_to_key[item["user_id"]]
                ref_name = "block" if item["name"].startswith("block ") else item["name"]
                picked_by_student[skey].add(f"{item['file_path']}#{ref_name}")
            for skey, exp in fixture.expected["hotspots"].items():
                assert picked_by_student[skey] == set(exp["required"])

            # Verify low_contribution flags & safe detail text (no names, emails, tokens, code).
            low_flags = [f for f in flags if f["type"] == "low_contribution"]
            assert {f["user_id"] for f in low_flags} == {
                str(student_ids[em]) for em in expected_low_emails
            }
            for f in low_flags:
                for display_name, email in students:
                    assert display_name not in f["detail"]
                    assert email not in f["detail"]

        # Verify persisted FunctionUnit metrics (complexity, churn, late_commit).
        with session_factory() as s:
            units = s.scalars(
                select(FunctionUnit).where(FunctionUnit.repository_id == repo_id)
            ).all()
            by_ref = {(u.file_path, u.name): u for u in units}
            if fixture_name == "single_author":
                assert by_ref[("src/main/java/library/Library.java", "checkout")].churn == 3
                assert by_ref[("legacy/ReportExport.vb", "block 1")].complexity is None
            if fixture_name == "late_large_commit":
                assert by_ref[("js/scoring.js", "scoreAnswers")].late_commit is True
                assert by_ref[("js/quiz.js", "checkAnswer")].late_commit is False


def test_put_authors_recomputes_without_clone_preserves_other_flags_and_failed_reimport_is_atomic(
    db_engine: Engine,
    test_settings: Settings,
    fixture_repos: dict[str, BuiltRepo],
) -> None:
    fixture = fixture_repos["even_split"]
    binh_email = "binh.tran@example.test"
    binh_noreply = "81234567+binhtran@users.noreply.github.com"
    chi_email = "chi.le@example.test"

    with _cleanup_committed_records(db_engine) as tracker:
        lecturer_id, course_id, team_id, repo_id, student_ids = _setup_committed_repo(
            db_engine,
            tracker,
            students=[("Binh Tran", binh_email), ("Chi Le", chi_email)],
            commit_ref_kind="hash",
            commit_ref=fixture.commits["c4"],
        )
        binh_id = student_ids[binh_email]
        chi_id = student_ids[chi_email]

        handler = make_import_job_handler(
            test_settings, _clone_source_resolver=lambda _r: fixture.path
        )
        session_factory = sessionmaker(bind=db_engine, expire_on_commit=False)
        worker = JobWorker(session_factory=session_factory, handlers={"import": handler})
        assert worker.run_once() is True

        # Seed a non-low_contribution flag (commit_mismatch) to verify it survives recompute.
        with session_factory() as s:
            s.add(
                AnalysisFlag(
                    repository_id=repo_id,
                    user_id=chi_id,
                    type="commit_mismatch",
                    file_path="src/main/java/shop/Payment.java",
                    line=22,
                    detail="Commit author differs from committer.",
                )
            )
            s.commit()

        app = _create_app_for_committed_test(test_settings, db_engine)
        with TestClient(app, base_url="https://testserver") as client:
            with session_factory() as s:
                lecturer = s.get(User, lecturer_id)
                assert lecturer is not None
                sign_in(client, lecturer)

            # Before mapping noreply, Binh already has 3 owned + 1 shared (Cart.total).
            # Now ignore Binh's main email so Binh drops to 0 suitable units -> low_contribution!
            authors = client.get(f"/api/v1/repositories/{repo_id}/authors").json()
            binh_main_alias = next(a for a in authors if a["email"] == binh_email)
            noreply_alias = next(a for a in authors if a["email"] == binh_noreply)

            resp_ignore = client.put(
                f"/api/v1/repositories/{repo_id}/authors",
                json={"authors": [{"id": binh_main_alias["id"], "ignored": True}]},
                headers=csrf_headers(client),
            )
            assert resp_ignore.status_code == 200
            flags_after_ignore = client.get(f"/api/v1/repositories/{repo_id}/flags").json()
            assert sorted(f["type"] for f in flags_after_ignore) == [
                "commit_mismatch",
                "low_contribution",
            ]
            assert next(f for f in flags_after_ignore if f["type"] == "low_contribution")[
                "user_id"
            ] == str(binh_id)

            # Now map both Binh emails -> recomputed purely from DB, low_contribution clears,
            # commit_mismatch stays intact, and Binh gets all 4 expected hot spots!
            resp_map = client.put(
                f"/api/v1/repositories/{repo_id}/authors",
                json={
                    "authors": [
                        {"id": binh_main_alias["id"], "user_id": str(binh_id), "ignored": False},
                        {"id": noreply_alias["id"], "user_id": str(binh_id), "ignored": False},
                    ]
                },
                headers=csrf_headers(client),
            )
            assert resp_map.status_code == 200

            flags_after_map = client.get(f"/api/v1/repositories/{repo_id}/flags").json()
            assert [f["type"] for f in flags_after_map] == ["commit_mismatch"]

            hs_after_map = client.get(f"/api/v1/repositories/{repo_id}/hotspots").json()
            binh_refs = {
                f"{h['file_path']}#{h['name']}"
                for h in hs_after_map
                if h["user_id"] == str(binh_id)
            }
            assert binh_refs == set(fixture.expected["hotspots"]["binh"]["required"])

            # Failed re-import preserves prior HotSpot, FunctionUnit, Authorship, and flag rows.
            reimport = client.post(
                f"/api/v1/teams/{team_id}/repository",
                json={
                    "url": "https://github.com/example-org/fixture-repo",
                    "commit": {"kind": "hash", "value": "0" * 40},
                    "exclude_patterns": [],
                },
                headers=csrf_headers(client),
            )
            assert reimport.status_code == 202
            assert worker.run_once() is True

            with session_factory() as s:
                repo = s.get(Repository, repo_id)
                assert repo is not None and repo.status == "failed"
                assert len(
                    s.scalars(
                        select(HotSpot)
                        .join(FunctionUnit, FunctionUnit.id == HotSpot.function_id)
                        .where(FunctionUnit.repository_id == repo_id)
                    ).all()
                ) == len(hs_after_map)
                assert (
                    len(
                        s.scalars(
                            select(AnalysisFlag).where(AnalysisFlag.repository_id == repo_id)
                        ).all()
                    )
                    == 1
                )
                assert (
                    len(
                        s.scalars(
                            select(Authorship)
                            .join(FunctionUnit, FunctionUnit.id == Authorship.function_id)
                            .where(FunctionUnit.repository_id == repo_id)
                        ).all()
                    )
                    > 0
                )


def test_hotspots_and_flags_permissions_and_unanalysed_conflict(
    client: TestClient, db_session: Session
) -> None:
    lecturer = create_user(db_session, role="lecturer")
    tutor = create_user(db_session, role="tutor")
    student = create_user(db_session, role="student")
    other_lecturer = create_user(db_session, role="lecturer")

    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    add_course_member(db_session, course=course, user=student, role="student")
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)

    pending_repo = create_repository(db_session, team=team, status="pending", analysed_at=None)
    now = datetime.now(UTC)
    team2 = create_team(db_session, assignment=assignment, name="Team 2")
    analysed_repo = create_repository(
        db_session,
        team=team2,
        commit_sha="c" * 40,
        commit_committed_at=now - timedelta(hours=1),
        status="analysed",
        analysed_at=now,
    )

    # Unanalysed repo returns 409 conflict.
    sign_in(client, lecturer)
    for suffix in ("hotspots", "flags"):
        r409 = client.get(f"/api/v1/repositories/{pending_repo.id}/{suffix}")
        assert r409.status_code == 409
        assert r409.json()["error"]["code"] == "conflict"

        # Analysed repo returns 200 for lecturer and tutor.
        assert client.get(f"/api/v1/repositories/{analysed_repo.id}/{suffix}").status_code == 200

    sign_in(client, tutor)
    for suffix in ("hotspots", "flags"):
        assert client.get(f"/api/v1/repositories/{analysed_repo.id}/{suffix}").status_code == 200

    # Student and other-course lecturer get 404.
    for denied in (student, other_lecturer):
        sign_in(client, denied)
        for suffix in ("hotspots", "flags"):
            resp = client.get(f"/api/v1/repositories/{analysed_repo.id}/{suffix}")
            assert resp.status_code == 404
            assert resp.json()["error"]["code"] == "not_found"
