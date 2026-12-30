import json
import math
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from pydantic import Field, SecretStr, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_SECRET_ENV_VARS = frozenset({"SESSION_SECRET", "TOKEN_ENCRYPTION_KEY", "CRON_SECRET"})


def resolve_env_file() -> Path | None:
    """Return repo-root .env path when running outside Docker, or None."""
    parents = Path(__file__).resolve().parents
    if len(parents) > 3:
        candidate = parents[3] / ".env"
        if candidate.is_file():
            return candidate
    return None


BUDGET_PROVIDERS: tuple[str, ...] = ("groq", "gemini", "vertex", "fake")
BUDGET_LIMITS: tuple[str, ...] = ("requests", "tokens", "audio_seconds")


@dataclass(frozen=True)
class DailyBudget:
    """What one AI model may use in a day (S9). A limit left out is not checked."""

    requests: int | None = None
    tokens: int | None = None
    audio_seconds: int | None = None


type DailyBudgets = dict[str, dict[str, DailyBudget]]


def _unique_names(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """json.loads keeps only the last of two equal names, which would drop a limit unseen."""
    result = dict(pairs)
    if len(result) != len(pairs):
        names = [name for name, _ in pairs]
        repeated = next(name for name in names if names.count(name) > 1)
        raise ValueError(f"{repeated} is listed twice")
    return result


def parse_daily_budgets(raw: str) -> DailyBudgets:
    """AI_DAILY_BUDGETS: {"groq": {"model name": {"requests": 1000, "tokens": 200000}}}."""
    if not raw.strip():
        return {}
    try:
        providers = json.loads(raw, object_pairs_hook=_unique_names)
    except json.JSONDecodeError:
        raise ValueError(
            'must be JSON such as {"groq": {"model name": {"requests": 1000}}}'
        ) from None
    if not isinstance(providers, dict):
        raise ValueError('must be a JSON object such as {"groq": {"model name": {...}}}')

    budgets: DailyBudgets = {}
    for provider, models in providers.items():
        if provider not in BUDGET_PROVIDERS:
            raise ValueError(f"{provider} is not one of {', '.join(BUDGET_PROVIDERS)}")
        if not isinstance(models, dict):
            raise ValueError(f"{provider} must hold model names, each with its limits")
        for model, limits in models.items():
            where = f"{provider} / {model}"
            if not model.strip():
                raise ValueError(f"{provider} has a model with no name")
            if not isinstance(limits, dict) or not limits:
                raise ValueError(f"{where} needs at least one of {', '.join(BUDGET_LIMITS)}")
            for name, value in limits.items():
                if name not in BUDGET_LIMITS:
                    raise ValueError(f"{where} / {name} is not one of {', '.join(BUDGET_LIMITS)}")
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    raise ValueError(f"{where} / {name} must be a whole number above 0")
            budgets.setdefault(provider, {})[model] = DailyBudget(**limits)
    return budgets


class Settings(BaseSettings):
    """Typed application settings loaded from environment variables and repo-root .env."""

    model_config = SettingsConfigDict(
        env_file=resolve_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
        hide_input_in_errors=True,
    )

    # Core (required in runtime; no defaults so missing secrets fail fast at startup)
    database_url: str
    session_secret: SecretStr
    token_encryption_key: SecretStr
    cron_secret: SecretStr
    frontend_url: str = "http://localhost:3000"
    cookie_secure: bool = True
    signup_email_domains: str = ""

    # Storage (Supabase Storage or S3-compatible; empty endpoint uses local disk)
    storage_endpoint: str = ""
    storage_region: str = ""
    storage_bucket: str = ""
    storage_key_id: str = ""
    storage_secret: SecretStr = SecretStr("")

    # AI providers
    groq_api_key: SecretStr = SecretStr("")
    groq_chat_model: str = "openai/gpt-oss-120b"
    groq_fallback_model: str = "openai/gpt-oss-20b"
    groq_stt_model: str = "whisper-large-v3-turbo"
    gemini_api_key: SecretStr = SecretStr("")
    gemini_model: str = ""
    llm_provider_override: str = ""
    # A tokens-per-minute limit for the fake provider, for the load test. 0: no limit.
    fake_tokens_per_minute: int = Field(default=0, ge=0)
    # Daily limits per model for the AI usage page and its warning (S9). NoDecode: the
    # validator below reads the JSON, so a bad value gets a clear startup error.
    ai_daily_budgets: Annotated[DailyBudgets, NoDecode] = {}

    # Vertex AI (optional)
    vertex_enabled: bool = False
    google_cloud_project: str = ""
    google_cloud_location: str = ""
    vertex_model: str = ""
    google_application_credentials: str = "/etc/secrets/vertex-sa.json"

    # GitHub
    github_api_token: SecretStr = SecretStr("")
    github_client_id: str = ""
    github_client_secret: SecretStr = SecretStr("")

    # Email
    resend_api_key: SecretStr = SecretStr("")
    email_from: str = ""
    smtp_host: str = ""
    smtp_port: int | None = None

    # Monitoring
    sentry_dsn: str = ""

    # Hot-spot scoring weights (M5)
    hotspot_weight_complexity: float = 1.0
    hotspot_weight_lines: float = 1.0
    hotspot_weight_churn: float = 1.0
    hotspot_weight_late_commit: float = 1.0
    hotspot_weight_ownership: float = 1.0

    @field_validator("database_url", mode="after")
    @classmethod
    def _require_non_empty_str(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("frontend_url", mode="after")
    @classmethod
    def _normalize_frontend_url(cls, value: str) -> str:
        error_msg = (
            "FRONTEND_URL must be a valid http:// or https:// origin with a host "
            "and no path, query, fragment, or wildcard (for example http://localhost:3000)"
        )
        cleaned = value.strip()
        if not cleaned or "?" in cleaned or "#" in cleaned:
            raise ValueError(error_msg)

        parsed = urlsplit(cleaned)
        scheme = parsed.scheme.lower()
        if scheme not in {"http", "https"}:
            raise ValueError(error_msg)
        if parsed.username is not None or parsed.password is not None or "@" in parsed.netloc:
            raise ValueError(error_msg)
        if parsed.path.rstrip("/"):
            raise ValueError(error_msg)
        if parsed.netloc.endswith(":"):
            raise ValueError(error_msg)

        host = parsed.hostname
        if not host or "*" in host or any(ch.isspace() for ch in host):
            raise ValueError(error_msg)

        try:
            port = parsed.port
        except ValueError as exc:
            raise ValueError(error_msg) from exc
        if port is not None and not (1 <= port <= 65535):
            raise ValueError(error_msg)

        formatted_host = f"[{host}]" if ":" in host else host
        if port is not None:
            return f"{scheme}://{formatted_host}:{port}"
        return f"{scheme}://{formatted_host}"

    @field_validator("session_secret", "token_encryption_key", "cron_secret", mode="after")
    @classmethod
    def _require_non_empty_secret(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().strip():
            raise ValueError("must not be empty")
        return value

    @field_validator("token_encryption_key", mode="after")
    @classmethod
    def _validate_fernet_key(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        if raw != raw.strip():
            raise ValueError("must be a valid 32-byte URL-safe base64 Fernet key")
        try:
            Fernet(raw.encode("ascii"))
        except (ValueError, TypeError, UnicodeEncodeError):
            raise ValueError("must be a valid 32-byte URL-safe base64 Fernet key") from None
        return value

    @field_validator("ai_daily_budgets", mode="before")
    @classmethod
    def _parse_ai_daily_budgets(cls, value: object) -> object:
        return parse_daily_budgets(value) if isinstance(value, str) else value

    @field_validator("smtp_port", mode="before")
    @classmethod
    def _empty_str_to_none(cls, value: object) -> object:
        if value is None or value == "":
            return None
        return value

    @field_validator(
        "hotspot_weight_complexity",
        "hotspot_weight_lines",
        "hotspot_weight_churn",
        "hotspot_weight_late_commit",
        "hotspot_weight_ownership",
        mode="after",
    )
    @classmethod
    def _non_negative_finite_weight(cls, value: float) -> float:
        if not math.isfinite(value) or value < 0:
            raise ValueError("must be a finite number >= 0")
        return value

    @model_validator(mode="after")
    def _require_full_storage_settings(self) -> "Settings":
        """With STORAGE_ENDPOINT set, audio goes to the bucket, so the rest is needed too."""
        if not self.storage_endpoint.strip():
            return self
        if urlsplit(self.storage_endpoint.strip()).scheme not in {"http", "https"}:
            raise ValueError("STORAGE_ENDPOINT must be an http:// or https:// URL")
        missing = [
            name
            for name, value in (
                ("STORAGE_REGION", self.storage_region),
                ("STORAGE_BUCKET", self.storage_bucket),
                ("STORAGE_KEY_ID", self.storage_key_id),
                ("STORAGE_SECRET", self.storage_secret.get_secret_value()),
            )
            if not value.strip()
        ]
        if missing:
            raise ValueError(f"STORAGE_ENDPOINT is set, so set {', '.join(missing)} too")
        return self

    @model_validator(mode="after")
    def _require_positive_hotspot_weight_sum(self) -> "Settings":
        total = (
            self.hotspot_weight_complexity
            + self.hotspot_weight_lines
            + self.hotspot_weight_churn
            + self.hotspot_weight_late_commit
            + self.hotspot_weight_ownership
        )
        if total <= 0:
            raise ValueError("at least one hotspot_weight_* must be > 0")
        return self


def _format_settings_error(exc: ValidationError) -> str:
    """Build a clear startup error naming invalid variables and reasons without leaking values."""
    details: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for err in exc.errors():
        loc = err.get("loc", ())
        name = str(loc[0]).upper() if loc else "SETTINGS"
        reason = str(err.get("msg", "invalid value")).removeprefix("Value error, ")
        item = (name, reason)
        if item not in seen:
            seen.add(item)
            details.append(item)

    lines = ["Invalid configuration:"]
    for name, reason in details:
        lines.append(f"  - {name}: {reason}")

    if any(name in _SECRET_ENV_VARS for name, _ in details):
        lines.append(
            "Copy .env.example to .env and set the required values. "
            "Generate secrets with:\n"
            "  SESSION_SECRET / CRON_SECRET: "
            "docker compose run --rm --no-deps backend python -c "
            '"import secrets; print(secrets.token_urlsafe(48))"\n'
            "  TOKEN_ENCRYPTION_KEY: "
            "docker compose run --rm --no-deps backend python -c "
            '"import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"'
        )
    return "\n".join(lines)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application Settings."""
    try:
        return Settings()
    except ValidationError as exc:
        raise RuntimeError(_format_settings_error(exc)) from None
