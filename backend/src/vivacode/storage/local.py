"""Audio on local disk, for development (STORAGE_ENDPOINT empty)."""

import contextlib
import os
import secrets
from collections.abc import Iterable
from pathlib import Path

from vivacode.storage.base import LocalFile, check_audio, check_key, media_type_for

# backend/.data/audio/, ignored by Git. In Docker, backend/ is mounted at /app.
DEFAULT_AUDIO_DIR = Path(__file__).resolve().parents[3] / ".data" / "audio"


class LocalAudioStorage:
    def __init__(self, root: Path) -> None:
        self.root = root

    def _path(self, key: str) -> Path:
        return self.root.joinpath(*check_key(key).split("/"))

    def save(self, key: str, data: bytes) -> None:
        check_audio(data)
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Write next to it and rename, so a reader never sees half a file.
        partial = path.with_name(f".{path.name}.{secrets.token_hex(4)}.partial")
        try:
            partial.write_bytes(data)
            os.replace(partial, path)
        finally:
            partial.unlink(missing_ok=True)

    def delete(self, keys: Iterable[str]) -> None:
        paths = [self._path(key) for key in keys]
        for path in paths:
            path.unlink(missing_ok=True)
            # The viva's folder goes once its last answer has.
            with contextlib.suppress(OSError):
                path.parent.rmdir()

    def playback(self, key: str) -> LocalFile | None:
        path = self._path(key)
        if not path.is_file():
            return None
        return LocalFile(path=path, media_type=media_type_for(key))
