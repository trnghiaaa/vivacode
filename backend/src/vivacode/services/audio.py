from fastapi import UploadFile

from vivacode.errors import AppError
from vivacode.storage import AUDIO_CONTENT_TYPES, base_content_type

MAX_AUDIO_BYTES = 5 * 1024 * 1024


def read_audio_upload(upload: UploadFile) -> tuple[bytes, str, str]:
    """Validate and read a bounded audio upload for mic checks and answer turns."""
    content_type = base_content_type(upload.content_type or "")
    if content_type not in AUDIO_CONTENT_TYPES:
        raise AppError("validation_error", "Only audio/webm and audio/mp4 are allowed.")

    audio = upload.file.read(MAX_AUDIO_BYTES + 1)
    if len(audio) > MAX_AUDIO_BYTES:
        raise AppError("file_too_large", "Audio files must be 5 MB or smaller.")
    if not audio:
        raise AppError("validation_error", "The audio file is empty.")

    filename = (upload.filename or "audio").replace("\\", "/").rsplit("/", maxsplit=1)[-1]
    return audio, content_type, filename or "audio"
