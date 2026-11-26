import gzip
import importlib.resources
import re
from functools import lru_cache

from pwdlib import PasswordHash
from pwdlib.hashers.argon2 import Argon2Hasher

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128

_password_hasher = PasswordHash((Argon2Hasher(),))

_LOCAL_PART_RE = re.compile(r"^[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*$")
_DOMAIN_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_TLD_RE = re.compile(r"^[a-z]{2,63}$")


def normalize_email(email: str) -> str:
    """Trim surrounding whitespace and lowercase an email address."""
    return email.strip().lower()


def is_valid_email(email: str) -> bool:
    """Validate basic email syntax without external dependencies."""
    normalized = normalize_email(email)
    if not normalized or len(normalized) > 254 or any(ch.isspace() for ch in normalized):
        return False
    if normalized.count("@") != 1:
        return False
    local, domain = normalized.split("@")
    if not (1 <= len(local) <= 64) or not _LOCAL_PART_RE.fullmatch(local):
        return False
    if "." not in domain or len(domain) > 253:
        return False
    labels = domain.split(".")
    if any(not _DOMAIN_LABEL_RE.fullmatch(label) for label in labels):
        return False
    return bool(_TLD_RE.fullmatch(labels[-1]))


@lru_cache(maxsize=1)
def get_common_passwords() -> frozenset[str]:
    """Load the bundled common-passwords list from package data."""
    resource = importlib.resources.files("vivacode.data").joinpath("common_passwords.txt.gz")
    with resource.open("rb") as raw_file, gzip.open(raw_file, "rt", encoding="utf-8") as gz_file:
        return frozenset(line.rstrip("\r\n") for line in gz_file if line.rstrip("\r\n"))


@lru_cache(maxsize=1)
def get_dummy_password_hash() -> str:
    """Return a cached Argon2 hash used to equalize unknown-account login timing."""
    return hash_password("vivacode-dummy-timing-password")


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2 hash."""
    return _password_hasher.verify(password, password_hash)


def verify_and_update_password(password: str, password_hash: str) -> tuple[bool, str | None]:
    """Verify a password and return an upgraded hash if parameters changed."""
    return _password_hasher.verify_and_update(password, password_hash)


def validate_password_error(password: str) -> str | None:
    """Return a user-safe validation message if the password breaks M1 rules."""
    if len(password) < PASSWORD_MIN_LENGTH:
        return f"Password must be at least {PASSWORD_MIN_LENGTH} characters."
    if len(password) > PASSWORD_MAX_LENGTH:
        return f"Password must be at most {PASSWORD_MAX_LENGTH} characters."
    if password.lower() in get_common_passwords():
        return "This password is too common. Choose a stronger password."
    return None
