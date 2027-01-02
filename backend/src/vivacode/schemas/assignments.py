import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any, ClassVar, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    field_validator,
)
from pydantic.json_schema import JsonSchemaValue
from pydantic_core import PydanticCustomError, core_schema

from vivacode.schemas.common import (
    CourseRole,
    Job,
    Name100,
    Name200,
    NoNulStr,
    PatchModel,
    ProgressCount,
)
from vivacode.viva import timing

QuestionType = Literal["explain", "why", "what_if", "trace"]

DEFAULT_EXCLUDE_PATTERNS: tuple[str, ...] = (
    "node_modules/",
    "dist/",
    "build/",
    "*.lock",
    "package-lock.json",
    "*.min.js",
)


@dataclass(frozen=True, slots=True)
class _Range:
    """An int that must lie in [low, high], refused with the guide 6.1 message
    ("Must be between 45 and 120."), and shown as minimum and maximum in openapi.json."""

    low: int
    high: int

    def _check(self, value: int) -> int:
        if not self.low <= value <= self.high:
            raise PydanticCustomError(
                "out_of_range",
                "Must be between {low} and {high}.",
                {"low": self.low, "high": self.high},
            )
        return value

    def __get_pydantic_core_schema__(
        self, source: Any, handler: GetCoreSchemaHandler
    ) -> core_schema.CoreSchema:
        return core_schema.no_info_after_validator_function(self._check, handler(source))

    def __get_pydantic_json_schema__(
        self, schema: core_schema.CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        json_schema = handler(schema)
        json_schema.update(minimum=self.low, maximum=self.high)
        return json_schema


# Allowed ranges (design section 6; section 11, Assignment.settings), checked on save.
ThinkingSeconds = Annotated[int, _Range(*timing.THINKING_SECONDS_RANGE)]
AnswerSeconds = Annotated[int, _Range(*timing.ANSWER_SECONDS_RANGE)]
FollowUpsPerQuestion = Annotated[int, _Range(*timing.FOLLOW_UPS_PER_QUESTION_RANGE)]
FollowUpsPerViva = Annotated[int, _Range(*timing.FOLLOW_UPS_PER_VIVA_RANGE)]
MixCount = Annotated[int, _Range(*timing.QUESTION_MIX_COUNT_RANGE)]
ConcurrencyCap = Annotated[int, _Range(*timing.CONCURRENCY_CAP_RANGE)]
SlotMinutes = Annotated[int, _Range(*timing.SLOT_MINUTES_RANGE)]


class _SettingsModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QuestionMix(_SettingsModel):
    """Questions per type in each viva. The counts must add up to 8, which
    AssignmentSettings checks after a PATCH has been merged in."""

    explain: MixCount = 2
    why: MixCount = 3
    what_if: MixCount = 2
    trace: MixCount = 1


class TypeTiming(_SettingsModel):
    thinking_seconds: ThinkingSeconds
    answer_seconds: AnswerSeconds


class SlotSettings(_SettingsModel):
    enabled: bool = False
    slot_minutes: SlotMinutes = 30
    slots_per_day: int = 8


class ReminderSettings(_SettingsModel):
    enabled: bool = True
    hours_before_close: list[int] = Field(default_factory=lambda: [48, 24])


class SebSettings(_SettingsModel):
    required: bool = False
    quit_password_hash: str | None = None


class RubricCriterion(_SettingsModel):
    key: NoNulStr
    name: NoNulStr
    levels: list[NoNulStr]


class Rubric(_SettingsModel):
    criteria: list[RubricCriterion]


class AssignmentSettings(_SettingsModel):
    """Shape and defaults of Assignment.settings (design section 11, JSON shapes).

    Allowed ranges are checked when settings are saved (timing rules, M13).
    Slot length against the longest viva is checked by the assignments service,
    since it depends on several fields.
    """

    thinking_seconds: ThinkingSeconds = 10
    answer_seconds: AnswerSeconds = 90
    follow_ups_per_question: FollowUpsPerQuestion = 2
    follow_ups_per_viva: FollowUpsPerViva = 6
    question_mix: QuestionMix = Field(default_factory=QuestionMix)
    # Per-type timings (S16) are optional; a missing type uses the main timings.
    per_type_timings: dict[QuestionType, TypeTiming] = Field(default_factory=dict)
    concurrency_cap: ConcurrencyCap = 4
    slots: SlotSettings = Field(default_factory=SlotSettings)
    reminders: ReminderSettings = Field(default_factory=ReminderSettings)
    exclude_patterns: list[NoNulStr] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE_PATTERNS))
    language: Literal["en", "vi"] = "en"
    seb: SebSettings = Field(default_factory=SebSettings)
    rubric: Rubric | None = None

    @field_validator("question_mix")
    @classmethod
    def _mix_adds_up(cls, mix: QuestionMix) -> QuestionMix:
        total = mix.explain + mix.why + mix.what_if + mix.trace
        if total != timing.QUESTIONS_PER_VIVA:
            raise PydanticCustomError(
                "question_mix_total",
                "The question mix must add up to {expected}; it adds up to {total}.",
                {"expected": timing.QUESTIONS_PER_VIVA, "total": total},
            )
        return mix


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


class QuestionMixPatch(PatchModel):
    """Counts to change; the others keep their stored value. The merged mix
    must add up to 8."""

    explain: MixCount | None = None
    why: MixCount | None = None
    what_if: MixCount | None = None
    trace: MixCount | None = None


class SebSettingsPatch(PatchModel):
    required: bool | None = None


class AssignmentSettingsPatch(PatchModel):
    """The settings PATCH /assignments/{id} may change. Each one sent replaces the
    stored value; nested objects are merged one level deep. The allowed ranges
    are checked on save (timing rules, M13)."""

    nullable: ClassVar[frozenset[str]] = frozenset({"rubric"})

    thinking_seconds: ThinkingSeconds | None = None
    answer_seconds: AnswerSeconds | None = None
    follow_ups_per_question: FollowUpsPerQuestion | None = None
    follow_ups_per_viva: FollowUpsPerViva | None = None
    question_mix: QuestionMixPatch | None = None
    per_type_timings: dict[QuestionType, TypeTiming] | None = None
    concurrency_cap: ConcurrencyCap | None = None
    slots: SlotSettings | None = None
    reminders: ReminderSettings | None = None
    exclude_patterns: list[NoNulStr] | None = None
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
    # As in Job.
    retries_left: int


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


class TimingEstimateQuery(BaseModel):
    """GET /assignments/{id}/timing-estimate: the timings to estimate, within
    the allowed ranges. A timing left out uses the assignment's saved value."""

    thinking_seconds: ThinkingSeconds | None = None
    answer_seconds: AnswerSeconds | None = None
    follow_ups_per_question: FollowUpsPerQuestion | None = None
    follow_ups_per_viva: FollowUpsPerViva | None = None


class TimingEstimate(BaseModel):
    """What the given timings lead to (design section 6 table; L6 live estimate)."""

    standard_minutes: int
    longest_minutes: int
    slot_minutes: int
    grace_minutes: int
    suggested_cap: int
    # One question or follow-up in the longest viva: read aloud, think, answer, save.
    turn_seconds: int
    # The follow-ups the longest viva counts: the per-viva limit, or fewer when
    # the per-question limit allows less over 8 questions.
    follow_ups: int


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
