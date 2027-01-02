"""Assignments and their teams (M2, L5, L6)."""

import unicodedata
import uuid
from datetime import UTC, datetime
from typing import Any

from pydantic import ValidationError
from sqlalchemy import ColumnElement, distinct, func, select
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.errors import AppError
from vivacode.jobs.handlers import GENERIC_JOB_ERROR
from vivacode.models import (
    Accommodation,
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
from vivacode.schemas.assignments import (
    LOCKED_SETTINGS,
    AddTeamRequest,
    AssignmentDetail,
    AssignmentSettings,
    AssignmentSettingsPublic,
    AssignmentStudent,
    AssignmentSummary,
    CourseRef,
    CreateAssignmentRequest,
    FailedJob,
    PersonRef,
    PipelineState,
    PipelineSteps,
    TeamCreated,
    TeamPipeline,
    TimingEstimate,
    TimingEstimateQuery,
    UpdateAssignmentRequest,
)
from vivacode.schemas.common import CourseRole, ProgressCount
from vivacode.services.course_data import lock_course, stop_jobs
from vivacode.services.courses import (
    DONE_STATES,
    NOT_OPENED_STATES,
    Access,
    assignment_progress,
    assignment_summaries,
    course_role,
    get_course,
    require_course_access,
)
from vivacode.services.jobs import job_to_schema, latest_jobs_by_target, retries_left
from vivacode.services.question_approval import (
    StudentQuestionState,
    active_generation_job,
    student_question_states,
)
from vivacode.services.viva_queue import assignment_cap, reconcile_queue
from vivacode.viva import timing

# Settings objects whose keys are merged one level deep on PATCH. Everything else,
# per_type_timings included, is replaced by the value sent.
_MERGED_SETTINGS: frozenset[str] = frozenset({"question_mix", "slots", "reminders", "seb"})


def get_assignment(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
    access: Access,
    *,
    for_update: bool = False,
) -> tuple[Assignment, Course, CourseRole]:
    """The assignment, if the user may see it (`read`) or change it (`write`).

    With `for_update`, its row stays locked until the commit, so a settings
    change and the first viva start cannot interleave.
    """
    if for_update:
        assignment = session.scalar(
            select(Assignment)
            .where(Assignment.id == assignment_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    else:
        assignment = session.get(Assignment, assignment_id)
    if assignment is None:
        raise AppError("not_found", "Not found.")
    course, role = require_course_access(
        session, user, session.get(Course, assignment.course_id), access
    )
    return assignment, course, role


def _check_window(opens_at: datetime, closes_at: datetime) -> None:
    if opens_at >= closes_at:
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"viva_closes_at": "The viva window must close after it opens."},
        )


def create_assignment(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    payload: CreateAssignmentRequest,
) -> AssignmentSummary:
    """Create an assignment with the default settings (design section 6)."""
    course, _ = get_course(session, user, course_id, "write")
    _check_window(payload.viva_opens_at, payload.viva_closes_at)
    assignment = Assignment(
        course_id=course.id,
        title=payload.title,
        deadline=payload.deadline.astimezone(UTC),
        viva_opens_at=payload.viva_opens_at.astimezone(UTC),
        viva_closes_at=payload.viva_closes_at.astimezone(UTC),
    )
    session.add(assignment)
    session.commit()
    return assignment_summaries(session, [assignment])[0]


# Detail -----------------------------------------------------------------------------------

_NOT_STARTED_STEPS = PipelineSteps(
    repo_added="not_started",
    analysed="not_started",
    authors_mapped="not_started",
    questions_generated="not_started",
    questions_approved="not_started",
    vivas_done="not_started",
    reviewed="not_started",
)


def _team_pipeline_status(
    repo: Repository | None,
    latest_job: Job | None,
    *,
    total_aliases: int,
    unmapped_authors: int,
) -> tuple[PipelineSteps, FailedJob | None]:
    if repo is None:
        return _NOT_STARTED_STEPS, None

    analysed: PipelineState
    if repo.status == "analysed":
        analysed = "done"
    elif repo.status == "failed" or (latest_job is not None and latest_job.status == "failed"):
        analysed = "failed"
    elif repo.status == "pending" and latest_job is not None and latest_job.status == "done":
        # Reset by "Delete all course data" (L4): nothing runs until someone imports again.
        analysed = "not_started"
    else:
        analysed = "running"

    authors_mapped: PipelineState
    if analysed != "done":
        authors_mapped = "not_started"
    elif total_aliases == 0:
        # Nothing to map, and no student code to ask about: for example every commit up to
        # the chosen one is a template commit. Another commit or repository is needed.
        authors_mapped = "failed"
    elif unmapped_authors > 0:
        authors_mapped = "running"
    else:
        authors_mapped = "done"

    failed_job: FailedJob | None = None
    if analysed == "failed" and latest_job is not None and latest_job.status == "failed":
        failed_job = FailedJob(
            id=latest_job.id,
            message=latest_job.error or repo.error or GENERIC_JOB_ERROR,
            retries_left=retries_left(latest_job),
        )

    steps = PipelineSteps(
        repo_added="done",
        analysed=analysed,
        authors_mapped=authors_mapped,
        questions_generated="not_started",
        questions_approved="not_started",
        # assignment_detail() fills in the question and viva steps.
        vivas_done="not_started",
        reviewed="not_started",
    )
    return steps, failed_job


def _team_question_steps(
    analysed: PipelineState,
    members: list[uuid.UUID],
    states: dict[uuid.UUID, StudentQuestionState],
    generation_job: Job | None,
) -> tuple[PipelineState, PipelineState]:
    """The team's `questions_generated` and `questions_approved` steps (L5).

    Generated is `not_started` until the assignment's generation job exists or every
    member has AI questions, `running` while any member's pool is being built, `done`
    once every member has questions, and `failed` when the assignment's generation
    job has finished (or failed) and left a member without any; each of those
    gets a pool with Regenerate pool on L9. Approved is `done` once every
    member's selection is approved, and `running` while some still need it.
    """
    if analysed != "done" or not members:
        return "not_started", "not_started"
    member_states = [states[m] for m in members if m in states]
    generated: PipelineState
    if any(state.status == "generating" for state in member_states):
        generated = "running"
    elif generation_job is None and not all(state.generated for state in member_states):
        # Questions written by hand (S8) don't stand in for the job: L5 must still offer it.
        generated = "not_started"
    elif member_states and all(state.status != "waiting" for state in member_states):
        generated = "done"
    elif generation_job is not None and generation_job.status in ("done", "failed"):
        generated = "failed"
    else:
        generated = "not_started"
    if generated != "done":
        return generated, "not_started"
    approved: PipelineState = (
        "done" if all(state.approved for state in member_states) else "running"
    )
    return generated, approved


def _team_viva_steps(
    members: int, *, opened: int, done: int, reviewed: int
) -> tuple[PipelineState, PipelineState]:
    """The team's `vivas_done` and `reviewed` steps (L5), from how many members have a
    viva that far.

    Vivas done is `done` once every member has a submitted or reviewed viva, and
    `running` while some have been opened; an expired or declined viva was opened but
    never submitted, so it keeps the step `running` until it is reset and taken again.
    Reviewed is `done` once every member's viva is reviewed, and `running` while some are.
    """
    vivas_done: PipelineState
    if members > 0 and done == members:
        vivas_done = "done"
    else:
        vivas_done = "running" if opened > 0 else "not_started"
    reviewed_step: PipelineState
    if vivas_done == "done" and reviewed == members:
        reviewed_step = "done"
    else:
        reviewed_step = "running" if reviewed > 0 else "not_started"
    return vivas_done, reviewed_step


def _team_viva_counts(
    session: Session, assignment_id: uuid.UUID, condition: ColumnElement[bool]
) -> dict[uuid.UUID, int]:
    """Members (not attempts) per team with a viva matching `condition`."""
    rows = session.execute(
        select(TeamMember.team_id, func.count(distinct(VivaSession.user_id)))
        .join(
            VivaSession,
            (VivaSession.user_id == TeamMember.user_id)
            & (VivaSession.assignment_id == TeamMember.assignment_id),
        )
        .where(TeamMember.assignment_id == assignment_id, condition)
        .group_by(TeamMember.team_id)
    ).all()
    return {team_id: count for team_id, count in rows}


def assignment_detail(
    session: Session,
    assignment: Assignment,
    course: Course,
    my_role: CourseRole,
) -> AssignmentDetail:
    """The assignment with its team pipeline and students (L5)."""
    teams = session.scalars(
        select(Team).where(Team.assignment_id == assignment.id).order_by(Team.name)
    ).all()
    member_rows = session.execute(
        select(TeamMember.team_id, User.id, User.display_name)
        .join(User, User.id == TeamMember.user_id)
        .where(TeamMember.assignment_id == assignment.id)
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    members_by_team: dict[uuid.UUID, list[PersonRef]] = {}
    team_name_by_user: dict[uuid.UUID, str] = {}
    team_names = {team.id: team.name for team in teams}
    for team_id, user_id, name in member_rows:
        members_by_team.setdefault(team_id, []).append(PersonRef(id=user_id, name=name))
        team_name_by_user[user_id] = team_names[team_id]

    unmapped = (
        dict(
            session.execute(
                select(GitAlias.team_id, func.count())
                .where(
                    GitAlias.team_id.in_(team_names.keys()),
                    GitAlias.user_id.is_(None),
                    GitAlias.ignored.is_(False),
                )
                .group_by(GitAlias.team_id)
            ).all()
        )
        if team_names
        else {}
    )
    total_aliases = (
        dict(
            session.execute(
                select(GitAlias.team_id, func.count())
                .where(GitAlias.team_id.in_(team_names.keys()))
                .group_by(GitAlias.team_id)
            ).all()
        )
        if team_names
        else {}
    )
    repos = (
        session.scalars(select(Repository).where(Repository.team_id.in_(team_names.keys()))).all()
        if team_names
        else []
    )
    repos_by_team = {repo.team_id: repo for repo in repos}
    latest_import_jobs = latest_jobs_by_target(session, "import", [repo.id for repo in repos])

    opened = _team_viva_counts(session, assignment.id, VivaSession.state.not_in(NOT_OPENED_STATES))
    done = _team_viva_counts(session, assignment.id, VivaSession.state.in_(DONE_STATES))
    reviewed = _team_viva_counts(session, assignment.id, VivaSession.state == "reviewed")

    students = session.execute(
        select(User.id, User.display_name)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(CourseMember.course_id == course.id, CourseMember.role == "student")
        .order_by(func.lower(User.display_name), User.email)
    ).all()
    open_vivas = set(
        session.scalars(
            select(VivaSession.user_id).where(
                VivaSession.assignment_id == assignment.id,
                VivaSession.state.not_in(NOT_OPENED_STATES),
            )
        )
    )
    vivas_started = (
        session.scalar(
            select(func.count(distinct(VivaSession.user_id))).where(
                VivaSession.assignment_id == assignment.id,
                VivaSession.started_at.is_not(None),
            )
        )
        or 0
    )

    members_by_team_id: dict[uuid.UUID, list[uuid.UUID]] = {
        team_id: [person.id for person in people] for team_id, people in members_by_team.items()
    }
    question_states = student_question_states(
        session, assignment, sorted({*team_name_by_user, *(s[0] for s in students)})
    )
    latest_generation = latest_jobs_by_target(session, "generate", [assignment.id]).get(
        assignment.id
    )
    generate_job = active_generation_job(session, assignment.id)

    team_pipelines: list[TeamPipeline] = []
    for team in teams:
        repo = repos_by_team.get(team.id)
        latest_job = latest_import_jobs.get(repo.id) if repo is not None else None
        unmapped_count = unmapped.get(team.id, 0)
        steps, failed_job = _team_pipeline_status(
            repo,
            latest_job,
            total_aliases=total_aliases.get(team.id, 0),
            unmapped_authors=unmapped_count,
        )
        members = members_by_team_id.get(team.id, [])
        generated, approved = _team_question_steps(
            steps.analysed, members, question_states, latest_generation
        )
        vivas_done, vivas_reviewed = _team_viva_steps(
            len(members),
            opened=opened.get(team.id, 0),
            done=done.get(team.id, 0),
            reviewed=reviewed.get(team.id, 0),
        )
        steps = steps.model_copy(
            update={
                "questions_generated": generated,
                "questions_approved": approved,
                "vivas_done": vivas_done,
                "reviewed": vivas_reviewed,
            }
        )
        team_pipelines.append(
            TeamPipeline(
                id=team.id,
                name=team.name,
                members=members_by_team.get(team.id, []),
                steps=steps,
                vivas=ProgressCount(done=done.get(team.id, 0), total=opened.get(team.id, 0)),
                unmapped_authors=unmapped_count,
                failed_job=failed_job,
            )
        )

    return AssignmentDetail(
        id=assignment.id,
        title=assignment.title,
        deadline=assignment.deadline,
        viva_opens_at=assignment.viva_opens_at,
        viva_closes_at=assignment.viva_closes_at,
        vivas_opened_at=assignment.vivas_opened_at,
        course=CourseRef(id=course.id, code=course.code, name=course.name),
        my_role=my_role,
        progress=assignment_progress(session, [assignment.id])[assignment.id],
        teams=team_pipelines,
        students=[
            AssignmentStudent(
                id=student_id,
                name=name,
                team=team_name_by_user.get(student_id),
                questions_approved=question_states[student_id].approved,
                viva_open=student_id in open_vivas,
                question_status=question_states[student_id].status,
                questions_selected=question_states[student_id].selected,
            )
            for student_id, name in students
        ],
        generate_job=job_to_schema(generate_job) if generate_job is not None else None,
        settings=AssignmentSettingsPublic.from_stored(assignment.settings),
        settings_locked_at=assignment.settings_locked_at,
        vivas_started=vivas_started,
    )


def get_assignment_detail(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
) -> AssignmentDetail:
    assignment, course, role = get_assignment(session, user, assignment_id, "read")
    return assignment_detail(session, assignment, course, role)


# Update -----------------------------------------------------------------------------------


def _merge_settings(stored: dict[str, Any], changes: dict[str, Any]) -> dict[str, Any]:
    merged = dict(stored)
    for key, value in changes.items():
        if key in _MERGED_SETTINGS and isinstance(merged.get(key), dict):
            merged[key] = {**merged[key], **value}
        else:
            merged[key] = value
    try:
        return AssignmentSettings.model_validate(merged).model_dump(mode="json")
    except ValidationError as exc:
        fields: dict[str, str] = {}
        for err in exc.errors():
            key = ".".join(["settings", *(str(part) for part in err["loc"])])
            fields.setdefault(key, err["msg"])
        raise AppError("validation_error", "Invalid request.", fields=fields) from exc


def _check_slot_length(settings: dict[str, Any]) -> None:
    """While slot booking is on, a slot must fit the longest viva (design section 6,
    slot length). While it is off the slot length is unused, so changing the
    timings never fails because of it."""
    slots = settings["slots"]
    if not slots["enabled"]:
        return
    shortest = timing.slot_minutes(timing.Timings.from_settings(settings))
    if slots["slot_minutes"] < shortest:
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={
                "settings.slots.slot_minutes": (
                    f"Must be at least {shortest} minutes, the longest viva with these timings."
                )
            },
        )


def update_assignment(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
    payload: UpdateAssignmentRequest,
) -> AssignmentDetail:
    """Change the title, dates or settings (L6).

    Once a student has started a viva (settings_locked_at), the timing settings
    are locked and the viva window can only be extended, so everyone gets the
    same rules.
    """
    assignment, course, role = get_assignment(
        session, user, assignment_id, "write", for_update=True
    )
    changes = payload.model_dump(exclude_unset=True, exclude={"settings"})
    for field in ("deadline", "viva_opens_at", "viva_closes_at"):
        if field in changes:
            changes[field] = changes[field].astimezone(UTC)

    opens_at = changes.get("viva_opens_at", assignment.viva_opens_at)
    closes_at = changes.get("viva_closes_at", assignment.viva_closes_at)
    _check_window(opens_at, closes_at)

    new_settings: dict[str, Any] | None = None
    if payload.settings is not None:
        new_settings = _merge_settings(
            assignment.settings,
            payload.settings.model_dump(mode="json", exclude_unset=True),
        )
        _check_slot_length(new_settings)

    if assignment.settings_locked_at is not None:
        if opens_at > assignment.viva_opens_at or closes_at < assignment.viva_closes_at:
            raise AppError(
                "conflict",
                "A student has started a viva, so the viva window can only be extended.",
            )
        old_settings = AssignmentSettings.model_validate(assignment.settings).model_dump(
            mode="json"
        )
        if new_settings is not None and any(
            new_settings[key] != old_settings[key] for key in LOCKED_SETTINGS
        ):
            raise AppError(
                "conflict",
                "A student has started a viva, so the timings and question mix are locked.",
            )

    old_cap = assignment_cap(assignment)
    for field, value in changes.items():
        setattr(assignment, field, value)
    if new_settings is not None:
        assignment.settings = new_settings
        if assignment_cap(assignment) > old_cap:
            reconcile_queue(session, assignment, now=datetime.now(UTC))
    session.commit()
    return assignment_detail(session, assignment, course, role)


def assignment_max_extra_time_pct(session: Session, assignment_id: uuid.UUID) -> int:
    """Largest extra_time_pct accommodation among an assignment's students (design §6)."""
    return int(
        session.scalar(
            select(func.max(Accommodation.extra_time_pct)).where(
                Accommodation.assignment_id == assignment_id
            )
        )
        or 0
    )


def timing_estimate(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
    query: TimingEstimateQuery,
) -> TimingEstimate:
    """What the given timings lead to (L6 live estimate, design section 6).

    Timings not given use the assignment's saved ones. Per-type timings (S16)
    are not counted yet (docs/fix-later.md).
    """
    assignment, _, _ = get_assignment(session, user, assignment_id, "read")
    saved = timing.Timings.from_settings(
        AssignmentSettings.model_validate(assignment.settings).model_dump()
    )
    given = query.model_dump(exclude_none=True)
    timings = timing.Timings(
        thinking_seconds=given.get("thinking_seconds", saved.thinking_seconds),
        answer_seconds=given.get("answer_seconds", saved.answer_seconds),
        follow_ups_per_question=given.get("follow_ups_per_question", saved.follow_ups_per_question),
        follow_ups_per_viva=given.get("follow_ups_per_viva", saved.follow_ups_per_viva),
    )
    max_extra_time_pct = assignment_max_extra_time_pct(session, assignment.id)
    values = timing.estimate(timings, max_extra_time_pct=max_extra_time_pct)
    return TimingEstimate(
        standard_minutes=values.standard_minutes,
        longest_minutes=values.longest_minutes,
        slot_minutes=values.slot_minutes,
        grace_minutes=values.grace_minutes,
        suggested_cap=values.suggested_cap,
        turn_seconds=values.turn_seconds,
        follow_ups=values.follow_ups,
    )


def team_name_key(name: str) -> str:
    """What two team names of an assignment must not share: "Team 9" and
    "team 9" are the same team, and so is an accented name stored either way."""
    return unicodedata.normalize("NFC", name).casefold()


def add_team(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
    payload: AddTeamRequest,
) -> TeamCreated:
    assignment, _, _ = get_assignment(session, user, assignment_id, "write")
    key = team_name_key(payload.name)
    taken = next(
        (
            name
            for name in session.scalars(
                select(Team.name).where(Team.assignment_id == assignment.id)
            )
            if team_name_key(name) == key
        ),
        None,
    )
    if taken is not None:
        raise AppError("conflict", f"{taken} already exists in {assignment.title}.")
    team = Team(assignment_id=assignment.id, name=payload.name)
    session.add(team)
    session.commit()
    return TeamCreated(id=team.id, name=team.name)


def delete_assignment(
    session: Session,
    user: User,
    assignment_id: uuid.UUID,
) -> None:
    """DELETE /assignments/{id}. Owner and co-owners; refused once any viva has started (M2)."""
    course_id = session.scalar(select(Assignment.course_id).where(Assignment.id == assignment_id))
    if course_id is None:
        raise AppError("not_found", "Not found.")

    course = lock_course(session, course_id)
    if course is None or course_role(session, user, course) not in ("owner", "co_owner"):
        raise AppError("not_found", "Not found.")

    assignment = session.scalar(
        select(Assignment)
        .where(Assignment.id == assignment_id, Assignment.course_id == course.id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if assignment is None:
        raise AppError("not_found", "Not found.")
    if assignment.settings_locked_at is not None:
        raise AppError(
            "conflict",
            "This assignment cannot be deleted because a student has already started a viva in it.",
        )

    stop_jobs(
        session,
        Job.type == "import",
        Job.target_id.in_(
            select(Repository.id)
            .join(Team, Team.id == Repository.team_id)
            .where(Team.assignment_id == assignment.id)
        ),
    )
    stop_jobs(
        session,
        Job.type == "generate",
        (Job.target_id == assignment.id)
        | Job.target_id.in_(select(TeamMember.id).where(TeamMember.assignment_id == assignment.id)),
    )
    session.execute(
        select(VivaSession.id).where(VivaSession.assignment_id == assignment.id).with_for_update()
    )
    session.execute(
        select(Question.id).where(Question.assignment_id == assignment.id).with_for_update()
    )

    title = assignment.title
    aid = assignment.id
    session.delete(assignment)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Assignment",
        entity_id=aid,
        action="delete",
        before={"title": title},
    )
    session.commit()
