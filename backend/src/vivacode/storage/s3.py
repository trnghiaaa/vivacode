"""Audio in a private S3-compatible bucket: Supabase Storage in production.

Supabase needs path-style addressing and Signature Version 4 with the
project's own region (a wrong region fails with SignatureDoesNotMatch).
"""

from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from vivacode.storage.base import (
    SIGNED_LINK_SECONDS,
    SignedLink,
    StorageError,
    check_audio,
    check_key,
    media_type_for,
)

if TYPE_CHECKING:
    from vivacode.config import Settings

# The most keys one DeleteObjects call takes.
_DELETE_BATCH = 1000


def _reason(exc: BotoCoreError | ClientError) -> str:
    """The error code or class only: botocore messages can hold the key."""
    if isinstance(exc, ClientError):
        return str(exc.response.get("Error", {}).get("Code", "ClientError"))
    return type(exc).__name__


class S3AudioStorage:
    def __init__(self, client: Any, bucket: str) -> None:
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: "Settings") -> "S3AudioStorage":
        client = boto3.client(
            "s3",
            endpoint_url=settings.storage_endpoint.strip(),
            region_name=settings.storage_region,
            aws_access_key_id=settings.storage_key_id,
            aws_secret_access_key=settings.storage_secret.get_secret_value(),
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"max_attempts": 3, "mode": "standard"},
            ),
        )
        return cls(client, settings.storage_bucket)

    def save(self, key: str, data: bytes) -> None:
        check_audio(data)
        try:
            self._client.put_object(
                Bucket=self._bucket,
                Key=key,
                Body=data,
                ContentType=media_type_for(key),
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Saving the audio failed ({_reason(exc)}).") from None

    def delete(self, keys: Iterable[str]) -> None:
        checked = [check_key(key) for key in keys]
        for start in range(0, len(checked), _DELETE_BATCH):
            batch = checked[start : start + _DELETE_BATCH]
            try:
                response = self._client.delete_objects(
                    Bucket=self._bucket,
                    Delete={"Objects": [{"Key": key} for key in batch], "Quiet": True},
                )
            except (BotoCoreError, ClientError) as exc:
                raise StorageError(f"Deleting audio failed ({_reason(exc)}).") from None
            # A key with no file is not an error in S3; anything listed here is.
            failed = response.get("Errors") or []
            if failed:
                raise StorageError(f"Deleting audio failed for {len(failed)} file(s).")

    def playback(self, key: str) -> SignedLink:
        """A link that works for SIGNED_LINK_SECONDS. It is not checked against the
        bucket first: a missing file answers 404 from the link itself."""
        checked = check_key(key)
        try:
            url = self._client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": checked},
                ExpiresIn=SIGNED_LINK_SECONDS,
            )
        except (BotoCoreError, ClientError) as exc:
            raise StorageError(f"Signing the audio link failed ({_reason(exc)}).") from None
        return SignedLink(url=url)
