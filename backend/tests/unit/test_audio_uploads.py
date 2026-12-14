from io import BytesIO

import pytest
from fastapi import UploadFile
from starlette.datastructures import Headers

from vivacode.errors import AppError
from vivacode.services.audio import MAX_AUDIO_BYTES, read_audio_upload


def _upload(content: bytes, content_type: str, filename: str = "clip.webm") -> UploadFile:
    return UploadFile(
        file=BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


def test_audio_reader_accepts_audio_with_media_type_parameters() -> None:
    upload = _upload(b"recorded audio", "audio/webm; codecs=opus")

    audio, content_type, filename = read_audio_upload(upload)

    assert audio == b"recorded audio"
    assert content_type == "audio/webm"
    assert filename == "clip.webm"


def test_audio_reader_rejects_non_audio_and_files_over_five_mb() -> None:
    with pytest.raises(AppError) as wrong_type:
        read_audio_upload(_upload(b"not audio", "text/plain"))
    assert wrong_type.value.code == "validation_error"

    with pytest.raises(AppError) as wrong_audio_type:
        read_audio_upload(_upload(b"not webm or mp4", "audio/wav"))
    assert wrong_audio_type.value.code == "validation_error"

    at_limit = read_audio_upload(_upload(b"0" * MAX_AUDIO_BYTES, "audio/webm"))[0]
    assert len(at_limit) == MAX_AUDIO_BYTES
    with pytest.raises(AppError) as too_large:
        read_audio_upload(_upload(b"0" * (MAX_AUDIO_BYTES + 1), "audio/webm"))
    assert too_large.value.code == "file_too_large"
