"""CSV imports of students (L3) and teams (L5): design section 5, "CSV files"."""

import unicodedata
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_git_alias,
    create_job,
    create_question,
    create_repository,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.models import (
    AuditLog,
    CourseMember,
    EmailLog,
    GitAlias,
    Invite,
    Team,
    TeamMember,
    User,
)
from vivacode.services import csv_import

BOM = b"\xef\xbb\xbf"


def _upload(client: TestClient, path: str, content: str | bytes, **fields: str) -> Any:
    raw = content.encode() if isinstance(content, str) else content
    return client.post(
        f"/api/v1{path}",
        files={"file": ("import.csv", raw, "text/csv")},
        data=fields,
        headers=csrf_headers(client),
    )


class _Setup:
    """A course with its owner signed in, and one assignment."""

    def __init__(self, client: TestClient, db_session: Session) -> None:
        self.client = client
        self.db = db_session
        self.owner = create_user(db_session, role="lecturer")
        self.course = create_course(db_session, owner=self.owner)
        self.assignment = create_assignment(db_session, course=self.course)
        sign_in(client, self.owner)

    def student(self, email: str, name: str = "Student", number: str = "s1") -> User:
        user = create_user(self.db, email=email, role="student", display_name=name, password=None)
        add_course_member(
            self.db, course=self.course, user=user, role="student", student_number=number
        )
        return user

    def students(self, content: str | bytes, **fields: str) -> Any:
        return _upload(self.client, f"/courses/{self.course.id}/students/import", content, **fields)

    def teams(self, content: str | bytes, **fields: str) -> Any:
        return _upload(
            self.client, f"/assignments/{self.assignment.id}/teams/import", content, **fields
        )

    def roster(self) -> dict[str, tuple[str, str | None]]:
        """The course's students: email to name and student ID, as stored."""
        self.db.expire_all()
        rows = self.db.execute(
            select(User.email, User.display_name, CourseMember.student_number)
            .join(CourseMember, CourseMember.user_id == User.id)
            .where(CourseMember.course_id == self.course.id, CourseMember.role == "student")
        )
        return {email: (name, number) for email, name, number in rows}

    def placements(self) -> dict[str, str]:
        """Who is in which team: email to team name, as stored."""
        self.db.expire_all()
        rows = self.db.execute(
            select(User.email, Team.name)
            .join(TeamMember, TeamMember.user_id == User.id)
            .join(Team, Team.id == TeamMember.team_id)
            .where(Team.assignment_id == self.assignment.id)
        )
        return {email: team for email, team in rows}

    def team_names(self) -> set[str]:
        return set(
            self.db.scalars(select(Team.name).where(Team.assignment_id == self.assignment.id))
        )


@pytest.fixture()
def s(client: TestClient, db_session: Session) -> _Setup:
    return _Setup(client, db_session)


def _count(db_session: Session, model: Any) -> int:
    # Commit first: a change left pending by a dry run would be saved and counted.
    db_session.commit()
    return db_session.scalar(select(func.count()).select_from(model)) or 0


def _file_error(resp: Any) -> str:
    assert resp.status_code == 422, resp.text
    error = resp.json()["error"]
    assert error["code"] == "validation_error"
    return error["fields"]["file"]


# Students ---------------------------------------------------------------------------------


def test_students_dry_run_returns_every_row_and_saves_nothing(
    s: _Setup, db_session: Session
) -> None:
    s.student("in@uni.edu", "Old Name", "s1")
    elsewhere = create_user(
        db_session, email="other@uni.edu", role="student", display_name="Other Course"
    )
    users = _count(db_session, User)

    resp = s.students(
        "name,student_id,email\n"
        "New Person,s2,New@Uni.edu\n"
        "New Name,s10,in@uni.edu\n"
        "Known Elsewhere,s3,other@uni.edu\n"
        ",s4,not-an-email\n",
        dry_run="true",
    )

    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert rows[0] == {
        "line": 2,
        "name": "New Person",
        "student_id": "s2",
        "email": "new@uni.edu",
        "action": "add",
        "kept_name": None,
        "errors": {},
    }
    assert [(r["line"], r["action"], r["kept_name"], r["errors"]) for r in rows[1:]] == [
        (3, "update", None, {}),
        (4, "add", "Other Course", {}),
        (5, "add", None, {"name": "Missing.", "email": "Enter a valid email address."}),
    ]
    assert _count(db_session, User) == users
    assert s.roster() == {"in@uni.edu": ("Old Name", "s1")}
    assert elsewhere.display_name == "Other Course"


def test_students_import_adds_updates_and_sends_no_invites(s: _Setup, db_session: Session) -> None:
    existing = s.student("in@uni.edu", "Old Name", "s1")
    create_user(db_session, email="other@uni.edu", role="student", display_name="Other Course")

    resp = s.students(
        "email,name,section,student_id\n"
        "new@uni.edu,New Person,A,s2\n"
        "IN@uni.edu,New Name,A,s10\n"
        "other@uni.edu,Known Elsewhere,B,s3\n"
    )

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"added": 2, "updated": 1, "skipped": 0}
    assert s.roster() == {
        "new@uni.edu": ("New Person", "s2"),
        "in@uni.edu": ("New Name", "s10"),
        # They joined in another course (they have a password): their name stays.
        "other@uni.edu": ("Other Course", "s3"),
    }
    new = db_session.scalar(select(User).where(User.email == "new@uni.edu"))
    assert new is not None and new.role == "student" and new.password_hash is None
    updated = db_session.get(User, existing.id)
    assert updated is not None and updated.display_name == "New Name"
    assert _count(db_session, Invite) == 0
    assert _count(db_session, EmailLog) == 0


def test_students_import_update_before_joining_changes_the_name_in_other_courses_too(
    s: _Setup, db_session: Session
) -> None:
    student = s.student("shared@uni.edu", "Old Name", "s1")
    other = create_course(db_session, owner=s.owner)
    add_course_member(
        db_session, course=other, user=student, role="student", student_number="other-id"
    )

    assert s.students("name,student_id,email\nNew Name,s9,shared@uni.edu\n").status_code == 200

    people = s.client.get(f"/api/v1/courses/{other.id}/people").json()["students"]
    # The name lives on the account; the student ID belongs to one course.
    assert [(p["name"], p["student_id"]) for p in people] == [("New Name", "other-id")]


def test_students_import_keeps_the_name_of_a_student_who_has_joined(
    s: _Setup, db_session: Session
) -> None:
    joined = create_user(
        db_session, email="an@uni.edu", role="student", display_name="Nguyễn Văn An"
    )
    waiting = create_user(
        db_session, email="b@uni.edu", role="student", display_name="Old B", password=None
    )
    content = "name,student_id,email\nAn Nguyen,{},an@uni.edu\nBinh,s2,b@uni.edu\n"
    expected = {"b@uni.edu": ("Binh", "s2")}

    # Not in the course yet, then already in it: the same rule both times.
    for number, action in (("s1", "add"), ("s9", "update")):
        file = content.format(number)
        rows = s.students(file, dry_run="true").json()["rows"]
        assert [(r["action"], r["kept_name"]) for r in rows] == [
            (action, "Nguyễn Văn An"),
            (action, None),
        ]
        assert s.students(file).status_code == 200
        assert s.roster() == {**expected, "an@uni.edu": ("Nguyễn Văn An", number)}
    same = "name,student_id,email\nNguyễn Văn An,s9,an@uni.edu\n"
    assert s.students(same, dry_run="true").json()["rows"][0]["kept_name"] is None
    assert {joined.email, waiting.email} == set(s.roster())


def test_students_import_same_file_twice_is_safe(s: _Setup) -> None:
    content = "name,student_id,email\nAn,s1,an@uni.edu\nBinh,s2,binh@uni.edu\n"

    first = s.students(content)
    second = s.students(content)

    assert first.json() == {"added": 2, "updated": 0, "skipped": 0}
    assert second.json() == {"added": 0, "updated": 2, "skipped": 0}
    assert s.roster() == {"an@uni.edu": ("An", "s1"), "binh@uni.edu": ("Binh", "s2")}


def test_students_bad_rows_name_each_problem(s: _Setup, db_session: Session) -> None:
    create_user(db_session, email="staff@uni.edu", role="tutor")

    rows = s.students(
        "name,student_id,email\n"
        "An,s1,an@uni.edu\n"
        "An Again,s2,AN@uni.edu\n"
        "Tutor,s3,staff@uni.edu\n"
        f"{'x' * 101},{'9' * 51},long@uni.edu\n"
        "Only a name\n"
        "Tran, Binh,s4,binh@uni.edu\n",
        dry_run="true",
    ).json()["rows"]

    assert [r["errors"] for r in rows[:5]] == [
        {},
        {"email": "This email is already on line 2."},
        {"email": "This email belongs to a staff account."},
        {"name": "Use at most 100 characters.", "student_id": "Use at most 50 characters."},
        {"student_id": "Missing.", "email": "Missing."},
    ]
    assert rows[5]["errors"]["name"].startswith("This row has more cells than the first row.")


def test_students_one_bad_row_saves_nothing_unless_skipped(s: _Setup) -> None:
    content = "name,student_id,email\nAn,s1,an@uni.edu\nBinh,s2,nope\nAn 2,s3,an@uni.edu\n"

    refused = s.students(content)

    assert _file_error(refused) == (
        "2 rows have problems, the first on line 3, so nothing was imported. "
        "Check the file again to see why."
    )
    assert s.roster() == {}

    skipped = s.students(content, skip_invalid="true")

    assert skipped.json() == {"added": 1, "updated": 0, "skipped": 2}
    assert s.roster() == {"an@uni.edu": ("An", "s1")}


def test_students_save_checks_the_file_again_after_the_preview(
    s: _Setup, db_session: Session
) -> None:
    content = "name,student_id,email\nAn,s1,an@uni.edu\n"
    assert s.students(content, dry_run="true").json()["rows"][0]["errors"] == {}
    # The email becomes a staff account between the preview and the import.
    create_user(db_session, email="an@uni.edu", role="tutor")

    assert "Line 2 has a problem" in _file_error(s.students(content))
    assert s.roster() == {}


def test_students_unexpected_failure_partway_leaves_nothing(
    s: _Setup, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    s.student("in@uni.edu", "Old Name", "s1")
    real = csv_import.enrol_student
    calls = 0

    def _fail_on_second(*args: Any, **kwargs: Any) -> Any:
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("boom")
        return real(*args, **kwargs)

    monkeypatch.setattr(csv_import, "enrol_student", _fail_on_second)
    with pytest.raises(RuntimeError, match="boom"):
        s.students(
            "name,student_id,email\nNew Name,s9,in@uni.edu\nAn,s2,an@uni.edu\nBinh,s3,b@uni.edu\n"
        )
    db_session.rollback()  # get_session() does this for a real request

    assert calls == 2
    assert s.roster() == {"in@uni.edu": ("Old Name", "s1")}
    assert db_session.scalar(select(User).where(User.email == "an@uni.edu")) is None


# The file itself --------------------------------------------------------------------------


def test_students_excel_utf8_file_with_bom_and_vietnamese_names_works(s: _Setup) -> None:
    text = (
        "name,student_id,email\r\n"
        "Nguyễn Thị Ánh,s3900001,anh@uni.edu\r\n"
        '"Đặng, Văn Đức",s3900002,duc@uni.edu\r\n'
        ",,\r\n"
    )

    resp = s.students(BOM + text.encode())

    assert resp.json() == {"added": 2, "updated": 0, "skipped": 0}
    assert s.roster() == {
        "anh@uni.edu": ("Nguyễn Thị Ánh", "s3900001"),
        "duc@uni.edu": ("Đặng, Văn Đức", "s3900002"),
    }


def test_students_excel_file_with_semicolons_works(s: _Setup) -> None:
    resp = s.students(BOM + "name;student_id;email\r\nĐỗ An;s1;an@uni.edu\r\n".encode())

    assert resp.json() == {"added": 1, "updated": 0, "skipped": 0}
    assert s.roster() == {"an@uni.edu": ("Đỗ An", "s1")}


def test_students_row_lines_match_the_file_past_blank_and_quoted_lines(s: _Setup) -> None:
    rows = s.students(
        'name,student_id,email\n\n"An\nNguyen",s1,an@uni.edu\nBinh,s2,binh@uni.edu\n',
        dry_run="true",
    ).json()["rows"]

    assert [r["line"] for r in rows] == [3, 5]


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "The file is empty."),
        (BOM + b"\r\n", "The file is empty."),
        ("name,student_id,email\nÁnh,s1,a@uni.edu\n".encode("cp1258"), "This file is not UTF-8."),
        ("name,student_id,email\n".encode("utf-16"), "This file is not UTF-8."),
        (b"name\x00,student_id,email\n", "This is not a CSV file."),
        (
            b"name,email\nAn,an@uni.edu\n",
            "The first row must name the columns name, student_id and email. Missing: student_id.",
        ),
        (b"name,student_id,email,Email\n", "The first row has the column email more than once."),
        (b'name,student_id,email\nAn,s1,a@uni.edu\n"Binh,s2,b@uni.edu\n', "Line 3 can't be read."),
    ],
)
def test_students_unreadable_file_is_a_file_error(s: _Setup, content: bytes, message: str) -> None:
    for fields in ({"dry_run": "true"}, {"skip_invalid": "true"}):
        assert _file_error(s.students(content, **fields)).startswith(message)
    assert s.roster() == {}


def test_header_only_file_has_no_rows(s: _Setup) -> None:
    assert s.students("name,student_id,email\n", dry_run="true").json() == {"rows": []}
    assert s.teams("team,email\n", dry_run="true").json() == {"rows": []}


def test_file_over_1_mb_is_refused_and_exactly_1_mb_is_read(s: _Setup) -> None:
    for upload, header in ((s.students, b"name,student_id,email\n"), (s.teams, b"team,email\n")):
        exact = header + b"\n" * (1024 * 1024 - len(header))
        assert upload(exact, dry_run="true").status_code == 200
        for fields in ({"dry_run": "true"}, {}):
            resp = upload(exact + b"\n", **fields)
            assert resp.status_code == 413
            assert resp.json()["error"]["code"] == "file_too_large"


# Teams ------------------------------------------------------------------------------------


def test_teams_dry_run_shows_create_join_move_and_saves_nothing(
    s: _Setup, db_session: Session
) -> None:
    one = create_team(db_session, assignment=s.assignment, name="Team 1")
    two = create_team(db_session, assignment=s.assignment, name="Team 2")
    s.student("a@uni.edu", "An")
    add_team_member(db_session, team=two, user=s.student("b@uni.edu", "Binh"))
    add_team_member(db_session, team=one, user=s.student("c@uni.edu", "Chi"))
    s.student("d@uni.edu", "Dung")

    resp = s.teams(
        "team,email\n"
        "Team 1,A@uni.edu\n"
        "Team 1,b@uni.edu\n"
        "Team 1,c@uni.edu\n"
        "Team 3,d@uni.edu\n"
        "Team 4,stranger@uni.edu\n",
        dry_run="true",
    )

    assert resp.status_code == 200, resp.text
    rows = resp.json()["rows"]
    assert rows[0] == {
        "line": 2,
        "team": "Team 1",
        "email": "a@uni.edu",
        "student_name": "An",
        "action": "add",
        "new_team": False,
        "from_team": None,
        "errors": {},
    }
    assert [(r["action"], r["new_team"], r["from_team"], r["errors"]) for r in rows[1:]] == [
        ("move", False, "Team 2", {}),
        ("none", False, None, {}),  # already in Team 1
        ("add", True, None, {}),
        ("add", True, None, {"email": "No student in this course has this email."}),
    ]
    assert _count(db_session, Team) == 2
    assert s.placements() == {"b@uni.edu": "Team 2", "c@uni.edu": "Team 1"}


def test_teams_import_sets_up_three_teams_of_four_and_again_changes_nothing(
    s: _Setup, db_session: Session
) -> None:
    emails = [f"s{i}@uni.edu" for i in range(12)]
    for email in emails:
        s.student(email)
    expected = {email: f"Nhóm {i // 4 + 1}" for i, email in enumerate(emails)}
    content = "team,email\n" + "".join(f"{team},{email}\n" for email, team in expected.items())

    first = s.teams(BOM + content.encode())
    # The same file from a Mac, which can store an accented letter as two characters.
    mac = unicodedata.normalize("NFD", content)
    again = s.teams(mac, dry_run="true").json()["rows"]
    second = s.teams(mac)

    assert first.json() == {"teams_created": 3, "students_placed": 12, "skipped": 0}
    assert second.json() == {"teams_created": 0, "students_placed": 0, "skipped": 0}
    assert {r["action"] for r in again} == {"none"}
    assert s.placements() == expected
    assert s.team_names() == {"Nhóm 1", "Nhóm 2", "Nhóm 3"}
    assert _count(db_session, AuditLog) == 0


def test_teams_names_match_ignoring_case(s: _Setup, db_session: Session) -> None:
    one = create_team(db_session, assignment=s.assignment, name="Team 1")
    s.student("a@uni.edu")
    add_team_member(db_session, team=one, user=s.student("b@uni.edu"))
    s.student("c@uni.edu")
    s.student("d@uni.edu")
    content = (
        "team,email\n"
        "team 1,a@uni.edu\n"  # joins the existing Team 1
        "TEAM 1,b@uni.edu\n"  # already in Team 1
        "Nhóm Hai,c@uni.edu\n"  # a new team, created with this first spelling
        "NHÓM HAI,d@uni.edu\n"
    )

    rows = s.teams(content, dry_run="true").json()["rows"]
    saved = s.teams(content)

    assert [(r["team"], r["action"], r["new_team"]) for r in rows] == [
        ("Team 1", "add", False),
        ("Team 1", "none", False),
        ("Nhóm Hai", "add", True),
        ("Nhóm Hai", "add", True),
    ]
    assert saved.json() == {"teams_created": 1, "students_placed": 3, "skipped": 0}
    assert s.team_names() == {"Team 1", "Nhóm Hai"}
    assert s.placements() == {
        "a@uni.edu": "Team 1",
        "b@uni.edu": "Team 1",
        "c@uni.edu": "Nhóm Hai",
        "d@uni.edu": "Nhóm Hai",
    }


def test_teams_bad_rows_name_each_problem_and_skipped_rows_create_no_team(s: _Setup) -> None:
    s.student("a@uni.edu")
    s.student("b@uni.edu")
    content = (
        "team,email\n"
        "Team 1,a@uni.edu\n"
        "Team 2,A@uni.edu\n"
        ",b@uni.edu\n"
        f"{'x' * 101},b@uni.edu\n"
        "Team 3,\n"
        f"Team 4,{s.owner.email}\n"
    )

    rows = s.teams(content, dry_run="true").json()["rows"]
    assert [r["errors"] for r in rows] == [
        {},
        {"email": "This email is already on line 2."},
        {"team": "Missing."},
        {"team": "Use at most 100 characters.", "email": "This email is already on line 4."},
        {"email": "Missing."},
        {"email": "No student in this course has this email."},
    ]

    assert "5 rows have problems" in _file_error(s.teams(content))
    assert s.team_names() == set()

    assert s.teams(content, skip_invalid="true").json() == {
        "teams_created": 1,
        "students_placed": 1,
        "skipped": 5,
    }
    assert s.placements() == {"a@uni.edu": "Team 1"}
    assert s.team_names() == {"Team 1"}


def test_teams_move_takes_git_emails_along_and_is_audited(s: _Setup, db_session: Session) -> None:
    one = create_team(db_session, assignment=s.assignment, name="Team 1")
    two = create_team(db_session, assignment=s.assignment, name="Team 2")
    a, b = s.student("a@uni.edu"), s.student("b@uni.edu")
    add_team_member(db_session, team=one, user=a)
    add_team_member(db_session, team=two, user=b)
    create_git_alias(db_session, team=one, user=a, git_email="a@laptop.dev")
    create_git_alias(db_session, team=two, user=b, git_email="b@laptop.dev")

    # Two students swap teams in one file.
    resp = s.teams("team,email\nTeam 2,a@uni.edu\nTeam 1,b@uni.edu\n")

    assert resp.json() == {"teams_created": 0, "students_placed": 2, "skipped": 0}
    assert s.placements() == {"a@uni.edu": "Team 2", "b@uni.edu": "Team 1"}
    aliases = {x.git_email: (x.team_id, x.user_id) for x in db_session.scalars(select(GitAlias))}
    assert aliases == {"a@laptop.dev": (two.id, a.id), "b@laptop.dev": (one.id, b.id)}
    audit = db_session.scalars(select(AuditLog).order_by(AuditLog.created_at)).all()
    assert [(x.entity, x.action, x.actor_id, x.after) for x in audit] == [
        ("TeamMember", "move", s.owner.id, {"team_id": str(two.id), "git_aliases": 1}),
        ("TeamMember", "move", s.owner.id, {"team_id": str(one.id), "git_aliases": 1}),
    ]


def test_teams_move_recomputes_each_analysed_repository_once(
    s: _Setup, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    one, two, three = (
        create_team(db_session, assignment=s.assignment, name=f"Team {i}") for i in (1, 2, 3)
    )
    repos = [create_repository(db_session, team=team) for team in (one, two, three)]
    for email in ("a@uni.edu", "b@uni.edu"):
        add_team_member(db_session, team=one, user=s.student(email))
    s.student("c@uni.edu")
    recomputed: list[Any] = []
    monkeypatch.setattr(
        csv_import,
        "recompute_analysed_team_repo",
        lambda _session, repo, *, settings: recomputed.append(repo.id),
    )

    resp = s.teams("team,email\nTeam 2,a@uni.edu\nTeam 2,b@uni.edu\nTeam 3,c@uni.edu\n")

    assert resp.json()["students_placed"] == 3
    # Adding a student recomputes nothing, as add_member() does.
    assert sorted(recomputed) == sorted([repos[0].id, repos[1].id])


def test_teams_refused_moves_are_row_errors(s: _Setup, db_session: Session) -> None:
    teams = {
        name: create_team(db_session, assignment=s.assignment, name=name)
        for name in ("Team 1", "Team 2", "Busy")
    }
    asked, started, busy, free, stays = (
        s.student(f"{name}@uni.edu") for name in ("asked", "started", "busy", "free", "stays")
    )
    for user in (asked, started, free, stays):
        add_team_member(db_session, team=teams["Team 1"], user=user)
    add_team_member(db_session, team=teams["Busy"], user=busy)
    create_question(db_session, assignment=s.assignment, user=asked)
    create_question(db_session, assignment=s.assignment, user=stays)
    viva = create_viva_session(db_session, assignment=s.assignment, user=started, state="recording")
    viva.started_at = viva.created_at
    repo = create_repository(db_session, team=teams["Busy"], status="importing")
    create_job(db_session, course=s.course, job_type="import", target_id=repo.id, status="running")
    db_session.commit()
    content = (
        "team,email\n"
        "Team 2,asked@uni.edu\n"
        "New,started@uni.edu\n"
        "Team 2,busy@uni.edu\n"
        "Busy,free@uni.edu\n"
        "Team 1,stays@uni.edu\n"
    )
    questions = "This student can't move: their questions have already been generated."
    importing = "Cannot move a team member while a repository import is in progress."

    rows = s.teams(content, dry_run="true").json()["rows"]

    assert [r["errors"] for r in rows] == [
        {"team": questions},
        {"team": questions},
        {"team": importing},
        {"team": importing},
        {},  # already in Team 1: nothing to refuse
    ]
    before = s.placements()
    assert "4 rows have problems" in _file_error(s.teams(content))
    assert s.teams(content, skip_invalid="true").json() == {
        "teams_created": 0,
        "students_placed": 0,
        "skipped": 4,
    }
    assert s.placements() == before
    assert "New" not in s.team_names()


def test_teams_unexpected_failure_partway_leaves_nothing(
    s: _Setup, db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    one = create_team(db_session, assignment=s.assignment, name="Team 1")
    mover = s.student("a@uni.edu")
    add_team_member(db_session, team=one, user=mover)
    create_git_alias(db_session, team=one, user=mover, git_email="a@laptop.dev")
    s.student("b@uni.edu")

    def _fail(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("boom")

    # The move (which flushes) comes first, then adding the second student fails.
    monkeypatch.setattr(csv_import, "place_member", _fail)
    with pytest.raises(RuntimeError, match="boom"):
        s.teams("team,email\nTeam 2,a@uni.edu\nTeam 2,b@uni.edu\n")
    db_session.rollback()  # get_session() does this for a real request

    assert s.placements() == {"a@uni.edu": "Team 1"}
    assert s.team_names() == {"Team 1"}
    alias = db_session.scalar(select(GitAlias))
    assert alias is not None and alias.team_id == one.id
    assert _count(db_session, AuditLog) == 0


# Roles ------------------------------------------------------------------------------------


def test_imports_are_for_the_courses_lecturers_only(s: _Setup, db_session: Session) -> None:
    uploads = ((s.students, "name,student_id,email\n"), (s.teams, "team,email\n"))
    member = {role: create_user(db_session, role=role) for role in ("lecturer", "tutor", "student")}
    for role, user in member.items():
        add_course_member(db_session, course=s.course, user=user, role=role)
    outsider = create_user(db_session, role="lecturer")

    for user, status in (
        (member["lecturer"], 200),
        (member["tutor"], 404),
        (member["student"], 404),
        (outsider, 404),
    ):
        sign_in(s.client, user)
        for upload, content in uploads:
            assert upload(content, dry_run="true").status_code == status
            assert upload(content).status_code == status
