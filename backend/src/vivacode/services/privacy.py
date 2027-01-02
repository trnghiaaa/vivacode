"""Privacy controls on Course settings (L4): deleting one student's data, deleting all
course data, and moving ownership to a co-owner.

Design section 15 (Privacy controls), section 12 (Auth and setup) and section 18
(Scheduled tasks), and the permission table in section 5 (M1): owners and co-owners
can delete one student's data; only the owner can delete all course data or transfer
ownership. Everyone else gets not_found (engineering guide 6.1).

What a delete removes (the database cascades do the rest):

- the vivas (`VivaSession`), which cascade to their `Turn` rows (transcripts and
  timings), `Decision`, `Appeal`, `IntegrityEvent`, `Flag` and `SurveyResponse` rows;
  `LLMCall.session_id` is emptied. Only `Turn.audio_key` points to audio, and the
  audio of those turns is deleted from `AudioStorage`.
- the questions (`Question`).
- the repository analysis: `RepositoryFile` snapshots, `FunctionUnit` (cascading to
  `Authorship` and `HotSpot`), `AnalysisFlag` and the `GitAlias` mappings. For one
  student, only their `Authorship`, `HotSpot`, `AnalysisFlag` and `GitAlias` rows go:
  the team's files and functions are shared with the other students.
- for the whole course only, what would stop the lecturer from starting again: the
  `generate` jobs and `Assignment.vivas_opened_at`, which both refuse or swallow a new
  Generate questions (L5). `settings_locked_at` stays, so the timing stays locked: the
  delete rules in M2 rely on it.

Work under way must not bring the data back. An answer being uploaded is waited for and
then deleted with its audio. Jobs that would save deleted data again when they finish
(imports and question generation) are stopped: they are marked failed here, and
JobContext.hold_course() makes a running one give up before it saves, also when its row is
gone. A scoring job ends by itself when its viva is gone.

What stays: the course, its members, invites, assignments, teams, accommodations and
repository settings (URL, commit choice, exclude patterns), the audit log, the email
log, the other job rows and `LLMCall` metadata. See docs/fix-later.md, "Privacy deletes", for
the cases the design leaves open.

Git clones are never kept: `import_and_inspect_repo()` clones into a temporary folder
and removes it when the import job finishes, so no clone on disk belongs to a course.
"""

import logging
import uuid
from dataclasses import asdict, dataclass
from datetime import date, datetime

from sqlalchemy import ColumnElement, Delete, Update, delete, select, update
from sqlalchemy.orm import Session

from vivacode.audit import write_audit
from vivacode.errors import AppError
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    Authorship,
    CommitCheck,
    Course,
    CourseMember,
    FunctionUnit,
    GitAlias,
    HotSpot,
    Job,
    Question,
    Repository,
    RepositoryFile,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.services.course_data import (
    JOB_STOPPED_ERROR,
    assignment_ids,
    function_ids,
    is_or_was_student,
    lock_course,
    repository_ids,
    stop_jobs,
    team_ids,
)
from vivacode.services.courses import course_role
from vivacode.storage import AudioStorage, StorageError

logger = logging.getLogger(__name__)


@dataclass
class DeletedRows:
    """How many rows each delete removed. Only counts, so it is safe in the audit log."""

    vivas: int = 0
    questions: int = 0
    audio_files: int = 0
    repository_files: int = 0
    function_units: int = 0
    authorship: int = 0
    hot_spots: int = 0
    analysis_flags: int = 0
    commit_checks: int = 0
    git_aliases: int = 0
    repositories_reset: int = 0
    generate_jobs: int = 0
    assignments_reset: int = 0

    def total(self) -> int:
        """Rows changed, for the tick task. Audio files are not rows."""
        return sum(asdict(self).values()) - self.audio_files

    def as_audit(self) -> dict[str, int]:
        return {name: count for name, count in asdict(self).items() if count}


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def _count(session: Session, statement: Delete | Update) -> int:
    result = session.execute(statement)
    return getattr(result, "rowcount", 0) or 0


def _delete_vivas(session: Session, *where: ColumnElement[bool]) -> tuple[int, list[str]]:
    """Delete the matching vivas and return how many, with their answer audio keys.

    The vivas are locked first, which waits for an answer that is being uploaded, so its
    audio key is among those read. The keys are read before the delete: once the vivas
    are gone, their turns are too.
    """
    session.execute(select(VivaSession.id).where(*where).with_for_update())
    viva_ids = select(VivaSession.id).where(*where)
    keys = list(
        session.scalars(
            select(Turn.audio_key).where(
                Turn.session_id.in_(viva_ids),
                Turn.audio_key.is_not(None),
            )
        )
    )
    deleted = _count(session, delete(VivaSession).where(*where))
    return deleted, [key for key in keys if key]


def _delete_questions(session: Session, *where: ColumnElement[bool]) -> int:
    """Delete the matching questions. They are locked first, which waits for one being
    replaced on L9 (it stays locked during the AI call), so its replacement goes too."""
    session.execute(select(Question.id).where(*where).with_for_update())
    return _count(session, delete(Question).where(*where))


def _delete_audio(storage: AudioStorage, keys: list[str]) -> None:
    """Delete the audio after the rows are deleted but before the caller commits.

    Storage is not part of the database transaction, so one side can fail after the
    other. In this order, a storage failure raises before the commit and every row is
    rolled back, so the delete can simply be run again. If the commit fails after the
    audio is gone, the rows still point to missing files until the delete is repeated,
    which is harmless: they were being deleted anyway, and a key with no file is
    skipped. The other order could commit the rows and then lose the keys, leaving
    audio that nothing points to and that nothing would ever delete.
    """
    if keys:
        storage.delete(keys)


def _student_data(
    session: Session, course_id: uuid.UUID, user_id: uuid.UUID
) -> tuple[DeletedRows, list[str]]:
    """Delete one student's data in the course and return the counts and the audio keys
    to delete. Does not touch storage and does not commit."""
    rows = DeletedRows()
    their_memberships = (TeamMember.user_id == user_id) & TeamMember.assignment_id.in_(
        assignment_ids(course_id)
    )
    # An import maps a Git email that is the student's own again by itself.
    stopped_imports = stop_jobs(
        session,
        Job.type == "import",
        Job.target_id.in_(
            select(Repository.id).where(
                Repository.team_id.in_(select(TeamMember.team_id).where(their_memberships))
            )
        ),
    )
    session.execute(
        update(Repository)
        .where(Repository.id.in_(stopped_imports))
        .values(status="failed", error=JOB_STOPPED_ERROR)
        .execution_options(synchronize_session=False)
    )
    # Their own pool (L9). Generation for the whole assignment goes on without them.
    stop_jobs(
        session,
        Job.type == "generate",
        Job.target_id.in_(select(TeamMember.id).where(their_memberships)),
    )
    rows.vivas, keys = _delete_vivas(
        session,
        VivaSession.user_id == user_id,
        VivaSession.assignment_id.in_(assignment_ids(course_id)),
    )
    rows.audio_files = len(keys)
    rows.questions = _delete_questions(
        session,
        Question.user_id == user_id,
        Question.assignment_id.in_(assignment_ids(course_id)),
    )
    rows.hot_spots = _count(
        session,
        delete(HotSpot).where(
            HotSpot.user_id == user_id, HotSpot.function_id.in_(function_ids(course_id))
        ),
    )
    rows.authorship = _count(
        session,
        delete(Authorship).where(
            Authorship.user_id == user_id, Authorship.function_id.in_(function_ids(course_id))
        ),
    )
    rows.analysis_flags = _count(
        session,
        delete(AnalysisFlag).where(
            AnalysisFlag.user_id == user_id,
            AnalysisFlag.repository_id.in_(repository_ids(course_id)),
        ),
    )
    # The whole alias goes, not only its user_id: the row holds the student's Git
    # email and name (design section 15, "removing their mappings").
    rows.git_aliases = _count(
        session,
        delete(GitAlias).where(
            GitAlias.user_id == user_id, GitAlias.team_id.in_(team_ids(course_id))
        ),
    )
    return rows, keys


def _course_data(session: Session, course_id: uuid.UUID) -> tuple[DeletedRows, list[str]]:
    """Delete all course data and return the counts and the audio keys to delete.
    Does not touch storage and does not commit."""
    rows = DeletedRows()
    # Assignments before vivas, like the waiting queue (services/viva_queue.py). A student
    # who finishes locks their own viva and then the waiting ones, so without this the
    # two could wait for each other.
    session.execute(
        assignment_ids(course_id).order_by(Assignment.id).with_for_update(key_share=True)
    )
    stop_jobs(session, Job.course_id == course_id)
    rows.vivas, keys = _delete_vivas(
        session, VivaSession.assignment_id.in_(assignment_ids(course_id))
    )
    rows.audio_files = len(keys)
    rows.questions = _delete_questions(
        session, Question.assignment_id.in_(assignment_ids(course_id))
    )
    repositories = repository_ids(course_id)
    rows.repository_files = _count(
        session, delete(RepositoryFile).where(RepositoryFile.repository_id.in_(repositories))
    )
    # Authorship and HotSpot rows cascade from FunctionUnit.
    rows.function_units = _count(
        session, delete(FunctionUnit).where(FunctionUnit.repository_id.in_(repositories))
    )
    rows.analysis_flags = _count(
        session, delete(AnalysisFlag).where(AnalysisFlag.repository_id.in_(repositories))
    )
    rows.commit_checks = _count(
        session, delete(CommitCheck).where(CommitCheck.repository_id.in_(repositories))
    )
    rows.git_aliases = _count(
        session, delete(GitAlias).where(GitAlias.team_id.in_(team_ids(course_id)))
    )
    # The repository's settings stay so the team can import again; what the last
    # import found goes with the analysis it describes. Only repos that still hold
    # something are touched, so a second run changes nothing.
    rows.repositories_reset = _count(
        session,
        update(Repository)
        .where(
            Repository.id.in_(repositories),
            (Repository.status != "pending")
            | Repository.commit_sha.is_not(None)
            | Repository.analysed_at.is_not(None)
            | Repository.error.is_not(None),
        )
        .values(
            status="pending",
            error=None,
            commit_sha=None,
            commit_committed_at=None,
            template_commit_sha=None,
            analysed_at=None,
            vivaignore_patterns=[],
        )
        .execution_options(synchronize_session=False),
    )
    # A fresh start: an old generation job or opened vivas would stop Generate questions
    # (L5) from building new pools. After stop_jobs(), so a job that is running is stopped
    # first; the worker then finds its row gone (JobDeletedError). settings_locked_at
    # stays (M2).
    rows.generate_jobs = _count(
        session, delete(Job).where(Job.course_id == course_id, Job.type == "generate")
    )
    rows.assignments_reset = _count(
        session,
        update(Assignment)
        .where(Assignment.course_id == course_id, Assignment.vivas_opened_at.is_not(None))
        .values(vivas_opened_at=None)
        .execution_options(synchronize_session=False),
    )
    return rows, keys


# Routes -----------------------------------------------------------------------------------


def delete_student_data(
    session: Session,
    storage: AudioStorage,
    user: User,
    course_id: uuid.UUID,
    student_id: uuid.UUID,
) -> DeletedRows:
    """DELETE /courses/{id}/students/{studentId}/data. Owner and co-owners.

    The student can also have been removed from the course already, as long as some of
    their data is still in it; anyone else gets not_found. Safe to repeat: for a current
    student a second call finds nothing left and changes nothing but the audit log, and
    for a removed one it answers not_found.
    """
    course = lock_course(session, course_id)
    if course is None or course_role(session, user, course) not in ("owner", "co_owner"):
        raise _not_found()
    if not is_or_was_student(session, course.id, student_id):
        raise _not_found()

    rows, keys = _student_data(session, course.id, student_id)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="User",
        entity_id=student_id,
        action="delete_data",
        after=rows.as_audit(),
    )
    _delete_audio(storage, keys)
    session.commit()
    return rows


def delete_course_data(
    session: Session,
    storage: AudioStorage,
    user: User,
    course_id: uuid.UUID,
) -> DeletedRows:
    """DELETE /courses/{id}/data. Owner only; the course itself stays. Safe to repeat."""
    course = lock_course(session, course_id)
    if course is None or course_role(session, user, course) != "owner":
        raise _not_found()
    rows, keys = _course_data(session, course.id)
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Course",
        entity_id=course.id,
        action="delete_data",
        after=rows.as_audit(),
    )
    _delete_audio(storage, keys)
    session.commit()
    return rows


def transfer_ownership(
    session: Session,
    user: User,
    course_id: uuid.UUID,
    new_owner_id: uuid.UUID,
) -> None:
    """POST /courses/{id}/transfer-ownership. Owner only.

    The new owner must already be a co-owner (a lecturer member). Anyone else is a
    validation_error on user_id: the request names someone this course can't take as
    owner, whatever its state. Naming the current owner is a conflict instead: the
    request is fine, but it already holds. The old owner stays a co-owner.
    """
    course = lock_course(session, course_id)
    if course is None or course_role(session, user, course) != "owner":
        raise _not_found()
    if new_owner_id == course.owner_id:
        raise AppError("conflict", "This person already owns the course.")
    role = session.scalar(
        select(CourseMember.role).where(
            CourseMember.course_id == course.id,
            CourseMember.user_id == new_owner_id,
        )
    )
    if role != "lecturer":
        raise AppError(
            "validation_error",
            "Invalid request.",
            fields={"user_id": "Choose a co-owner of this course."},
        )

    old_owner_id = course.owner_id
    course.owner_id = new_owner_id
    # create_course() makes the owner a lecturer member, but make sure of it: that
    # row is what keeps the old owner a co-owner.
    has_member_row = session.scalar(
        select(CourseMember.id).where(
            CourseMember.course_id == course.id, CourseMember.user_id == old_owner_id
        )
    )
    if has_member_row is None:
        session.add(CourseMember(course_id=course.id, user_id=old_owner_id, role="lecturer"))
    else:
        session.execute(
            update(CourseMember)
            .where(CourseMember.id == has_member_row)
            .values(role="lecturer")
            .execution_options(synchronize_session=False)
        )
    write_audit(
        session,
        course_id=course.id,
        actor_id=user.id,
        entity="Course",
        entity_id=course.id,
        action="transfer_ownership",
        before={"owner_id": str(old_owner_id)},
        after={"owner_id": str(new_owner_id)},
    )
    session.commit()


# Scheduled task ---------------------------------------------------------------------------


def delete_expired_course_data(session: Session, now: datetime, storage: AudioStorage) -> int:
    """Delete the data of every course whose retention date has come (design section 18).

    `retention_until` is the day the data is deleted (design section 11), so a course
    is due from the start of that day in UTC. Each course runs in its own savepoint:
    when its audio can't be deleted, its rows are rolled back and logged, and the
    other courses still go. The next tick tries it again. Returns the rows changed,
    so a second run returns 0. Does not commit.
    """
    today: date = now.date()
    course_ids = list(
        session.scalars(
            select(Course.id).where(Course.retention_until <= today).order_by(Course.id)
        )
    )
    changed = 0
    for course_id in course_ids:
        savepoint = session.begin_nested()
        try:
            course = lock_course(session, course_id)
            # The date is checked again now that it can't change: a lecturer may have
            # moved it later since the list was read.
            if course is None or course.retention_until > today:
                savepoint.rollback()
                continue
            rows, keys = _course_data(session, course_id)
            if rows.total() == 0:
                savepoint.rollback()
                continue
            write_audit(
                session,
                course_id=course_id,
                actor_id=None,
                entity="Course",
                entity_id=course_id,
                action="retention_delete",
                after=rows.as_audit(),
            )
            _delete_audio(storage, keys)
            savepoint.commit()
        except StorageError:
            savepoint.rollback()
            # Only the course ID: never the keys (engineering guide 8).
            logger.exception("Retention delete failed for course %s; retrying next tick", course_id)
            continue
        changed += rows.total()
    return changed
