import uuid
from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from vivacode.schemas.common import CourseRole, Job, Name100, Name200, PatchModel, ProgressCount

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


class SebSettingsPublic(_SettingsModel):
    """The Safe Exam Browser settings staff may see: never the quit password hash."""

    required: bool = False


class AssignmentSettingsPublic(AssignmentSettings):
    """Assignment.settings as the API returns it."""

    # Every field is always sent, so openapi.json marks them all required,
    # including those with a default factory (otherwise the generated types
    # make them optional).
    model_config = ConfigDict(extra="forbid", json_schema_serialization_defaults_required=True)

    seb: SebSettingsPublic = Field(default_factory=SebSettingsPublic)  # type: ignore[assignment]

    @classmethod
    def from_stored(cls, stored: dict[str, Any]) -> "AssignmentSettingsPublic":
        data = AssignmentSettings.model_validate(stored).model_dump(mode="json")
        data["seb"].pop("quit_password_hash", None)
        return cls.model_validate(data)


class SebSettingsPatch(PatchModel):
    required: bool | None = None


class AssignmentSettingsPatch(PatchModel):
    """The settings PATCH /assignments/{id} may change. Each one sent replaces the
    stored value; nested objects are merged one level deep. The allowed ranges
    are checked on save (timing rules, M13)."""

    nullable: ClassVar[frozenset[str]] = frozenset({"rubric"})

    thinking_seconds: int | None = None
    answer_seconds: int | None = None
    follow_ups_per_question: int | None = None
    follow_ups_per_viva: int | None = None
    question_mix: QuestionMix | None = None
    per_type_timings: dict[QuestionType, TypeTiming] | None = None
    concurrency_cap: int | None = None
    slots: SlotSettings | None = None
    reminders: ReminderSettings | None = None
    exclude_patterns: list[str] | None = None
    language: Literal["en", "vi"] | None = None
    seb: SebSettingsPatch | None = None
    rubric: Rubric | None = None


# Settings that decide how long each student gets. Once a viva has started
# they are locked, so everyone gets the same rules (L6).
LOCKED_SETTINGS: frozenset[str] = frozenset(
    {
        "thinking_seconds",
        "answer_seconds",
        "follow_ups_per_question",
        "follow_ups_per_viva",
        "question_mix",
        "per_type_timings",
    }
)


class UpdateAssignmentRequest(PatchModel):
    """PATCH /assignments/{id} (L6). Once a viva has started, the locked settings
    cannot change and the viva window can only be extended."""

    title: Name200 | None = None
    deadline: AwareDatetime | None = None
    viva_opens_at: AwareDatetime | None = None
    viva_closes_at: AwareDatetime | None = None
    settings: AssignmentSettingsPatch | None = None


PipelineState = Literal["done", "running", "failed", "not_started"]


class PipelineSteps(BaseModel):
    """The steps of a team's pipeline on Assignment overview (L5)."""

    repo_added: PipelineState
    analysed: PipelineState
    authors_mapped: PipelineState
    questions_generated: PipelineState
    questions_approved: PipelineState
    vivas_done: PipelineState
    reviewed: PipelineState


class PersonRef(BaseModel):
    id: uuid.UUID
    name: str


class FailedJob(BaseModel):
    id: uuid.UUID
    message: str


class TeamPipeline(BaseModel):
    """One team's row on Assignment overview (L5)."""

    id: uuid.UUID
    name: str
    members: list[PersonRef]
    steps: PipelineSteps
    # The team's vivas: finished of opened.
    vivas: ProgressCount
    # Git authors not yet mapped or ignored; they block question generation (M4).
    unmapped_authors: int
    failed_job: FailedJob | None


class AssignmentStudent(BaseModel):
    """A student of the course, for Open vivas (L5) and Questions (L9)."""

    id: uuid.UUID
    name: str
    team: str | None
    questions_approved: bool
    viva_open: bool
    question_status: Literal["waiting", "generating", "needs_approval", "approved"]
    questions_selected: int


class CourseRef(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class AssignmentProgress(BaseModel):
    """Each step counts against what can be done so far: repos against teams,
    approved question sets against students in teams, finished vivas against
    opened ones, reviewed vivas against finished ones."""

    repos_imported: ProgressCount
    questions_approved: ProgressCount
    vivas_done: ProgressCount
    vivas_reviewed: ProgressCount


class AssignmentSummary(BaseModel):
    """An assignment as Course overview (L2) lists it."""

    id: uuid.UUID
    title: str
    deadline: datetime
    viva_opens_at: datetime
    viva_closes_at: datetime
    progress: AssignmentProgress


class AssignmentDetail(BaseModel):
    """GET /assignments/{id}: details, the team pipeline and the students (L5)."""

    id: uuid.UUID
    title: str
    deadline: datetime
    viva_opens_at: datetime
    viva_closes_at: datetime
    vivas_opened_at: datetime | None
    course: CourseRef
    my_role: CourseRole
    progress: AssignmentProgress
    teams: list[TeamPipeline]
    students: list[AssignmentStudent]
    # The latest question generation job while queued, running or failed.
    generate_job: Job | None
    settings: AssignmentSettingsPublic
    settings_locked_at: datetime | None
    # How many students have started a viva, for "Timing is locked" (L6).
    vivas_started: int


class AddTeamRequest(BaseModel):
    """POST /assignments/{id}/teams: one team; members and the repo are set on L7."""

    model_config = ConfigDict(extra="forbid")

    name: Name100


class TeamCreated(BaseModel):
    id: uuid.UUID
    name: str


class CreateAssignmentRequest(BaseModel):
    """POST /courses/{id}/assignments. Settings take their defaults (L6 changes them)."""

    model_config = ConfigDict(extra="forbid")

    title: Name200
    deadline: AwareDatetime
    viva_opens_at: AwareDatetime
    viva_closes_at: AwareDatetime
