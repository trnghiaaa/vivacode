"""Team members (M2, L7): add, remove and move students between teams."""

import uuid
from collections.abc import Iterable

from sqlalchemy import delete, exists, func, select, union
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.config import Settings
from vivacode.errors import AppError
from vivacode.models import (
    Assignment,
    Course,
    CourseMember,
    GitAlias,
    Job,
    Question,
    Repository,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import AssignmentSettings
from vivacode.schemas.common import CourseRole
from vivacode.schemas.teams import (
    AddTeamMemberRequest,
    MoveTeamMemberRequest,
    TeamAssignment,
    TeamCourse,
    TeamDetail,
    TeamMemberOut,
    TeamRef,
)
from vivacode.services.authorship import (
    recompute_repository_authorship,
    recompute_repository_integrity_flags,
)
from vivacode.services.course_data import lock_course, stop_jobs
from vivacode.services.courses import (
    Access,
    cancel_open_vivas,
    course_role,
    require_course_access,
)
from vivacode.services.hotspots import recompute_repository_hotspots
from vivacode.services.jobs import job_to_schema, latest_jobs_by_target
from vivacode.services.repositories import has_active_import_job, repository_to_info

# Why a move is refused (M2): the message for a single move and for a CSV row.
MOVE_DURING_IMPORT = "Cannot move a team member while a repository import is in progress."
MOVE_AFTER_QUESTIONS = "This student can't move: their questions have already been generated."


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def get_team(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    access: Access,
) -> tuple[Team, Assignment, Course, CourseRole]:
    team = session.get(Team, team_id)
    if team is None:
        raise _not_found()
    assignment = session.get(Assignment, team.assignment_id)
    if assignment is None:
        raise _not_found()
    course, role = require_course_access(
        session, user, session.get(Course, assignment.course_id), access
    )
    return team, assignment, course, role


def _viva_started(session: Session, assignment_id: uuid.UUID, user_ids: list[uuid.UUID]) -> bool:
    if not user_ids:
        return False
    return bool(
        session.scalar(
            select(
                exists().where(
                    VivaSession.assignment_id == assignment_id,
                    VivaSession.user_id.in_(user_ids),
                    VivaSession.started_at.is_not(None),
                )
            )
        )
    )


def _has_questions(session: Session, assignment_id: uuid.UUID, user_ids: list[uuid.UUID]) -> bool:
    """True once any of the students has questions for the assignment (M2)."""
    if not user_ids:
        return False
    return bool(
        session.scalar(
            select(
                exists().where(
                    Question.assignment_id == assignment_id,
                    Question.user_id.in_(user_ids),
                )
            )
        )
    )


def _students(session: Session, course: Course, *conditions: object) -> list[TeamMemberOut]:
    rows = session.execute(
        select(User.id, User.display_name, CourseMember.student_number)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(CourseMember.course_id == course.id, CourseMember.role == "student", *conditions)
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    return [
        TeamMemberOut(id=user_id, name=name, student_id=number or "")
        for user_id, name, number in rows
    ]


def get_team_detail(session: Session, user: User, team_id: uuid.UUID) -> TeamDetail:
    """One team for Team and repo setup (L7)."""
    team, assignment, course, role = get_team(session, user, team_id, "read")
    in_this_team = exists().where(TeamMember.team_id == team.id, TeamMember.user_id == User.id)
    in_any_team = exists().where(
        TeamMember.assignment_id == assignment.id, TeamMember.user_id == User.id
    )
    members = _students(session, course, in_this_team)
    other_teams = session.scalars(
        select(Team)
        .where(Team.assignment_id == assignment.id, Team.id != team.id)
        .order_by(Team.name)
    ).all()
    settings = AssignmentSettings.model_validate(assignment.settings)
    repo = session.scalar(select(Repository).where(Repository.team_id == team.id))
    if repo is not None:
        repository = repository_to_info(repo)
        latest_job = latest_jobs_by_target(session, "import", [repo.id]).get(repo.id)
        import_job = job_to_schema(latest_job) if latest_job is not None else None
    else:
        repository = None
        import_job = None
    return TeamDetail(
        id=team.id,
        name=team.name,
        my_role=role,
        course=TeamCourse(id=course.id, code=course.code),
        assignment=TeamAssignment(
            id=assignment.id,
            title=assignment.title,
            exclude_patterns=settings.exclude_patterns,
        ),
        members=members,
        available=_students(session, course, ~in_any_team),
        other_teams=[TeamRef(id=t.id, name=t.name) for t in other_teams],
        repository=repository,
        import_job=import_job,
        questions_generated=_has_questions(session, assignment.id, [m.id for m in members]),
        viva_started=_viva_started(session, assignment.id, [m.id for m in members]),
    )


def place_member(session: Session, team: Team, user_id: uuid.UUID) -> None:
    """Put a course student who is in no team of the assignment into this one.
    Does not commit; the caller has checked both."""
    session.add(TeamMember(team_id=team.id, assignment_id=team.assignment_id, user_id=user_id))


def add_member(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    payload: AddTeamMemberRequest,
) -> None:
    """Add a course student who is in no team of this assignment yet."""
    team, assignment, course, _ = get_team(session, user, team_id, "write")
    is_student = session.scalar(
        select(CourseMember.id).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == payload.user_id,
            CourseMember.role == "student",
        )
    )
    if is_student is None:
        raise _not_found()
    current_team = session.scalar(
        select(Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.assignment_id == assignment.id, TeamMember.user_id == payload.user_id)
    )
    if current_team is not None:
        raise AppError("conflict", f"This student is already in {current_team}.")
    place_member(session, team, payload.user_id)
    session.commit()


def _team_member(session: Session, team: Team, member_user_id: uuid.UUID) -> TeamMember:
    member = session.scalar(
        select(TeamMember).where(
            TeamMember.team_id == team.id,
            TeamMember.user_id == member_user_id,
        )
    )
    if member is None:
        raise _not_found()
    return member


def recompute_analysed_team_repo(
    session: Session,
    repo: Repository | None,
    *,
    settings: Settings,
) -> None:
    """Bring an analysed repository's authorship, flags and hot spots in line with its
    team's members and mapped emails. Does not commit."""
    if repo is None or repo.analysed_at is None:
        return
    recompute_repository_authorship(session, repository_id=repo.id, team_id=repo.team_id)
    team = session.get(Team, repo.team_id)
    assignment = session.get(Assignment, team.assignment_id) if team is not None else None
    if assignment is not None:
        recompute_repository_integrity_flags(
            session,
            repository_id=repo.id,
            team_id=repo.team_id,
            deadline=assignment.deadline,
        )
    recompute_repository_hotspots(
        session,
        repository_id=repo.id,
        team_id=repo.team_id,
        settings=settings,
    )


def remove_member(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    member_user_id: uuid.UUID,
    settings: Settings,
) -> None:
    """Take a student out of the team, unmap/audit their aliases, cancel open vivas, and
    recompute any analysed repository."""
    team, assignment, course, _ = get_team(session, user, team_id, "write")
    # Lock Assignment (FOR NO KEY UPDATE) before Repository to match
    # csv_import.import_teams() and cancel_open_vivas() without blocking FK checks.
    session.execute(
        select(Assignment.id).where(Assignment.id == assignment.id).with_for_update(key_share=True)
    )
    repo = session.scalar(select(Repository).where(Repository.team_id == team.id).with_for_update())
    if repo is not None and has_active_import_job(session, repo.id):
        raise AppError(
            "conflict",
            "Cannot remove a team member while a repository import is in progress.",
        )

    member = _team_member(session, team, member_user_id)
    aliases = list(
        session.scalars(
            select(GitAlias)
            .where(GitAlias.team_id == team.id, GitAlias.user_id == member_user_id)
            .order_by(GitAlias.id.asc())
            .with_for_update()
        ).all()
    )
    for alias in aliases:
        before = {"user_id": str(alias.user_id), "ignored": alias.ignored}
        alias.user_id = None
        write_audit(
            session,
            course_id=course.id,
            actor_id=user.id,
            entity="GitAlias",
            entity_id=alias.id,
            action="unmap_author",
            before=before,
            after={
                "user_id": None,
                "ignored": alias.ignored,
                "reason": "team member removed",
            },
        )

    cancel_open_vivas(
        session,
        course_id=course.id,
        actor_id=user.id,
        user_id=member_user_id,
        assignment_ids=[assignment.id],
        reason="removed_from_team",
    )
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="TeamMember",
        entity_id=member.id,
        action="remove",
        before={"team_id": str(team.id), "user_id": str(member_user_id)},
        after=None,
    )
    session.delete(member)
    session.flush()
    recompute_analysed_team_repo(session, repo, settings=settings)
    session.commit()


def teams_being_imported(session: Session, team_ids: Iterable[uuid.UUID]) -> set[uuid.UUID]:
    """The teams whose repository import is queued or running: no one can move
    out of or into them until it ends."""
    return set(
        session.scalars(
            select(Repository.team_id)
            .join(Job, Job.target_id == Repository.id)
            .where(
                Repository.team_id.in_(list(team_ids)),
                Job.type == "import",
                Job.status.in_(("queued", "running")),
            )
        )
    )


def students_fixed_in_team(
    session: Session, assignment_id: uuid.UUID, user_ids: Iterable[uuid.UUID]
) -> set[uuid.UUID]:
    """The students who can no longer change team (M2).

    A viva needs questions, so having questions covers a started viva too; the
    second part keeps a started viva immovable even if its questions were removed.
    """
    ids = list(user_ids)
    return set(
        session.scalars(
            union(
                select(Question.user_id).where(
                    Question.assignment_id == assignment_id, Question.user_id.in_(ids)
                ),
                select(VivaSession.user_id).where(
                    VivaSession.assignment_id == assignment_id,
                    VivaSession.user_id.in_(ids),
                    VivaSession.started_at.is_not(None),
                ),
            )
        )
    )


def transfer_member(
    session: Session,
    *,
    course_id: uuid.UUID,
    actor_id: uuid.UUID,
    member: TeamMember,
    target: Team,
) -> None:
    """Move a member to another team with their mapped Git emails, and audit it.

    Flushes but does not commit. The caller has locked both teams' repositories,
    checked that the move is allowed, and recomputes the repositories after.
    """
    source_id = member.team_id
    locked_aliases = list(
        session.scalars(
            select(GitAlias)
            .where(GitAlias.team_id.in_([source_id, target.id]))
            .order_by(GitAlias.id.asc())
            .with_for_update()
        ).all()
    )
    aliases = [
        item
        for item in locked_aliases
        if item.team_id == source_id and item.user_id == member.user_id
    ]
    target_by_email = {item.git_email: item for item in locked_aliases if item.team_id == target.id}

    moved_aliases = 0
    for alias in aliases:
        existing = target_by_email.get(alias.git_email)
        if existing is None:
            alias.team_id = target.id
            moved_aliases += 1
        elif existing.user_id is None and not existing.ignored:
            # Target repo already has this email unmapped: map it to the moving student.
            existing.user_id = member.user_id
            session.delete(alias)
            moved_aliases += 1
        else:
            # Never overwrite a lecturer's manual choice (mapped to someone else or ignored).
            before = {"user_id": str(alias.user_id), "ignored": alias.ignored}
            alias.user_id = None
            write_audit(
                session,
                course_id=course_id,
                actor_id=actor_id,
                entity="GitAlias",
                entity_id=alias.id,
                action="unmap_author",
                before=before,
                after={
                    "user_id": None,
                    "ignored": alias.ignored,
                    "reason": "team member moved",
                },
            )

    member.team_id = target.id
    write_audit(
        session,
        course_id=course_id,
        actor_id=actor_id,
        entity="TeamMember",
        entity_id=member.id,
        action="move",
        before={"team_id": str(source_id), "user_id": str(member.user_id)},
        after={"team_id": str(target.id), "git_aliases": moved_aliases},
    )
    session.flush()


def move_member(
    session: Session,
    user: User,
    team_id: uuid.UUID,
    member_user_id: uuid.UUID,
    payload: MoveTeamMemberRequest,
    settings: Settings,
) -> None:
    """Move a student to another team of the same assignment, with their mapped
    Git emails (without overwriting manual target choices), before questions are generated (M2)."""
    team, assignment, course, _ = get_team(session, user, team_id, "write")
    target = session.get(Team, payload.team_id)
    if target is None or target.assignment_id != assignment.id:
        raise _not_found()
    if target.id == team.id:
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"team_id": "The student is already in this team."},
        )

    locked_repos = list(
        session.scalars(
            select(Repository)
            .where(Repository.team_id.in_([team.id, target.id]))
            .order_by(Repository.id.asc())
            .with_for_update()
        ).all()
    )
    if teams_being_imported(session, [team.id, target.id]):
        raise AppError("conflict", MOVE_DURING_IMPORT)

    member = _team_member(session, team, member_user_id)
    if students_fixed_in_team(session, assignment.id, [member_user_id]):
        raise AppError("conflict", MOVE_AFTER_QUESTIONS)

    transfer_member(session, course_id=course.id, actor_id=user.id, member=member, target=target)
    for locked_repo in locked_repos:
        recompute_analysed_team_repo(session, locked_repo, settings=settings)
    session.commit()


def delete_team(
    session: Session,
    user: User,
    team_id: uuid.UUID,
) -> None:
    """DELETE /teams/{id}. Owner and co-owners; once a viva has started in the assignment,
    only a team with no members and no repository can be deleted (M2)."""
    ids = session.execute(
        select(Team.assignment_id, Assignment.course_id)
        .join(Assignment, Assignment.id == Team.assignment_id)
        .where(Team.id == team_id)
    ).one_or_none()
    if ids is None:
        raise _not_found()
    assignment_id, course_id = ids

    course = lock_course(session, course_id)
    if course is None or course_role(session, user, course) not in ("owner", "co_owner"):
        raise _not_found()

    assignment = session.scalar(
        select(Assignment)
        .where(Assignment.id == assignment_id, Assignment.course_id == course.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        raise _not_found()

    team = session.scalar(
        select(Team)
        .where(Team.id == team_id, Team.assignment_id == assignment.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if team is None:
        raise _not_found()

    members = session.execute(
        select(TeamMember.id, TeamMember.user_id).where(TeamMember.team_id == team.id)
    ).all()
    member_ids = [row.id for row in members]
    member_user_ids = [row.user_id for row in members]
    repo_ids = list(session.scalars(select(Repository.id).where(Repository.team_id == team.id)))

    if assignment.settings_locked_at is not None and (member_ids or repo_ids):
        raise AppError(
            "conflict",
            "This team cannot be deleted because a student in this assignment has already "
            "started a viva. Only an empty team with no repository can be deleted now.",
        )

    if repo_ids:
        stop_jobs(session, Job.type == "import", Job.target_id.in_(repo_ids))
    if member_ids:
        stop_jobs(session, Job.type == "generate", Job.target_id.in_(member_ids))
    if member_ids or repo_ids:
        stop_jobs(session, Job.type == "generate", Job.target_id == assignment.id)

    if member_user_ids:
        viva_where = (
            VivaSession.assignment_id == assignment.id,
            VivaSession.user_id.in_(member_user_ids),
        )
        session.execute(select(VivaSession.id).where(*viva_where).with_for_update())
        session.execute(delete(VivaSession).where(*viva_where))

        question_where = (
            Question.assignment_id == assignment.id,
            Question.user_id.in_(member_user_ids),
        )
        session.execute(select(Question.id).where(*question_where).with_for_update())
        session.execute(delete(Question).where(*question_where))

    team_name = team.name
    tid = team.id
    session.delete(team)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Team",
        entity_id=tid,
        action="delete",
        before={
            "title": team_name,
            "assignment_id": str(assignment.id),
            "assignment_title": assignment.title,
        },
    )
    session.commit()
