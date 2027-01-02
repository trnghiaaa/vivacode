import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_git_alias,
    create_job,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.models import Assignment, Course, Job, User
from vivacode.schemas.assignments import default_assignment_settings


def _send(client: TestClient, method: str, path: str, body: Any = None) -> Any:
    return client.request(method, f"/api/v1{path}", json=body, headers=csrf_headers(client))


def _owner_course(db_session: Session) -> tuple[User, Course]:
    owner = create_user(db_session, role="lecturer")
    return owner, create_course(db_session, owner=owner)


def _student(db_session: Session, course: Course, name: str) -> User:
    user = create_user(db_session, role="student", display_name=name, password=None)
    add_course_member(db_session, course=course, user=user, role="student")
    return user


def _lock(db_session: Session, assignment: Assignment) -> None:
    assignment.settings_locked_at = datetime.now(UTC)
    db_session.commit()


# Create ----------------------------------------------------------------------------------


def test_create_assignment_stores_utc_times_and_default_settings(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    sign_in(client, owner)

    resp = _send(
        client,
        "POST",
        f"/courses/{course.id}/assignments",
        {
            "title": " Group project ",
            "deadline": "2027-01-10T23:59:00+07:00",
            "viva_opens_at": "2027-01-12T09:00:00+07:00",
            "viva_closes_at": "2027-01-19T17:00:00+07:00",
        },
    )

    assert resp.status_code == 201
    body = resp.json()
    assert body["title"] == "Group project"
    assert body["progress"]["vivas_done"] == {"done": 0, "total": 0}
    assignment = db_session.get(Assignment, uuid.UUID(body["id"]))
    assert assignment is not None
    assert assignment.deadline == datetime(2027, 1, 10, 16, 59, tzinfo=UTC)
    assert assignment.viva_opens_at == datetime(2027, 1, 12, 2, 0, tzinfo=UTC)
    assert assignment.settings == default_assignment_settings()


def test_create_assignment_window_closing_first_or_naive_time_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    sign_in(client, owner)
    path = f"/courses/{course.id}/assignments"

    backwards = _send(
        client,
        "POST",
        path,
        {
            "title": "A",
            "deadline": "2027-01-10T00:00:00Z",
            "viva_opens_at": "2027-01-12T00:00:00Z",
            "viva_closes_at": "2027-01-12T00:00:00Z",
        },
    )
    naive = _send(
        client,
        "POST",
        path,
        {
            "title": "A",
            "deadline": "2027-01-10T00:00:00",
            "viva_opens_at": "2027-01-12T00:00:00Z",
            "viva_closes_at": "2027-01-13T00:00:00Z",
        },
    )

    assert backwards.status_code == 422
    assert backwards.json()["error"]["fields"] == {
        "viva_closes_at": "The viva window must close after it opens."
    }
    assert naive.status_code == 422
    assert "deadline" in naive.json()["error"]["fields"]


# Detail ----------------------------------------------------------------------------------


def test_get_assignment_teams_students_and_counts(client: TestClient, db_session: Session) -> None:
    owner, course = _owner_course(db_session)
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    assignment = create_assignment(db_session, course=course, title="Project")
    team_b = create_team(db_session, assignment=assignment, name="Team B")
    team_a = create_team(db_session, assignment=assignment, name="Team A")
    bao = _student(db_session, course, "Bao")
    an = _student(db_session, course, "An")
    chi = _student(db_session, course, "Chi")
    add_team_member(db_session, team=team_a, user=bao)
    add_team_member(db_session, team=team_a, user=an)
    create_git_alias(db_session, team=team_a)
    create_git_alias(db_session, team=team_a)
    create_git_alias(db_session, team=team_a, user=an)
    create_git_alias(db_session, team=team_a, ignored=True)
    create_viva_session(db_session, assignment=assignment, user=an, state="submitted")
    started = create_viva_session(db_session, assignment=assignment, user=bao, state="recording")
    started.started_at = datetime.now(UTC)
    create_viva_session(db_session, assignment=assignment, user=chi, state="not_open")
    db_session.commit()
    sign_in(client, tutor)

    resp = client.get(f"/api/v1/assignments/{assignment.id}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["my_role"] == "tutor"
    assert body["course"] == {"id": str(course.id), "code": course.code, "name": course.name}
    assert [t["name"] for t in body["teams"]] == ["Team A", "Team B"]
    first = body["teams"][0]
    assert [m["name"] for m in first["members"]] == ["An", "Bao"]
    assert first["unmapped_authors"] == 2
    assert first["vivas"] == {"done": 1, "total": 2}
    # No repository, so only the viva step has moved.
    assert first["steps"].pop("vivas_done") == "running"
    assert set(first["steps"].values()) == {"not_started"}
    assert first["failed_job"] is None
    assert body["teams"][1]["id"] == str(team_b.id)
    assert [(s["name"], s["team"], s["viva_open"]) for s in body["students"]] == [
        ("An", "Team A", True),
        ("Bao", "Team A", True),
        ("Chi", None, False),
    ]
    assert body["vivas_started"] == 1
    assert body["progress"]["questions_approved"] == {"done": 0, "total": 2}
    assert body["generate_job"] is None
    assert body["settings"]["thinking_seconds"] == 10
    assert body["settings"]["seb"] == {"required": False}


def test_get_assignment_never_returns_quit_password_hash(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    settings = default_assignment_settings()
    settings["seb"] = {"required": True, "quit_password_hash": "$argon2id$secret"}
    assignment = create_assignment(db_session, course=course, settings=settings)
    sign_in(client, owner)

    resp = client.get(f"/api/v1/assignments/{assignment.id}")

    assert resp.json()["settings"]["seb"] == {"required": True}
    assert "argon2" not in resp.text


def test_assignment_routes_another_course_returns_not_found(
    client: TestClient, db_session: Session
) -> None:
    owner, _ = _owner_course(db_session)
    other = create_assignment(db_session)
    sign_in(client, owner)

    responses = [
        client.get(f"/api/v1/assignments/{other.id}"),
        client.get(f"/api/v1/assignments/{uuid.uuid4()}"),
        _send(client, "PATCH", f"/assignments/{other.id}", {"title": "Mine"}),
        _send(client, "POST", f"/assignments/{other.id}/teams", {"name": "Mine"}),
    ]

    assert [r.status_code for r in responses] == [404] * 4


# Update ----------------------------------------------------------------------------------


def test_patch_assignment_merges_settings_and_keeps_the_rest(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    settings = default_assignment_settings()
    settings["seb"] = {"required": False, "quit_password_hash": "kept"}
    assignment = create_assignment(db_session, course=course, settings=settings)
    sign_in(client, owner)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {
            "title": "Renamed",
            "settings": {
                "thinking_seconds": 20,
                "question_mix": {"why": 4, "trace": 0},
                "exclude_patterns": ["vendor/"],
                "seb": {"required": True},
            },
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Renamed"
    assert body["settings"]["thinking_seconds"] == 20
    assert body["settings"]["answer_seconds"] == 90
    assert body["settings"]["question_mix"] == {"explain": 2, "why": 4, "what_if": 2, "trace": 0}
    assert body["settings"]["exclude_patterns"] == ["vendor/"]
    db_session.refresh(assignment)
    assert assignment.settings["seb"] == {"required": True, "quit_password_hash": "kept"}


def test_patch_assignment_unknown_setting_or_null_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    sign_in(client, owner)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {"title": None, "settings": {"speed": 2, "answer_seconds": None}},
    )

    assert resp.status_code == 422
    assert {"title", "settings.speed", "settings.answer_seconds"} <= resp.json()["error"][
        "fields"
    ].keys()


def test_patch_assignment_window_closing_before_it_opens_returns_validation_error(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    sign_in(client, owner)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {"viva_closes_at": (assignment.viva_opens_at - timedelta(hours=1)).isoformat()},
    )

    assert resp.status_code == 422
    assert "viva_closes_at" in resp.json()["error"]["fields"]


def test_patch_assignment_locked_refuses_timing_changes_and_shorter_window(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    _lock(db_session, assignment)
    sign_in(client, owner)
    path = f"/assignments/{assignment.id}"
    closes = assignment.viva_closes_at

    timing = _send(client, "PATCH", path, {"settings": {"answer_seconds": 120}})
    mix = _send(client, "PATCH", path, {"settings": {"question_mix": {"why": 2, "explain": 3}}})
    shorter = _send(
        client, "PATCH", path, {"viva_closes_at": (closes - timedelta(hours=1)).isoformat()}
    )
    later_start = _send(
        client,
        "PATCH",
        path,
        {"viva_opens_at": (assignment.viva_opens_at + timedelta(hours=1)).isoformat()},
    )

    assert [r.status_code for r in (timing, mix, shorter, later_start)] == [409] * 4
    db_session.refresh(assignment)
    assert assignment.settings["answer_seconds"] == 90
    assert assignment.viva_closes_at == closes


def test_patch_assignment_locked_allows_longer_window_same_timings_and_other_settings(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    _lock(db_session, assignment)
    sign_in(client, owner)
    later = assignment.viva_closes_at + timedelta(days=2)

    resp = _send(
        client,
        "PATCH",
        f"/assignments/{assignment.id}",
        {
            "title": "Still editable",
            "viva_closes_at": later.isoformat(),
            "settings": {"answer_seconds": 90, "concurrency_cap": 6},
        },
    )

    assert resp.status_code == 200
    body = resp.json()
    assert body["title"] == "Still editable"
    assert body["settings"]["concurrency_cap"] == 6
    assert datetime.fromisoformat(body["viva_closes_at"]) == later


def test_assignment_tutor_reads_but_cannot_change(client: TestClient, db_session: Session) -> None:
    _, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course, title="Kept")
    tutor = create_user(db_session, role="tutor")
    add_course_member(db_session, course=course, user=tutor, role="tutor")
    sign_in(client, tutor)

    assert client.get(f"/api/v1/assignments/{assignment.id}").status_code == 200
    patch = _send(client, "PATCH", f"/assignments/{assignment.id}", {"title": "Changed"})
    team = _send(client, "POST", f"/assignments/{assignment.id}/teams", {"name": "T"})

    assert (patch.status_code, team.status_code) == (404, 404)


# Teams -----------------------------------------------------------------------------------


def test_add_team_creates_team_and_duplicate_name_returns_conflict(
    client: TestClient, db_session: Session
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course, title="Assignment 2")
    sign_in(client, owner)
    path = f"/assignments/{assignment.id}/teams"

    created = _send(client, "POST", path, {"name": "  Team 2 "})
    duplicate = _send(client, "POST", path, {"name": "Team 2"})
    other_case = _send(client, "POST", path, {"name": "TEAM 2"})
    blank = _send(client, "POST", path, {"name": "  "})

    assert created.status_code == 201
    assert created.json()["name"] == "Team 2"
    assert duplicate.status_code == 409
    assert duplicate.json()["error"]["message"] == "Team 2 already exists in Assignment 2."
    # Names differing only in case are the same team, as in the teams CSV import.
    assert other_case.status_code == 409
    assert other_case.json()["error"]["message"] == "Team 2 already exists in Assignment 2."
    assert blank.status_code == 422
    assert "name" in blank.json()["error"]["fields"]


# Repository pipeline status ----------------------------------------------------------------


def test_get_assignment_team_pipeline_reflects_repository_and_import_states(
    client: TestClient,
    db_session: Session,
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    student = _student(db_session, course, "Student One")

    create_team(db_session, assignment=assignment, name="T1 None")

    t_pending = create_team(db_session, assignment=assignment, name="T2 Pending")
    r_pending = create_repository(db_session, team=t_pending, status="pending")
    create_job(
        db_session, course=course, job_type="import", target_id=r_pending.id, status="queued"
    )

    t_importing = create_team(db_session, assignment=assignment, name="T3 Importing")
    r_importing = create_repository(db_session, team=t_importing, status="importing")
    create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=r_importing.id,
        status="running",
        progress=50,
        current_step="cloning",
    )

    t_failed = create_team(db_session, assignment=assignment, name="T4 Failed")
    r_failed = create_repository(
        db_session, team=t_failed, status="failed", error="Repo not found."
    )
    j_failed = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=r_failed.id,
        status="failed",
        progress=10,
        current_step="cloning",
        error="Repo not found.",
    )

    t_no_aliases = create_team(db_session, assignment=assignment, name="T5 Analysed No Aliases")
    create_repository(
        db_session,
        team=t_no_aliases,
        status="analysed",
        analysed_at=datetime.now(UTC),
    )

    t_unmapped = create_team(db_session, assignment=assignment, name="T6 Unmapped Authors")
    create_repository(
        db_session,
        team=t_unmapped,
        status="analysed",
        analysed_at=datetime.now(UTC),
    )
    create_git_alias(db_session, team=t_unmapped, user=student, git_email="mapped@example.edu")
    create_git_alias(db_session, team=t_unmapped, git_email="unknown@example.edu")

    t_mapped = create_team(db_session, assignment=assignment, name="T7 Mapped Authors")
    create_repository(
        db_session,
        team=t_mapped,
        status="analysed",
        analysed_at=datetime.now(UTC),
    )
    create_git_alias(db_session, team=t_mapped, user=student, git_email="a@example.edu")
    create_git_alias(db_session, team=t_mapped, git_email="bot@example.edu", ignored=True)

    sign_in(client, owner)
    resp = client.get(f"/api/v1/assignments/{assignment.id}")

    assert resp.status_code == 200
    body = resp.json()
    assert body["progress"]["repos_imported"] == {"done": 3, "total": 7}
    assert body["generate_job"] is None

    by_name = {row["name"]: row for row in body["teams"]}
    assert by_name["T1 None"]["steps"] == {
        "repo_added": "not_started",
        "analysed": "not_started",
        "authors_mapped": "not_started",
        "questions_generated": "not_started",
        "questions_approved": "not_started",
        "vivas_done": "not_started",
        "reviewed": "not_started",
    }
    assert by_name["T1 None"]["failed_job"] is None

    assert by_name["T2 Pending"]["steps"]["repo_added"] == "done"
    assert by_name["T2 Pending"]["steps"]["analysed"] == "running"
    assert by_name["T2 Pending"]["steps"]["authors_mapped"] == "not_started"
    assert by_name["T2 Pending"]["failed_job"] is None

    assert by_name["T3 Importing"]["steps"]["repo_added"] == "done"
    assert by_name["T3 Importing"]["steps"]["analysed"] == "running"
    assert by_name["T3 Importing"]["steps"]["authors_mapped"] == "not_started"
    assert by_name["T3 Importing"]["failed_job"] is None

    assert by_name["T4 Failed"]["steps"]["repo_added"] == "done"
    assert by_name["T4 Failed"]["steps"]["analysed"] == "failed"
    assert by_name["T4 Failed"]["steps"]["authors_mapped"] == "not_started"
    assert by_name["T4 Failed"]["failed_job"] == {
        "id": str(j_failed.id),
        "message": "Repo not found.",
        "retries_left": 3,
    }

    assert by_name["T5 Analysed No Aliases"]["steps"]["analysed"] == "done"
    # No student commits: another commit or repository is needed, so it must not look waiting.
    assert by_name["T5 Analysed No Aliases"]["steps"]["authors_mapped"] == "failed"
    assert by_name["T5 Analysed No Aliases"]["unmapped_authors"] == 0
    assert by_name["T5 Analysed No Aliases"]["failed_job"] is None

    assert by_name["T6 Unmapped Authors"]["steps"]["analysed"] == "done"
    assert by_name["T6 Unmapped Authors"]["steps"]["authors_mapped"] == "running"
    assert by_name["T6 Unmapped Authors"]["unmapped_authors"] == 1

    assert by_name["T7 Mapped Authors"]["steps"]["analysed"] == "done"
    assert by_name["T7 Mapped Authors"]["steps"]["authors_mapped"] == "done"
    assert by_name["T7 Mapped Authors"]["unmapped_authors"] == 0
    assert by_name["T7 Mapped Authors"]["steps"]["questions_generated"] == "not_started"
    assert by_name["T7 Mapped Authors"]["steps"]["questions_approved"] == "not_started"
    assert by_name["T7 Mapped Authors"]["steps"]["vivas_done"] == "not_started"
    assert by_name["T7 Mapped Authors"]["steps"]["reviewed"] == "not_started"


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ([], ("not_started", "not_started")),
        ([None, None], ("not_started", "not_started")),
        (["not_open", "cancelled"], ("not_started", "not_started")),
        (["ready", None], ("running", "not_started")),
        # Every opened viva is submitted, but one member's was never opened.
        (["submitted", None], ("running", "not_started")),
        (["submitted", "scoring"], ("running", "not_started")),
        (["submitted", "expired"], ("running", "not_started")),
        (["submitted", "declined"], ("running", "not_started")),
        (["expired", "declined"], ("running", "not_started")),
        (["reviewed", "expired"], ("running", "running")),
        (["submitted", "submitted"], ("done", "not_started")),
        (["reviewed", "submitted"], ("done", "running")),
        (["reviewed", "reviewed"], ("done", "done")),
    ],
)
def test_get_assignment_viva_steps_follow_every_members_viva(
    client: TestClient,
    db_session: Session,
    states: list[str | None],
    expected: tuple[str, str],
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment, name="Team 1")
    for i, state in enumerate(states):
        member = _student(db_session, course, f"Member {i}")
        add_team_member(db_session, team=team, user=member)
        if state is not None:
            create_viva_session(db_session, assignment=assignment, user=member, state=state)
    # Another team's vivas don't count here, and neither do those of a student in no team.
    other = create_team(db_session, assignment=assignment, name="Team 2")
    for name, in_team in (("Other", True), ("Left the team", False)):
        student = _student(db_session, course, name)
        if in_team:
            add_team_member(db_session, team=other, user=student)
        create_viva_session(db_session, assignment=assignment, user=student, state="reviewed")
    sign_in(client, owner)

    teams = client.get(f"/api/v1/assignments/{assignment.id}").json()["teams"]

    steps = {row["name"]: (row["steps"]["vivas_done"], row["steps"]["reviewed"]) for row in teams}
    assert steps == {"Team 1": expected, "Team 2": ("done", "done")}


def test_get_assignment_retry_failed_import_clears_failed_job_and_sets_running(
    client: TestClient,
    db_session: Session,
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment, name="Team A")
    repo = create_repository(db_session, team=team, status="failed", error="Clone failed.")
    failed_job = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        progress=10,
        current_step="cloning",
        error="Clone failed.",
    )
    sign_in(client, owner)

    before = client.get(f"/api/v1/assignments/{assignment.id}").json()["teams"][0]
    assert before["steps"]["analysed"] == "failed"
    assert before["failed_job"] == {
        "id": str(failed_job.id),
        "message": "Clone failed.",
        "retries_left": 3,
    }

    retry_resp = _send(client, "POST", f"/jobs/{failed_job.id}/retry")
    assert retry_resp.status_code == 202
    retried_id = uuid.UUID(retry_resp.json()["id"])

    after = client.get(f"/api/v1/assignments/{assignment.id}").json()["teams"][0]
    assert after["steps"]["analysed"] == "running"
    assert after["failed_job"] is None

    # Complete the retried job and mark repository analysed.
    retried_job = db_session.get(Job, retried_id)
    assert retried_job is not None
    retried_job.status = "done"
    retried_job.progress = 100
    retried_job.current_step = "picking_hot_spots"
    repo.status = "analysed"
    repo.analysed_at = datetime.now(UTC)
    db_session.commit()

    final = client.get(f"/api/v1/assignments/{assignment.id}").json()
    assert final["teams"][0]["steps"]["analysed"] == "done"
    assert final["teams"][0]["failed_job"] is None
    assert final["progress"]["repos_imported"] == {"done": 1, "total": 1}


def test_reimport_failure_after_success_updates_pipeline_and_progress_while_keeping_assessed(
    client: TestClient,
    db_session: Session,
) -> None:
    owner, course = _owner_course(db_session)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment, name="Team A")
    first_committed = datetime(2026, 11, 10, 10, 0, tzinfo=UTC)
    first_analysed = datetime(2026, 11, 10, 10, 5, tzinfo=UTC)
    repo = create_repository(
        db_session,
        team=team,
        commit_sha="1234567890abcdef1234567890abcdef12345678",
        commit_committed_at=first_committed,
        analysed_at=first_analysed,
        status="failed",
        error="Commit not found.",
    )
    t0 = datetime(2026, 11, 10, 10, 5, tzinfo=UTC)
    create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=repo.id,
        status="done",
        progress=100,
        current_step="picking_hot_spots",
        created_at=t0,
    )
    failed_reimport = create_job(
        db_session,
        course=course,
        job_type="import",
        target_id=repo.id,
        status="failed",
        progress=10,
        current_step="cloning",
        error="Commit not found.",
        created_at=t0 + timedelta(minutes=1),
        attempts=3,
    )
    sign_in(client, owner)

    team_body = client.get(f"/api/v1/teams/{team.id}").json()
    assert team_body["repository"]["assessed"] == {
        "sha": "1234567890abcdef1234567890abcdef12345678",
        "committed_at": "2026-11-10T10:00:00Z",
    }
    assert team_body["repository"]["imported_at"] == "2026-11-10T10:05:00Z"
    assert team_body["import_job"]["id"] == str(failed_reimport.id)
    assert team_body["import_job"]["status"] == "failed"

    assign_body = client.get(f"/api/v1/assignments/{assignment.id}").json()
    assert assign_body["progress"]["repos_imported"] == {"done": 0, "total": 1}
    assert assign_body["teams"][0]["steps"]["analysed"] == "failed"
    assert assign_body["teams"][0]["failed_job"] == {
        "id": str(failed_reimport.id),
        "message": "Commit not found.",
        "retries_left": 0,
    }
