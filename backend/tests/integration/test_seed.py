from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.factories import csrf_headers

from vivacode import seed
from vivacode.config import Settings
from vivacode.models import Assignment, Course, CourseMember, Team, TeamMember, User
from vivacode.services.passwords import verify_password

DEMO_EMAILS = [d.email for d in seed.DEMO_USERS]


def _count(db_session: Session, model: type) -> int:
    return db_session.scalar(select(func.count()).select_from(model)) or 0


@pytest.fixture()
def accounts_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """Skip the repos, questions and vivas (test_seed_content.py), which take seconds."""
    monkeypatch.setattr(seed, "seed_demo_content", lambda *args, **kwargs: None)


def _sign_in(client: TestClient, email: str, password: str = seed.DEMO_PASSWORD) -> int:
    client.cookies.clear()
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers=csrf_headers(client),
    )
    return response.status_code


def test_seed_creates_the_demo_accounts_course_and_teams(db_session: Session) -> None:
    now = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
    result = seed.seed_demo_data(db_session, now=now)

    users = db_session.scalars(select(User).where(User.email.in_(DEMO_EMAILS))).all()
    assert {(u.email, u.role) for u in users} == {(d.email, d.role) for d in seed.DEMO_USERS}
    assert all(u.email_verified_at is not None for u in users)

    course = result.course
    assert (course.code, course.data_mode) == (seed.DEMO_COURSE_CODE, "demo")
    assert course.owner_id == result.users[seed.DEMO_LECTURER.email].id
    members = db_session.scalars(
        select(CourseMember).where(CourseMember.course_id == course.id)
    ).all()
    assert sorted(m.role for m in members) == ["lecturer", *["student"] * 5, "tutor"]
    assert sorted(m.student_number for m in members if m.role == "student") == [
        "DEMO0001",
        "DEMO0002",
        "DEMO0003",
        "DEMO0004",
        "DEMO0005",
    ]

    # The viva window is open on the day the seed runs.
    assignment = result.assignment
    assert assignment.viva_opens_at <= now < assignment.viva_closes_at
    assert assignment.viva_closes_at - now > timedelta(days=20)

    teams = db_session.scalars(select(Team).where(Team.assignment_id == assignment.id)).all()
    by_team = {
        team.name: sorted(
            db_session.scalars(
                select(User.email)
                .join(TeamMember, TeamMember.user_id == User.id)
                .where(TeamMember.team_id == team.id)
            ).all()
        )
        for team in teams
    }
    assert by_team == {
        "Team 1": [
            "student1@vivacode.test",
            "student2@vivacode.test",
            "student5@vivacode.test",
        ],
        "Team 2": ["student3@vivacode.test", "student4@vivacode.test"],
    }


def test_running_the_seed_again_creates_nothing_and_resets_the_demo_passwords(
    db_session: Session,
) -> None:
    first = seed.seed_demo_data(db_session)
    counts = {m: _count(db_session, m) for m in (User, Course, CourseMember, Team, TeamMember)}

    lecturer = first.users[seed.DEMO_LECTURER.email]
    lecturer.password_hash = "changed-by-someone"
    lecturer.failed_logins = 5
    lecturer.locked_until = datetime.now(UTC) + timedelta(minutes=1)
    tutor = first.users[seed.DEMO_TUTOR.email]
    tutor.role = "student"
    db_session.commit()

    second = seed.seed_demo_data(db_session)

    assert second.created == []
    assert {m: _count(db_session, m) for m in counts} == counts
    db_session.refresh(lecturer)
    assert verify_password(seed.DEMO_PASSWORD, lecturer.password_hash)
    assert (lecturer.failed_logins, lecturer.locked_until) == (0, None)
    db_session.refresh(tutor)
    assert tutor.role == "tutor"


def test_renaming_the_course_assignment_and_teams_creates_nothing_new(
    db_session: Session,
) -> None:
    first = seed.seed_demo_data(db_session)
    models = (Course, CourseMember, Assignment, Team, TeamMember)
    counts = {m: _count(db_session, m) for m in models}

    first.course.code = "OOP2026"
    first.course.name = "Renamed in a demo"
    first.assignment.title = "Final project"
    for team in db_session.scalars(select(Team)).all():
        team.name = f"Renamed {team.name}"
    db_session.commit()

    second = seed.seed_demo_data(db_session)

    assert second.created == []
    assert {m: _count(db_session, m) for m in models} == counts
    assert (second.course.id, second.assignment.id) == (first.course.id, first.assignment.id)
    assert (second.course.code, second.assignment.title) == ("OOP2026", "Final project")


def test_a_closed_viva_window_is_opened_again_and_an_open_one_is_left_alone(
    db_session: Session,
) -> None:
    now = datetime(2026, 12, 8, 9, 30, tzinfo=UTC)
    first = seed.seed_demo_data(db_session, now=now)
    closes = first.assignment.viva_closes_at

    later = seed.seed_demo_data(db_session, now=closes - timedelta(minutes=1))
    assert (later.assignment.viva_closes_at, later.notes) == (closes, [])

    after = seed.seed_demo_data(db_session, now=closes + timedelta(days=30))
    assert after.assignment.viva_closes_at > closes + timedelta(days=50)
    assert "open again until" in after.notes[0]


def test_a_student_moved_to_another_team_stays_there(db_session: Session) -> None:
    result = seed.seed_demo_data(db_session)
    student1 = result.users["student1@vivacode.test"]
    team2 = db_session.scalar(
        select(Team).where(Team.assignment_id == result.assignment.id, Team.name == "Team 2")
    )
    assert team2 is not None
    membership = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student1.id))
    assert membership is not None
    membership.team_id = team2.id
    db_session.commit()

    seed.seed_demo_data(db_session)

    rows = db_session.scalars(select(TeamMember).where(TeamMember.user_id == student1.id)).all()
    assert [r.team_id for r in rows] == [team2.id]


def test_every_demo_account_signs_in_with_the_shared_password(
    client: TestClient, db_session: Session
) -> None:
    seed.seed_demo_data(db_session)

    for email in DEMO_EMAILS:
        assert _sign_in(client, email) == 200, email

    _sign_in(client, seed.DEMO_LECTURER.email)
    courses = client.get("/api/v1/courses").json()["items"]
    assert [(c["code"], c["my_role"], c["student_count"]) for c in courses] == [
        (seed.DEMO_COURSE_CODE, "owner", 5)
    ]


def test_the_shared_password_passes_the_password_rules() -> None:
    from vivacode.services.passwords import validate_password_error

    assert validate_password_error(seed.DEMO_PASSWORD) is None


@pytest.mark.usefixtures("accounts_only")
def test_main_prints_the_accounts_and_the_shared_password(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
) -> None:
    monkeypatch.setattr(seed, "get_settings", lambda: test_settings)

    assert seed.main([], session=db_session) == 0
    out = capsys.readouterr().out
    assert "Created" in out
    for email in DEMO_EMAILS:
        assert email in out
    assert seed.DEMO_PASSWORD in out

    assert seed.main([], session=db_session) == 0
    assert "nothing new was created" in capsys.readouterr().out


@pytest.mark.parametrize(
    "frontend_url", ["https://vivacode.vercel.app", "http://192.168.1.20:3000"]
)
def test_main_refuses_the_shared_password_outside_a_laptop(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
    frontend_url: str,
) -> None:
    settings = test_settings.model_copy(update={"frontend_url": frontend_url})
    monkeypatch.setattr(seed, "get_settings", lambda: settings)

    assert seed.main([], session=db_session) == 1
    assert "--ask-password" in capsys.readouterr().err
    assert db_session.scalar(select(User).where(User.email.in_(DEMO_EMAILS))) is None


def test_main_on_start_skips_the_seed_outside_a_laptop_and_exits_0(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
) -> None:
    settings = test_settings.model_copy(update={"frontend_url": "http://192.168.1.20:3000"})
    monkeypatch.setattr(seed, "get_settings", lambda: settings)

    assert seed.main(["--on-start"], session=db_session) == 0
    err = capsys.readouterr().err
    assert "Warning" in err and "--ask-password" in err
    assert db_session.scalar(select(User).where(User.email.in_(DEMO_EMAILS))) is None


def test_main_on_start_exits_0_when_the_seed_fails(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
) -> None:
    monkeypatch.setattr(seed, "get_settings", lambda: test_settings)

    def broken_seed(*args: object, **kwargs: object) -> seed.SeedResult:
        raise RuntimeError("database is not ready")

    monkeypatch.setattr(seed, "seed_demo_data", broken_seed)

    assert seed.main(["--on-start"], session=db_session) == 0
    err = capsys.readouterr().err
    assert "database is not ready" in err
    assert "server starts anyway" in err

    # Run by hand, the same failure still stops with the error.
    with pytest.raises(RuntimeError):
        seed.main([], session=db_session)


@pytest.mark.usefixtures("accounts_only")
def test_main_with_ask_password_uses_the_typed_password(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
) -> None:
    settings = test_settings.model_copy(update={"frontend_url": "https://vivacode.vercel.app"})
    monkeypatch.setattr(seed, "get_settings", lambda: settings)
    typed = "Another-Demo-Pass-77"
    monkeypatch.setattr(seed.getpass, "getpass", lambda prompt="": typed)

    assert seed.main(["--ask-password"], session=db_session) == 0
    out = capsys.readouterr().out
    assert seed.DEMO_PASSWORD not in out
    lecturer = db_session.scalar(select(User).where(User.email == seed.DEMO_LECTURER.email))
    assert lecturer is not None and lecturer.password_hash is not None
    assert verify_password(typed, lecturer.password_hash)


def test_main_with_ask_password_stops_when_the_passwords_differ(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
) -> None:
    monkeypatch.setattr(seed, "get_settings", lambda: test_settings)
    answers = iter(["Another-Demo-Pass-77", "Something-Else-88"])
    monkeypatch.setattr(seed.getpass, "getpass", lambda prompt="": next(answers))

    assert seed.main(["--ask-password"], session=db_session) == 1
    assert "do not match" in capsys.readouterr().err
