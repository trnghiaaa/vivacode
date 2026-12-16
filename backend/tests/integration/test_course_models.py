from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_git_alias,
    create_team,
    create_turn,
    create_user,
    create_viva_session,
)

from vivacode.audit import write_audit
from vivacode.models import (
    VIVA_STATES,
    Assignment,
    AuditLog,
    Course,
    CourseMember,
    GitAlias,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import AssignmentSettings


def _rejected(session: Session, row: Any, constraint: str) -> None:
    """Assert that inserting row breaks the named constraint, keeping the session usable."""
    with pytest.raises(IntegrityError, match=constraint), session.begin_nested():
        session.add(row)


def _count(session: Session, model: type) -> int:
    return session.scalar(select(func.count()).select_from(model)) or 0


# Course


def test_course_defaults_demo_mode_and_six_month_retention(db_session: Session) -> None:
    course = create_course(db_session)

    expected = db_session.scalar(text("SELECT (CURRENT_DATE + INTERVAL '6 months')::date"))
    assert course.data_mode == "demo"
    assert course.retention_until == expected


def test_course_unknown_data_mode_rejected(db_session: Session) -> None:
    owner = create_user(db_session)
    course = Course(name="C", code="C1", term="2026B", owner_id=owner.id, data_mode="live")

    _rejected(db_session, course, "ck_course_data_mode")


def test_course_owner_delete_restricted(db_session: Session) -> None:
    course = create_course(db_session)
    owner = db_session.get(User, course.owner_id)

    with pytest.raises(IntegrityError, match="fk_course_owner_id_user"), db_session.begin_nested():
        db_session.delete(owner)


# CourseMember


def test_course_member_same_user_twice_rejected(db_session: Session) -> None:
    course = create_course(db_session)
    member = add_course_member(db_session, course=course)

    duplicate = CourseMember(course_id=course.id, user_id=member.user_id, role="tutor")
    _rejected(db_session, duplicate, "uq_course_member_course_id_user_id")


def test_course_member_unknown_role_rejected(db_session: Session) -> None:
    course = create_course(db_session)
    user = create_user(db_session)

    member = CourseMember(course_id=course.id, user_id=user.id, role="admin")
    _rejected(db_session, member, "ck_course_member_role")


# Assignment


def test_assignment_settings_default_to_design_values(db_session: Session) -> None:
    assignment = create_assignment(db_session)

    assert assignment.settings == AssignmentSettings().model_dump(mode="json")
    assert assignment.settings["thinking_seconds"] == 10
    assert assignment.settings["answer_seconds"] == 90
    assert sum(assignment.settings["question_mix"].values()) == 8
    # Per-type timings (S16) are optional, so none are set by default.
    assert assignment.settings["per_type_timings"] == {}
    assert assignment.vivas_opened_at is None
    assert assignment.settings_locked_at is None


def test_assignment_viva_closing_before_opening_rejected(db_session: Session) -> None:
    course = create_course(db_session)
    valid = create_assignment(db_session, course=course)

    backwards = Assignment(
        course_id=course.id,
        title="Backwards",
        deadline=valid.deadline,
        viva_opens_at=valid.viva_closes_at,
        viva_closes_at=valid.viva_opens_at,
    )
    _rejected(db_session, backwards, "ck_assignment_viva_window")


def test_assignment_closing_window_is_after_opening_by_default(db_session: Session) -> None:
    assignment = create_assignment(db_session)

    assert assignment.viva_closes_at - assignment.viva_opens_at == timedelta(days=7)
    assert assignment.viva_opens_at > assignment.deadline


# Team and TeamMember


def test_team_name_twice_in_assignment_rejected(db_session: Session) -> None:
    team = create_team(db_session, name="Team A")

    duplicate = Team(assignment_id=team.assignment_id, name="Team A")
    _rejected(db_session, duplicate, "uq_team_assignment_id_name")


def test_team_same_name_in_other_assignment_allowed(db_session: Session) -> None:
    create_team(db_session, name="Team A")

    other = create_team(db_session, name="Team A")

    assert other.id is not None


def test_team_member_second_team_same_assignment_rejected(db_session: Session) -> None:
    first = create_team(db_session)
    assignment = db_session.get(Assignment, first.assignment_id)
    assert assignment is not None
    second = create_team(db_session, assignment=assignment)
    member = add_team_member(db_session, team=first)

    again = TeamMember(team_id=second.id, assignment_id=assignment.id, user_id=member.user_id)
    _rejected(db_session, again, "uq_team_member_assignment_id_user_id")


# GitAlias


def test_git_alias_same_email_twice_in_team_rejected(db_session: Session) -> None:
    team = create_team(db_session)
    create_git_alias(db_session, team=team, git_email="sam@example.edu")

    duplicate = GitAlias(team_id=team.id, git_email="sam@example.edu", git_name="Sam")
    _rejected(db_session, duplicate, "uq_git_alias_team_id_git_email")


def test_git_alias_ignored_and_mapped_rejected(db_session: Session) -> None:
    team = create_team(db_session)
    student = create_user(db_session, role="student")

    alias = GitAlias(
        team_id=team.id,
        user_id=student.id,
        git_email="bot@example.edu",
        git_name="Bot",
        ignored=True,
    )
    _rejected(db_session, alias, "ck_git_alias_ignored_unmapped")


def test_git_alias_upper_case_email_rejected(db_session: Session) -> None:
    team = create_team(db_session)

    alias = GitAlias(team_id=team.id, git_email="Sam@Example.edu", git_name="Sam")
    _rejected(db_session, alias, "ck_git_alias_git_email_lowercase")


def test_git_alias_user_deleted_becomes_unmapped(db_session: Session) -> None:
    team = create_team(db_session)
    student = create_user(db_session, role="student")
    alias = create_git_alias(db_session, team=team, user=student)

    db_session.delete(student)
    db_session.commit()
    db_session.refresh(alias)

    assert alias.user_id is None


# VivaSession


def test_viva_session_defaults(db_session: Session) -> None:
    viva = create_viva_session(db_session)

    assert viva.state == "not_open"
    assert viva.attempt == 1
    assert viva.mode == "voice"
    assert viva.current_question == 0
    assert viva.interruptions == 0
    assert viva.mic_check_tries == 0
    assert viva.mic_check_transcript is None
    assert viva.mic_check_confirmed_at is None
    assert viva.is_practice is False
    assert viva.seb_used is False


def test_viva_session_same_attempt_twice_rejected(db_session: Session) -> None:
    viva = create_viva_session(db_session)

    duplicate = VivaSession(user_id=viva.user_id, assignment_id=viva.assignment_id, attempt=1)
    _rejected(db_session, duplicate, "uq_viva_session_user_id_assignment_id_attempt")


def test_viva_session_next_attempt_allowed(db_session: Session) -> None:
    viva = create_viva_session(db_session)
    assignment = db_session.get(Assignment, viva.assignment_id)
    student = db_session.get(User, viva.user_id)

    second = create_viva_session(db_session, assignment=assignment, user=student, attempt=2)

    assert second.attempt == 2


@pytest.mark.parametrize(
    ("field", "value", "constraint"),
    [
        ("state", "unknown", "ck_viva_session_state"),
        ("attempt", 0, "ck_viva_session_attempt"),
        ("mode", "video", "ck_viva_session_mode"),
        ("paused_reason", "bored", "ck_viva_session_paused_reason"),
        ("reset_type", "retake", "ck_viva_session_reset_type"),
        ("mic_check_tries", 4, "ck_viva_session_mic_check_tries"),
    ],
)
def test_viva_session_value_outside_check_rejected(
    db_session: Session, field: str, value: Any, constraint: str
) -> None:
    assignment = create_assignment(db_session)
    student = create_user(db_session, role="student")

    viva = VivaSession(user_id=student.id, assignment_id=assignment.id, **{field: value})
    _rejected(db_session, viva, constraint)


def test_viva_session_every_valid_state_accepted(db_session: Session) -> None:
    assignment = create_assignment(db_session)
    student = create_user(db_session, role="student")

    for attempt, state in enumerate(VIVA_STATES, start=1):
        viva = VivaSession(
            user_id=student.id,
            assignment_id=assignment.id,
            attempt=attempt,
            state=state,
        )
        db_session.add(viva)

    db_session.flush()


# Turn


def test_turn_same_seq_twice_rejected(db_session: Session) -> None:
    viva = create_viva_session(db_session)
    create_turn(db_session, viva_session=viva, seq=1)

    duplicate = Turn(session_id=viva.id, seq=1, kind="question")
    _rejected(db_session, duplicate, "uq_turn_session_id_seq")


def test_turn_unknown_kind_rejected(db_session: Session) -> None:
    viva = create_viva_session(db_session)

    turn = Turn(session_id=viva.id, seq=1, kind="hint")
    _rejected(db_session, turn, "ck_turn_kind")


def test_turn_answer_links_to_question_and_defaults_false(db_session: Session) -> None:
    viva = create_viva_session(db_session)
    question = create_turn(db_session, viva_session=viva, seq=1)

    answer = create_turn(db_session, viva_session=viva, seq=2, kind="answer", reply_to=question)

    assert answer.reply_to_turn_id == question.id
    assert answer.silent is False
    assert answer.no_answer is False
    assert answer.needs_audio_review is False
    assert answer.transcript_marked_inaccurate is False


# Deleting a course


def test_course_delete_removes_everything_below_it(db_session: Session) -> None:
    course = create_course(db_session)
    add_course_member(db_session, course=course)
    assignment = create_assignment(db_session, course=course)
    team = create_team(db_session, assignment=assignment)
    member = add_team_member(db_session, team=team)
    create_git_alias(db_session, team=team)
    student = db_session.get(User, member.user_id)
    viva = create_viva_session(db_session, assignment=assignment, user=student)
    create_turn(db_session, viva_session=viva)
    write_audit(
        db_session,
        course_id=course.id,
        actor_id=course.owner_id,
        entity="Team",
        entity_id=team.id,
        action="create",
    )
    db_session.commit()
    users_before = _count(db_session, User)

    db_session.delete(course)
    db_session.commit()

    for model in (
        Course,
        CourseMember,
        Assignment,
        Team,
        TeamMember,
        GitAlias,
        VivaSession,
        Turn,
        AuditLog,
    ):
        assert _count(db_session, model) == 0, model.__name__
    assert _count(db_session, User) == users_before
