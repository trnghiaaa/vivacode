"""Delete course, assignment and team routes (PBI-07, M2).

DELETE /courses/{id} (owner only), DELETE /assignments/{id} (owner and co-owners),
and DELETE /teams/{id} (owner and co-owners), enforcing settings_locked_at so started
vivas and assessment evidence are never wiped.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_authorship,
    create_course,
    create_function_unit,
    create_git_alias,
    create_invite,
    create_job,
    create_question,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)

from vivacode.models import (
    Accommodation,
    AnalysisFlag,
    Assignment,
    AuditLog,
    Authorship,
    Course,
    CourseMember,
    EmailLog,
    FunctionUnit,
    GitAlias,
    HotSpot,
    Invite,
    Job,
    LLMCall,
    Question,
    Repository,
    RepositoryFile,
    Team,
    TeamMember,
    User,
    VivaSession,
)
from vivacode.services.course_data import JOB_STOPPED_ERROR


@dataclass
class SetupBundle:
    owner: User
    co_owner: User
    tutor: User
    student: User
    outsider: User
    course: Course
    assignment: Assignment
    team: Team
    member: TeamMember
    repo: Repository
    repo_file: RepositoryFile
    func_unit: FunctionUnit
    authorship: Authorship
    hotspot: HotSpot
    analysis_flag: AnalysisFlag
    alias: GitAlias
    accommodation: Accommodation
    question: Question
    viva: VivaSession
    invite: Invite
    audit: AuditLog
    email_log: EmailLog
    llm_call: LLMCall
    import_job: Job
    assignment_gen_job: Job
    member_gen_job: Job


def _build_bundle(db: Session, *, course_code: str = "DEL101") -> SetupBundle:
    now = datetime.now(UTC)
    owner = create_user(db, role="lecturer", display_name="Owner")
    co_owner = create_user(db, role="lecturer", display_name="CoOwner")
    tutor = create_user(db, role="tutor", display_name="Tutor")
    student = create_user(db, role="student", display_name="Student")
    outsider = create_user(db, role="lecturer", display_name="Outsider")

    course = create_course(db, owner=owner, code=course_code, name=f"Course {course_code}")
    add_course_member(db, course=course, user=owner, role="lecturer")
    add_course_member(db, course=course, user=co_owner, role="lecturer")
    add_course_member(db, course=course, user=tutor, role="tutor")
    add_course_member(db, course=course, user=student, role="student")

    assignment = create_assignment(db, course=course, title="Assignment A")
    team = create_team(db, assignment=assignment, name="Team Alpha")
    member = add_team_member(db, team=team, user=student)
    repo = create_repository(db, team=team, status="analysed", analysed_at=now)
    repo_file = create_repository_file(
        db, repository=repo, file_path="src/app.py", language="python"
    )
    func_unit = create_function_unit(db, repository=repo, file_path="src/app.py", name="run")
    authorship = create_authorship(db, function_unit=func_unit, user=student)
    hotspot = HotSpot(
        function_id=func_unit.id,
        user_id=student.id,
        score=Decimal("0.850"),
        rank=1,
        signals={"ownership": 1.0},
    )
    analysis_flag = AnalysisFlag(
        repository_id=repo.id,
        user_id=student.id,
        type="low_contribution",
        detail="Low contribution.",
        source="analysis",
    )
    alias = create_git_alias(db, team=team, user=student)
    accommodation = Accommodation(user_id=student.id, assignment_id=assignment.id)
    question = create_question(db, assignment=assignment, user=student, status="pool")
    viva = create_viva_session(db, assignment=assignment, user=student, state="not_open")
    invite, _ = create_invite(db, course=course, invited_by=owner)
    audit = AuditLog(
        course_id=course.id,
        actor_id=owner.id,
        entity="Course",
        entity_id=course.id,
        action="change_retention",
        before={"retention_until": "2030-01-01"},
        after={"retention_until": "2031-01-01"},
    )
    email_log = EmailLog(
        to_email=student.email,
        template="student_invite",
        related_id=invite.id,
        course_id=course.id,
        status="sent",
    )
    llm_call = LLMCall(
        task="question_generation",
        provider="fake",
        model="fake-model",
        course_id=course.id,
        session_id=viva.id,
        latency_ms=10,
        ok=True,
    )
    db.add_all([hotspot, analysis_flag, accommodation, audit, email_log, llm_call])
    db.commit()

    import_job = create_job(
        db, course=course, job_type="import", target_id=repo.id, status="queued"
    )
    assignment_gen_job = create_job(
        db, course=course, job_type="generate", target_id=assignment.id, status="running"
    )
    member_gen_job = create_job(
        db, course=course, job_type="generate", target_id=member.id, status="queued"
    )

    return SetupBundle(
        owner=owner,
        co_owner=co_owner,
        tutor=tutor,
        student=student,
        outsider=outsider,
        course=course,
        assignment=assignment,
        team=team,
        member=member,
        repo=repo,
        repo_file=repo_file,
        func_unit=func_unit,
        authorship=authorship,
        hotspot=hotspot,
        analysis_flag=analysis_flag,
        alias=alias,
        accommodation=accommodation,
        question=question,
        viva=viva,
        invite=invite,
        audit=audit,
        email_log=email_log,
        llm_call=llm_call,
        import_job=import_job,
        assignment_gen_job=assignment_gen_job,
        member_gen_job=member_gen_job,
    )


def _count(db: Session, model: type, *where: object) -> int:
    return db.scalar(select(func.count()).select_from(model).where(*where)) or 0


def _delete(client: TestClient, user: User, path: str) -> object:
    sign_in(client, user)
    return client.delete(f"/api/v1{path}", headers=csrf_headers(client))


def _clear_course_data(client: TestClient, owner: User, course: Course) -> None:
    resp = _delete(client, owner, f"/courses/{course.id}/data")
    assert resp.status_code == 204, resp.text


# DELETE /courses/{id} ---------------------------------------------------------------------


def test_delete_course_owner_removes_everything_and_keeps_other_courses(
    client: TestClient, db_session: Session
) -> None:
    b = _build_bundle(db_session, course_code="DEL101")
    other = _build_bundle(db_session, course_code="KEEP202")
    course_id = b.course.id
    team_id = b.team.id
    member_id = b.member.id
    repo_id = b.repo.id
    repo_file_id = b.repo_file.id
    func_unit_id = b.func_unit.id
    authorship_id = b.authorship.id
    hotspot_id = b.hotspot.id
    analysis_flag_id = b.analysis_flag.id
    alias_id = b.alias.id
    accommodation_id = b.accommodation.id
    question_id = b.question.id
    viva_id = b.viva.id
    owner_id = b.owner.id
    student_id = b.student.id
    llm_call_id = b.llm_call.id
    other_course_id = other.course.id
    other_assignment_id = other.assignment.id
    other_team_id = other.team.id
    other_import_job_id = other.import_job.id

    resp = _delete(client, b.owner, f"/courses/{course_id}")
    assert resp.status_code == 204, resp.text

    db_session.expire_all()
    assert db_session.get(Course, course_id) is None
    assert _count(db_session, CourseMember, CourseMember.course_id == course_id) == 0
    assert _count(db_session, Invite, Invite.course_id == course_id) == 0
    assert _count(db_session, Assignment, Assignment.course_id == course_id) == 0
    assert _count(db_session, Team, Team.id == team_id) == 0
    assert _count(db_session, TeamMember, TeamMember.id == member_id) == 0
    assert _count(db_session, Repository, Repository.id == repo_id) == 0
    assert _count(db_session, RepositoryFile, RepositoryFile.id == repo_file_id) == 0
    assert _count(db_session, FunctionUnit, FunctionUnit.id == func_unit_id) == 0
    assert _count(db_session, Authorship, Authorship.id == authorship_id) == 0
    assert _count(db_session, HotSpot, HotSpot.id == hotspot_id) == 0
    assert _count(db_session, AnalysisFlag, AnalysisFlag.id == analysis_flag_id) == 0
    assert _count(db_session, GitAlias, GitAlias.id == alias_id) == 0
    assert _count(db_session, Accommodation, Accommodation.id == accommodation_id) == 0
    assert _count(db_session, Question, Question.id == question_id) == 0
    assert _count(db_session, VivaSession, VivaSession.id == viva_id) == 0
    assert _count(db_session, Job, Job.course_id == course_id) == 0
    assert _count(db_session, AuditLog, AuditLog.course_id == course_id) == 0
    assert _count(db_session, EmailLog, EmailLog.course_id == course_id) == 0

    # User accounts stay and LLMCall metadata stays with course_id cleared.
    assert db_session.get(User, owner_id) is not None
    assert db_session.get(User, student_id) is not None
    llm = db_session.get(LLMCall, llm_call_id)
    assert llm is not None
    assert llm.course_id is None
    assert llm.session_id is None

    # Another course is completely untouched.
    assert db_session.get(Course, other_course_id) is not None
    assert db_session.get(Assignment, other_assignment_id) is not None
    assert db_session.get(Team, other_team_id) is not None
    assert db_session.get(Job, other_import_job_id) is not None


@pytest.mark.parametrize("role_attr", ["co_owner", "tutor", "student", "outsider"])
def test_delete_course_non_owner_returns_404(
    client: TestClient, db_session: Session, role_attr: str
) -> None:
    b = _build_bundle(db_session)
    resp = _delete(client, getattr(b, role_attr), f"/courses/{b.course.id}")
    assert resp.status_code == 404
    assert db_session.get(Course, b.course.id) is not None


def test_delete_course_unknown_id_returns_404(client: TestClient, db_session: Session) -> None:
    owner = create_user(db_session, role="lecturer")
    resp = _delete(client, owner, f"/courses/{uuid.uuid4()}")
    assert resp.status_code == 404


@pytest.mark.parametrize("clear_data_first", [False, True])
def test_delete_course_after_viva_started_returns_conflict(
    client: TestClient, db_session: Session, clear_data_first: bool
) -> None:
    b = _build_bundle(db_session)
    b.assignment.settings_locked_at = datetime.now(UTC)
    db_session.commit()

    if clear_data_first:
        _clear_course_data(client, b.owner, b.course)

    resp = _delete(client, b.owner, f"/courses/{b.course.id}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    assert db_session.get(Course, b.course.id) is not None
    assert db_session.get(Assignment, b.assignment.id) is not None


# DELETE /assignments/{id} -----------------------------------------------------------------


@pytest.mark.parametrize("role_attr", ["owner", "co_owner"])
def test_delete_assignment_removes_children_stops_jobs_and_audits(
    client: TestClient, db_session: Session, role_attr: str
) -> None:
    b = _build_bundle(db_session)
    sibling = create_assignment(db_session, course=b.course, title="Assignment B")
    sibling_team = create_team(db_session, assignment=sibling, name="Team Sibling")
    sibling_repo = create_repository(db_session, team=sibling_team)
    sibling_job = create_job(
        db_session, course=b.course, job_type="import", target_id=sibling_repo.id, status="queued"
    )
    sibling_gen = create_job(
        db_session, course=b.course, job_type="generate", target_id=sibling.id, status="queued"
    )

    actor = getattr(b, role_attr)
    actor_id = actor.id
    course_id = b.course.id
    assignment_id = b.assignment.id
    team_id = b.team.id
    member_id = b.member.id
    repo_id = b.repo.id
    repo_file_id = b.repo_file.id
    func_unit_id = b.func_unit.id
    authorship_id = b.authorship.id
    hotspot_id = b.hotspot.id
    analysis_flag_id = b.analysis_flag.id
    alias_id = b.alias.id
    accommodation_id = b.accommodation.id
    question_id = b.question.id
    viva_id = b.viva.id
    import_job_id = b.import_job.id
    assignment_gen_job_id = b.assignment_gen_job.id
    member_gen_job_id = b.member_gen_job.id
    sibling_id = sibling.id
    sibling_team_id = sibling_team.id
    sibling_job_id = sibling_job.id
    sibling_gen_id = sibling_gen.id

    resp = _delete(client, actor, f"/assignments/{assignment_id}")
    assert resp.status_code == 204, resp.text

    db_session.expire_all()
    assert db_session.get(Assignment, assignment_id) is None
    assert _count(db_session, Team, Team.id == team_id) == 0
    assert _count(db_session, TeamMember, TeamMember.id == member_id) == 0
    assert _count(db_session, Repository, Repository.id == repo_id) == 0
    assert _count(db_session, RepositoryFile, RepositoryFile.id == repo_file_id) == 0
    assert _count(db_session, FunctionUnit, FunctionUnit.id == func_unit_id) == 0
    assert _count(db_session, Authorship, Authorship.id == authorship_id) == 0
    assert _count(db_session, HotSpot, HotSpot.id == hotspot_id) == 0
    assert _count(db_session, AnalysisFlag, AnalysisFlag.id == analysis_flag_id) == 0
    assert _count(db_session, GitAlias, GitAlias.id == alias_id) == 0
    assert _count(db_session, Accommodation, Accommodation.id == accommodation_id) == 0
    assert _count(db_session, Question, Question.id == question_id) == 0
    assert _count(db_session, VivaSession, VivaSession.id == viva_id) == 0

    # Jobs for the deleted assignment are stopped; sibling jobs stay queued.
    for job_id in (import_job_id, assignment_gen_job_id, member_gen_job_id):
        job = db_session.get(Job, job_id)
        assert job is not None
        assert job.status == "failed"
        assert job.error == JOB_STOPPED_ERROR
        assert job.finished_at is not None

    assert db_session.get(Job, sibling_job_id).status == "queued"
    assert db_session.get(Job, sibling_gen_id).status == "queued"

    # Course and sibling assignment stay untouched.
    assert db_session.get(Course, course_id) is not None
    assert db_session.get(Assignment, sibling_id) is not None
    assert db_session.get(Team, sibling_team_id) is not None

    # Audit log records the delete with title in before.
    audit_row = db_session.scalar(
        select(AuditLog).where(
            AuditLog.course_id == course_id,
            AuditLog.entity == "Assignment",
            AuditLog.action == "delete",
            AuditLog.entity_id == assignment_id,
        )
    )
    assert audit_row is not None
    assert audit_row.actor_id == actor_id
    assert audit_row.before == {"title": "Assignment A"}

    sign_in(client, b.owner)
    log_resp = client.get(f"/api/v1/courses/{course_id}/audit-log?type=course_data")
    assert log_resp.status_code == 200
    assert any(
        item["summary"] == "Assignment deleted: Assignment A" for item in log_resp.json()["items"]
    )


@pytest.mark.parametrize("role_attr", ["tutor", "student", "outsider"])
def test_delete_assignment_unauthorized_returns_404(
    client: TestClient, db_session: Session, role_attr: str
) -> None:
    b = _build_bundle(db_session)
    resp = _delete(client, getattr(b, role_attr), f"/assignments/{b.assignment.id}")
    assert resp.status_code == 404
    assert db_session.get(Assignment, b.assignment.id) is not None


@pytest.mark.parametrize("clear_data_first", [False, True])
def test_delete_assignment_after_viva_started_returns_conflict(
    client: TestClient, db_session: Session, clear_data_first: bool
) -> None:
    b = _build_bundle(db_session)
    b.assignment.settings_locked_at = datetime.now(UTC)
    db_session.commit()

    if clear_data_first:
        _clear_course_data(client, b.owner, b.course)

    resp = _delete(client, b.owner, f"/assignments/{b.assignment.id}")
    assert resp.status_code == 409
    assert resp.json()["error"]["code"] == "conflict"
    assert db_session.get(Assignment, b.assignment.id) is not None


# DELETE /teams/{id} -----------------------------------------------------------------------


@pytest.mark.parametrize("role_attr", ["owner", "co_owner"])
def test_delete_team_removes_students_questions_and_unstarted_vivas(
    client: TestClient, db_session: Session, role_attr: str
) -> None:
    b = _build_bundle(db_session)
    # Another team in the same assignment with its own student, repo, question, viva and job.
    other_student = create_user(db_session, role="student", display_name="Other Student")
    add_course_member(db_session, course=b.course, user=other_student, role="student")
    other_team = create_team(db_session, assignment=b.assignment, name="Team Beta")
    other_member = add_team_member(db_session, team=other_team, user=other_student)
    other_repo = create_repository(db_session, team=other_team)
    other_q = create_question(db_session, assignment=b.assignment, user=other_student)
    other_viva = create_viva_session(
        db_session, assignment=b.assignment, user=other_student, state="not_open"
    )
    other_import_job = create_job(
        db_session, course=b.course, job_type="import", target_id=other_repo.id, status="queued"
    )

    # Same student also has a question and viva in another assignment of the same course.
    other_assignment = create_assignment(db_session, course=b.course, title="Assignment B")
    other_assignment_q = create_question(db_session, assignment=other_assignment, user=b.student)
    other_assignment_viva = create_viva_session(
        db_session, assignment=other_assignment, user=b.student, state="not_open"
    )

    actor = getattr(b, role_attr)
    actor_id = actor.id
    course_id = b.course.id
    assignment_id = b.assignment.id
    team_id = b.team.id
    member_id = b.member.id
    student_id = b.student.id
    repo_id = b.repo.id
    repo_file_id = b.repo_file.id
    func_unit_id = b.func_unit.id
    authorship_id = b.authorship.id
    hotspot_id = b.hotspot.id
    analysis_flag_id = b.analysis_flag.id
    alias_id = b.alias.id
    question_id = b.question.id
    viva_id = b.viva.id
    import_job_id = b.import_job.id
    member_gen_job_id = b.member_gen_job.id
    assignment_gen_job_id = b.assignment_gen_job.id
    other_team_id = other_team.id
    other_member_id = other_member.id
    other_q_id = other_q.id
    other_viva_id = other_viva.id
    other_import_job_id = other_import_job.id
    other_assignment_q_id = other_assignment_q.id
    other_assignment_viva_id = other_assignment_viva.id

    resp = _delete(client, actor, f"/teams/{team_id}")
    assert resp.status_code == 204, resp.text

    db_session.expire_all()
    assert db_session.get(Team, team_id) is None
    assert _count(db_session, TeamMember, TeamMember.id == member_id) == 0
    assert _count(db_session, Repository, Repository.id == repo_id) == 0
    assert _count(db_session, RepositoryFile, RepositoryFile.id == repo_file_id) == 0
    assert _count(db_session, FunctionUnit, FunctionUnit.id == func_unit_id) == 0
    assert _count(db_session, Authorship, Authorship.id == authorship_id) == 0
    assert _count(db_session, HotSpot, HotSpot.id == hotspot_id) == 0
    assert _count(db_session, AnalysisFlag, AnalysisFlag.id == analysis_flag_id) == 0
    assert _count(db_session, GitAlias, GitAlias.id == alias_id) == 0
    assert _count(db_session, Question, Question.id == question_id) == 0
    assert _count(db_session, VivaSession, VivaSession.id == viva_id) == 0

    # Jobs for this team (and assignment-wide generation) are stopped.
    for job_id in (import_job_id, member_gen_job_id, assignment_gen_job_id):
        job = db_session.get(Job, job_id)
        assert job is not None
        assert job.status == "failed"
        assert job.error == JOB_STOPPED_ERROR
        assert job.finished_at is not None

    # Student stays in the course; other team and other assignment stay untouched.
    assert (
        _count(
            db_session,
            CourseMember,
            CourseMember.course_id == course_id,
            CourseMember.user_id == student_id,
        )
        == 1
    )
    assert db_session.get(Team, other_team_id) is not None
    assert db_session.get(TeamMember, other_member_id) is not None
    assert db_session.get(Question, other_q_id) is not None
    assert db_session.get(VivaSession, other_viva_id) is not None
    assert db_session.get(Job, other_import_job_id).status == "queued"
    assert db_session.get(Question, other_assignment_q_id) is not None
    assert db_session.get(VivaSession, other_assignment_viva_id) is not None

    # Audit log entry recorded.
    audit_row = db_session.scalar(
        select(AuditLog).where(
            AuditLog.course_id == course_id,
            AuditLog.entity == "Team",
            AuditLog.action == "delete",
            AuditLog.entity_id == team_id,
        )
    )
    assert audit_row is not None
    assert audit_row.actor_id == actor_id
    assert audit_row.before == {
        "title": "Team Alpha",
        "assignment_id": str(assignment_id),
        "assignment_title": "Assignment A",
    }

    # Audit log stays readable even after the assignment itself is deleted later.
    del_a = _delete(client, b.owner, f"/assignments/{assignment_id}")
    assert del_a.status_code == 204
    sign_in(client, b.owner)
    log_resp = client.get(f"/api/v1/courses/{course_id}/audit-log?type=course_data")
    assert log_resp.status_code == 200
    assert any(
        item["summary"] == "Team deleted: Team Alpha (Assignment A)"
        for item in log_resp.json()["items"]
    )


@pytest.mark.parametrize("role_attr", ["tutor", "student", "outsider"])
def test_delete_team_unauthorized_returns_404(
    client: TestClient, db_session: Session, role_attr: str
) -> None:
    b = _build_bundle(db_session)
    resp = _delete(client, getattr(b, role_attr), f"/teams/{b.team.id}")
    assert resp.status_code == 404
    assert db_session.get(Team, b.team.id) is not None


@pytest.mark.parametrize("clear_data_first", [False, True])
def test_delete_team_with_members_or_repo_after_lock_returns_conflict(
    client: TestClient, db_session: Session, clear_data_first: bool
) -> None:
    b = _build_bundle(db_session)
    member_only = create_team(db_session, assignment=b.assignment, name="Member Only")
    member_student = create_user(db_session, role="student")
    add_course_member(db_session, course=b.course, user=member_student, role="student")
    add_team_member(db_session, team=member_only, user=member_student)

    repo_only = create_team(db_session, assignment=b.assignment, name="Repo Only")
    create_repository(db_session, team=repo_only)

    b.assignment.settings_locked_at = datetime.now(UTC)
    db_session.commit()

    if clear_data_first:
        _clear_course_data(client, b.owner, b.course)

    for team in (b.team, member_only, repo_only):
        resp = _delete(client, b.owner, f"/teams/{team.id}")
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "conflict"
        assert db_session.get(Team, team.id) is not None


def test_delete_empty_team_without_repo_allowed_after_lock_and_keeps_assignment_job(
    client: TestClient, db_session: Session
) -> None:
    b = _build_bundle(db_session)
    empty_team = create_team(db_session, assignment=b.assignment, name="Empty Team")
    b.assignment.settings_locked_at = datetime.now(UTC)
    db_session.commit()

    resp = _delete(client, b.co_owner, f"/teams/{empty_team.id}")
    assert resp.status_code == 204, resp.text

    db_session.expire_all()
    assert db_session.get(Team, empty_team.id) is None
    assert db_session.get(Job, b.assignment_gen_job.id).status == "running"
    assert db_session.get(Job, b.import_job.id).status == "queued"
