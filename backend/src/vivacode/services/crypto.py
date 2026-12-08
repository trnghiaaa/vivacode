"""Fernet encryption and decryption for stored repository access tokens."""

from cryptography.fernet import Fernet, InvalidToken


class TokenDecryptionError(ValueError):
    """Raised when a stored encrypted token cannot be decrypted with the configured key."""


def validate_fernet_key(raw_key: str) -> bytes:
    """Validate that `raw_key` is a 32-byte URL-safe base64 Fernet key and return ASCII bytes."""
    if not isinstance(raw_key, str) or not raw_key or raw_key != raw_key.strip():
        raise ValueError("must be a valid 32-byte URL-safe base64 Fernet key")
    try:
        key_bytes = raw_key.encode("ascii")
        Fernet(key_bytes)
    except (ValueError, TypeError, UnicodeEncodeError) as exc:
        raise ValueError("must be a valid 32-byte URL-safe base64 Fernet key") from exc
    return key_bytes


def encrypt_token(plaintext: str, key: str) -> str:
    """Encrypt a non-empty GitHub token using Fernet."""
    if not plaintext:
        raise ValueError("Token must not be empty.")
    key_bytes = validate_fernet_key(key)
    return Fernet(key_bytes).encrypt(plaintext.encode("utf-8")).decode("ascii")


def decrypt_token(ciphertext: str, key: str) -> str:
    """Decrypt a stored Fernet token, raising TokenDecryptionError on failure."""
    key_bytes = validate_fernet_key(key)
    try:
        plaintext_bytes = Fernet(key_bytes).decrypt(ciphertext.encode("ascii"))
        return plaintext_bytes.decode("utf-8")
    except (InvalidToken, ValueError, TypeError, UnicodeEncodeError) as exc:
        raise TokenDecryptionError("Stored token could not be decrypted.") from exc
