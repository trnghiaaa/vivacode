"""GET /assignments/{id}/export.csv (PBI-53, S7): one row per student per attempt, with
the numbers L10 shows. Which roles may call it is also in the permission matrix
(tests/permissions.py). Resetting a viva has its own tests (M20): these add the later
attempts themselves."""

import csv
import io
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_flag,
    create_score,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    sign_in,
)

from vivacode.models import Appeal, CourseMember, Decision, Question, Score, User, VivaSession

COLUMNS = [
    "student_id",
    "name",
    "email",
    "team",
    "attempt",
    "reset_type",
    "status",
    "started_at",
    "duration_minutes",
    "understanding",
    "reasoning",
    "ownership",
    "review_flags",
    "info_flags",
    "decision",
    "decided_by",
    "decided_at",
    "appeal",
]
START = datetime(2026, 11, 20, 2, 0, tzinfo=UTC)  # 09:00 in Vietnam


class DemoClass:
    """A course with a lecturer, a tutor, an assignment and one team."""

    def __init__(self, db: Session, *, title: str = "Assignment 2", team: str = "Team 1") -> None:
        self.db = db
        self.lecturer = create_user(db, role="lecturer", display_name="Dr Hà")
        self.course = create_course(db, owner=self.lecturer)
        self.tutor = create_user(db, role="tutor", display_name="Trần Lan")
        add_course_member(db, course=self.course, user=self.tutor, role="tutor")
        self.assignment = create_assignment(db, course=self.course, title=title)
        self.team = create_team(db, assignment=self.assignment, name=team)

    def student(self, name: str, *, number: str | None = "s3900001", team: bool = True) -> User:
        student = create_user(self.db, role="student", display_name=name)
        add_course_member(
            self.db, course=self.course, user=student, role="student", student_number=number
        )
        if team:
            add_team_member(self.db, team=self.team, user=student)
        return student

    def viva(self, student: User, state: str, attempt: int = 1, **fields: Any) -> VivaSession:
        viva = create_viva_session(
            self.db, assignment=self.assignment, user=student, state=state, attempt=attempt
        )
        for key, value in fields.items():
            setattr(viva, key, value)
        self.db.commit()
        return viva

    def scored(self, viva: VivaSession, *questions: tuple[int, int, int]) -> list[Question]:
        """One question asked per item, with the AI's three scores for it."""
        asked = []
        for seq, values in enumerate(questions, start=1):
            question = Question(
                user_id=viva.user_id,
                assignment_id=self.assignment.id,
                text="Why do you cap the discount at the subtotal?",
                type="why",
                difficulty="medium",
                file_path="src/Cart.java",
                start_line=1,
                end_line=2,
                snippet="a\nb",
                expected_points=["It works.", "It is short."],
                status="selected",
            )
            self.db.add(question)
            self.db.commit()
            create_turn(self.db, viva_session=viva, seq=seq, question_id=question.id)
            for criterion, value in zip(
                ("understanding", "reasoning", "ownership"), values, strict=True
            ):
                create_score(
                    self.db,
                    viva_session=viva,
                    question_id=question.id,
                    criterion=criterion,
                    value=value,
                )
            asked.append(question)
        return asked

    def decide(self, viva: VivaSession, outcome: str, by: User | None, minutes: int = 0) -> None:
        self.db.add(
            Decision(
                session_id=viva.id,
                reviewer_id=by.id if by else None,
                outcome=outcome,
                decided_at=START + timedelta(days=1, minutes=minutes),
            )
        )
        self.db.commit()


def _export(client: TestClient, c: DemoClass) -> list[dict[str, str]]:
    resp = client.get(f"/api/v1/assignments/{c.assignment.id}/export.csv")
    assert resp.status_code == 200, resp.text
    text = resp.content.decode("utf-8")
    assert text.startswith("\ufeff"), "Excel needs the byte order mark"
    reader = csv.DictReader(io.StringIO(text[1:], newline=""), strict=True)
    rows = list(reader)
    assert reader.fieldnames == COLUMNS
    return rows


def _l10(client: TestClient, c: DemoClass) -> dict[str, Any]:
    resp = client.get(f"/api/v1/assignments/{c.assignment.id}/vivas")
    assert resp.status_code == 200, resp.text
    return {row["student"]["name"]: row for row in resp.json()["items"]}


def test_every_column_of_a_reviewed_viva(client: TestClient, db_session: Session) -> None:
    c = DemoClass(db_session, team="Nhóm 1")
    student = c.student("Nguyễn Thị Đào", number="s3912345")
    viva = c.viva(
        student,
        "reviewed",
        started_at=datetime(2026, 11, 20, 18, 5, tzinfo=UTC),  # past midnight in Vietnam
        finished_at=datetime(2026, 11, 20, 18, 17, 40, tzinfo=UTC),
    )
    c.scored(viva, (3, 2, 1), (2, 2, 0))
    create_flag(db_session, viva_session=viva, severity="review", type="injection")
    create_flag(db_session, viva_session=viva, type="slow_start")
    create_flag(db_session, viva_session=viva, type="long_pause")
    c.decide(viva, "needs_follow_up", c.tutor)
    sign_in(client, c.lecturer)

    assert _export(client, c) == [
        {
            "student_id": "s3912345",
            "name": "Nguyễn Thị Đào",
            "email": student.email,
            "team": "Nhóm 1",
            "attempt": "1",
            "reset_type": "",
            "status": "reviewed",
            "started_at": "2026-11-21 01:05",
            "duration_minutes": "12.7",
            "understanding": "2.5",
            "reasoning": "2.0",
            "ownership": "0.5",
            "review_flags": "1",
            "info_flags": "2",
            "decision": "needs_follow_up",
            "decided_by": "Trần Lan",
            "decided_at": "2026-11-21 09:00",
            "appeal": "",
        }
    ]


def test_every_attempt_has_a_row_with_its_own_numbers_and_reset_type(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session)
    binh = c.student("Binh Tran")
    an = c.student("An Nguyen")
    # Saved out of order: the file sorts them by attempt.
    third = c.viva(an, "ready", attempt=3)
    second = c.viva(an, "reset", attempt=2, reset_type="second_chance", started_at=START)
    first = c.viva(
        an,
        "reset",
        attempt=1,
        reset_type="technical",
        started_at=START,
        finished_at=START + timedelta(minutes=5),
    )
    c.scored(first, (1, 1, 1))
    create_flag(db_session, viva_session=first, severity="review", type="injection")
    c.decide(first, "concern", c.lecturer)
    c.scored(second, (3, 3, 3))
    c.viva(binh, "paused", paused_reason="interruptions", started_at=START)
    sign_in(client, c.tutor)

    rows = _export(client, c)

    shown = [
        (r["name"], r["attempt"], r["reset_type"], r["status"], r["understanding"], r["decision"])
        for r in rows
    ]
    assert shown == [
        ("An Nguyen", "1", "technical", "reset", "1.0", "concern"),
        ("An Nguyen", "2", "second_chance", "reset", "3.0", ""),
        ("An Nguyen", "3", "", "not_started", "", ""),
        ("Binh Tran", "1", "", "paused", "", ""),
    ]
    assert [r["review_flags"] for r in rows] == ["1", "0", "0", "0"]
    assert [r["duration_minutes"] for r in rows] == ["5.0", "", "", ""]
    assert third.reset_type is None


def test_students_with_the_same_name_keep_their_attempts_together(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session)
    for number in ("s1", "s2"):
        student = c.student("An Nguyen", number=number)
        c.viva(student, "reset", attempt=1, reset_type="technical")
        c.viva(student, "ready", attempt=2)
    sign_in(client, c.lecturer)

    rows = [(r["student_id"], r["attempt"]) for r in _export(client, c)]

    assert sorted(rows) == [("s1", "1"), ("s1", "2"), ("s2", "1"), ("s2", "2")]
    assert rows[0][0] == rows[1][0] and rows[2][0] == rows[3][0]


@pytest.mark.parametrize(
    ("state", "status"),
    [
        ("mic_check", "not_started"),
        ("declined", "declined"),
        ("waiting", "waiting"),
        ("recording", "in_progress"),
        ("scoring", "submitted"),
        ("expired", "expired"),
        ("cancelled", "cancelled"),
    ],
)
def test_the_status_is_the_one_on_l10(
    client: TestClient, db_session: Session, state: str, status: str
) -> None:
    c = DemoClass(db_session)
    c.viva(c.student("An Nguyen"), state)
    sign_in(client, c.lecturer)

    assert _export(client, c)[0]["status"] == status == _l10(client, c)["An Nguyen"]["status"]


def test_the_file_has_the_students_l10_lists_and_never_opened_vivas(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session)
    c.student("An Nguyen", number=None)
    left = c.student("Chi Le")
    c.viva(left, "submitted", started_at=START)
    db_session.delete(db_session.query(CourseMember).filter_by(user_id=left.id).one())
    c.student("Dung Pham", team=False)  # in no team and no viva
    no_team = c.student("Giang Vo", team=False)
    c.viva(no_team, "submitted", started_at=START)
    db_session.commit()
    sign_in(client, c.lecturer)

    rows = _export(client, c)

    assert [r["name"] for r in rows] == ["An Nguyen", "Giang Vo"]
    assert set(_l10(client, c)) == {"An Nguyen", "Giang Vo"}
    assert rows[1]["team"] == ""
    never_opened = {k: v for k, v in rows[0].items() if v and k not in ("name", "email", "team")}
    assert never_opened == {
        "attempt": "1",
        "status": "not_started",
        "review_flags": "0",
        "info_flags": "0",
    }


def test_scores_and_flags_are_the_ones_on_l10(client: TestClient, db_session: Session) -> None:
    c = DemoClass(db_session)
    an = c.viva(c.student("An Nguyen"), "submitted", started_at=START)
    # Understanding averages 2.25, which L10 shows as 2.3. Reasoning becomes 1.25.
    questions = c.scored(an, (3, 0, 1), (2, 1, 1), (2, 1, 1), (2, 1, 0))
    db_session.add(
        Score(
            session_id=an.id,
            question_id=questions[0].id,
            criterion="reasoning",
            value=2,
            source="human",
            note="Explained it later.",
            scored_by=c.lecturer.id,
        )
    )
    create_flag(db_session, viva_session=an, severity="review", type="injection")
    not_useful = create_flag(db_session, viva_session=an, severity="review", type="second_tab")
    not_useful.marked_not_useful = True
    unscored = c.viva(c.student("Binh Tran"), "submitted", started_at=START)
    for criterion in ("understanding", "reasoning", "ownership"):
        # What the scoring job saves when the AI could not score: a 0 with no confidence.
        create_score(
            db_session,
            viva_session=unscored,
            question_id=questions[0].id,
            criterion=criterion,
            value=0,
            confidence=None,
        )
    db_session.commit()
    sign_in(client, c.lecturer)

    rows = {r["name"]: r for r in _export(client, c)}
    listed = _l10(client, c)

    a = rows["An Nguyen"]
    assert (a["understanding"], a["reasoning"], a["ownership"]) == ("2.3", "1.3", "0.8")
    assert listed["An Nguyen"]["averages"] == {
        "understanding": 2.25,
        "reasoning": 1.25,
        "ownership": 0.75,
    }
    assert (a["review_flags"], a["info_flags"]) == ("1", "0")
    assert listed["An Nguyen"]["flags"] == {"review": 1, "info": 0}
    b = rows["Binh Tran"]
    assert (b["understanding"], b["reasoning"], b["ownership"]) == ("", "", "")
    assert listed["Binh Tran"]["averages"] is None


def test_a_changed_decision_shows_the_newest_and_who_made_it(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session)
    changed = c.viva(c.student("An Nguyen"), "reviewed", started_at=START)
    c.decide(changed, "concern", c.lecturer)
    c.decide(changed, "accept", c.tutor, minutes=30)
    gone = c.viva(c.student("Binh Tran"), "reviewed", started_at=START)
    c.decide(gone, "accept", None)  # deleting an account clears reviewer_id
    sign_in(client, c.lecturer)

    first, second = _export(client, c)

    assert (first["decision"], first["decided_by"], first["decided_at"]) == (
        "accept",
        "Trần Lan",
        "2026-11-21 09:30",
    )
    assert (second["decision"], second["decided_by"]) == ("accept", "A former staff member")


def test_the_appeal_column_says_sent_or_replied_but_never_the_note(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session)
    an = c.student("An Nguyen")
    answered = c.viva(an, "reset", attempt=1, reset_type="second_chance", started_at=START)
    c.viva(an, "reviewed", attempt=2, started_at=START)
    waiting = c.viva(c.student("Binh Tran"), "reviewed", started_at=START)
    db_session.add_all(
        [
            Appeal(session_id=answered.id, text="Private", reply="Secret", replied_at=START),
            Appeal(session_id=waiting.id, text="Private note"),
        ]
    )
    db_session.commit()
    sign_in(client, c.lecturer)

    rows = _export(client, c)

    assert [(r["name"], r["attempt"], r["appeal"]) for r in rows] == [
        ("An Nguyen", "1", "replied"),
        ("An Nguyen", "2", ""),
        ("Binh Tran", "1", "sent"),
    ]
    assert not any("Private" in value or "Secret" in value for r in rows for value in r.values())


def test_text_a_spreadsheet_would_run_is_made_plain(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session, team="+1+1")
    names = {
        "=1+1": "'=1+1",
        "+1+1": "'+1+1",
        "-1+1": "'-1+1",
        "@SUM(1,1)": "'@SUM(1,1)",
        "\t=1+1": "'\t'=1+1",
        "\r=1+1": "'\r'=1+1",
        '=HYPERLINK("http://example.test","Open")': '\'=HYPERLINK("http://example.test","Open")',
        # Split on semicolons, these would start a cell of their own.
        "An;=1+1": "An;'=1+1",
        'An;"=1+1;': "An;'\"=1+1;",
        "An\n=1+1": "An\n'=1+1",
    }
    for name in names:
        c.student(name, number="=2+2")
    sign_in(client, c.lecturer)

    rows = _export(client, c)

    assert sorted(r["name"] for r in rows) == sorted(names.values())
    assert {r["team"] for r in rows} == {"'+1+1"}
    assert {r["student_id"] for r in rows} == {"'=2+2"}


def test_a_formula_like_email_and_reviewer_name_are_made_plain(
    client: TestClient, db_session: Session
) -> None:
    c = DemoClass(db_session)
    student = c.student("An Nguyen")
    student.email = "=cmd@example.test"
    c.tutor.display_name = "@Lan"
    c.decide(c.viva(student, "reviewed"), "accept", c.tutor)
    sign_in(client, c.lecturer)

    (row,) = _export(client, c)

    assert (row["email"], row["decided_by"]) == ("'=cmd@example.test", "'@Lan")


@pytest.mark.parametrize(
    "name",
    [
        'Lê "Tí", An',
        "An\nNguyen",
        "An\r\nNguyen",
        "Nguyen, An; Jr",
        "Jean-Luc Đỗ",
        "Đặng Thùy Trâm",
        "O'Neil",
    ],
)
def test_ordinary_names_stay_as_they_are(
    client: TestClient, db_session: Session, name: str
) -> None:
    c = DemoClass(db_session)
    c.student(name)
    sign_in(client, c.lecturer)

    assert [r["name"] for r in _export(client, c)] == [name]


@pytest.mark.parametrize(
    ("number", "cell"),
    [
        ("s3900001", "s3900001"),
        ("3900001", "3900001"),
        ("0012345", '="0012345"'),
        ("1234567890123456", '="1234567890123456"'),
        ('0"&A1&"', '0"&A1&"'),
    ],
)
def test_a_student_number_excel_would_change_is_kept(
    client: TestClient, db_session: Session, number: str, cell: str
) -> None:
    c = DemoClass(db_session)
    c.student("An Nguyen", number=number)
    sign_in(client, c.lecturer)

    assert _export(client, c)[0]["student_id"] == cell


def test_an_empty_class_has_only_the_header(client: TestClient, db_session: Session) -> None:
    c = DemoClass(db_session)
    sign_in(client, c.lecturer)

    assert _export(client, c) == []


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("Bài tập lớn 2: Đồ án", "bai-tap-lon-2-do-an"),
        ('../"x"\r\nSet-Cookie: a=b; ', "x-set-cookie-a-b"),
        ("レポート", "assignment"),
        ("A" * 200, "a" * 60),
    ],
)
def test_the_file_name_is_safe_and_the_file_is_never_cached(
    client: TestClient, db_session: Session, title: str, slug: str
) -> None:
    c = DemoClass(db_session, title=title)
    sign_in(client, c.lecturer)

    resp = client.get(f"/api/v1/assignments/{c.assignment.id}/export.csv")

    assert resp.headers["content-type"] == "text/csv; charset=utf-8"
    assert resp.headers["cache-control"] == "private, no-store"
    assert re.fullmatch(
        rf'attachment; filename="{slug}-vivas-\d{{4}}-\d\d-\d\d\.csv"',
        resp.headers["content-disposition"],
    )


def test_only_the_courses_staff_get_the_file(client: TestClient, db_session: Session) -> None:
    c = DemoClass(db_session)
    student = c.student("An Nguyen")
    other = create_user(db_session, role="lecturer")
    create_course(db_session, owner=other)
    path = f"/api/v1/assignments/{c.assignment.id}/export.csv"

    for user, status in ((c.lecturer, 200), (c.tutor, 200), (student, 404), (other, 404)):
        sign_in(client, user)
        resp = client.get(path)
        assert resp.status_code == status, user.role
        if status != 200:
            assert resp.json()["error"]["code"] == "not_found"
            assert "content-disposition" not in resp.headers
    client.cookies.clear()
    assert client.get(path).status_code == 401


def test_a_bigger_class_takes_no_more_queries(client: TestClient, db_session: Session) -> None:
    c = DemoClass(db_session)
    sign_in(client, c.lecturer)

    def add(count: int) -> None:
        for n in range(count):
            viva = c.viva(c.student(f"Student {n}"), "reviewed", started_at=START)
            create_flag(db_session, viva_session=viva)
            c.decide(viva, "accept", c.tutor)

    def queries() -> int:
        statements: list[str] = []
        connection = db_session.connection()

        def count(_c: Any, _cur: Any, statement: str, *_: Any) -> None:
            if statement.lstrip().upper().startswith("SELECT"):
                statements.append(statement)

        db_session.expire_all()
        event.listen(connection, "before_cursor_execute", count)
        try:
            assert _export(client, c)
        finally:
            event.remove(connection, "before_cursor_execute", count)
        return len(statements)

    add(2)
    small = queries()
    add(12)
    assert queries() == small


def test_nothing_from_the_file_is_logged(
    client: TestClient, db_session: Session, caplog: pytest.LogCaptureFixture
) -> None:
    c = DemoClass(db_session)
    student = c.student("Nguyễn Thị Đào", number="s3912345")
    sign_in(client, c.lecturer)
    caplog.clear()

    with caplog.at_level("DEBUG"):
        _export(client, c)

    for private in (student.email, "Đào", "s3912345"):
        assert private not in caplog.text
