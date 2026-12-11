"""What both audio stores share: keys, content types and the playback result."""

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

# Signed links for playback last 5 minutes (design section 15, Privacy controls).
SIGNED_LINK_SECONDS = 5 * 60

# What MediaRecorder records: WebM/Opus, and MP4/AAC on Safari (engineering guide 6).
AUDIO_CONTENT_TYPES: dict[str, str] = {"audio/webm": "webm", "audio/mp4": "m4a"}
_MEDIA_TYPES = {extension: content_type for content_type, extension in AUDIO_CONTENT_TYPES.items()}

# Only IDs, so a key never holds a name, an email or a path of the caller's choosing.
_KEY_RE = re.compile(r"answers/[0-9a-f-]{36}/[0-9a-f-]{36}\.(?:webm|m4a)")


class StorageError(Exception):
    """The storage service failed. The message is safe to log: it never holds a key."""


@dataclass(frozen=True, slots=True)
class SignedLink:
    """A short-lived link to the file in the bucket (production)."""

    url: str


@dataclass(frozen=True, slots=True)
class LocalFile:
    """The file on this machine's disk (local development)."""

    path: Path
    media_type: str


Playback = SignedLink | LocalFile


class AudioStorage(Protocol):
    def save(self, key: str, data: bytes) -> None:
        """Store the audio under key, replacing any file already there."""
        ...

    def delete(self, keys: Iterable[str]) -> None:
        """Delete these files; a key with no file is skipped."""
        ...

    def playback(self, key: str) -> Playback | None:
        """How the browser gets the audio, or None when the store knows it is missing."""
        ...


def base_content_type(content_type: str) -> str:
    """'audio/webm;codecs=opus' -> 'audio/webm'."""
    return content_type.split(";", 1)[0].strip().lower()


def answer_audio_key(viva_id: uuid.UUID, turn_id: uuid.UUID, content_type: str) -> str:
    """The key for an answer's audio: answers/<viva id>/<turn id>.<webm or m4a>.

    Codec parameters such as ';codecs=opus' are fine. Any type other than
    audio/webm or audio/mp4 raises ValueError; the upload routes refuse those
    with validation_error before they get here.
    """
    extension = AUDIO_CONTENT_TYPES.get(base_content_type(content_type))
    if extension is None:
        raise ValueError("Only audio/webm and audio/mp4 can be stored.")
    return f"answers/{viva_id}/{turn_id}.{extension}"


def check_key(key: str) -> str:
    """Return key if answer_audio_key() could have made it, else raise ValueError."""
    if not _KEY_RE.fullmatch(key):
        raise ValueError("Not an audio storage key.")
    return key


def media_type_for(key: str) -> str:
    return _MEDIA_TYPES[check_key(key).rsplit(".", 1)[1]]


def check_audio(data: bytes) -> bytes:
    if not data:
        raise ValueError("Audio must not be empty.")
    return data
