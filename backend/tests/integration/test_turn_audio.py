"""GET /turns/{id}/audio: answer audio for the review page (L10, design section 15)."""

import uuid

from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from tests.factories import (
    FAKE_WEBM,
    TEST_AUDIO_DIR,
    add_course_member,
    create_answer_with_audio,
    create_assignment,
    create_course,
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
)

from vivacode.models import Assignment, Course, Turn, User, VivaSession
from vivacode.services.turns import audio_url
from vivacode.storage import LocalAudioStorage, SignedLink

PASSWORD = "Correct-Horse-Battery-99!"


def _course_of(db_session: Session, answer: Turn) -> Course:
    viva = db_session.get(VivaSession, answer.session_id)
    assert viva is not None and viva.assignment_id is not None
    assignment = db_session.get(Assignment, viva.assignment_id)
    assert assignment is not None
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    return course


def _staff(db_session: Session, course: Course, role: str) -> User:
    user = create_user(db_session, role=role, password=PASSWORD)
    add_course_member(db_session, course=course, user=user, role=role)
    return user


def login(client: TestClient, email: str, password: str) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
        headers=csrf_headers(client),
    )
    assert resp.status_code == 200


def test_audio_url_is_the_route() -> None:
    turn_id = uuid.uuid4()

    assert audio_url(turn_id) == f"/api/v1/turns/{turn_id}/audio"


def test_lecturer_and_tutor_of_the_course_hear_the_answer(
    client: TestClient, db_session: Session
) -> None:
    answer = create_answer_with_audio(db_session)
    course = _course_of(db_session, answer)

    for role in ("lecturer", "tutor"):
        client.cookies.clear()
        login(client, _staff(db_session, course, role).email, PASSWORD)

        resp = client.get(audio_url(answer.id), follow_redirects=False)

        assert resp.status_code == 200, role
        assert resp.content == FAKE_WEBM
        assert resp.headers["content-type"] == "audio/webm"
        assert resp.headers["cache-control"] == "private, no-store"


def test_the_course_owner_hears_the_answer(client: TestClient, db_session: Session) -> None:
    owner = create_user(db_session, role="lecturer", password=PASSWORD)
    course = create_course(db_session, owner=owner)
    viva = create_viva_session(
        db_session, assignment=create_assignment(db_session, course=course), state="submitted"
    )
    answer = create_answer_with_audio(db_session, viva_session=viva, content_type="audio/mp4")
    login(client, owner.email, PASSWORD)

    resp = client.get(audio_url(answer.id))

    assert resp.status_code == 200
    assert resp.headers["content-type"] == "audio/mp4"


def test_seeking_gets_part_of_the_file(client: TestClient, db_session: Session) -> None:
    answer = create_answer_with_audio(db_session)
    login(client, _staff(db_session, _course_of(db_session, answer), "tutor").email, PASSWORD)

    resp = client.get(audio_url(answer.id), headers={"Range": "bytes=0-3"})

    assert resp.status_code == 206
    assert resp.content == FAKE_WEBM[:4]


def test_another_courses_staff_get_404(client: TestClient, db_session: Session) -> None:
    answer = create_answer_with_audio(db_session)
    other_course = create_course(db_session)

    for role in ("lecturer", "tutor"):
        client.cookies.clear()
        login(client, _staff(db_session, other_course, role).email, PASSWORD)

        resp = client.get(audio_url(answer.id))

        assert resp.status_code == 404, role
        assert resp.json()["error"]["code"] == "not_found"


def test_the_student_who_answered_gets_404(client: TestClient, db_session: Session) -> None:
    student = create_user(db_session, role="student", password=PASSWORD)
    viva = create_viva_session(db_session, user=student, state="submitted")
    answer = create_answer_with_audio(db_session, viva_session=viva)
    assignment = db_session.get(Assignment, viva.assignment_id)
    assert assignment is not None
    course = db_session.get(Course, assignment.course_id)
    assert course is not None
    add_course_member(db_session, course=course, user=student, role="student")
    login(client, student.email, PASSWORD)

    resp = client.get(audio_url(answer.id))

    assert resp.status_code == 404


def test_turns_without_audio_get_404(client: TestClient, db_session: Session) -> None:
    answer = create_answer_with_audio(db_session)
    course = _course_of(db_session, answer)
    viva = db_session.get(VivaSession, answer.session_id)
    assert viva is not None
    question = db_session.get(Turn, answer.reply_to_turn_id)
    assert question is not None
    text_answer = create_turn(
        db_session, viva_session=viva, seq=3, kind="answer", text="typed", reply_to=question
    )
    login(client, _staff(db_session, course, "lecturer").email, PASSWORD)

    for turn_id in (question.id, text_answer.id, uuid.uuid4()):
        resp = client.get(audio_url(turn_id))

        assert resp.status_code == 404
        assert resp.json()["error"]["code"] == "not_found"


def test_a_missing_file_gets_404(client: TestClient, db_session: Session) -> None:
    answer = create_answer_with_audio(db_session)
    assert answer.audio_key is not None
    LocalAudioStorage(TEST_AUDIO_DIR).delete([answer.audio_key])
    login(client, _staff(db_session, _course_of(db_session, answer), "lecturer").email, PASSWORD)

    resp = client.get(audio_url(answer.id))

    assert resp.status_code == 404


def test_practice_viva_audio_is_never_served(client: TestClient, db_session: Session) -> None:
    answer = create_answer_with_audio(db_session)
    course = _course_of(db_session, answer)
    viva = db_session.get(VivaSession, answer.session_id)
    assert viva is not None
    viva.assignment_id = None
    viva.is_practice = True
    db_session.commit()
    login(client, _staff(db_session, course, "lecturer").email, PASSWORD)

    resp = client.get(audio_url(answer.id))

    assert resp.status_code == 404


class _Bucket:
    """Stands in for S3AudioStorage: every play gets a fresh signed link."""

    def __init__(self) -> None:
        self.signed: list[str] = []

    def save(self, key: str, data: bytes) -> None:
        raise AssertionError("not used")

    def delete(self, keys: object) -> None:
        raise AssertionError("not used")

    def playback(self, key: str) -> SignedLink:
        self.signed.append(key)
        return SignedLink(url=f"https://bucket.test/{key}?X-Amz-Signature={len(self.signed)}")


def test_in_production_each_play_redirects_to_a_fresh_signed_link(
    client: TestClient, db_session: Session
) -> None:
    answer = create_answer_with_audio(db_session)
    bucket = _Bucket()
    client.app.state.audio_storage = bucket  # type: ignore[attr-defined]
    login(client, _staff(db_session, _course_of(db_session, answer), "tutor").email, PASSWORD)

    first = client.get(audio_url(answer.id), follow_redirects=False)
    second = client.get(audio_url(answer.id), follow_redirects=False)

    assert first.status_code == 307
    assert first.headers["location"] == f"https://bucket.test/{answer.audio_key}?X-Amz-Signature=1"
    assert first.headers["cache-control"] == "private, no-store"
    assert second.headers["location"].endswith("X-Amz-Signature=2")
    assert bucket.signed == [answer.audio_key, answer.audio_key]


def test_signed_out_gets_401(client: TestClient, db_session: Session) -> None:
    answer = create_answer_with_audio(db_session)

    resp = client.get(audio_url(answer.id))

    assert resp.status_code == 401
