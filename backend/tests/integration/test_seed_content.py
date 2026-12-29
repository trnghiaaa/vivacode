"""The demo repos, questions, vivas and load test that `python -m vivacode.seed` adds."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from tests.factories import csrf_headers

from vivacode import seed, seed_content, seed_large_course, seed_load_test
from vivacode.ai.provider import LLMProvider
from vivacode.config import Settings
from vivacode.models import (
    AnalysisFlag,
    Assignment,
    Course,
    CourseMember,
    Decision,
    EmailLog,
    Flag,
    HotSpot,
    IntegrityEvent,
    Job,
    LLMCall,
    Question,
    Repository,
    Score,
    Team,
    TeamMember,
    Turn,
    User,
    VivaSession,
)
from vivacode.scoring.scorer import ScoredCriterion, ScoredQuestion, _big_gap_flags
from vivacode.services.question_approval import student_question_states
from vivacode.storage import LocalAudioStorage, answer_audio_key

CONTENT = (Repository, Question, VivaSession, Turn, Score, Flag, Job, Team, TeamMember, User)


def _counts(session: Session, models: tuple[type, ...] = CONTENT) -> dict[str, int]:
    return {
        model.__name__: session.scalar(select(func.count()).select_from(model)) or 0
        for model in models
    }


def _seed_all(session: Session, settings: Settings) -> seed.SeedResult:
    result = seed.seed_demo_data(session)
    seed.seed_demo_content(session, settings, result)
    return result


def _user(result: seed.SeedResult, number: int) -> User:
    return result.users[f"student{number}@vivacode.test"]


def _sign_in(client: TestClient, email: str) -> None:
    client.cookies.clear()
    response = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": seed.DEMO_PASSWORD},
        headers=csrf_headers(client),
    )
    assert response.status_code == 200


def _as_seeded_before_week_9(session: Session) -> seed.SeedResult:
    """The database the earlier seed made: 4 students, no repos, questions or vivas."""
    result = seed.seed_demo_data(session)
    late = result.users[seed.LATE_STUDENT.email]
    session.execute(delete(TeamMember).where(TeamMember.user_id == late.id))
    session.execute(delete(CourseMember).where(CourseMember.user_id == late.id))
    session.execute(delete(User).where(User.id == late.id))
    session.commit()
    session.expunge(late)
    return result


@pytest.fixture()
def no_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: object, **kwargs: object) -> LLMProvider:
        raise AssertionError("the seed must never call an AI provider")

    monkeypatch.setattr("vivacode.ai.router.LLMRouter.complete", refuse)
    monkeypatch.setattr("vivacode.ai.router.LLMRouter.transcribe", refuse)


@pytest.mark.usefixtures("no_ai")
def test_every_demo_student_starts_at_their_own_step(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    # Other tests can leave rows here: the AI router saves its log in its own session.
    logged = _counts(db_session, (EmailLog, LLMCall))
    result = _seed_all(db_session, test_settings)
    assignment = result.assignment
    ids = {number: _user(result, number).id for number in range(1, 6)}

    states = student_question_states(db_session, assignment, list(ids.values()))
    assert {n: (states[i].status, states[i].selected) for n, i in ids.items()} == {
        1: ("approved", 8),
        2: ("approved", 8),
        3: ("needs_approval", 0),
        4: ("approved", 8),
        5: ("needs_approval", 0),
    }
    pools = dict(
        db_session.execute(select(Question.user_id, func.count()).group_by(Question.user_id)).all()
    )
    assert {n: pools[i] for n, i in ids.items()} == {1: 12, 2: 12, 3: 12, 4: 12, 5: 6}
    assert db_session.scalars(select(Question).where(Question.hotspot_id.is_(None))).all() == []

    # The analysis itself found too little code by student 5, and only by them.
    flags = db_session.scalars(select(AnalysisFlag)).all()
    assert [(f.user_id, f.type, f.source) for f in flags] == [
        (ids[5], "low_contribution", "analysis")
    ]
    late = db_session.scalars(
        select(HotSpot.user_id).where(HotSpot.late_commit.is_(True)).distinct()
    ).all()
    assert late == [ids[4]]

    vivas = {v.user_id: v for v in db_session.scalars(select(VivaSession)).all()}
    assert {i: v.state for i, v in vivas.items()} == {ids[1]: "submitted", ids[2]: "ready"}
    assert db_session.scalar(select(func.count()).select_from(Decision)) == 0

    # Everything happened before now, in the order the app needs.
    viva = vivas[ids[1]]
    repo_times = db_session.scalars(select(Repository.analysed_at)).all()
    approved = db_session.scalars(
        select(Question.approved_at).where(Question.approved_at.is_not(None))
    ).all()
    opened = assignment.vivas_opened_at
    assert opened is not None and viva.started_at is not None and viva.finished_at is not None
    assert max(repo_times) < min(approved) < opened < viva.started_at < viva.finished_at
    assert viva.finished_at < datetime.now(UTC)
    assert assignment.viva_opens_at < viva.started_at
    assert assignment.settings_locked_at == viva.started_at

    # No email goes out, no AI is asked, and no job is left for the worker.
    assert _counts(db_session, (EmailLog, LLMCall)) == logged
    assert set(db_session.scalars(select(Job.status)).all()) == {"done"}

    # What the pages get. Lecturer: L5's assignment, L10 and L11.
    _sign_in(client, seed.DEMO_LECTURER.email)
    listed = client.get(f"/api/v1/assignments/{assignment.id}/vivas").json()["items"]
    first = listed[0]
    assert (first["student"]["name"], first["status"], first["decision"]) == (
        "An Nguyen",
        "submitted",
        None,
    )
    assert first["flags"] == {"review": 1, "info": 0}
    assert [row["status"] for row in listed[1:]] == ["not_started"] * 4
    review = client.get(f"/api/v1/vivas/{viva.id}/review")
    assert review.status_code == 200
    assert len(review.json()["questions"]) == 8
    # Students 1 and 2 on ST1.
    for number, state in ((1, "submitted"), (2, "ready")):
        _sign_in(client, f"student{number}@vivacode.test")
        mine = client.get("/api/v1/me/vivas")
        assert mine.status_code == 200
        assert state in mine.text


def test_the_finished_viva_is_what_the_app_itself_would_have_saved(
    db_session: Session, test_settings: Settings
) -> None:
    result = _seed_all(db_session, test_settings)
    viva = db_session.scalar(select(VivaSession).where(VivaSession.user_id == _user(result, 1).id))
    assert viva is not None
    turns = db_session.scalars(
        select(Turn).where(Turn.session_id == viva.id).order_by(Turn.seq)
    ).all()
    assert [t.seq for t in turns] == list(range(1, len(turns) + 1))
    assert all(t.audio_key is None for t in turns)
    prompts = {t.id: t for t in turns if t.kind != "answer"}
    answers = [t for t in turns if t.kind == "answer"]
    assert {a.reply_to_turn_id for a in answers} == set(prompts)
    for answer in answers:
        assert answer.reply_to_turn_id is not None
        prompt = prompts[answer.reply_to_turn_id]
        assert prompt.answer_deadline is not None and answer.created_at < prompt.answer_deadline
    follow_ups = [t for t in turns if t.kind == "follow_up"]
    assert viva.follow_ups_used == len(follow_ups) <= 6

    # Each quote is in that question's own answers, or L11 could not underline it.
    scores = db_session.scalars(select(Score).where(Score.session_id == viva.id)).all()
    assert len(scores) == 8 * 3
    said: dict[object, list[str]] = {}
    for answer in answers:
        said.setdefault(answer.question_id, []).append(answer.text or "")
    for score in scores:
        assert any(score.evidence_quote in text for text in said[score.question_id])

    # Exactly one flag, for review: the scoring rules would not have added another.
    flags = db_session.scalars(select(Flag).where(Flag.session_id == viva.id)).all()
    assert [(f.type, f.severity) for f in flags] == [("second_tab", "review")]
    events = db_session.scalars(select(IntegrityEvent)).all()
    assert [(e.type, e.turn_id) for e in events] == [("second_tab", flags[0].turn_id)]
    questions = {q.id: q for q in db_session.scalars(select(Question)).all()}
    scored = tuple(
        ScoredQuestion(
            question_id=question_id,
            scores=tuple(
                ScoredCriterion(s.criterion, s.value, s.evidence_quote or "", s.confidence)
                for s in scores
                if s.question_id == question_id
            ),
            flags=(),
            turn_id=None,
            file_path=questions[question_id].file_path,
            hotspot_id=None,
        )
        for question_id in said
    )
    assert _big_gap_flags(scored) == ()
    assert "low" not in {s.confidence for s in scores}


def test_a_second_run_leaves_what_people_changed_in_the_demo(
    db_session: Session, test_settings: Settings
) -> None:
    first = _seed_all(db_session, test_settings)
    viva = db_session.scalar(select(VivaSession).where(VivaSession.user_id == _user(first, 1).id))
    assert viva is not None
    db_session.add(
        Decision(
            session_id=viva.id,
            reviewer_id=first.users[seed.DEMO_LECTURER.email].id,
            outcome="accept",
        )
    )
    viva.state = "reviewed"
    dropped = db_session.scalars(
        select(Question).where(Question.user_id == _user(first, 3).id).limit(1)
    ).one()
    dropped.status = "dropped"
    for team in db_session.scalars(select(Team)).all():
        team.name = f"Renamed {team.name}"
    db_session.commit()
    counts = _counts(db_session)

    second = _seed_all(db_session, test_settings)

    assert (second.created, second.notes) == ([], [])
    assert _counts(db_session) == counts
    db_session.refresh(viva)
    db_session.refresh(dropped)
    assert (viva.state, dropped.status) == ("reviewed", "dropped")


def test_deleted_course_data_does_not_come_back(
    client: TestClient, db_session: Session, test_settings: Settings
) -> None:
    result = _seed_all(db_session, test_settings)
    _sign_in(client, seed.DEMO_LECTURER.email)
    response = client.delete(
        f"/api/v1/courses/{result.course.id}/data", headers=csrf_headers(client)
    )
    assert response.status_code < 300, response.text
    db_session.expire_all()

    again = _seed_all(db_session, test_settings)

    assert (again.created, again.notes) == ([], [])
    assert _counts(db_session, (Question, VivaSession)) == {"Question": 0, "VivaSession": 0}


def test_a_database_from_the_earlier_seed_gets_the_new_student_and_content(
    db_session: Session, test_settings: Settings
) -> None:
    old = _as_seeded_before_week_9(db_session)
    for team in db_session.scalars(select(Team)).all():
        team.name = f"Renamed {team.name}"
    old.assignment.viva_opens_at -= timedelta(days=60)
    old.assignment.deadline -= timedelta(days=60)
    old.assignment.viva_closes_at -= timedelta(days=60)
    db_session.commit()

    result = _seed_all(db_session, test_settings)

    late = result.users[seed.LATE_STUDENT.email]
    team = db_session.scalar(
        select(Team.name)
        .join(TeamMember, TeamMember.team_id == Team.id)
        .where(TeamMember.user_id == late.id)
    )
    assert team == "Renamed Team 1"
    assert _counts(db_session, (Repository, VivaSession, Team)) == {
        "Repository": 2,
        "VivaSession": 2,
        "Team": 2,
    }
    assert result.assignment.viva_closes_at > datetime.now(UTC)


@pytest.mark.parametrize("change", ["moved", "viva", "own_repo"])
def test_changed_demo_data_is_left_alone_with_a_note(
    db_session: Session, test_settings: Settings, change: str
) -> None:
    old = _as_seeded_before_week_9(db_session)
    student1 = _user(old, 1)
    teams = {team.name: team for team in db_session.scalars(select(Team)).all()}
    if change == "moved":
        member = db_session.scalar(select(TeamMember).where(TeamMember.user_id == student1.id))
        assert member is not None
        member.team_id = teams["Team 2"].id
    elif change == "viva":
        db_session.add(
            VivaSession(user_id=student1.id, assignment_id=old.assignment.id, state="ready")
        )
    else:
        db_session.add(
            Repository(
                team_id=teams["Team 1"].id,
                url="https://github.com/vivacode-fixtures/single_author",
                commit_ref_kind="before_deadline",
            )
        )
    db_session.commit()
    counts = _counts(db_session, (Repository, Question, VivaSession, TeamMember))

    result = _seed_all(db_session, test_settings)

    assert _counts(db_session, (Repository, Question, VivaSession, TeamMember)) == counts
    assert "were not added" in result.notes[0] and "docker compose down -v" in result.notes[0]


def test_a_failure_in_the_content_keeps_the_accounts_and_nothing_else(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
) -> None:
    monkeypatch.setattr(seed, "get_settings", lambda: test_settings)
    load = seed_content._load

    def outdated(name: str) -> dict[str, object]:
        data = load(name)
        if name == "questions.json":
            data["students"]["student5"][0]["snippet"] = "not in the file"
        return data

    monkeypatch.setattr(seed_content, "_load", outdated)

    assert seed.main(["--on-start"], session=db_session) == 0
    err = capsys.readouterr().err
    assert "no longer fits the demo repo" in err and "server starts anyway" in err
    db_session.rollback()
    assert _counts(db_session, (User, Team, Repository, Question, VivaSession)) == {
        "User": len(seed.DEMO_USERS),
        "Team": 2,
        "Repository": 0,
        "Question": 0,
        "VivaSession": 0,
    }

    # The next start tries again.
    monkeypatch.setattr(seed_content, "_load", load)
    assert seed.main(["--on-start"], session=db_session) == 0
    assert _counts(db_session, (Repository, VivaSession)) == {"Repository": 2, "VivaSession": 2}


@pytest.mark.usefixtures("no_ai")
def test_the_load_test_has_its_own_course_and_starts_over_on_a_second_run(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
    tmp_path: object,
) -> None:
    monkeypatch.setattr(seed_load_test, "LOAD_TEST_STUDENTS", 4)
    result = seed.seed_demo_data(db_session)
    lecturer = result.users[seed.DEMO_LECTURER.email]
    storage = LocalAudioStorage(tmp_path)  # type: ignore[arg-type]
    demo_viva = VivaSession(
        user_id=_user(result, 1).id, assignment_id=result.assignment.id, state="ready"
    )
    db_session.add(demo_viva)
    db_session.commit()

    def run() -> None:
        seed_load_test.seed_load_test(
            db_session,
            test_settings,
            lecturer=lecturer,
            password=seed.DEMO_PASSWORD,
            storage=storage,
        )

    run()
    course = db_session.scalar(select(Course).where(Course.code == "LOAD101"))
    assert course is not None
    assignment = db_session.scalar(select(Assignment).where(Assignment.course_id == course.id))
    assert assignment is not None
    students = list(db_session.scalars(select(User.id).where(User.email.like("loadtest%"))).all())
    assert len(students) == 4
    states = student_question_states(db_session, assignment, students)
    assert all(state.approved for state in states.values())
    in_course = select(VivaSession).where(VivaSession.assignment_id == assignment.id)
    vivas = db_session.scalars(in_course).all()
    assert [viva.state for viva in vivas] == ["ready"] * 4
    _sign_in(client, seed_load_test.load_test_email(4))
    assert "LOAD101" in client.get("/api/v1/me/vivas").text

    # Someone took a viva, and the course was renamed.
    used = vivas[0]
    turn = Turn(session_id=used.id, seq=1, kind="answer", text="An answer")
    db_session.add(turn)
    db_session.flush()
    turn.audio_key = answer_audio_key(used.id, turn.id, "audio/webm")
    storage.save(turn.audio_key, b"\x1a\x45\xdf\xa3 not real audio")
    used.state = "submitted"
    seen = db_session.scalars(
        select(Question).where(Question.assignment_id == assignment.id).limit(1)
    ).one()
    seen.first_shown_at = datetime.now(UTC)
    assignment.settings_locked_at = datetime.now(UTC)
    course.code = "RENAMED"
    db_session.commit()
    counts = _counts(db_session, (Course, Team, Repository, Question, User, VivaSession))
    key, old_ids = turn.audio_key, {viva.id for viva in vivas}

    run()
    db_session.expire_all()

    assert _counts(db_session, (Course, Team, Repository, Question, User, VivaSession)) == counts
    vivas = db_session.scalars(in_course).all()
    assert [viva.state for viva in vivas] == ["ready"] * 4
    assert old_ids.isdisjoint(viva.id for viva in vivas)
    assert storage.playback(key) is None
    assert seen.first_shown_at is None and assignment.settings_locked_at is None
    assert db_session.get(VivaSession, demo_viva.id) is not None
    # The demo course is still the first one the seed finds.
    assert seed.seed_demo_data(db_session).course.id == result.course.id


@pytest.mark.usefixtures("no_ai")
def test_the_large_course_has_students_at_every_step_and_is_added_once(
    monkeypatch: pytest.MonkeyPatch,
    client: TestClient,
    db_session: Session,
    test_settings: Settings,
) -> None:
    monkeypatch.setattr(seed_large_course, "LARGE_COURSE_TEAMS", 2)
    lecturer = seed.seed_demo_data(db_session).users[seed.DEMO_LECTURER.email]

    def run() -> list[str]:
        return seed_large_course.seed_large_course(
            db_session, test_settings, lecturer=lecturer, password=seed.DEMO_PASSWORD
        )

    assert "8 students in 2 teams" in run()[0]
    assignment = db_session.scalar(select(Assignment).join(Course).where(Course.code == "LARGE101"))
    assert assignment is not None
    _sign_in(client, seed.DEMO_LECTURER.email)
    page = client.get(f"/api/v1/assignments/{assignment.id}/vivas")
    assert page.status_code == 200
    states = db_session.scalars(
        select(VivaSession.state).where(VivaSession.assignment_id == assignment.id)
    ).all()
    assert sorted(states) == ["ready"] * 2 + ["submitted"] * 4
    _sign_in(client, seed_large_course.large_course_email(8))
    assert client.get("/api/v1/me").status_code == 200

    tables = (Course, Team, Repository, Question, User, VivaSession)
    counts = _counts(db_session, tables)
    assert "already there" in run()[0]
    assert _counts(db_session, tables) == counts


@pytest.mark.parametrize("flag", ["--load-test", "--large-course"])
@pytest.mark.parametrize(
    "changes",
    [{"llm_provider_override": ""}, {"frontend_url": "https://vivacode.vercel.app"}],
)
def test_the_test_courses_are_refused_with_real_ai_or_outside_a_laptop(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    db_session: Session,
    test_settings: Settings,
    changes: dict[str, str],
    flag: str,
) -> None:
    settings = test_settings.model_copy(update=changes)
    monkeypatch.setattr(seed, "get_settings", lambda: settings)

    assert seed.main([flag], session=db_session) == 1
    assert "LLM_PROVIDER_OVERRIDE=fake" in capsys.readouterr().err
    assert _counts(db_session, (User,)) == {"User": 0}
