"""Answer audio (design sections 11 and 15). Only this package touches audio files.

Locally, with STORAGE_ENDPOINT empty, the files go to backend/.data/audio/.
In production they go to a private S3-compatible bucket (Supabase Storage) and
are played only through signed links that last 5 minutes. Keys hold only IDs,
but never log them all the same (engineering guide 8).
"""

from typing import TYPE_CHECKING

from vivacode.storage.base import (
    AUDIO_CONTENT_TYPES,
    SIGNED_LINK_SECONDS,
    AudioStorage,
    LocalFile,
    Playback,
    SignedLink,
    StorageError,
    answer_audio_key,
    base_content_type,
)
from vivacode.storage.local import DEFAULT_AUDIO_DIR, LocalAudioStorage

if TYPE_CHECKING:
    from vivacode.config import Settings

__all__ = [
    "AUDIO_CONTENT_TYPES",
    "DEFAULT_AUDIO_DIR",
    "SIGNED_LINK_SECONDS",
    "AudioStorage",
    "LocalAudioStorage",
    "LocalFile",
    "Playback",
    "SignedLink",
    "StorageError",
    "answer_audio_key",
    "base_content_type",
    "build_audio_storage",
]


def build_audio_storage(settings: "Settings") -> AudioStorage:
    """Local disk when STORAGE_ENDPOINT is empty, otherwise the S3-compatible bucket."""
    if not settings.storage_endpoint.strip():
        return LocalAudioStorage(DEFAULT_AUDIO_DIR)
    # Imported here so local runs and tests don't load boto3 unless they use it.
    from vivacode.storage.s3 import S3AudioStorage

    return S3AudioStorage.from_settings(settings)
