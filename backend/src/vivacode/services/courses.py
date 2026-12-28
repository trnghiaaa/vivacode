"""Courses, people and course access (M1, M2).

Every course-scoped route finds its course and calls `require_course_access`.
Someone who is not staff of the course, or a tutor asking to change something,
gets not_found, never a "forbidden", so IDs cannot be probed (design section 12).
"""

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from sqlalchemy import (
    ColumnElement,
    Select,
    and_,
    delete,
    distinct,
    exists,
    func,
    or_,
    select,
    update,
)
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.errors import AppError
from vivacode.models import (
    Assignment,
    Course,
    CourseMember,
    Invite,
    Job,
    LLMCall,
    Question,
    Repository,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import AssignmentProgress, AssignmentSummary
from vivacode.schemas.common import CourseRole, Page, ProgressCount
from vivacode.schemas.courses import (
    AddMemberRequest,
    CourseDetail,
    CoursePeople,
    CourseSort,
    CourseStaffEntry,
    CourseStaffMember,
    CourseStudent,
    CourseSummary,
    CreateCourseRequest,
    InviteStatus,
    RemovedStudent,
    UpdateCourseRequest,
)
from vivacode.services.course_data import lock_course, removed_students, stop_jobs
from vivacode.services.viva_queue import reconcile_queue
from vivacode.viva import state_machine

Access = Literal["read", "write"]

# Dates people choose and read are in Vietnam time (design section 14, Time zones).
VIETNAM_TIME = ZoneInfo("Asia/Ho_Chi_Minh")

STAFF_MEMBER_ROLES: tuple[str, ...] = ("lecturer", "tutor")
# Viva states that count as finished, for course and assignment progress.
DONE_STATES: tuple[str, ...] = ("submitted", "reviewed")
# Sessions that were never opened, were cancelled, or were reset do not count as opened.
NOT_OPENED_STATES: tuple[str, ...] = ("not_open", state_machine.CANCELLED, "reset")

_ROLE_ORDER: dict[str, int] = {"owner": 0, "co_owner": 1, "tutor": 2}


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def to_course_role(
    course: Course, user_id: uuid.UUID, member_role: str | None
) -> CourseRole | None:
    """The person's place in the course: owner, co-owner (a lecturer member) or tutor."""
    if course.owner_id == user_id:
        return "owner"
    if member_role == "lecturer":
        return "co_owner"
    if member_role == "tutor":
        return "tutor"
    return None


def course_role(session: Session, user: User, course: Course) -> CourseRole | None:
    member_role = session.scalar(
        select(CourseMember.role).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == user.id,
        )
    )
    return to_course_role(course, user.id, member_role)


def require_course_access(
    session: Session,
    user: User,
    course: Course | None,
    access: Access,
) -> tuple[Course, CourseRole]:
    """Return the course and the user's role in it, or raise not_found.

    Reading needs any staff role; changing needs owner or co-owner (M1: tutors
    are read-only for course setup).
    """
    if course is None:
        raise _not_found()
    role = course_role(session, user, course)
    if role is None or (access == "write" and role == "tutor"):
        raise _not_found()
    return course, role


def get_course(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    access: Access,
) -> tuple[Course, CourseRole]:
    return require_course_access(session, user, session.get(Course, course_id), access)


def has_team_started_viva(
    session: Session,
    assignment_id: uuid.UUID,
    team_id: uuid.UUID,
) -> bool:
    """Return True if any current team member has started a viva for this assignment."""
    return bool(
        session.scalar(
            select(
                exists().where(
                    TeamMember.team_id == team_id,
                    TeamMember.assignment_id == assignment_id,
                    VivaSession.assignment_id == assignment_id,
                    VivaSession.user_id == TeamMember.user_id,
                    VivaSession.started_at.is_not(None),
                )
            )
        )
    )


# Progress ---------------------------------------------------------------------------------


def _counts_by_assignment(
    session: Session, stmt: Select[tuple[uuid.UUID, int]]
) -> dict[uuid.UUID, int]:
    return {assignment_id: count for assignment_id, count in session.execute(stmt).all()}


def _viva_counts(
    session: Session,
    assignment_ids: list[uuid.UUID],
    condition: ColumnElement[bool],
) -> dict[uuid.UUID, int]:
    """Students (not attempts) with a viva session matching `condition`, per assignment."""
    return _counts_by_assignment(
        session,
        select(VivaSession.assignment_id, func.count(distinct(VivaSession.user_id)))
        .where(VivaSession.assignment_id.in_(assignment_ids), condition)
        .group_by(VivaSession.assignment_id),
    )


def assignment_progress(
    session: Session,
    assignment_ids: list[uuid.UUID],
) -> dict[uuid.UUID, AssignmentProgress]:
    """Progress of each assignment (L2, L5)."""
    if not assignment_ids:
        return {}
    teams = _counts_by_assignment(
        session,
        select(Team.assignment_id, func.count())
        .where(Team.assignment_id.in_(assignment_ids))
        .group_by(Team.assignment_id),
    )
    repos_imported = _counts_by_assignment(
        session,
        select(Team.assignment_id, func.count())
        .join(Repository, Repository.team_id == Team.id)
        .where(Team.assignment_id.in_(assignment_ids), Repository.status == "analysed")
        .group_by(Team.assignment_id),
    )
    students = _counts_by_assignment(
        session,
        select(TeamMember.assignment_id, func.count())
        .where(TeamMember.assignment_id.in_(assignment_ids))
        .group_by(TeamMember.assignment_id),
    )
    # Imported here: question_approval builds on this module (course access).
    from vivacode.services.question_approval import approved_student_counts

    approved = approved_student_counts(session, assignment_ids)
    opened = _viva_counts(session, assignment_ids, VivaSession.state.not_in(NOT_OPENED_STATES))
    done = _viva_counts(session, assignment_ids, VivaSession.state.in_(DONE_STATES))
    reviewed = _viva_counts(session, assignment_ids, VivaSession.state == "reviewed")
    return {
        assignment_id: AssignmentProgress(
            repos_imported=ProgressCount(
                done=repos_imported.get(assignment_id, 0),
                total=teams.get(assignment_id, 0),
            ),
            questions_approved=ProgressCount(
                done=approved.get(assignment_id, 0),
                total=students.get(assignment_id, 0),
            ),
            vivas_done=ProgressCount(
                done=done.get(assignment_id, 0),
                total=opened.get(assignment_id, 0),
            ),
            vivas_reviewed=ProgressCount(
                done=reviewed.get(assignment_id, 0),
                total=done.get(assignment_id, 0),
            ),
        )
        for assignment_id in assignment_ids
    }


def assignment_summaries(
    session: Session,
    assignments: Iterable[Assignment],
) -> list[AssignmentSummary]:
    assignments = list(assignments)
    progress = assignment_progress(session, [a.id for a in assignments])
    return [
        AssignmentSummary(
            id=a.id,
            title=a.title,
            deadline=a.deadline,
            viva_opens_at=a.viva_opens_at,
            viva_closes_at=a.viva_closes_at,
            progress=progress[a.id],
        )
        for a in assignments
    ]


# Courses ----------------------------------------------------------------------------------


def _sort_clause(sort: CourseSort) -> ColumnElement[object]:
    column = {
        "name": Course.name,
        "code": Course.code,
        "term": Course.term,
        "created_at": Course.created_at,
    }[sort.lstrip("-")]
    return column.desc() if sort.startswith("-") else column.asc()


def list_courses(
    session: Session,
    user: User,
    *,
    page: int,
    page_size: int,
    sort: CourseSort,
) -> Page[CourseSummary]:
    """The courses the user owns or is lecturer or tutor of, with their counts (L1)."""
    member_role = (
        select(CourseMember.role)
        .where(CourseMember.course_id == Course.id, CourseMember.user_id == user.id)
        .scalar_subquery()
    )
    visible = or_(
        Course.owner_id == user.id,
        exists().where(
            CourseMember.course_id == Course.id,
            CourseMember.user_id == user.id,
            CourseMember.role.in_(STAFF_MEMBER_ROLES),
        ),
    )
    student_count = (
        select(func.count())
        .where(CourseMember.course_id == Course.id, CourseMember.role == "student")
        .scalar_subquery()
    )
    assignment_count = (
        select(func.count()).where(Assignment.course_id == Course.id).scalar_subquery()
    )
    vivas_to_review = (
        select(func.count())
        .select_from(VivaSession)
        .join(Assignment, Assignment.id == VivaSession.assignment_id)
        .where(Assignment.course_id == Course.id, VivaSession.state == "submitted")
        .scalar_subquery()
    )

    total = session.scalar(select(func.count()).select_from(Course).where(visible)) or 0
    rows = session.execute(
        select(Course, member_role, student_count, assignment_count, vivas_to_review)
        .where(visible)
        .order_by(_sort_clause(sort), Course.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()

    items = []
    for course, role, students, assignments, to_review in rows:
        my_role = to_course_role(course, user.id, role)
        assert my_role is not None  # guaranteed by `visible`
        items.append(
            CourseSummary(
                id=course.id,
                code=course.code,
                name=course.name,
                term=course.term,
                data_mode=course.data_mode,  # type: ignore[arg-type]
                my_role=my_role,
                student_count=students,
                assignment_count=assignments,
                vivas_to_review=to_review,
            )
        )
    return Page[CourseSummary](items=items, total=total, page=page, page_size=page_size)


def create_course(session: Session, user: User, payload: CreateCourseRequest) -> CourseSummary:
    """Create a course; the creator becomes its owner and a lecturer member."""
    course = Course(
        name=payload.name,
        code=payload.code,
        term=payload.term,
        data_mode=payload.data_mode,
        owner_id=user.id,
    )
    session.add(course)
    session.flush()
    session.add(CourseMember(course_id=course.id, user_id=user.id, role="lecturer"))
    session.commit()
    return CourseSummary(
        id=course.id,
        code=course.code,
        name=course.name,
        term=course.term,
        data_mode=payload.data_mode,
        my_role="owner",
        student_count=0,
        assignment_count=0,
        vivas_to_review=0,
    )


def _staff(session: Session, course: Course) -> list[tuple[User, CourseRole]]:
    """The owner, then co-owners, then tutors, each by name."""
    rows = session.execute(
        select(User, CourseMember.role)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(
            CourseMember.course_id == course.id,
            CourseMember.role.in_(STAFF_MEMBER_ROLES),
            User.id != course.owner_id,
        )
    ).all()
    staff: list[tuple[User, CourseRole]] = []
    owner = session.get(User, course.owner_id)
    if owner is not None:
        staff.append((owner, "owner"))
    for user, member_role in rows:
        role = to_course_role(course, user.id, member_role)
        assert role is not None
        staff.append((user, role))
    staff.sort(key=lambda item: (_ROLE_ORDER[item[1]], item[0].display_name.lower(), item[0].email))
    return staff


def course_detail(session: Session, course: Course, my_role: CourseRole) -> CourseDetail:
    assignments = session.scalars(
        select(Assignment)
        .where(Assignment.course_id == course.id)
        .order_by(Assignment.deadline.desc(), Assignment.created_at.desc())
    ).all()
    return CourseDetail(
        id=course.id,
        code=course.code,
        name=course.name,
        term=course.term,
        data_mode=course.data_mode,  # type: ignore[arg-type]
        my_role=my_role,
        retention_until=course.retention_until,
        staff=[
            CourseStaffMember(id=user.id, display_name=user.display_name, role=role)
            for user, role in _staff(session, course)
        ],
        assignments=assignment_summaries(session, assignments),
    )


def get_course_detail(session: Session, user: User, course_id: uuid.UUID) -> CourseDetail:
    course, role = get_course(session, user, course_id, "read")
    return course_detail(session, course, role)


def update_course(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    payload: UpdateCourseRequest,
) -> CourseDetail:
    """PATCH /courses/{id}. A new retention date must be after today in Vietnam, because
    the course's data is deleted on that date; one already past can stay as it is, so
    the other fields can still be saved. Only the owner can move it earlier: a co-owner
    could otherwise get round the owner-only "Delete all course data"."""
    # Locked before the role and the date are read, as in privacy.py, so another save or
    # an ownership transfer can't change either in between.
    locked = session.get(
        Course, course_id, with_for_update={"key_share": True}, populate_existing=True
    )
    course, role = require_course_access(session, user, locked, "write")
    changes = payload.model_dump(exclude_unset=True)
    old_date = course.retention_until
    new_date = changes.get("retention_until", old_date)
    if new_date != old_date:
        problem = None
        if new_date <= datetime.now(VIETNAM_TIME).date():
            problem = "Choose a date after today."
        elif new_date < old_date and role != "owner":
            problem = "Only the course's owner can choose an earlier date."
        if problem is not None:
            raise AppError(
                "validation_error", "Invalid request.", fields={"retention_until": problem}
            )
        write_audit(
            session,
            course_id=course.id,
            actor_id=user.id,
            entity="Course",
            entity_id=course.id,
            action="change_retention",
            before={"retention_until": old_date.isoformat()},
            after={"retention_until": new_date.isoformat()},
        )
    for field, value in changes.items():
        setattr(course, field, value)
    session.commit()
    return course_detail(session, course, role)


# People -----------------------------------------------------------------------------------


def _teams_in_newest_assignment(session: Session, course: Course) -> dict[uuid.UUID, str]:
    newest = session.scalar(
        select(Assignment.id)
        .where(Assignment.course_id == course.id)
        .order_by(Assignment.created_at.desc(), Assignment.id.desc())
        .limit(1)
    )
    if newest is None:
        return {}
    rows = session.execute(
        select(TeamMember.user_id, Team.name)
        .join(Team, Team.id == TeamMember.team_id)
        .where(TeamMember.assignment_id == newest)
    ).all()
    return {user_id: name for user_id, name in rows}


def _course_student(
    user: User,
    member: CourseMember,
    team: str | None,
    latest_invite: Invite | None = None,
) -> CourseStudent:
    invite_status: InviteStatus
    invite_id: uuid.UUID | None
    invite_sent_at = None
    if user.password_hash is not None and (
        latest_invite is None or latest_invite.used_at is not None
    ):
        invite_status = "joined"
        invite_id = latest_invite.id if latest_invite is not None else None
        invite_sent_at = latest_invite.updated_at if latest_invite is not None else None
    elif latest_invite is not None and latest_invite.used_at is None:
        invite_status = "sent"
        invite_id = latest_invite.id
        invite_sent_at = latest_invite.updated_at
    else:
        invite_status = "not_sent"
        invite_id = None

    return CourseStudent(
        id=user.id,
        name=user.display_name,
        student_id=member.student_number or "",
        email=user.email,
        team=team,
        invite_status=invite_status,
        invite_id=invite_id,
        invite_sent_at=invite_sent_at,
    )


def get_people(session: Session, user: User, course_id: uuid.UUID) -> CoursePeople:
    """Students by name with their invite status, and staff with the owner first (L3)."""
    course, role = get_course(session, user, course_id, "read")
    teams = _teams_in_newest_assignment(session, course)
    students = session.execute(
        select(User, CourseMember)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(CourseMember.course_id == course.id, CourseMember.role == "student")
        .order_by(func.lower(User.display_name), User.email)
    ).all()

    course_invites = session.scalars(
        select(Invite)
        .where(Invite.course_id == course.id)
        .order_by(Invite.updated_at.desc(), Invite.created_at.desc(), Invite.id.desc())
    ).all()
    student_invites: dict[str, Invite] = {}
    pending_staff_invites: dict[str, Invite] = {}
    for inv in course_invites:
        if inv.role == "student":
            student_invites.setdefault(inv.email, inv)
        elif inv.role in STAFF_MEMBER_ROLES and inv.used_at is None:
            pending_staff_invites.setdefault(inv.email, inv)

    joined_staff = _staff(session, course)
    joined_staff_emails = {staff_user.email for staff_user, _ in joined_staff}
    staff_entries = [
        CourseStaffEntry(
            id=staff_user.id,
            display_name=staff_user.display_name,
            email=staff_user.email,
            role=role,
            invite_status="joined",
            invite_id=None,
            invite_sent_at=None,
        )
        for staff_user, role in joined_staff
    ]
    pending_staff_entries = [
        CourseStaffEntry(
            id=inv.id,
            display_name=None,
            email=inv.email,
            role="co_owner" if inv.role == "lecturer" else "tutor",
            invite_status="sent",
            invite_id=inv.id,
            invite_sent_at=inv.updated_at,
        )
        for inv in pending_staff_invites.values()
        if inv.email not in joined_staff_emails
    ]
    pending_staff_entries.sort(key=lambda entry: (_ROLE_ORDER[entry.role], entry.email))

    return CoursePeople(
        students=[
            _course_student(u, m, teams.get(u.id), student_invites.get(u.email))
            for u, m in students
        ],
        staff=[*staff_entries, *pending_staff_entries],
        removed_students=[
            RemovedStudent(id=u.id, name=u.display_name, email=u.email)
            for u in (removed_students(session, course.id) if role != "tutor" else [])
        ],
    )


def student_account_problem(account: User | None) -> str | None:
    """Why this email's account can't be a student of a course, or None when it can."""
    if account is not None and account.role != "student":
        return "This email belongs to a staff account."
    return None


def enrol_student(
    session: Session,
    course: Course,
    account: User | None,
    payload: AddMemberRequest,
) -> tuple[User, CourseMember]:
    """Make a student a member of the course, creating their account (with no
    password) if they have none. Does not commit.

    An existing student account joins as it is; its name stays the one it has.
    The caller has checked `student_account_problem()` and that the student is
    not in the course yet.
    """
    if account is None:
        account = User(
            email=payload.email,
            password_hash=None,
            role="student",
            display_name=payload.name,
        )
        session.add(account)
        session.flush()
    member = CourseMember(
        course_id=course.id,
        user_id=account.id,
        role="student",
        student_number=payload.student_id,
    )
    session.add(member)
    return account, member


def add_student(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    payload: AddMemberRequest,
) -> CourseStudent:
    """Add one student to the course (see `enrol_student()`)."""
    course, _ = get_course(session, user, course_id, "write")
    account = session.scalar(select(User).where(User.email == payload.email))
    problem = student_account_problem(account)
    if problem is not None:
        raise AppError("validation_error", "Invalid request.", fields={"email": problem})
    if account is not None and session.scalar(
        select(CourseMember.id).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == account.id,
        )
    ):
        raise AppError("conflict", f"This student is already in {course.code}.")

    student, member = enrol_student(session, course, account, payload)
    session.commit()
    return _course_student(student, member, None)


def cancel_open_vivas(
    session: Session,
    *,
    course_id: uuid.UUID,
    actor_id: uuid.UUID,
    user_id: uuid.UUID,
    assignment_ids: list[uuid.UUID],
    reason: Literal["removed_from_course", "removed_from_team"],
) -> int:
    """Cancel the student's open vivas in these assignments and audit each one
    (design section 10, "Student removed"). Does not commit."""
    if not assignment_ids:
        return 0
    unique_ids = sorted(set(assignment_ids))
    # Canonical lock order: Assignment (FOR NO KEY UPDATE) -> VivaSession
    # (matches start_viva / reconcile_queue and avoids blocking FK FOR KEY SHARE
    # checks when another transaction updates VivaSession during submit_answer).
    assignments = {
        a.id: a
        for a in session.scalars(
            select(Assignment)
            .where(Assignment.id.in_(unique_ids))
            .order_by(Assignment.id.asc())
            .with_for_update(key_share=True)
        ).all()
    }
    vivas = session.scalars(
        select(VivaSession)
        .where(VivaSession.user_id == user_id, VivaSession.assignment_id.in_(unique_ids))
        .order_by(VivaSession.id.asc())
        .with_for_update()
    ).all()
    cancelled = 0
    affected_assignment_ids: set[uuid.UUID] = set()
    for viva in vivas:
        previous = state_machine.cancel(viva)
        if previous is None:
            continue
        viva.queue_position = None
        viva.interrupted_at = None
        if viva.assignment_id is not None:
            affected_assignment_ids.add(viva.assignment_id)
        cancelled += 1
        write_audit(
            session,
            course_id=course_id,
            actor_id=actor_id,
            entity="VivaSession",
            entity_id=viva.id,
            action="cancel",
            before={"state": previous},
            after={"state": state_machine.CANCELLED, "reason": reason},
        )
    if affected_assignment_ids:
        now = datetime.now(UTC)
        for assignment_id in sorted(affected_assignment_ids):
            assignment = assignments.get(assignment_id)
            if assignment is not None:
                reconcile_queue(session, assignment, now=now)
    return cancelled


def remove_member(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    member_user_id: uuid.UUID,
) -> None:
    """Remove a person from the course. A student also leaves their teams in it,
    and their open vivas are cancelled. Their data stays until the course's is deleted
    or a lecturer deletes it on L4, which still lists them (`removed_students`)."""
    course, _ = get_course(session, user, course_id, "write")
    if member_user_id == course.owner_id:
        raise AppError("conflict", "The owner can't be removed. Transfer ownership first.")
    member = session.scalar(
        select(CourseMember).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == member_user_id,
        )
    )
    if member is None:
        raise _not_found()

    if member.role == "student":
        assignment_ids = list(
            session.scalars(select(Assignment.id).where(Assignment.course_id == course.id))
        )
        # Lock Assignments and cancel open vivas BEFORE deleting TeamMember rows so
        # lock order matches csv_import.import_teams() and teams.remove_member()
        # (Assignment -> VivaSession / TeamMember).
        cancel_open_vivas(
            session,
            course_id=course.id,
            actor_id=user.id,
            user_id=member_user_id,
            assignment_ids=assignment_ids,
            reason="removed_from_course",
        )
        if assignment_ids:
            session.execute(
                delete(TeamMember).where(
                    and_(
                        TeamMember.user_id == member_user_id,
                        TeamMember.assignment_id.in_(assignment_ids),
                    )
                )
            )

    member_user = session.get(User, member_user_id)
    if member_user is not None:
        session.execute(
            delete(Invite).where(
                Invite.course_id == course.id,
                Invite.email == member_user.email,
                Invite.used_at.is_(None),
            )
        )

    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="CourseMember",
        entity_id=member.id,
        action="remove",
        before={"user_id": str(member_user_id), "role": member.role},
        after=None,
    )
    session.delete(member)
    session.commit()


def delete_course(
    session: Session,
    user: User,
    course_id: uuid.UUID,
) -> None:
    """DELETE /courses/{id}. Owner only; refused once any viva has started (M2)."""
    course = lock_course(session, course_id)
    if course is None or course_role(session, user, course) != "owner":
        raise _not_found()

    assignments = list(
        session.scalars(
            select(Assignment)
            .where(Assignment.course_id == course.id)
            .order_by(Assignment.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    )
    if any(assignment.settings_locked_at is not None for assignment in assignments):
        raise AppError(
            "conflict",
            "This course cannot be deleted because a student has already started a viva in it.",
        )

    stop_jobs(session, Job.course_id == course.id)
    assignment_id_list = [assignment.id for assignment in assignments]
    if assignment_id_list:
        viva_ids = select(VivaSession.id).where(VivaSession.assignment_id.in_(assignment_id_list))
        session.execute(
            select(VivaSession.id)
            .where(VivaSession.assignment_id.in_(assignment_id_list))
            .with_for_update()
        )
        session.execute(
            select(Question.id)
            .where(Question.assignment_id.in_(assignment_id_list))
            .with_for_update()
        )
        # Clear both FKs before deleting the course: Postgres collides when two
        # ON DELETE SET NULL triggers fire on the same llm_call row in one DELETE.
        session.execute(
            update(LLMCall)
            .where(LLMCall.session_id.in_(viva_ids))
            .values(session_id=None)
            .execution_options(synchronize_session=False)
        )
    session.execute(
        update(LLMCall)
        .where(LLMCall.course_id == course.id)
        .values(course_id=None)
        .execution_options(synchronize_session=False)
    )

    session.delete(course)
    session.commit()
