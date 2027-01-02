"""The audit log (M18, L4): GET /courses/{id}/audit-log, and proof that every kind of
change is recorded.

Each `_Case` makes one change through its real route. Tests over all of them check that
the row is written and listed with its type and line, that the row and the change are
saved in one transaction, and that there is a case for every pair the code writes."""

import ast
import re
import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, event, func, select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_flag,
    create_function_unit,
    create_git_alias,
    create_question,
    create_repository,
    create_repository_file,
    create_score,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

import vivacode
from vivacode.analysis.blame import encode_line_emails
from vivacode.config import Settings
from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Appeal,
    Assignment,
    AuditLog,
    Course,
    CourseMember,
    Decision,
    Flag,
    GitAlias,
    HotSpot,
    Job,
    Question,
    Score,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.services.audit_log import AUDIT_PAIRS, Names, summarise
from vivacode.viva.consent import CONSENT_VERSION

# Must never reach the log: question text, a transcript, code, a staff note and an appeal.
QUESTION_TEXT = "Why does `process_order` return the total unchanged?"
NEW_TEXT = "What does `process_order` return to its caller?"
TRANSCRIPT = "Because the subtotal is already rounded."
NOTE = "They explained this well in person."
CODE = "def process_order(order):\n    total = order.total\n    return total"
APPEAL = "I did explain the rounding in question 2."
REPLY = "Thank you, please come to my office hour."
PRIVATE = (QUESTION_TEXT, NEW_TEXT, TRANSCRIPT, NOTE, APPEAL, REPLY, "process_order")
MIX = ["explain"] * 2 + ["why"] * 3 + ["what_if"] * 2 + ["trace"]


class World:
    """A course with two lecturers, a tutor and Student C, whose team's repository is
    analysed. `questions()` adds 8 questions that fit the mix."""

    def __init__(self, db: Session, settings: Settings) -> None:
        self.db = db
        self.settings = settings
        now = datetime.now(UTC)
        self.owner = create_user(db, role="lecturer", display_name="Lecturer 1")
        self.course = create_course(db, owner=self.owner)
        add_course_member(db, course=self.course, user=self.owner, role="lecturer")
        self.co_owner = create_user(db, role="lecturer", display_name="Lecturer 2")
        add_course_member(db, course=self.course, user=self.co_owner, role="lecturer")
        self.tutor = create_user(db, role="tutor", display_name="Tutor 1")
        add_course_member(db, course=self.course, user=self.tutor, role="tutor")
        self.student = create_user(db, role="student", display_name="Student C")
        add_course_member(db, course=self.course, user=self.student, role="student")
        self.assignment = create_assignment(
            db,
            course=self.course,
            title="Assignment 1",
            deadline=now - timedelta(days=2),
            viva_opens_at=now - timedelta(days=1),
            viva_closes_at=now + timedelta(days=6),
        )
        self.team = create_team(db, assignment=self.assignment, name="Team 1")
        self.other_team = create_team(db, assignment=self.assignment, name="Team 2")
        self.member = add_team_member(db, team=self.team, user=self.student)
        self.alias = create_git_alias(
            db, team=self.team, user=self.student, git_email="c@example.edu"
        )
        self.repo = create_repository(db, team=self.team, status="analysed", analysed_at=now)
        create_repository_file(
            db,
            repository=self.repo,
            file_path="src/orders.py",
            language="python",
            line_count=3,
            content=f"{CODE}\n",
            line_emails=encode_line_emails(["c@example.edu"] * 3),
        )
        unit = create_function_unit(
            db,
            repository=self.repo,
            file_path="src/orders.py",
            language="python",
            name="process_order",
            start_line=1,
            end_line=3,
        )
        self.hotspot = HotSpot(
            function_id=unit.id,
            user_id=self.student.id,
            score=Decimal("0.900"),
            rank=1,
            signals={"ownership": 1.0},
        )
        db.add(self.hotspot)
        db.commit()

    def questions(self, *, selected: int = 0) -> list[Question]:
        """The 8-question pool, the first `selected` of them selected."""
        return [
            create_question(
                self.db,
                assignment=self.assignment,
                user=self.student,
                type=kind,
                text=QUESTION_TEXT,
                status="selected" if index < selected else "pool",
                end_line=3,
                snippet=CODE,
                hotspot_id=self.hotspot.id,
            )
            for index, kind in enumerate(MIX)
        ]

    def viva(self, state: str = "submitted", *, attempt: int = 1) -> VivaSession:
        return create_viva_session(
            self.db,
            assignment=self.assignment,
            user=self.student,
            state=state,
            attempt=attempt,
            started_at=datetime.now(UTC) - timedelta(minutes=20),
        )

    def answered_viva(self) -> tuple[VivaSession, list[Question], Turn]:
        """A submitted viva that asked three questions, and its last answer."""
        viva = self.viva()
        questions = self.questions(selected=8)[:3]
        for index, question in enumerate(questions):
            asked = create_turn(
                self.db,
                viva_session=viva,
                seq=2 * index + 1,
                text=QUESTION_TEXT,
                question_id=question.id,
            )
            answer = create_turn(
                self.db,
                viva_session=viva,
                seq=2 * index + 2,
                kind="answer",
                text=TRANSCRIPT,
                reply_to=asked,
                question_id=question.id,
            )
        return viva, questions, answer

    def student_path(self, suffix: str) -> str:
        return f"/students/{self.student.id}/{suffix}?assignment={self.assignment.id}"

    def value(self, column: Any, *where: Any) -> Any:
        """One value as the database holds it in this transaction."""
        return self.db.execute(select(column).where(*where)).scalar()

    def count(self, model: Any, *where: Any) -> int:
        return self.db.scalar(select(func.count()).select_from(model).where(*where)) or 0


@dataclass
class Change:
    """One request, what it changes and the line it should leave."""

    method: str
    path: str
    body: Any = None
    # Reads what the change changes, so it differs before and after.
    state: Callable[[], Any] = lambda: None
    summary: str = ""
    # A user of World, or None for the scheduled task.
    actor: str | None = "owner"
    headers: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class _Case:
    pair: tuple[str, str]
    type: str
    build: Callable[[World], Change]


CASES: list[_Case] = []


def _case(entity: str, action: str, type: str) -> Callable[..., Callable[[World], Change]]:
    def add(build: Callable[[World], Change]) -> Callable[[World], Change]:
        CASES.append(_Case((entity, action), type, build))
        return build

    return add


# Questions


def _question_change(w: World, question: Question, body: Any, summary: str = "") -> Change:
    return Change(
        "PATCH",
        f"/questions/{question.id}",
        body,
        state=lambda: (
            w.value(Question.status, Question.id == question.id),
            w.value(Question.text, Question.id == question.id),
        ),
        summary=f"Student C, Assignment 1: question {summary}",
        actor="tutor",
    )


@_case("Question", "create", "question_edit")
def _add_by_hand(w: World) -> Change:
    return Change(
        "POST",
        w.student_path("questions"),
        {
            "text": QUESTION_TEXT,
            "type": "why",
            "difficulty": "medium",
            "file_path": "src/orders.py",
            "start_line": 1,
            "end_line": 3,
            "expected_points": ["`process_order` reads the total", "It returns it unchanged"],
        },
        state=lambda: w.count(Question, Question.source == "manual"),
        summary="Student C, Assignment 1: question added by hand",
        actor="tutor",
    )


@_case("Question", "select", "question_edit")
def _select(w: World) -> Change:
    return _question_change(w, w.questions()[0], {"selected": True}, "selected")


@_case("Question", "unselect", "question_edit")
def _unselect(w: World) -> Change:
    return _question_change(w, w.questions(selected=1)[0], {"selected": False}, "unselected")


@_case("Question", "edit", "question_edit")
def _edit(w: World) -> Change:
    return _question_change(w, w.questions()[0], {"text": NEW_TEXT}, "text edited")


@_case("Question", "edit", "question_edit")
def _edit_that_fails_the_validator(w: World) -> Change:
    return _question_change(
        w,
        w.questions(selected=1)[0],
        {"text": "Why does `ship_order` call the payment gateway?"},
        "text edited; it now fails the validator and was unselected",
    )


@_case("Question", "drop", "question_edit")
def _drop(w: World) -> Change:
    return _question_change(w, w.questions()[0], {"dropped": True}, "dropped")


@_case("Question", "regenerate", "question_edit")
def _regenerate(w: World) -> Change:
    question = w.questions()[0]
    return Change(
        "POST",
        f"/questions/{question.id}/regenerate",
        state=lambda: w.value(Question.status, Question.id == question.id),
        summary="Student C, Assignment 1: question replaced with a new one",
    )


@_case("TeamMember", "regenerate_questions", "question_edit")
def _regenerate_pool(w: World) -> Change:
    w.questions()
    return Change(
        "POST",
        w.student_path("questions/regenerate"),
        state=lambda: w.count(Job, Job.target_id == w.member.id),
        summary="Student C, Assignment 1: new question pool requested",
    )


def _selection_change(w: World, action: str, done: str) -> Change:
    w.questions(selected=8 if action == "approve" else 0)
    mine = Question.user_id == w.student.id
    return Change(
        "POST",
        w.student_path("questions/selection"),
        {"action": action},
        state=lambda: (
            w.count(Question, mine, Question.status == "selected"),
            w.count(Question, mine, Question.approved_at.is_not(None)),
        ),
        summary=f"Student C, Assignment 1: 8 questions {done}",
    )


@_case("TeamMember", "auto_select_questions", "question_edit")
def _auto_select(w: World) -> Change:
    return _selection_change(w, "auto", "selected by Auto-select")


@_case("TeamMember", "approve_questions", "question_edit")
def _approve(w: World) -> Change:
    return _selection_change(w, "approve", "approved")


@_case("User", "auto_select_questions", "question_edit")
def _auto_select_with_no_team(w: World) -> Change:
    w.db.delete(w.member)
    return _selection_change(w, "auto", "selected by Auto-select")


@_case("User", "approve_questions", "question_edit")
def _approve_with_no_team(w: World) -> Change:
    w.db.delete(w.member)
    return _selection_change(w, "approve", "approved")


# Scores and decisions


def _override_change(w: World, change: str, **score: Any) -> Change:
    viva, questions, _ = w.answered_viva()
    row = create_score(
        w.db, viva_session=viva, question_id=questions[2].id, criterion="reasoning", **score
    )
    return Change(
        "POST",
        f"/vivas/{viva.id}/scores",
        {
            "question": 3,
            "criterion": "reasoning",
            "score": 2,
            "note": NOTE,
            "based_on_id": str(row.id),
        },
        state=lambda: w.count(Score, Score.session_id == viva.id),
        summary=f"Student C, Assignment 1, question 3, Reasoning: {change}",
        actor="tutor",
    )


@_case("Score", "override", "score_override")
def _override(w: World) -> Change:
    return _override_change(w, "1 → 2", value=1)


@_case("Score", "override", "score_override")
def _override_a_real_zero(w: World) -> Change:
    return _override_change(w, "0 → 2", value=0, confidence="low")


@_case("Score", "override", "score_override")
def _override_what_the_ai_did_not_score(w: World) -> Change:
    return _override_change(w, "not scored → 2", value=0, confidence=None)


def _decision_change(w: World, viva: VivaSession, outcome: str, version: int, line: str) -> Change:
    return Change(
        "POST",
        f"/vivas/{viva.id}/decision",
        {"decision": outcome, "note": NOTE, "version": version},
        state=lambda: w.count(Decision, Decision.session_id == viva.id),
        summary=f"Student C, Assignment 1: {line}",
        actor="tutor",
    )


@_case("Decision", "decide", "decision")
def _decide(w: World) -> Change:
    return _decision_change(w, w.viva(), "needs_follow_up", 0, "Needs follow-up")


@_case("Decision", "decide", "decision")
def _change_a_decision(w: World) -> Change:
    viva = w.viva("reviewed")
    w.db.add(Decision(session_id=viva.id, reviewer_id=w.owner.id, outcome="accept"))
    w.db.commit()
    return _decision_change(w, viva, "concern", 1, "Accept → Concern")


def _decided_viva(w: World) -> VivaSession:
    viva = w.viva("reviewed")
    w.db.add(Decision(session_id=viva.id, reviewer_id=w.owner.id, outcome="concern"))
    w.db.commit()
    return viva


@_case("Appeal", "send", "decision")
def _send_an_appeal(w: World) -> Change:
    viva = _decided_viva(w)
    return Change(
        "POST",
        f"/vivas/{viva.id}/appeal",
        {"text": APPEAL},
        state=lambda: w.count(Appeal, Appeal.session_id == viva.id),
        summary="Student C, Assignment 1: appeal sent",
        actor="student",
    )


@_case("Appeal", "reply", "decision")
def _reply_to_an_appeal(w: World) -> Change:
    appeal = Appeal(session_id=_decided_viva(w).id, text=APPEAL)
    w.db.add(appeal)
    w.db.commit()
    return Change(
        "POST",
        f"/appeals/{appeal.id}/reply",
        {"reply": REPLY},
        state=lambda: w.value(Appeal.reply, Appeal.id == appeal.id),
        summary="Student C, Assignment 1: appeal answered",
        actor="tutor",
    )


# Author mappings


def _mapping_change(w: World, alias: GitAlias, user: User | None, ignored: bool, line: str) -> Any:
    author = {"id": str(alias.id), "user_id": str(user.id) if user else None, "ignored": ignored}
    return Change(
        "PUT",
        f"/repositories/{w.repo.id}/authors",
        {"authors": [author]},
        state=lambda: (
            w.value(GitAlias.user_id, GitAlias.id == alias.id),
            w.value(GitAlias.ignored, GitAlias.id == alias.id),
        ),
        summary=f"Team 1, {alias.git_email}: {line}",
    )


@_case("GitAlias", "map_author", "author_mapping")
def _map_author(w: World) -> Change:
    alias = create_git_alias(w.db, team=w.team, git_email="c.home@example.edu")
    return _mapping_change(w, alias, w.student, False, "not mapped → Student C")


@_case("GitAlias", "map_author", "author_mapping")
def _ignore_author(w: World) -> Change:
    return _mapping_change(w, w.alias, None, True, "Student C → ignored")


@_case("GitAlias", "unmap_author", "author_mapping")
def _unmap_author(w: World) -> Change:
    return Change(
        "DELETE",
        f"/teams/{w.team.id}/members/{w.student.id}",
        state=lambda: w.value(GitAlias.user_id, GitAlias.id == w.alias.id),
        summary="Team 1, c@example.edu: Student C → not mapped (left the team)",
    )


@_case("GitAlias", "unmap_author", "author_mapping")
def _unmap_author_by_moving(w: World) -> Change:
    """The new team's repository has this email too, and a lecturer chose to ignore it."""
    create_git_alias(w.db, team=w.other_team, git_email="c@example.edu", ignored=True)
    return Change(
        "POST",
        f"/teams/{w.team.id}/members/{w.student.id}/move",
        {"team_id": str(w.other_team.id)},
        state=lambda: w.value(GitAlias.user_id, GitAlias.id == w.alias.id),
        summary="Team 1, c@example.edu: Student C → not mapped (moved team)",
    )


# Vivas


@_case("VivaSession", "open", "viva_change")
def _open(w: World) -> Change:
    for question in w.questions(selected=8):
        question.approved_at = datetime.now(UTC)
    w.db.commit()
    return Change(
        "POST",
        f"/assignments/{w.assignment.id}/vivas/open",
        {"student_ids": [str(w.student.id)]},
        state=lambda: w.count(VivaSession, VivaSession.user_id == w.student.id),
        summary="Student C, Assignment 1: viva opened",
    )


@_case("VivaSession", "reset", "viva_reset")
def _reset(w: World) -> Change:
    viva = w.viva("submitted")
    return Change(
        "POST",
        f"/vivas/{viva.id}/reset",
        {"type": "technical", "note": NOTE},
        state=lambda: (
            w.value(VivaSession.state, VivaSession.id == viva.id),
            w.count(VivaSession, VivaSession.user_id == w.student.id),
        ),
        summary="Student C, Assignment 1: attempt 1 reset (technical problem)",
        actor="tutor",
    )


@_case("VivaSession", "continue", "viva_change")
def _continue(w: World) -> Change:
    viva = w.viva("paused")
    viva.paused_reason, viva.paused_at, viva.interruptions = "interruptions", datetime.now(UTC), 4
    w.db.commit()
    return Change(
        "POST",
        f"/vivas/{viva.id}/continue",
        state=lambda: w.value(VivaSession.state, VivaSession.id == viva.id),
        summary="Student C, Assignment 1: paused viva continued after 4 interruptions",
        actor="tutor",
    )


@_case("VivaSession", "cancel", "viva_change")
def _cancel(w: World) -> Change:
    viva = w.viva("mic_check", attempt=2)
    return Change(
        "DELETE",
        f"/teams/{w.team.id}/members/{w.student.id}",
        state=lambda: w.value(VivaSession.state, VivaSession.id == viva.id),
        summary="Student C, Assignment 1, attempt 2: viva cancelled (removed from the team)",
    )


@_case("VivaSession", "decline_consent", "viva_change")
def _decline_consent(w: World) -> Change:
    viva = w.viva("consent")
    return Change(
        "POST",
        f"/vivas/{viva.id}/decline-consent",
        state=lambda: w.value(VivaSession.state, VivaSession.id == viva.id),
        summary="Student C, Assignment 1: consent declined",
        actor="student",
    )


def _short_viva_change(w: World, count: int | None, line: str) -> Change:
    return Change(
        "PUT",
        w.student_path("accommodation"),
        {"short_viva_questions": count, "note": NOTE},
        state=lambda: w.value(
            Accommodation.short_viva_questions, Accommodation.user_id == w.student.id
        ),
        summary=f"Student C, Assignment 1: {line}",
    )


@_case("Accommodation", "approve_short_viva", "viva_change")
def _approve_short_viva(w: World) -> Change:
    w.questions(selected=5)
    w.db.add(
        AnalysisFlag(
            repository_id=w.repo.id,
            user_id=w.student.id,
            type="low_contribution",
            detail="Only 5 valid questions could be built.",
            source="question_generation",
        )
    )
    w.db.commit()
    return _short_viva_change(w, 5, "shorter viva of 5 questions approved")


@_case("Accommodation", "withdraw_short_viva", "viva_change")
def _withdraw_short_viva(w: World) -> Change:
    w.db.add(
        Accommodation(user_id=w.student.id, assignment_id=w.assignment.id, short_viva_questions=5)
    )
    w.db.commit()
    return _short_viva_change(w, None, "shorter viva withdrawn")


# People


@_case("CourseMember", "remove", "people_change")
def _remove_from_course(w: World) -> Change:
    return Change(
        "DELETE",
        f"/courses/{w.course.id}/members/{w.tutor.id}",
        state=lambda: w.count(CourseMember, CourseMember.user_id == w.tutor.id),
        summary="Tutor 1 removed from the course (tutor)",
    )


@_case("TeamMember", "remove", "people_change")
def _remove_from_team(w: World) -> Change:
    return Change(
        "DELETE",
        f"/teams/{w.team.id}/members/{w.student.id}",
        state=lambda: w.count(TeamMember, TeamMember.user_id == w.student.id),
        summary="Student C, Assignment 1: removed from Team 1",
    )


@_case("TeamMember", "move", "people_change")
def _move(w: World) -> Change:
    return Change(
        "POST",
        f"/teams/{w.team.id}/members/{w.student.id}/move",
        {"team_id": str(w.other_team.id)},
        state=lambda: w.value(TeamMember.team_id, TeamMember.user_id == w.student.id),
        summary="Student C, Assignment 1: moved from Team 1 to Team 2",
    )


# Review marks


def _turn_change(w: World, marked: bool, line: str) -> Change:
    _, _, answer = w.answered_viva()
    answer.transcript_marked_inaccurate = not marked
    w.db.commit()
    return Change(
        "PATCH",
        f"/turns/{answer.id}",
        {"not_accurate": marked},
        state=lambda: w.value(Turn.transcript_marked_inaccurate, Turn.id == answer.id),
        summary=f"Student C, Assignment 1: transcript {line}",
        actor="tutor",
    )


@_case("Turn", "mark_not_accurate", "review_mark")
def _mark_transcript(w: World) -> Change:
    return _turn_change(w, True, "marked not accurate")


@_case("Turn", "clear_not_accurate", "review_mark")
def _clear_transcript(w: World) -> Change:
    return _turn_change(w, False, '"not accurate" mark removed')


def _flag_change(w: World, marked: bool, line: str) -> Change:
    flag = create_flag(w.db, viva_session=w.viva(), type="slow_start")
    flag.marked_not_useful = not marked
    w.db.commit()
    return Change(
        "PATCH",
        f"/flags/{flag.id}",
        {"not_useful": marked},
        state=lambda: w.value(Flag.marked_not_useful, Flag.id == flag.id),
        summary=f'Student C, Assignment 1: "Slow start" flag {line}',
        actor="tutor",
    )


@_case("Flag", "mark_not_useful", "review_mark")
def _mark_flag(w: World) -> Change:
    return _flag_change(w, True, "marked not useful")


@_case("Flag", "clear_not_useful", "review_mark")
def _clear_flag(w: World) -> Change:
    return _flag_change(w, False, '"not useful" mark removed')


# Course data


def _data_change(w: World, method: str, path: str, line: str, **extra: Any) -> Change:
    w.viva()
    w.questions()
    return Change(
        method,
        path,
        state=lambda: (
            w.count(VivaSession, VivaSession.user_id == w.student.id),
            w.count(Question, Question.user_id == w.student.id),
        ),
        summary=f"{line} (1 viva, 8 questions)",
        **extra,
    )


@_case("User", "delete_data", "course_data")
def _delete_student_data(w: World) -> Change:
    path = f"/courses/{w.course.id}/students/{w.student.id}/data"
    return _data_change(w, "DELETE", path, "Student C: data deleted", actor="co_owner")


@_case("Course", "delete_data", "course_data")
def _delete_course_data(w: World) -> Change:
    return _data_change(w, "DELETE", f"/courses/{w.course.id}/data", "All course data deleted")


@_case("Course", "retention_delete", "course_data")
def _retention_delete(w: World) -> Change:
    w.course.retention_until = datetime.now(UTC).date() - timedelta(days=1)
    w.db.commit()
    return _data_change(
        w,
        "POST",
        "/internal/tick",
        "All course data deleted on the retention date",
        headers={"X-Cron-Secret": w.settings.cron_secret.get_secret_value()},
        actor=None,
    )


@_case("Course", "change_retention", "course_data")
def _change_retention(w: World) -> Change:
    w.course.retention_until = date(2099, 5, 31)
    w.db.commit()
    return Change(
        "PATCH",
        f"/courses/{w.course.id}",
        {"retention_until": "2099-01-02"},
        state=lambda: w.value(Course.retention_until, Course.id == w.course.id),
        summary="Retention date moved earlier: 31 May 2099 → 2 Jan 2099",
    )


@_case("Course", "transfer_ownership", "course_data")
def _transfer_ownership(w: World) -> Change:
    return Change(
        "POST",
        f"/courses/{w.course.id}/transfer-ownership",
        {"user_id": str(w.co_owner.id)},
        state=lambda: w.value(Course.owner_id, Course.id == w.course.id),
        summary="Ownership moved from Lecturer 1 to Lecturer 2",
    )


@_case("Assignment", "delete", "course_data")
def _delete_assignment(w: World) -> Change:
    return Change(
        "DELETE",
        f"/assignments/{w.assignment.id}",
        state=lambda: w.count(Assignment, Assignment.id == w.assignment.id),
        summary="Assignment deleted: Assignment 1",
        actor="co_owner",
    )


@_case("Team", "delete", "course_data")
def _delete_team(w: World) -> Change:
    return Change(
        "DELETE",
        f"/teams/{w.team.id}",
        state=lambda: w.count(Team, Team.id == w.team.id),
        summary="Team deleted: Team 1 (Assignment 1)",
        actor="co_owner",
    )


def _give_consent(w: World) -> Change:
    """Recorded, but not a case: the log leaves it out, because the viva holds it."""
    viva = w.viva("consent")
    return Change(
        "POST",
        f"/vivas/{viva.id}/consent",
        {"consent_version": CONSENT_VERSION},
        state=lambda: w.value(VivaSession.consent_at, VivaSession.id == viva.id),
        actor="student",
    )


CONSENT = _Case(("VivaSession", "consent"), "viva_change", _give_consent)


# Every change is recorded ------------------------------------------------------------------


@pytest.fixture()
def world(db_session: Session, test_settings: Settings) -> World:
    return World(db_session, test_settings)


def _request(client: TestClient, w: World, change: Change) -> Any:
    if change.actor:
        sign_in(client, getattr(w, change.actor))
    return client.request(
        change.method,
        f"/api/v1{change.path}",
        json=change.body,
        headers={**csrf_headers(client), **change.headers},
    )


def _done(client: TestClient, w: World, *changes: Change) -> None:
    for change in changes:
        response = _request(client, w, change)
        assert response.status_code < 300, response.text


def _add_row(w: World, entity: str, action: str, **fields: Any) -> AuditLog:
    row = AuditLog(
        course_id=w.course.id,
        actor_id=fields.pop("actor_id", w.owner.id),
        entity=entity,
        entity_id=fields.pop("entity_id", uuid.uuid4()),
        action=action,
        **fields,
    )
    w.db.add(row)
    w.db.commit()
    return row


def _rows(w: World, pair: tuple[str, str] | None = None) -> list[AuditLog]:
    found = select(AuditLog).where(AuditLog.course_id == w.course.id)
    if pair is not None:
        found = found.where(AuditLog.entity == pair[0], AuditLog.action == pair[1])
    return list(w.db.scalars(found.execution_options(populate_existing=True)))


def _log(client: TestClient, w: World, query: str = "", *, user: User | None = None) -> Any:
    sign_in(client, user or w.owner)
    response = client.get(f"/api/v1/courses/{w.course.id}/audit-log{query}")
    assert response.status_code == 200, response.text
    return response.json()


def _ids(body: Any) -> list[str]:
    return [item["id"] for item in body["items"]]


def _summaries(body: Any) -> list[str]:
    return [item["summary"] for item in body["items"]]


def _each(cases: list[_Case]) -> pytest.MarkDecorator:
    return pytest.mark.parametrize(
        "case", cases, ids=[case.build.__name__.strip("_") for case in cases]
    )


@_each(CASES)
def test_the_change_is_recorded_and_listed(client: TestClient, world: World, case: _Case) -> None:
    change = case.build(world)
    old = _add_row(world, "Question", "drop", at=datetime.now(UTC) - timedelta(days=1))
    old_id, old_values = old.id, (old.actor_id, old.before, old.after, old.at)
    before = change.state()

    _done(client, world, change)

    assert change.state() != before
    [row] = [row for row in _rows(world, case.pair) if row.id != old_id]
    actor = getattr(world, change.actor) if change.actor else None
    assert row.actor_id == (actor.id if actor else None)
    # The change adds rows; it never touches the ones already there.
    [kept] = [kept for kept in _rows(world) if kept.id == old_id]
    assert (kept.actor_id, kept.before, kept.after, kept.at) == old_values

    body = _log(client, world)
    [entry] = [item for item in body["items"] if item["id"] == str(row.id)]
    assert datetime.fromisoformat(entry.pop("at")) == row.at
    assert entry == {
        "id": str(row.id),
        "actor": {"id": str(actor.id), "display_name": actor.display_name} if actor else None,
        "automatic": actor is None,
        "type": case.type,
        "summary": change.summary,
    }
    assert [text for text in PRIVATE if text in repr(body)] == []


class _CommitFailed(Exception):
    pass


@_each([*CASES, CONSENT])
def test_the_change_and_its_row_are_one_transaction(
    client: TestClient, world: World, case: _Case, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commit that would save the audit row fails. The change must be waiting in the
    same transaction, and the rollback must undo both. A commit that saves one without
    the other fails the check inside `_commit`."""
    change = case.build(world)
    before = change.state()
    if change.actor:
        sign_in(client, getattr(world, change.actor))
    headers = {**csrf_headers(client), **change.headers}
    commit = world.db.commit

    def _commit() -> None:
        world.db.flush()
        recorded, changed = bool(_rows(world, case.pair)), change.state() != before
        assert recorded == changed, f"commit with recorded={recorded}, changed={changed}"
        if recorded:
            raise _CommitFailed
        commit()

    with monkeypatch.context() as patch, pytest.raises(_CommitFailed):
        patch.setattr(world.db, "commit", _commit)
        client.request(change.method, f"/api/v1{change.path}", json=change.body, headers=headers)
    world.db.rollback()  # get_session() does this for a real request

    assert change.state() == before
    assert _rows(world) == []


# What the code writes ----------------------------------------------------------------------

SRC = Path(vivacode.__file__).parent
NOT_WRITTEN_YET: set[tuple[str, str]] = set()


def _calls(scope: ast.AST, name: str) -> Iterator[ast.Call]:
    for node in ast.walk(scope):
        if isinstance(node, ast.Call) and getattr(node.func, "id", None) == name:
            yield node


def _strings(node: ast.expr | None, scope: ast.FunctionDef, module: ast.Module) -> set[str]:
    """Every string `node` can be: a literal, either side of a conditional, or a name set
    in the function or passed to it from the same file."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _strings(node.body, scope, module) | _strings(node.orelse, scope, module)
    if not isinstance(node, ast.Name):
        return set()
    params = [arg.arg for arg in scope.args.args]
    found: set[str] = set()
    if node.id in params:
        position = params.index(node.id)
        for caller in ast.walk(module):
            if isinstance(caller, ast.FunctionDef):
                for call in _calls(caller, scope.name):
                    if len(call.args) > position:
                        found |= _strings(call.args[position], caller, module)
        return found
    for assign in ast.walk(scope):
        if isinstance(assign, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == node.id for target in assign.targets
        ):
            found |= _strings(assign.value, scope, module)
    return found


def _pairs_written() -> set[tuple[str, str]]:
    """The (entity, action) pairs of every write_audit() call in the backend."""
    pairs: set[tuple[str, str]] = set()
    for path in SRC.rglob("*.py"):
        module = ast.parse(path.read_text(encoding="utf-8"))
        for scope in ast.walk(module):
            if not isinstance(scope, ast.FunctionDef):
                continue
            for call in _calls(scope, "write_audit"):
                named = {keyword.arg: keyword.value for keyword in call.keywords}
                entities = _strings(named.get("entity"), scope, module)
                actions = _strings(named.get("action"), scope, module)
                assert entities and actions, f"{path.name}:{call.lineno}: can't read this call"
                pairs |= {(entity, action) for entity in entities for action in actions}
    return pairs


def test_every_pair_the_code_writes_has_a_type_and_a_case() -> None:
    written = _pairs_written()
    assert written == set(AUDIT_PAIRS) - NOT_WRITTEN_YET, (
        "Give a new pair a type and a line in services/audit_log.py (AUDIT_PAIRS)."
    )
    hidden = {pair for pair, known in AUDIT_PAIRS.items() if known is None}
    assert {case.pair for case in CASES} == written - hidden, "Add a _case for a new pair."


def test_no_route_or_code_edits_or_deletes_audit_rows(client: TestClient) -> None:
    routes = {
        (method.upper(), path)
        for path, operations in client.app.openapi()["paths"].items()  # type: ignore[attr-defined]
        for method in operations
        if "audit" in path
    }
    assert routes == {("GET", "/api/v1/courses/{course_id}/audit-log")}

    # Only the helper that inserts and the service that reads touch the table.
    sources = {
        path.relative_to(SRC).as_posix(): path.read_text(encoding="utf-8")
        for path in SRC.rglob("*.py")
    }
    users = {
        name
        for name, code in sources.items()
        for node in ast.walk(ast.parse(code))
        if "AuditLog" in (getattr(node, "id", None), getattr(node, "name", None))
    }
    assert users == {
        "audit/__init__.py",
        "models/__init__.py",
        "models/ops.py",
        "services/audit_log.py",
    }
    assert [name for name, code in sources.items() if re.search(r"\"audit_log\"", code)] == [
        "models/ops.py"
    ]
    writes = r"\b(insert|update|delete|add|add_all|merge|flush|commit|text)\("
    assert re.findall(writes, sources["services/audit_log.py"]) == []
    assert re.findall(writes, sources["audit/__init__.py"]) == ["add", "flush"]


# Reading the log ---------------------------------------------------------------------------


def test_newest_first_and_pages_never_repeat_or_skip_rows_saved_at_one_time(
    client: TestClient, world: World
) -> None:
    now = datetime.now(UTC)
    old = _add_row(world, "Question", "drop", at=now - timedelta(hours=1))
    same = [_add_row(world, "Question", "drop", at=now) for _ in range(30)]
    new = _add_row(world, "Question", "drop", at=now + timedelta(seconds=1))

    pages = [_log(client, world, f"?page={page}&page_size=7") for page in range(1, 6)]

    seen = [entry_id for page in pages for entry_id in _ids(page)]
    assert [len(page["items"]) for page in pages] == [7, 7, 7, 7, 4]
    assert (seen[0], seen[-1]) == (str(new.id), str(old.id))
    # Rows with one time come in the order of their ids, whichever page they are on.
    assert seen[1:-1] == sorted((str(row.id) for row in same), reverse=True)
    assert {(page["total"], page["page_size"]) for page in pages} == {(32, 7)}
    default = _log(client, world)
    assert (default["page"], default["page_size"], len(default["items"])) == (1, 25, 25)


def test_filters_by_person_and_type_alone_and_together(client: TestClient, world: World) -> None:
    owner, tutor = world.owner.id, world.tutor.id
    drop = _add_row(world, "Question", "drop")
    tutor_drop = _add_row(world, "Question", "drop", actor_id=tutor)
    decision = _add_row(world, "Decision", "decide", actor_id=tutor)

    def found(query: str) -> tuple[set[str], int]:
        body = _log(client, world, query)
        # The person filter offers everyone, whatever is chosen.
        assert [person["display_name"] for person in body["people"]] == ["Lecturer 1", "Tutor 1"]
        return set(_ids(body)), body["total"]

    assert found("") == ({str(drop.id), str(tutor_drop.id), str(decision.id)}, 3)
    assert found(f"?actor={tutor}") == ({str(tutor_drop.id), str(decision.id)}, 2)
    assert found("?type=question_edit") == ({str(drop.id), str(tutor_drop.id)}, 2)
    assert found(f"?actor={tutor}&type=question_edit") == ({str(tutor_drop.id)}, 1)
    assert found(f"?actor={owner}&type=decision") == (set(), 0)
    assert found(f"?actor={uuid.uuid4()}") == (set(), 0)


@pytest.mark.parametrize("query", ["page=0", "page_size=101", "type=edit", "actor=me"])
def test_a_bad_filter_is_a_validation_error(client: TestClient, world: World, query: str) -> None:
    sign_in(client, world.owner)
    response = client.get(f"/api/v1/courses/{world.course.id}/audit-log?{query}")
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def test_only_the_courses_owner_and_co_owners_see_it(client: TestClient, world: World) -> None:
    _add_row(world, "Question", "drop")
    outsider = create_user(world.db, role="lecturer")
    elsewhere = create_course(world.db, owner=outsider)
    # A lecturer who teaches this course as a tutor.
    lecturer_as_tutor = create_user(world.db, role="lecturer")
    add_course_member(world.db, course=world.course, user=lecturer_as_tutor, role="tutor")

    assert _log(client, world, user=world.co_owner)["total"] == 1
    for user in (world.tutor, lecturer_as_tutor, world.student, outsider):
        sign_in(client, user)
        response = client.get(f"/api/v1/courses/{world.course.id}/audit-log")
        assert response.status_code == 404
        assert response.json()["error"]["code"] == "not_found"
    # Another course's log holds none of this one's rows.
    own = client.get(f"/api/v1/courses/{elsewhere.id}/audit-log").json()
    assert (own["items"], own["total"], own["people"]) == ([], 0, [])


def test_giving_consent_is_left_out_of_the_page_the_total_and_the_people(
    client: TestClient, world: World
) -> None:
    _done(client, world, CONSENT.build(world))
    assert len(_rows(world, CONSENT.pair)) == 1

    body = _log(client, world)
    assert (body["items"], body["total"], body["people"]) == ([], 0, [])


def test_an_unknown_pair_shows_as_another_change(client: TestClient, world: World) -> None:
    known = _add_row(world, "Question", "drop")
    unknown = _add_row(world, "Course", "archive", before={"title": ["odd"]})

    body = _log(client, world)

    assert body["total"] == 2
    [entry] = [item for item in body["items"] if item["id"] == str(unknown.id)]
    assert (entry["type"], entry["summary"]) == ("other", "Other change (Course, archive)")
    assert _ids(_log(client, world, "?type=other")) == [str(unknown.id)]
    assert _ids(_log(client, world, "?type=question_edit")) == [str(known.id)]


def test_people_who_left_or_whose_account_is_gone(client: TestClient, world: World) -> None:
    left = _add_row(world, "Question", "drop", actor_id=world.tutor.id)
    gone = create_user(world.db, role="tutor", display_name="Tutor 9")
    row = _add_row(world, "Question", "drop", actor_id=gone.id)
    world.db.execute(delete(CourseMember).where(CourseMember.user_id == world.tutor.id))
    world.db.execute(delete(User).where(User.id == gone.id))
    world.db.commit()
    world.db.expire_all()

    body = _log(client, world)

    assert body["people"] == [{"id": str(world.tutor.id), "display_name": "Tutor 1"}]
    entries = {item["id"]: item for item in body["items"]}
    assert entries[str(left.id)]["actor"]["display_name"] == "Tutor 1"
    # No person, but no scheduled task either.
    assert entries[str(row.id)]["actor"] is None
    assert entries[str(row.id)]["automatic"] is False
    assert _ids(_log(client, world, f"?actor={world.tutor.id}")) == [str(left.id)]


def test_entries_stay_readable_after_the_students_data_is_deleted(
    client: TestClient, world: World
) -> None:
    override = _override(world)
    viva = world.db.scalars(select(VivaSession)).one()
    question = world.db.scalars(select(Question).where(Question.first_shown_at.is_(None))).first()
    assert question is not None
    path = f"/courses/{world.course.id}/students/{world.student.id}/data"

    _done(
        client,
        world,
        override,
        _decision_change(world, viva, "accept", 0, ""),
        _question_change(world, question, {"text": NEW_TEXT}),
        _mapping_change(world, world.alias, None, False, ""),
        _mapping_change(world, world.alias, world.student, False, ""),
        Change("DELETE", path),
        Change("DELETE", path),
    )

    assert _summaries(_log(client, world)) == [
        "Student C: data deleted (nothing was left)",
        "Student C: data deleted (1 viva, 8 questions)",
        "Deleted Git email: not mapped → Student C",
        "Deleted Git email: Student C → not mapped",
        "Deleted question: text edited",
        "Deleted viva: Accept",
        "Deleted viva, Reasoning: 1 → 2",
    ]


def test_a_move_still_names_a_student_who_then_left_the_team(
    client: TestClient, world: World
) -> None:
    leave = Change("DELETE", f"/teams/{world.other_team.id}/members/{world.student.id}")
    _done(client, world, _move(world), leave)

    assert _summaries(_log(client, world, "?type=people_change")) == [
        "Student C, Assignment 1: removed from Team 2",
        "Student C, Assignment 1: moved from Team 1 to Team 2",
    ]


def test_more_rows_need_no_more_queries(
    client: TestClient, world: World, db_engine: Engine
) -> None:
    """Names are looked up per table, not per row."""

    def add(times: int) -> None:
        for _ in range(times):
            viva = world.viva(attempt=world.count(VivaSession) + 1)
            question = world.questions()[0]
            asked = create_turn(world.db, viva_session=viva, question_id=question.id)
            flag = create_flag(world.db, viva_session=viva)
            team = create_team(world.db, assignment=world.assignment)
            person = create_user(world.db, role="tutor", password=None)
            alias = create_git_alias(world.db, team=team, user=person)
            ids = {"session_id": str(viva.id), "question_id": str(question.id)}
            who = {"user_id": str(person.id), "team_id": str(team.id)}
            _add_row(world, "Question", "drop", entity_id=question.id, actor_id=person.id)
            _add_row(world, "Score", "override", before=ids, after=ids)
            _add_row(world, "Turn", "mark_not_accurate", entity_id=asked.id)
            _add_row(world, "Flag", "mark_not_useful", entity_id=flag.id)
            _add_row(world, "GitAlias", "map_author", entity_id=alias.id, after=who)
            _add_row(world, "TeamMember", "remove", entity_id=world.member.id, before=who)
            _add_row(world, "VivaSession", "open", entity_id=viva.id, after=who)

    def queries(expected_total: int) -> int:
        sign_in(client, world.owner)
        statements: list[str] = []

        def note(_conn: Any, _cursor: Any, statement: str, *_: Any) -> None:
            statements.append(statement)

        event.listen(db_engine, "before_cursor_execute", note)
        try:
            response = client.get(f"/api/v1/courses/{world.course.id}/audit-log?page_size=100")
        finally:
            event.remove(db_engine, "before_cursor_execute", note)
        assert response.json()["total"] == expected_total
        return len(statements)

    add(1)
    few = queries(7)
    add(8)
    assert queries(63) == few


# One line at a time ------------------------------------------------------------------------


def _row(entity: str, action: str, before: Any = None, after: Any = None) -> AuditLog:
    return AuditLog(
        entity=entity, entity_id=uuid.uuid4(), action=action, before=before, after=after
    )


_ID_KEYS = ("user_id", "owner_id", "team_id", "session_id", "question_id", "question_ids")
ODD_VALUES: list[Any] = [
    None,
    {},
    dict.fromkeys(_ID_KEYS, "not-an-id") | {"vivas": "x", "interruptions": None, "reason": 3},
    {"question_ids": [None], "user_id": None, "outcome": "new_outcome", "criterion": "style"},
]


@pytest.mark.parametrize("pair", [pair for pair, known in AUDIT_PAIRS.items() if known])
@pytest.mark.parametrize("value", ODD_VALUES)
def test_a_line_is_written_whatever_a_row_misses(pair: tuple[str, str], value: Any) -> None:
    line = summarise(_row(*pair, before=value, after=value), Names())
    assert line and "None" not in line and "not-an-id" not in line


@pytest.mark.parametrize(
    ("before", "change"),
    [
        # Rows from before `confidence` was saved: only an AI 0 is unclear.
        ({"value": 0, "source": "ai"}, "AI score changed to 2"),
        ({"value": 1, "source": "ai"}, "1 → 2"),
        ({"value": 0, "source": "human"}, "0 → 2"),
        ({"value": 0, "source": "human", "confidence": None}, "0 → 2"),
        ({"value": 0, "source": "ai", "confidence": None}, "not scored → 2"),
        ({"value": 0, "source": "ai", "confidence": "low"}, "0 → 2"),
    ],
)
def test_an_unscored_zero_is_never_given_as_the_old_score(
    before: dict[str, Any], change: str
) -> None:
    row = _row("Score", "override", before, {"criterion": "ownership", "value": 2})
    assert summarise(row, Names()) == f"Deleted viva, Ownership: {change}"


def test_a_decision_saved_again_says_so() -> None:
    row = _row("Decision", "decide", {"outcome": "accept"}, {"outcome": "accept"})
    assert summarise(row, Names()) == "Deleted viva: Accept (saved again)"


def test_a_technical_problem_is_named_when_a_viva_is_continued() -> None:
    row = _row("VivaSession", "continue", {"paused_reason": "technical_problem"})
    line = "Deleted viva: paused viva continued after a technical problem"
    assert summarise(row, Names()) == line


@pytest.mark.parametrize(
    ("reason", "shown"),
    [("technical", " (technical problem)"), ("second_chance", " (second chance)"), (None, "")],
)
def test_a_reset_names_the_attempt_and_the_reason(
    client: TestClient, world: World, reason: str | None, shown: str
) -> None:
    """Verify how reset rows render for each reason value (M20)."""
    viva = world.viva("reset", attempt=2)
    after = {"state": "reset", "reason": reason}
    _add_row(world, "VivaSession", "reset", entity_id=viva.id, after=after)

    [entry] = _log(client, world, "?type=viva_reset")["items"]

    assert entry["type"] == "viva_reset"
    assert entry["summary"] == f"Student C, Assignment 1: attempt 2 reset{shown}"
