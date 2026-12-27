import os
import tempfile
import threading
import time
import uuid
from collections.abc import Callable, Generator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, text
from sqlalchemy.orm import Session, sessionmaker

from vivacode.models import (
    Assignment,
    Authorship,
    Course,
    CourseMember,
    Flag,
    FunctionUnit,
    GitAlias,
    Invite,
    Job,
    Question,
    Repository,
    RepositoryFile,
    Score,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.services.auth import CSRF_COOKIE_NAME
from vivacode.services.password_reset import hash_token
from vivacode.services.passwords import hash_password, normalize_email
from vivacode.storage import LocalAudioStorage, answer_audio_key

# The test app keeps answer audio here (conftest's client), never in backend/.data/audio/.
TEST_AUDIO_DIR = Path(tempfile.gettempdir()) / f"vivacode-test-audio-{os.getpid()}"
# Stands in for a recording: nothing in the tests decodes it.
FAKE_WEBM = b"fake webm audio"


def webm_recording(seconds: float, *, start_ms: int = 0) -> bytes:
    """A silent WebM like the ones a browser's MediaRecorder makes: sizes not known in
    advance, no length in the header, one 20 ms Opus packet per block, a new cluster
    every 5 seconds."""
    unknown = b"\x01\xff\xff\xff\xff\xff\xff\xff"
    parts = [
        b"\x1a\x45\xdf\xa3\x80",
        b"\x18\x53\x80\x67" + unknown,
        b"\x15\x49\xa9\x66\x87" + b"\x2a\xd7\xb1\x83\x0f\x42\x40",
    ]
    for index in range(round(seconds * 50)):
        time = start_ms + index * 20
        in_cluster = index % 250
        if in_cluster == 0:
            parts.append(b"\x1f\x43\xb6\x75" + unknown + b"\xe7\x84" + time.to_bytes(4, "big"))
        packet = b"\x81" + (in_cluster * 20).to_bytes(2, "big") + b"\x80" + b"\xf8\xff\xfe"
        parts.append(b"\xa3" + bytes([0x80 | len(packet)]) + packet)
    return b"".join(parts)


_user_seq = count(1)
_seq = count(1)


def create_user(
    session: Session,
    *,
    email: str | None = None,
    password: str | None = "Correct-Horse-Battery-99!",
    role: str = "lecturer",
    display_name: str = "Test User",
    failed_logins: int = 0,
    locked_until: datetime | None = None,
    session_version: int = 0,
) -> User:
    """Create and persist a User row for tests."""
    seq = next(_user_seq)
    resolved_email = normalize_email(email or f"user{seq}@example.edu")
    user = User(
        email=resolved_email,
        password_hash=hash_password(password) if password is not None else None,
        role=role,
        display_name=display_name,
        failed_logins=failed_logins,
        locked_until=locked_until,
        session_version=session_version,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def csrf_headers(
    client: TestClient,
    *,
    origin: str = "http://localhost:3000",
) -> dict[str, str]:
    """Ensure csrf_token cookie is present on client and return Origin + X-CSRF-Token headers."""
    token = client.cookies.get(CSRF_COOKIE_NAME)
    if not token:
        client.get("/api/v1/health")
        token = client.cookies.get(CSRF_COOKIE_NAME)
    assert token, "csrf_token cookie was not set by middleware"
    return {"Origin": origin, "X-CSRF-Token": token}


def attach_viva(client: TestClient, viva_id: uuid.UUID) -> str:
    """Attach the current browser tab to `viva_id` and return the raw X-Viva-Tab token."""
    response = client.post(
        f"/api/v1/vivas/{viva_id}/attach",
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text
    return str(response.json()["tab_token"])


def viva_headers(
    client: TestClient,
    tab_token: str,
    *,
    write: bool = True,
) -> dict[str, str]:
    """Return X-Viva-Tab header (plus CSRF headers when `write=True`)."""
    headers = csrf_headers(client) if write else {}
    return {**headers, "X-Viva-Tab": tab_token}


def sign_in(
    client: TestClient,
    user: User,
    password: str = "Correct-Horse-Battery-99!",
) -> None:
    """Sign the client in as `user` (created with create_user's default password)."""
    client.cookies.clear()
    response = client.post(
        "/api/v1/auth/login",
        json={"email": user.email, "password": password},
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text


def _save[T](session: Session, row: T) -> T:
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def create_course(
    session: Session,
    *,
    owner: User | None = None,
    name: str = "Software Engineering Project",
    code: str | None = None,
    term: str = "2026B",
    data_mode: str = "demo",
) -> Course:
    owner = owner or create_user(session, role="lecturer", password=None)
    course = Course(
        name=name,
        code=code or f"ISYS{2100 + next(_seq)}",
        term=term,
        owner_id=owner.id,
        data_mode=data_mode,
    )
    return _save(session, course)


def add_course_member(
    session: Session,
    *,
    course: Course,
    user: User | None = None,
    role: str = "student",
    student_number: str | None = None,
) -> CourseMember:
    user = user or create_user(session, role=role, password=None)
    member = CourseMember(
        course_id=course.id,
        user_id=user.id,
        role=role,
        student_number=student_number,
    )
    return _save(session, member)


def create_assignment(
    session: Session,
    *,
    course: Course | None = None,
    title: str = "Group project",
    deadline: datetime | None = None,
    viva_opens_at: datetime | None = None,
    viva_closes_at: datetime | None = None,
    settings: dict[str, Any] | None = None,
) -> Assignment:
    """Create an Assignment whose code deadline is in a week and whose viva window
    opens a day later and lasts a week."""
    course = course or create_course(session)
    deadline = deadline or datetime.now(UTC) + timedelta(days=7)
    viva_opens_at = viva_opens_at or deadline + timedelta(days=1)
    viva_closes_at = viva_closes_at or viva_opens_at + timedelta(days=7)
    assignment = Assignment(
        course_id=course.id,
        title=title,
        deadline=deadline,
        viva_opens_at=viva_opens_at,
        viva_closes_at=viva_closes_at,
    )
    if settings is not None:
        assignment.settings = settings
    return _save(session, assignment)


def create_team(
    session: Session,
    *,
    assignment: Assignment | None = None,
    name: str | None = None,
) -> Team:
    assignment = assignment or create_assignment(session)
    team = Team(assignment_id=assignment.id, name=name or f"Team {next(_seq)}")
    return _save(session, team)


def add_team_member(
    session: Session,
    *,
    team: Team,
    user: User | None = None,
) -> TeamMember:
    """Add a student to a team; assignment_id is copied from the team."""
    user = user or create_user(session, role="student", password=None)
    member = TeamMember(team_id=team.id, assignment_id=team.assignment_id, user_id=user.id)
    return _save(session, member)


def create_git_alias(
    session: Session,
    *,
    team: Team,
    user: User | None = None,
    git_email: str | None = None,
    git_name: str = "Test Author",
    ignored: bool = False,
) -> GitAlias:
    alias = GitAlias(
        team_id=team.id,
        user_id=user.id if user else None,
        git_email=git_email or f"author{next(_seq)}@example.edu",
        git_name=git_name,
        ignored=ignored,
    )
    return _save(session, alias)


def create_repository(
    session: Session,
    *,
    team: Team | None = None,
    url: str | None = None,
    access_token_encrypted: str | None = None,
    commit_ref_kind: str = "before_deadline",
    commit_ref: str | None = None,
    commit_sha: str | None = None,
    commit_committed_at: datetime | None = None,
    template_commit_sha: str | None = None,
    status: str = "pending",
    error: str | None = None,
    analysed_at: datetime | None = None,
    exclude_patterns: list[str] | None = None,
    vivaignore_patterns: list[str] | None = None,
) -> Repository:
    team = team or create_team(session)
    repo = Repository(
        team_id=team.id,
        url=url or f"https://github.com/example-org/team-repo-{next(_seq)}",
        access_token_encrypted=access_token_encrypted,
        commit_ref_kind=commit_ref_kind,
        commit_ref=commit_ref,
        commit_sha=commit_sha,
        commit_committed_at=commit_committed_at,
        template_commit_sha=template_commit_sha,
        status=status,
        error=error,
        analysed_at=analysed_at,
        exclude_patterns=list(exclude_patterns) if exclude_patterns is not None else [],
        vivaignore_patterns=list(vivaignore_patterns) if vivaignore_patterns is not None else [],
    )
    return _save(session, repo)


def create_repository_file(
    session: Session,
    *,
    repository: Repository | None = None,
    file_path: str | None = None,
    language: str | None = "java",
    best_effort: bool = False,
    skip_reason: str | None = None,
    line_count: int = 1,
    content: str | None = "class App {}\n",
    line_emails: dict[str, Any] | None = None,
) -> RepositoryFile:
    repository = repository or create_repository(session)
    row = RepositoryFile(
        repository_id=repository.id,
        file_path=file_path or f"src/File{next(_seq)}.java",
        language=language,
        best_effort=best_effort,
        skip_reason=skip_reason,
        line_count=line_count,
        content=content,
        line_emails=line_emails,
    )
    return _save(session, row)


def create_function_unit(
    session: Session,
    *,
    repository: Repository | None = None,
    file_path: str = "src/App.java",
    language: str = "java",
    kind: str = "function",
    best_effort: bool = False,
    name: str = "run",
    start_line: int = 1,
    end_line: int = 5,
    complexity: int | None = None,
    churn: int = 0,
    late_commit: bool = False,
) -> FunctionUnit:
    repository = repository or create_repository(session)
    row = FunctionUnit(
        repository_id=repository.id,
        file_path=file_path,
        language=language,
        kind=kind,
        best_effort=best_effort,
        name=name,
        start_line=start_line,
        end_line=end_line,
        complexity=complexity,
        churn=churn,
        late_commit=late_commit,
    )
    return _save(session, row)


def create_authorship(
    session: Session,
    *,
    function_unit: FunctionUnit,
    user: User,
    lines: int = 5,
    share: str = "1.0000",
    claimed: bool = False,
) -> Authorship:
    from decimal import Decimal

    row = Authorship(
        function_id=function_unit.id,
        user_id=user.id,
        lines=lines,
        share=Decimal(share),
        claimed=claimed,
    )
    return _save(session, row)


def create_viva_session(
    session: Session,
    *,
    assignment: Assignment | None = None,
    user: User | None = None,
    attempt: int = 1,
    state: str = "not_open",
    started_at: datetime | None = None,
) -> VivaSession:
    assignment = assignment or create_assignment(session)
    user = user or create_user(session, role="student", password=None)
    viva = VivaSession(
        user_id=user.id,
        assignment_id=assignment.id,
        attempt=attempt,
        state=state,
        started_at=started_at,
    )
    return _save(session, viva)


def create_turn(
    session: Session,
    *,
    viva_session: VivaSession,
    seq: int = 1,
    kind: str = "question",
    text: str | None = "Explain what this function does.",
    reply_to: Turn | None = None,
    question_id: uuid.UUID | None = None,
) -> Turn:
    turn = Turn(
        session_id=viva_session.id,
        seq=seq,
        kind=kind,
        text=text,
        reply_to_turn_id=reply_to.id if reply_to else None,
        question_id=question_id,
    )
    return _save(session, turn)


def create_score(
    session: Session,
    *,
    viva_session: VivaSession,
    question_id: uuid.UUID,
    criterion: str = "understanding",
    value: int = 2,
    evidence_quote: str | None = None,
    confidence: str | None = "medium",
    created_at: datetime | None = None,
) -> Score:
    """One AI score, as the scoring job saves it."""
    score = Score(
        session_id=viva_session.id,
        question_id=question_id,
        criterion=criterion,
        value=value,
        evidence_quote=evidence_quote,
        confidence=confidence,
        source="ai",
        prompt_version="scoring.v1",
        created_at=created_at,
    )
    return _save(session, score)


def create_flag(
    session: Session,
    *,
    viva_session: VivaSession,
    turn: Turn | None = None,
    type: str = "low_confidence",
    reason: str = "The AI was not confident in this question's scores.",
    severity: str = "info",
) -> Flag:
    flag = Flag(
        session_id=viva_session.id,
        turn_id=turn.id if turn else None,
        type=type,
        reason=reason,
        severity=severity,
    )
    return _save(session, flag)


def create_answer_with_audio(
    session: Session,
    *,
    viva_session: VivaSession | None = None,
    data: bytes = FAKE_WEBM,
    content_type: str = "audio/webm",
) -> Turn:
    """A question and its spoken answer, with the audio saved where the test app looks."""
    viva_session = viva_session or create_viva_session(session, state="submitted")
    question = create_turn(session, viva_session=viva_session, seq=1)
    answer = create_turn(
        session,
        viva_session=viva_session,
        seq=2,
        kind="answer",
        text="It counts the lines each author wrote.",
        reply_to=question,
    )
    answer.audio_key = answer_audio_key(viva_session.id, answer.id, content_type)
    LocalAudioStorage(TEST_AUDIO_DIR).save(answer.audio_key, data)
    return _save(session, answer)


PASSED_CHECKS: tuple[str, ...] = (
    "file_exists",
    "snippet_matches_lines",
    "lines_owned_by_student",
    "identifiers_exist",
    "valid_question_shape",
)


def validation_log(*, passed: bool = True, try_number: int = 1) -> list[dict[str, Any]]:
    """A validator log for one run; a failed run fails the identifier check."""
    return [
        {
            "try_number": try_number,
            "check": check,
            "ok": passed or check != "identifiers_exist",
            "detail": f"{check} detail",
        }
        for check in PASSED_CHECKS
    ]


def create_question(
    session: Session,
    *,
    assignment: Assignment,
    user: User,
    type: str = "why",
    difficulty: str = "medium",
    status: str = "pool",
    text: str = "Why does process_order return the order unchanged?",
    file_path: str = "src/orders.py",
    start_line: int = 1,
    end_line: int = 2,
    snippet: str = "def process_order(order):\n    return order",
    passed: bool = True,
    hotspot_id: uuid.UUID | None = None,
    approved_at: datetime | None = None,
    first_shown_at: datetime | None = None,
    source: str = "ai",
) -> Question:
    question = Question(
        user_id=user.id,
        assignment_id=assignment.id,
        hotspot_id=hotspot_id,
        text=text,
        type=type,
        difficulty=difficulty,
        file_path=file_path,
        start_line=start_line,
        end_line=end_line,
        snippet=snippet,
        expected_points=["It returns its input.", "Nothing is changed on the way."],
        source=source,
        status=status,
        approved_at=approved_at,
        first_shown_at=first_shown_at,
        prompt_version="question_generation.v1" if source == "ai" else None,
        validation_log=validation_log(passed=passed),
    )
    return _save(session, question)


def create_job(
    session: Session,
    *,
    course: Course | None = None,
    job_type: str = "import",
    target_id: uuid.UUID | None = None,
    status: str = "queued",
    progress: int = 0,
    current_step: str | None = None,
    log: str = "",
    error: str | None = None,
    attempts: int = 0,
    created_at: datetime | None = None,
    started_at: datetime | None = None,
    finished_at: datetime | None = None,
) -> Job:
    course = course or create_course(session)
    job = Job(
        type=job_type,
        target_id=target_id or uuid.uuid4(),
        course_id=course.id,
        status=status,
        progress=progress,
        current_step=current_step,
        log=log,
        error=error,
        attempts=attempts,
        started_at=started_at,
        finished_at=finished_at,
    )
    if created_at is not None:
        job.created_at = created_at
    return _save(session, job)


def create_invite(
    session: Session,
    *,
    course: Course | None = None,
    email: str | None = None,
    role: str = "student",
    invited_by: User | None = None,
    raw_token: str | None = None,
    expires_at: datetime | None = None,
    used_at: datetime | None = None,
    accepted_user: User | None = None,
) -> tuple[Invite, str]:
    """Create an Invite row and return `(invite, raw_token)`."""
    course = course or create_course(session)
    seq = next(_seq)
    resolved_email = normalize_email(email or f"invited{seq}@example.edu")
    token = raw_token or f"invite-token-{seq}-{uuid.uuid4().hex}"
    now = datetime.now(UTC)
    invite = Invite(
        course_id=course.id,
        email=resolved_email,
        role=role,
        token_hash=hash_token(token),
        invited_by=invited_by.id if invited_by is not None else course.owner_id,
        expires_at=expires_at or (now + timedelta(days=14)),
        used_at=used_at,
        accepted_user_id=accepted_user.id if accepted_user is not None else None,
        created_at=now,
        updated_at=now,
    )
    return _save(session, invite), token


@dataclass(frozen=True)
class CommittedRepoSetup:
    """IDs created by `setup_committed_repo` for real-commit worker tests."""

    lecturer_id: uuid.UUID
    course_id: uuid.UUID
    assignment_id: uuid.UUID
    team_id: uuid.UUID
    repo_id: uuid.UUID
    import_job_id: uuid.UUID
    student_ids: dict[str, uuid.UUID]


@contextmanager
def cleanup_committed_records(engine: Engine) -> Generator[dict[str, list[uuid.UUID]], None, None]:
    """Delete courses, jobs, and users created by real-commit integration tests."""
    tracker: dict[str, list[uuid.UUID]] = {"courses": [], "users": []}
    try:
        yield tracker
    finally:
        with sessionmaker(bind=engine, expire_on_commit=False)() as cleanup:
            if tracker["courses"]:
                cleanup.execute(delete(Job).where(Job.course_id.in_(tracker["courses"])))
                cleanup.execute(delete(Course).where(Course.id.in_(tracker["courses"])))
            if tracker["users"]:
                cleanup.execute(delete(User).where(User.id.in_(tracker["users"])))
            cleanup.commit()


def run_while_locked(
    factory: sessionmaker[Session],
    under_way: Callable[[Session], None],
    call: Callable[[Session], None],
) -> BaseException | None:
    """Start `call` on its own connection while `under_way` holds its rows, commit
    `under_way` once `call` is waiting for them, and return what `call` raised."""
    errors: list[BaseException] = []

    def run() -> None:
        try:
            with factory() as session:
                call(session)
        except BaseException as exc:  # returned to the test
            errors.append(exc)

    thread = threading.Thread(target=run, daemon=True)
    with factory() as working, factory() as watching:
        pid = working.scalar(text("SELECT pg_backend_pid()"))
        under_way(working)
        working.flush()
        thread.start()
        waiting = text(
            "SELECT count(*) FROM pg_stat_activity WHERE :pid = ANY(pg_blocking_pids(pid))"
        )
        give_up = time.monotonic() + 10
        while not watching.scalar(waiting, {"pid": pid}):
            assert time.monotonic() < give_up, f"it never waited for the lock: {errors}"
            watching.rollback()
            time.sleep(0.05)
        working.commit()
    thread.join(timeout=10)
    assert not thread.is_alive()
    return errors[0] if errors else None


def setup_committed_repo(
    db_engine: Engine,
    tracker: dict[str, list[uuid.UUID]],
    *,
    students: list[tuple[str, str]],
    commit_ref_kind: str = "before_deadline",
    commit_ref: str | None = None,
    deadline: datetime | None = None,
) -> CommittedRepoSetup:
    """Create a committed course/team/repository and queued import job for fixture tests."""
    with sessionmaker(bind=db_engine, expire_on_commit=False)() as session:
        lecturer = create_user(session, role="lecturer")
        course = create_course(session, owner=lecturer)
        assignment = create_assignment(
            session,
            course=course,
            deadline=deadline or (datetime.now(UTC) + timedelta(days=7)),
        )
        team = create_team(session, assignment=assignment, name="Fixture Team")
        student_ids: dict[str, uuid.UUID] = {}
        for display_name, email in students:
            student = create_user(session, role="student", display_name=display_name, email=email)
            add_course_member(session, course=course, user=student, role="student")
            add_team_member(session, team=team, user=student)
            student_ids[email.lower()] = student.id
            tracker["users"].append(student.id)

        repo = create_repository(
            session,
            team=team,
            commit_ref_kind=commit_ref_kind,
            commit_ref=commit_ref,
        )
        import_job = create_job(session, course=course, job_type="import", target_id=repo.id)
        tracker["courses"].append(course.id)
        tracker["users"].append(lecturer.id)
        session.commit()
        return CommittedRepoSetup(
            lecturer_id=lecturer.id,
            course_id=course.id,
            assignment_id=assignment.id,
            team_id=team.id,
            repo_id=repo.id,
            import_job_id=import_job.id,
            student_ids=student_ids,
        )
