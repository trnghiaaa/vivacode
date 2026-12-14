"""The audio store (storage/): local disk in development, an S3 bucket in production."""

import base64
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from botocore.exceptions import EndpointConnectionError
from botocore.stub import Stubber
from pydantic import SecretStr

from vivacode.config import Settings
from vivacode.storage import (
    SIGNED_LINK_SECONDS,
    LocalAudioStorage,
    LocalFile,
    SignedLink,
    StorageError,
    answer_audio_key,
    build_audio_storage,
)
from vivacode.storage.s3 import S3AudioStorage

VIVA_ID = uuid.UUID("11111111-1111-4111-8111-111111111111")
TURN_ID = uuid.UUID("22222222-2222-4222-8222-222222222222")
KEY = f"answers/{VIVA_ID}/{TURN_ID}.webm"
ENDPOINT = "https://projectref.storage.supabase.co/storage/v1/s3"


def _settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "database_url": "postgresql+psycopg://vivacode:vivacode@127.0.0.1:5432/vivacode",
        "session_secret": SecretStr("unit-session-secret"),
        "token_encryption_key": SecretStr(base64.urlsafe_b64encode(b"k" * 32).decode()),
        "cron_secret": SecretStr("unit-cron-secret"),
    }
    values.update(overrides)
    return Settings(**values)


def _bucket_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "storage_endpoint": ENDPOINT,
        "storage_region": "ap-southeast-1",
        "storage_bucket": "audio",
        "storage_key_id": "test-key-id",
        "storage_secret": SecretStr("test-key-secret"),
    }
    values.update(overrides)
    return _settings(**values)


# Keys


@pytest.mark.parametrize(
    ("content_type", "extension"),
    [
        ("audio/webm", "webm"),
        ("audio/webm;codecs=opus", "webm"),
        ("Audio/MP4", "m4a"),
        ("audio/mp4; codecs=mp4a.40.2", "m4a"),
    ],
)
def test_the_key_holds_only_ids_and_the_type(content_type: str, extension: str) -> None:
    key = answer_audio_key(VIVA_ID, TURN_ID, content_type)

    assert key == f"answers/{VIVA_ID}/{TURN_ID}.{extension}"


@pytest.mark.parametrize("content_type", ["audio/wav", "text/plain", "video/webm", ""])
def test_other_types_get_no_key(content_type: str) -> None:
    with pytest.raises(ValueError):
        answer_audio_key(VIVA_ID, TURN_ID, content_type)


# Local disk


def test_local_saves_plays_and_deletes_a_file(tmp_path: Path) -> None:
    storage = LocalAudioStorage(tmp_path)

    storage.save(KEY, b"first")
    storage.save(KEY, b"second")
    playback = storage.playback(KEY)

    assert playback == LocalFile(
        path=tmp_path / "answers" / str(VIVA_ID) / f"{TURN_ID}.webm",
        media_type="audio/webm",
    )
    assert playback.path.read_bytes() == b"second"
    assert [p.name for p in playback.path.parent.iterdir()] == [f"{TURN_ID}.webm"]

    storage.delete([KEY])

    assert storage.playback(KEY) is None
    assert not (tmp_path / "answers" / str(VIVA_ID)).exists()


def test_local_mp4_plays_as_audio_mp4(tmp_path: Path) -> None:
    storage = LocalAudioStorage(tmp_path)
    key = answer_audio_key(VIVA_ID, TURN_ID, "audio/mp4")
    storage.save(key, b"aac")

    playback = storage.playback(key)

    assert isinstance(playback, LocalFile)
    assert playback.media_type == "audio/mp4"


def test_local_delete_skips_missing_files_and_keeps_other_answers(tmp_path: Path) -> None:
    storage = LocalAudioStorage(tmp_path)
    other = f"answers/{VIVA_ID}/{uuid.uuid4()}.webm"
    storage.save(other, b"kept")

    storage.delete([KEY])

    assert storage.playback(other) is not None


def test_local_refuses_empty_audio(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        LocalAudioStorage(tmp_path).save(KEY, b"")


@pytest.mark.parametrize(
    "key",
    [
        "../outside.webm",
        f"answers/{VIVA_ID}/../../outside.webm",
        f"/answers/{VIVA_ID}/{TURN_ID}.webm",
        f"answers/{VIVA_ID}/{TURN_ID}.exe",
        f"answers\\{VIVA_ID}\\{TURN_ID}.webm",
        "",
    ],
)
def test_local_refuses_keys_it_did_not_make(tmp_path: Path, key: str) -> None:
    storage = LocalAudioStorage(tmp_path / "audio")

    with pytest.raises(ValueError):
        storage.save(key, b"x")
    with pytest.raises(ValueError):
        storage.playback(key)
    with pytest.raises(ValueError):
        storage.delete([key])
    assert list(tmp_path.iterdir()) == []


# S3 bucket


def test_settings_pick_the_store() -> None:
    assert isinstance(build_audio_storage(_settings()), LocalAudioStorage)
    assert isinstance(build_audio_storage(_bucket_settings()), S3AudioStorage)


def test_s3_signed_link_is_path_style_v4_for_5_minutes() -> None:
    storage = S3AudioStorage.from_settings(_bucket_settings())

    playback = storage.playback(KEY)

    assert isinstance(playback, SignedLink)
    url = urlsplit(playback.url)
    query = parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ENDPOINT}/audio/{KEY}"
    assert query["X-Amz-Algorithm"] == ["AWS4-HMAC-SHA256"]
    assert query["X-Amz-Expires"] == [str(SIGNED_LINK_SECONDS)]
    assert SIGNED_LINK_SECONDS == 300
    assert "/ap-southeast-1/s3/aws4_request" in query["X-Amz-Credential"][0]
    assert "test-key-secret" not in playback.url


def test_a_blank_endpoint_uses_local_disk_and_spaces_are_trimmed() -> None:
    assert isinstance(build_audio_storage(_settings(storage_endpoint="   ")), LocalAudioStorage)

    storage = S3AudioStorage.from_settings(_bucket_settings(storage_endpoint=f"  {ENDPOINT}  "))

    assert storage.playback(KEY).url.startswith(f"{ENDPOINT}/audio/")


def test_s3_signing_failure_is_a_storage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = S3AudioStorage.from_settings(_bucket_settings())

    def _fail(*_: Any, **__: Any) -> None:
        raise EndpointConnectionError(endpoint_url=f"{ENDPOINT}/audio/{KEY}")

    monkeypatch.setattr(storage._client, "generate_presigned_url", _fail)

    with pytest.raises(StorageError) as caught:
        storage.playback(KEY)

    assert str(TURN_ID) not in str(caught.value)
    assert caught.value.__cause__ is None


def _stubbed() -> tuple[S3AudioStorage, Stubber]:
    storage = S3AudioStorage.from_settings(_bucket_settings())
    return storage, Stubber(storage._client)


def test_s3_save_puts_the_object_with_its_type() -> None:
    storage, stubber = _stubbed()
    stubber.add_response(
        "put_object",
        {},
        {"Bucket": "audio", "Key": KEY, "Body": b"audio", "ContentType": "audio/webm"},
    )

    with stubber:
        storage.save(KEY, b"audio")

    stubber.assert_no_pending_responses()


def test_s3_save_failure_names_the_code_not_the_key() -> None:
    storage, stubber = _stubbed()
    stubber.add_client_error("put_object", service_error_code="AccessDenied", http_status_code=403)

    with stubber, pytest.raises(StorageError) as caught:
        storage.save(KEY, b"audio")

    assert "AccessDenied" in str(caught.value)
    assert str(TURN_ID) not in str(caught.value)
    assert caught.value.__cause__ is None


def test_s3_connection_failure_is_a_storage_error(monkeypatch: pytest.MonkeyPatch) -> None:
    storage = S3AudioStorage.from_settings(_bucket_settings())

    def _fail(**_: Any) -> None:
        raise EndpointConnectionError(endpoint_url=f"{ENDPOINT}/audio/{KEY}")

    monkeypatch.setattr(storage._client, "put_object", _fail)

    with pytest.raises(StorageError) as caught:
        storage.save(KEY, b"audio")

    assert str(TURN_ID) not in str(caught.value)


def test_s3_delete_sends_batches_of_1000() -> None:
    storage, stubber = _stubbed()
    keys = [answer_audio_key(VIVA_ID, uuid.uuid4(), "audio/webm") for _ in range(1001)]
    for batch in (keys[:1000], keys[1000:]):
        stubber.add_response(
            "delete_objects",
            {},
            {
                "Bucket": "audio",
                "Delete": {"Objects": [{"Key": key} for key in batch], "Quiet": True},
            },
        )

    with stubber:
        storage.delete(keys)

    stubber.assert_no_pending_responses()


def test_s3_delete_reports_files_it_could_not_delete() -> None:
    storage, stubber = _stubbed()
    stubber.add_response(
        "delete_objects",
        {"Errors": [{"Key": KEY, "Code": "AccessDenied", "Message": "Access Denied"}]},
    )

    with stubber, pytest.raises(StorageError) as caught:
        storage.delete([KEY])

    assert "1 file" in str(caught.value)
    assert str(TURN_ID) not in str(caught.value)


def test_s3_delete_failure_names_the_code_not_the_key() -> None:
    storage, stubber = _stubbed()
    stubber.add_client_error("delete_objects", service_error_code="SlowDown", http_status_code=503)

    with stubber, pytest.raises(StorageError) as caught:
        storage.delete([KEY])

    assert "SlowDown" in str(caught.value)
    assert str(TURN_ID) not in str(caught.value)


def test_s3_with_no_keys_calls_nothing() -> None:
    storage, stubber = _stubbed()

    with stubber:
        storage.delete([])


def test_s3_refuses_keys_it_did_not_make() -> None:
    storage = S3AudioStorage.from_settings(_bucket_settings())

    with pytest.raises(ValueError):
        storage.playback("answers/../secret.webm")
    with pytest.raises(ValueError):
        storage.delete(["other-bucket-file.txt"])


# Settings


@pytest.mark.parametrize(
    "missing",
    ["storage_region", "storage_bucket", "storage_key_id", "storage_secret"],
)
def test_an_endpoint_needs_the_other_storage_settings(missing: str) -> None:
    value: Any = SecretStr(" ") if missing == "storage_secret" else " "

    with pytest.raises(ValueError, match=missing.upper()):
        _bucket_settings(**{missing: value})


def test_the_endpoint_must_be_a_web_url() -> None:
    with pytest.raises(ValueError, match="STORAGE_ENDPOINT"):
        _bucket_settings(storage_endpoint="projectref.storage.supabase.co")
