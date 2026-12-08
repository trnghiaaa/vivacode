from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import (
    create_turn,
    create_user,
    create_viva_session,
    csrf_headers,
    sign_in,
)


def test_mic_check_transcribes_counts_tries_and_confirms(
    client: TestClient,
    db_session: Session,
) -> None:
    student = create_user(db_session, role="student")
    viva = create_viva_session(db_session, state="mic_check", user=student)

    assert student is not None
    sign_in(client, student)
    headers = csrf_headers(client)

    response = client.post(
        f"/api/v1/vivas/{viva.id}/mic-check",
        files={"file": ("mic.webm", b"recorded audio", "audio/webm")},
        headers=headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["transcript"] == "Fake transcript."
    assert body["tries_left"] == 2
    assert body["clip_id"]

    confirm = client.post(
        f"/api/v1/vivas/{viva.id}/mic-check/confirm",
        json={"clip_id": body["clip_id"]},
        headers=headers,
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.json()["confirmed"] is True

    db_session.refresh(viva)
    assert viva.mic_check_tries == 1
    assert viva.mic_check_transcript == "Fake transcript."
    assert viva.mic_check_confirmed_at is not None


def test_mic_check_rejects_large_and_non_audio_uploads(
    client: TestClient,
    db_session: Session,
) -> None:
    student = create_user(db_session, role="student")
    viva = create_viva_session(db_session, state="mic_check", user=student)

    assert student is not None
    sign_in(client, student)
    headers = csrf_headers(client)
    path = f"/api/v1/vivas/{viva.id}/mic-check"

    too_large = client.post(
        path,
        files={"file": ("mic.webm", b"x" * (5 * 1024 * 1024 + 1), "audio/webm")},
        headers=headers,
    )
    assert too_large.status_code == 413
    assert too_large.json()["error"]["code"] == "file_too_large"

    wrong_type = client.post(
        path,
        files={"file": ("notes.txt", b"text", "text/plain")},
        headers=headers,
    )
    assert wrong_type.status_code == 422
    assert wrong_type.json()["error"]["code"] == "validation_error"


def test_answer_upload_transcribes_and_updates_turn(
    client: TestClient,
    db_session: Session,
) -> None:
    student = create_user(db_session, role="student")
    viva = create_viva_session(db_session, state="recording", user=student)
    question = create_turn(db_session, viva_session=viva, seq=1, kind="question")
    answer = create_turn(
        db_session,
        viva_session=viva,
        seq=2,
        kind="answer",
        reply_to=question,
    )
    sign_in(client, student)

    response = client.post(
        f"/api/v1/vivas/{viva.id}/answers",
        files={"file": ("answer.webm", b"recorded answer", "audio/webm")},
        data={
            "turn_id": str(answer.id),
            "duration_ms": "4200",
            "speech_start_ms": "900",
            "longest_pause_ms": "120",
        },
        headers=csrf_headers(client),
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"transcript": "Fake transcript."}

    db_session.refresh(answer)
    assert answer.text == "Fake transcript."
