from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

QuestionType = Literal["explain", "why", "what_if", "trace"]

DEFAULT_EXCLUDE_PATTERNS: tuple[str, ...] = (
    "node_modules/",
    "dist/",
    "build/",
    "*.lock",
    "package-lock.json",
    "*.min.js",
)


class _SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuestionMix(_SettingsModel):
    explain: int = 2
    why: int = 3
    what_if: int = 2
    trace: int = 1


class TypeTiming(_SettingsModel):
    thinking_seconds: int
    answer_seconds: int


class SlotSettings(_SettingsModel):
    enabled: bool = False
    slot_minutes: int = 30
    slots_per_day: int = 8


class ReminderSettings(_SettingsModel):
    enabled: bool = True
    hours_before_close: list[int] = Field(default_factory=lambda: [48, 24])


class SebSettings(_SettingsModel):
    required: bool = False
    quit_password_hash: str | None = None


class RubricCriterion(_SettingsModel):
    key: str
    name: str
    levels: list[str]


class Rubric(_SettingsModel):
    criteria: list[RubricCriterion]


class AssignmentSettings(_SettingsModel):
    """Shape and defaults of Assignment.settings (design section 11, JSON shapes).

    Allowed ranges are checked when settings are saved (timing rules, M13).
    """

    thinking_seconds: int = 10
    answer_seconds: int = 90
    follow_ups_per_question: int = 2
    follow_ups_per_viva: int = 6
    question_mix: QuestionMix = Field(default_factory=QuestionMix)
    per_type_timings: dict[QuestionType, TypeTiming] = Field(
        default_factory=lambda: {"trace": TypeTiming(thinking_seconds=20, answer_seconds=120)}
    )
    concurrency_cap: int = 4
    slots: SlotSettings = Field(default_factory=SlotSettings)
    reminders: ReminderSettings = Field(default_factory=ReminderSettings)
    exclude_patterns: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE_PATTERNS))
    language: Literal["en", "vi"] = "en"
    seb: SebSettings = Field(default_factory=SebSettings)
    rubric: Rubric | None = None


def default_assignment_settings() -> dict[str, Any]:
    """Return the default settings as stored in the jsonb column."""
    return AssignmentSettings().model_dump(mode="json")
