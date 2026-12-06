import base64

import pytest
from cryptography.fernet import Fernet

from vivacode.services.crypto import (
    TokenDecryptionError,
    decrypt_token,
    encrypt_token,
    validate_fernet_key,
)

_KEY_A = base64.urlsafe_b64encode(b"crypto-unit-test-key-a-32-bytes!").decode("ascii")
_KEY_B = base64.urlsafe_b64encode(b"crypto-unit-test-key-b-32-bytes!").decode("ascii")


def test_encrypt_decrypt_round_trip_returns_original_token() -> None:
    plaintext = "ghp_exampleReadOnlyToken123456"
    ciphertext = encrypt_token(plaintext, _KEY_A)

    assert ciphertext != plaintext
    assert plaintext not in ciphertext
    assert decrypt_token(ciphertext, _KEY_A) == plaintext


def test_encrypt_token_uses_random_iv_on_repeated_calls() -> None:
    plaintext = "ghp_same_token_different_ciphertext"
    first = encrypt_token(plaintext, _KEY_A)
    second = encrypt_token(plaintext, _KEY_A)

    assert first != second
    assert decrypt_token(first, _KEY_A) == plaintext
    assert decrypt_token(second, _KEY_A) == plaintext


def test_decrypt_token_with_wrong_key_raises_token_decryption_error() -> None:
    ciphertext = encrypt_token("ghp_secret", _KEY_A)

    with pytest.raises(TokenDecryptionError, match="could not be decrypted"):
        decrypt_token(ciphertext, _KEY_B)


def test_decrypt_token_with_tampered_ciphertext_raises_token_decryption_error() -> None:
    ciphertext = encrypt_token("ghp_secret", _KEY_A)
    tampered = ciphertext[:-2] + ("AA" if not ciphertext.endswith("AA") else "BB")

    with pytest.raises(TokenDecryptionError):
        decrypt_token(tampered, _KEY_A)


@pytest.mark.parametrize(
    "bad_key",
    [
        "",
        "   ",
        "not-a-fernet-key",
        f" {_KEY_A}",
        f"{_KEY_A}\n",
        base64.urlsafe_b64encode(b"too-short").decode("ascii"),
        "non-ascii-key-\u00e9",
    ],
)
def test_validate_fernet_key_rejects_invalid_keys_without_leaking_value(bad_key: str) -> None:
    with pytest.raises(ValueError) as exc_info:
        validate_fernet_key(bad_key)

    message = str(exc_info.value)
    assert "32-byte URL-safe base64 Fernet key" in message
    if bad_key.strip():
        assert bad_key.strip() not in message


def test_encrypt_token_rejects_empty_plaintext() -> None:
    with pytest.raises(ValueError, match="must not be empty"):
        encrypt_token("", _KEY_A)


def test_validate_fernet_key_accepts_generated_fernet_key() -> None:
    generated = Fernet.generate_key().decode("ascii")
    assert validate_fernet_key(generated) == generated.encode("ascii")
