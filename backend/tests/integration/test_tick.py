from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, select
from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    attach_viva,
    create_assignment,
    create_course,
    create_invite,
    create_question,
    create_turn,
    create_user,
    create_viva_session,
    sign_in,
    viva_headers,
)

from vivacode.config import Settings
from vivacode.models import (
    Accommodation,
    Course,
    EmailLog,
    Flag,
    IntegrityEvent,
    Invite,
    Job,
    PasswordResetToken,
    Turn,
    User,
    VivaSession,
)
from vivacode.schemas.assignments import default_assignment_settings
from vivacode.tasks import tick as tick_module
from vivacode.tasks.tick import run_tick, tick_task
from vivacode.viva.timing import Timings, grace_minutes

TICK = "/api/v1/internal/tick"


def _cron_headers(settings: Settings) -> dict[str, str]:
    return {"X-Cron-Secret": settings.cron_secret.get_secret_value()}


def _reset_token(db_session: Session, user: User, *, expires_at: datetime) -> PasswordResetToken:
    token = PasswordResetToken(
        user_id=user.id, token_hash=f"hash-{expires_at.timestamp()}", expires_at=expires_at
    )
    db_session.add(token)
    db_session.commit()
    return token


@pytest.mark.parametrize("secret", [None, "", "not-the-cron-secret"])
def test_tick_without_the_cron_secret_is_not_found(client: TestClient, secret: str | None) -> None:
    headers = {} if secret is None else {"X-Cron-Secret": secret}

    response = client.post(TICK, headers=headers)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


def test_tick_with_the_cron_secret_needs_no_csrf_token(
    client: TestClient, test_settings: Settings
) -> None:
    client.cookies.clear()

    response = client.post(TICK, headers=_cron_headers(test_settings))

    assert response.status_code == 200
    tasks = {t["task"]: t for t in response.json()["tasks"]}
    assert tasks["expired_password_reset_tokens"]["ok"] is True


def test_tick_is_left_out_of_the_api_schema(client: TestClient) -> None:
    paths = client.app.openapi()["paths"]  # type: ignore[attr-defined]
    assert not [p for p in paths if "internal" in p]


def test_tick_deletes_expired_reset_links_and_keeps_live_ones(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    user = create_user(db_session)
    now = datetime.now(UTC)
    expired = _reset_token(db_session, user, expires_at=now - timedelta(minutes=1))
    live = _reset_token(db_session, user, expires_at=now + timedelta(minutes=30))
    expired_id, live_id = expired.id, live.id

    first = client.post(TICK, headers=_cron_headers(test_settings)).json()
    second = client.post(TICK, headers=_cron_headers(test_settings)).json()

    remaining = set(db_session.scalars(select(PasswordResetToken.id)).all())
    assert live_id in remaining and expired_id not in remaining

    def changed(body: dict[str, list[dict[str, object]]]) -> object:
        task = "expired_password_reset_tokens"
        return next(t["changed"] for t in body["tasks"] if t["task"] == task)

    # Safe to run twice: the second tick finds nothing left to do.
    assert changed(first) >= 1
    assert changed(second) == 0


def test_a_failing_task_is_rolled_back_and_the_others_still_run(db_session: Session) -> None:
    # Tasks never commit; run_tick commits once at the end.
    def add_user(session: Session, email: str) -> None:
        session.add(User(email=email, role="student", display_name="Tick"))
        session.flush()

    def adds_a_user_then_fails(session: Session, now: datetime) -> int:
        add_user(session, "rolled-back@example.edu")
        raise RuntimeError("boom")

    def adds_a_user(session: Session, now: datetime) -> int:
        add_user(session, "kept@example.edu")
        return 1

    results = run_tick(
        db_session,
        datetime.now(UTC),
        tasks={"fails": adds_a_user_then_fails, "works": adds_a_user},
    )

    assert [(r.task, r.ok, r.changed) for r in results] == [("fails", False, 0), ("works", True, 1)]
    emails = set(db_session.scalars(select(User.email)).all())
    assert "kept@example.edu" in emails
    assert "rolled-back@example.edu" not in emails


def test_task_names_must_be_unique(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tick_module, "_TASKS", {})

    @tick_task("only_once")
    def first(session: Session, now: datetime) -> int:
        return 0

    with pytest.raises(ValueError, match="only_once"):

        @tick_task("only_once")
        def second(session: Session, now: datetime) -> int:
            return 0


def test_tick_deletes_only_unaccepted_expired_invites_and_l3_shows_not_sent(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    now = datetime.now(UTC)
    lecturer = create_user(db_session, role="lecturer")
    expired_student = create_user(db_session, role="student", password=None)
    live_student = create_user(db_session, role="student", password=None)
    joined_student = create_user(db_session, role="student")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=expired_student, role="student")
    add_course_member(db_session, course=course, user=live_student, role="student")
    add_course_member(db_session, course=course, user=joined_student, role="student")

    expired_unused, _ = create_invite(
        db_session,
        course=course,
        email=expired_student.email,
        expires_at=now - timedelta(seconds=1),
        used_at=None,
    )
    at_boundary, _ = create_invite(
        db_session,
        course=course,
        email="staff-boundary@example.edu",
        role="tutor",
        expires_at=now,
        used_at=None,
    )
    live_unused, _ = create_invite(
        db_session,
        course=course,
        email=live_student.email,
        expires_at=now + timedelta(days=5),
        used_at=None,
    )
    expired_used, _ = create_invite(
        db_session,
        course=course,
        email=joined_student.email,
        expires_at=now - timedelta(days=2),
        used_at=now - timedelta(days=10),
        accepted_user=joined_student,
    )
    ids = (expired_unused.id, at_boundary.id, live_unused.id, expired_used.id)

    first = run_tick(db_session, now)
    second = run_tick(db_session, now)

    first_changed = next(r.changed for r in first if r.task == "expired_invites")
    second_changed = next(r.changed for r in second if r.task == "expired_invites")
    assert first_changed == 2
    assert second_changed == 0

    remaining = set(db_session.scalars(select(Invite.id)).all())
    assert ids[0] not in remaining
    assert ids[1] not in remaining
    assert ids[2] in remaining
    assert ids[3] in remaining

    # After tick deletion, L3 shows the unaccepted expired student as not_sent and
    # preserves joined metadata for the accepted invite.
    sign_in(client, lecturer)
    people = client.get(f"/api/v1/courses/{course.id}/people")
    assert people.status_code == 200, people.text
    by_email = {row["email"]: row for row in people.json()["students"]}
    assert by_email[expired_student.email]["invite_status"] == "not_sent"
    assert by_email[expired_student.email]["invite_id"] is None
    assert by_email[live_student.email]["invite_status"] == "sent"
    assert by_email[joined_student.email]["invite_status"] == "joined"
    assert by_email[joined_student.email]["invite_sent_at"] is not None


def test_tick_expire_unstarted_vivas_boundaries_and_vn_midnight(db_session: Session) -> None:
    vn = timezone(timedelta(hours=7))
    # 2026-12-21 00:00:00+07:00 == 2026-12-20 17:00:00Z (Vietnam midnight rollover).
    vn_midnight = datetime(2026, 12, 21, 0, 0, 0, tzinfo=vn)
    closes_utc = vn_midnight.astimezone(UTC)
    before_midnight_vn = datetime(2026, 12, 20, 23, 59, 59, tzinfo=vn).astimezone(UTC)

    course = create_course(db_session)
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=closes_utc - timedelta(days=5),
        viva_opens_at=closes_utc - timedelta(days=2),
        viva_closes_at=closes_utc,
        settings={**default_assignment_settings(), "concurrency_cap": 1},
    )
    # Give one student an extra-time accommodation so the assignment's grace period stretches,
    # and hold the single concurrency slot with an extended running viva so `waiting` stays queued.
    extra_student = create_user(db_session, role="student")
    db_session.add(
        Accommodation(
            user_id=extra_student.id,
            assignment_id=assignment.id,
            extra_time_pct=50,
            extended_until=closes_utc + timedelta(hours=4),
        )
    )
    holding_viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=extra_student,
        state="question_shown",
        started_at=closes_utc - timedelta(minutes=10),
    )
    db_session.flush()
    holding_turn = create_turn(
        db_session,
        viva_session=holding_viva,
        seq=1,
        kind="question",
        text="Explain how you implemented this feature.",
    )
    holding_turn.shown_at = closes_utc - timedelta(minutes=10)
    holding_turn.answer_deadline = closes_utc + timedelta(hours=2)
    scaled_grace = grace_minutes(Timings.from_settings(assignment.settings), max_extra_time_pct=50)
    assert scaled_grace > 45

    states_to_vivas: dict[str, VivaSession] = {}
    for state in ("not_open", "ready", "consent", "mic_check", "declined", "waiting"):
        student = create_user(db_session, role="student")
        viva = create_viva_session(db_session, assignment=assignment, user=student, state=state)
        if state == "waiting":
            viva.queue_position = 1
        states_to_vivas[state] = viva

    # Extended student should not expire at assignment closes_at.
    extended_student = create_user(db_session, role="student")
    db_session.add(
        Accommodation(
            user_id=extended_student.id,
            assignment_id=assignment.id,
            extended_until=closes_utc + timedelta(hours=2),
        )
    )
    extended_viva = create_viva_session(
        db_session, assignment=assignment, user=extended_student, state="ready"
    )
    db_session.commit()

    # 1 second before VN midnight (closes_at - 1s): nothing expires.
    before_res = run_tick(db_session, before_midnight_vn)
    assert next(r.changed for r in before_res if r.task == "expire_unstarted_vivas") == 0
    for state, viva in states_to_vivas.items():
        db_session.refresh(viva)
        assert viva.state == state

    # Exactly at VN midnight (closes_at): ready, consent, mic_check, declined expire;
    # not_open, waiting (still in grace), and extended_viva stay untouched.
    at_close = run_tick(db_session, closes_utc)
    assert next(r.changed for r in at_close if r.task == "expire_unstarted_vivas") == 4
    # Safe to run twice at exact closes_at.
    at_close_again = run_tick(db_session, closes_utc)
    assert next(r.changed for r in at_close_again if r.task == "expire_unstarted_vivas") == 0

    for expired_state in ("ready", "consent", "mic_check", "declined"):
        db_session.refresh(states_to_vivas[expired_state])
        assert states_to_vivas[expired_state].state == "expired"
    db_session.refresh(states_to_vivas["not_open"])
    assert states_to_vivas["not_open"].state == "not_open"
    db_session.refresh(states_to_vivas["waiting"])
    assert states_to_vivas["waiting"].state == "waiting"
    db_session.refresh(extended_viva)
    assert extended_viva.state == "ready"

    # At default 45 min after close, waiting STILL stays open because assignment max extra is 50%.
    at_default_grace = run_tick(db_session, closes_utc + timedelta(minutes=45))
    assert next(r.changed for r in at_default_grace if r.task == "expire_unstarted_vivas") == 0
    db_session.refresh(states_to_vivas["waiting"])
    assert states_to_vivas["waiting"].state == "waiting"

    # At scaled grace deadline, waiting expires and queue_position clears.
    at_scaled_grace = run_tick(db_session, closes_utc + timedelta(minutes=scaled_grace))
    assert next(r.changed for r in at_scaled_grace if r.task == "expire_unstarted_vivas") == 1
    assert (
        next(
            r.changed
            for r in run_tick(db_session, closes_utc + timedelta(minutes=scaled_grace))
            if r.task == "expire_unstarted_vivas"
        )
        == 0
    )
    db_session.refresh(states_to_vivas["waiting"])
    assert states_to_vivas["waiting"].state == "expired"
    assert states_to_vivas["waiting"].queue_position is None


def test_tick_submit_overdue_vivas_bypasses_all_answered_closes_only_open_turn_and_is_idempotent(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    closes_at = now - timedelta(minutes=30)
    lecturer = create_user(db_session, role="lecturer")
    student = create_user(db_session, role="student")
    other_student = create_user(db_session, role="student")
    course = create_course(db_session, owner=lecturer)
    add_course_member(db_session, course=course, user=student, role="student")
    add_course_member(db_session, course=course, user=other_student, role="student")
    assignment = create_assignment(
        db_session,
        course=course,
        deadline=closes_at - timedelta(days=2),
        viva_opens_at=closes_at - timedelta(days=1),
        viva_closes_at=closes_at,
    )
    # 3 approved questions (shorter viva), but only Q1 was ever shown (unanswered).
    db_session.add(
        Accommodation(
            user_id=student.id,
            assignment_id=assignment.id,
            short_viva_questions=3,
            extra_time_pct=0,
        )
    )
    # Another student in the assignment has 50% extra time -> assignment grace is scaled.
    db_session.add(
        Accommodation(
            user_id=other_student.id,
            assignment_id=assignment.id,
            extra_time_pct=50,
        )
    )
    questions = []
    for idx in range(3):
        q = create_question(
            db_session,
            assignment=assignment,
            user=student,
            status="selected",
            text=f"Explain function {idx + 1} in your own words.",
        )
        q.approved_at = closes_at - timedelta(days=1)
        questions.append(q)

    viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=student,
        state="question_shown",
        started_at=closes_at - timedelta(minutes=10),
    )
    open_turn = create_turn(
        db_session,
        viva_session=viva,
        seq=1,
        kind="question",
        text=questions[0].text,
    )
    open_turn.question_id = questions[0].id
    open_turn.shown_at = closes_at - timedelta(minutes=10)
    open_turn.answer_deadline = closes_at - timedelta(minutes=8)

    # Also test a paused overdue viva clears paused_reason and paused_at.
    paused_student = create_user(db_session, role="student")
    paused_viva = create_viva_session(
        db_session,
        assignment=assignment,
        user=paused_student,
        state="paused",
        started_at=closes_at - timedelta(minutes=20),
    )
    paused_viva.paused_reason = "interruptions"
    paused_viva.paused_at = closes_at - timedelta(minutes=15)
    db_session.commit()

    scaled_grace = grace_minutes(Timings.from_settings(assignment.settings), max_extra_time_pct=50)
    grace_end = closes_at + timedelta(minutes=scaled_grace)

    # Before grace ends: finish_viva() refuses (not all questions answered) and tick does nothing.
    sign_in(client, student)
    tab = attach_viva(client, viva.id)
    finish_attempt = client.post(
        f"/api/v1/vivas/{viva.id}/finish",
        headers=viva_headers(client, tab),
    )
    assert finish_attempt.status_code == 409
    assert finish_attempt.json()["error"]["code"] == "conflict"

    before_grace = run_tick(db_session, grace_end - timedelta(seconds=1))
    assert next(r.changed for r in before_grace if r.task == "submit_overdue_vivas") == 0

    # At grace_end: tick bypasses finish_viva()'s "all answered" rule and submits both.
    first = run_tick(db_session, grace_end)
    second = run_tick(db_session, grace_end)
    assert next(r.changed for r in first if r.task == "submit_overdue_vivas") == 2
    assert next(r.changed for r in second if r.task == "submit_overdue_vivas") == 0

    db_session.refresh(viva)
    assert viva.state == "scoring"
    assert viva.finished_at == grace_end

    # Only the open turn was closed as no_answer; NO turns synthesized for Q2 or Q3.
    turns = db_session.scalars(
        select(Turn).where(Turn.session_id == viva.id).order_by(Turn.seq.asc())
    ).all()
    assert len(turns) == 2
    assert turns[0].id == open_turn.id
    assert turns[1].kind == "answer"
    assert turns[1].reply_to_turn_id == open_turn.id
    assert turns[1].no_answer is True

    # Server IntegrityEvent(no_answer) logged for the closed open turn.
    events = db_session.scalars(
        select(IntegrityEvent).where(
            IntegrityEvent.session_id == viva.id,
            IntegrityEvent.type == "no_answer",
        )
    ).all()
    assert len(events) == 1
    assert events[0].source == "server"
    assert events[0].turn_id == turns[1].id

    # Exactly one 'incomplete' review flag, one queued score job, and zero emails sent.
    flags = db_session.scalars(select(Flag).where(Flag.session_id == viva.id)).all()
    assert len(flags) == 1
    assert flags[0].type == "incomplete"
    assert flags[0].severity == "review"

    jobs = db_session.scalars(
        select(Job).where(Job.type == "score", Job.target_id == viva.id)
    ).all()
    assert len(jobs) == 1
    assert jobs[0].status == "queued"

    emails = db_session.scalars(select(EmailLog).where(EmailLog.related_id == viva.id)).all()
    assert emails == []

    db_session.refresh(paused_viva)
    assert paused_viva.state == "scoring"
    assert paused_viva.paused_reason is None
    assert paused_viva.paused_at is None


def test_tick_submit_overdue_vivas_skips_viva_finished_concurrently(db_engine: Engine) -> None:
    """Prove submit_overdue_vivas skips a viva locked by an in-flight finish_viva()
    and re-reads state after locking so a concurrently finished viva is never marked
    incomplete or re-submitted."""
    now = datetime.now(UTC)
    closes_at = now - timedelta(hours=2)
    grace_end = closes_at + timedelta(minutes=60)

    created_course_id = None
    created_user_ids: list[object] = []
    viva_id = None
    try:
        with Session(db_engine) as setup_session:
            lecturer = create_user(setup_session, role="lecturer")
            student = create_user(setup_session, role="student")
            course = create_course(setup_session, owner=lecturer)
            assignment = create_assignment(
                setup_session,
                course=course,
                deadline=closes_at - timedelta(days=2),
                viva_opens_at=closes_at - timedelta(days=1),
                viva_closes_at=closes_at,
            )
            viva = create_viva_session(
                setup_session,
                assignment=assignment,
                user=student,
                state="deciding",
                started_at=closes_at - timedelta(minutes=10),
            )
            setup_session.commit()
            created_course_id = course.id
            created_user_ids = [lecturer.id, student.id]
            viva_id = viva.id

        # Session 1 holds FOR UPDATE (simulating in-flight finish_viva).
        with Session(db_engine) as finish_session, Session(db_engine) as tick_session:
            # Pre-load a stale ORM copy in tick_session's identity map before finish commits.
            stale = tick_session.get(VivaSession, viva_id)
            assert stale is not None and stale.state == "deciding"

            locked = finish_session.scalar(
                select(VivaSession).where(VivaSession.id == viva_id).with_for_update()
            )
            assert locked is not None

            # While finish_session holds the row lock, tick skips it via SKIP LOCKED.
            while_locked = run_tick(tick_session, grace_end)
            assert next(r.changed for r in while_locked if r.task == "submit_overdue_vivas") == 0

            # finish_session completes and commits state='scoring'.
            locked.state = "scoring"
            locked.finished_at = now
            finish_session.commit()

            # Even with the stale identity-map copy loaded earlier, tick re-reads the row
            # after locking and skips the already-finished viva (no incomplete flag added).
            after_finish = run_tick(tick_session, grace_end)
            assert next(r.changed for r in after_finish if r.task == "submit_overdue_vivas") == 0

        with Session(db_engine) as verify_session:
            refreshed = verify_session.get(VivaSession, viva_id)
            assert refreshed is not None
            assert refreshed.state == "scoring"
            flags = verify_session.scalars(select(Flag).where(Flag.session_id == viva_id)).all()
            assert flags == []
    finally:
        with Session(db_engine) as cleanup_session:
            if viva_id is not None:
                cleanup_session.execute(
                    delete(Job).where(Job.type == "score", Job.target_id == viva_id)
                )
            if created_course_id is not None:
                cleanup_session.execute(delete(Course).where(Course.id == created_course_id))
            if created_user_ids:
                cleanup_session.execute(delete(User).where(User.id.in_(created_user_ids)))
            cleanup_session.commit()


def test_tick_does_not_lock_non_overdue_vivas(db_engine: Engine) -> None:
    """Prove expire_unstarted_vivas and submit_overdue_vivas do not lock vivas still
    within their window or grace period while the rest of run_tick() executes."""
    now = datetime.now(UTC)
    future_close = now + timedelta(hours=2)
    recent_close = now - timedelta(minutes=10)  # closed, but still inside 45-min grace period

    created_course_id = None
    created_user_ids: list[object] = []
    try:
        with Session(db_engine) as setup_session:
            lecturer = create_user(setup_session, role="lecturer")
            s_unstarted = create_user(setup_session, role="student")
            s_waiting = create_user(setup_session, role="student")
            s_live_open = create_user(setup_session, role="student")
            s_live_grace = create_user(setup_session, role="student")
            course = create_course(setup_session, owner=lecturer)
            open_assignment = create_assignment(
                setup_session,
                course=course,
                deadline=now - timedelta(days=1),
                viva_opens_at=now - timedelta(hours=2),
                viva_closes_at=future_close,
            )
            grace_assignment = create_assignment(
                setup_session,
                course=course,
                deadline=recent_close - timedelta(days=1),
                viva_opens_at=recent_close - timedelta(hours=2),
                viva_closes_at=recent_close,
            )
            unstarted_viva = create_viva_session(
                setup_session, assignment=open_assignment, user=s_unstarted, state="ready"
            )
            waiting_viva = create_viva_session(
                setup_session,
                assignment=grace_assignment,
                user=s_waiting,
                state="waiting",
                started_at=recent_close - timedelta(minutes=5),
            )
            live_open_viva = create_viva_session(
                setup_session,
                assignment=open_assignment,
                user=s_live_open,
                state="recording",
                started_at=now - timedelta(minutes=5),
            )
            live_grace_viva = create_viva_session(
                setup_session,
                assignment=grace_assignment,
                user=s_live_grace,
                state="question_shown",
                started_at=recent_close - timedelta(minutes=5),
            )
            setup_session.commit()
            created_course_id = course.id
            created_user_ids = [
                lecturer.id,
                s_unstarted.id,
                s_waiting.id,
                s_live_open.id,
                s_live_grace.id,
            ]
            watch_ids = [
                unstarted_viva.id,
                waiting_viva.id,
                live_open_viva.id,
                live_grace_viva.id,
            ]

        probe_ran = False

        def probe_locks(_session: Session, _now: datetime) -> int:
            nonlocal probe_ran
            # Runs inside the same tick transaction after expiry tasks, before commit.
            # If any non-overdue viva were locked by the tick, NOWAIT would raise LockNotAvailable.
            with Session(db_engine) as second_session:
                rows = second_session.scalars(
                    select(VivaSession)
                    .where(VivaSession.id.in_(watch_ids))
                    .with_for_update(nowait=True)
                ).all()
                assert {r.id for r in rows} == set(watch_ids)
                second_session.rollback()
            probe_ran = True
            return 0

        with Session(db_engine) as tick_session:
            results = run_tick(
                tick_session,
                now,
                tasks={
                    "expire_unstarted_vivas": tick_module.expire_unstarted_vivas,
                    "submit_overdue_vivas": tick_module.submit_overdue_vivas,
                    "probe_locks": probe_locks,
                },
            )

        assert probe_ran is True
        assert all(r.ok for r in results)
        assert next(r.changed for r in results if r.task == "expire_unstarted_vivas") == 0
        assert next(r.changed for r in results if r.task == "submit_overdue_vivas") == 0
    finally:
        with Session(db_engine) as cleanup_session:
            if created_course_id is not None:
                cleanup_session.execute(delete(Course).where(Course.id == created_course_id))
            if created_user_ids:
                cleanup_session.execute(delete(User).where(User.id.in_(created_user_ids)))
            cleanup_session.commit()
