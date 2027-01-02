import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from vivacode.schemas.common import no_nul, no_nul_in_json


class ConsentRequest(BaseModel):
    """POST /vivas/{id}/consent: the consent text version the student read on ST2."""

    model_config = ConfigDict(extra="forbid")

    consent_version: Annotated[str, Field(min_length=1, max_length=50)]


class VivaConsent(BaseModel):
    """The consent text version agreed to, and when; both null until consent is given."""

    version: str | None
    given_at: datetime | None


class VivaConsentOut(BaseModel):
    """POST /vivas/{id}/consent and /decline-consent: where the viva stands now.
    The pages reload the full viva (GET /vivas/{id}) afterwards."""

    id: uuid.UUID
    state: str
    consent: VivaConsent


class TranscriptSegmentOut(BaseModel):
    start: float
    end: float
    text: str


class MicCheckOut(BaseModel):
    id: uuid.UUID
    transcript: str
    segments: list[TranscriptSegmentOut]
    tries_left: int


class MicCheckConfirmOut(BaseModel):
    id: uuid.UUID
    confirmed_at: datetime


MyVivaStatus = Literal[
    "not_open",
    "ready",
    "waiting",
    "started",
    "interrupted",
    "paused",
    "submitted",
    "reviewed",
    "expired",
    "declined",
]


class VivaRefAssignment(BaseModel):
    id: uuid.UUID
    title: str


class VivaRefCourse(BaseModel):
    id: uuid.UUID
    code: str
    name: str


class VivaCourseDetail(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    retention_until: date


class MyVivaTimings(BaseModel):
    thinking_seconds: int
    answer_seconds: int
    standard_minutes: int
    longest_minutes: int


class ReopenedInfo(BaseModel):
    attempt: int
    at: datetime


class MyVivaOut(BaseModel):
    """GET /me/vivas: one assignment card on Student home (ST1). Never scores or flags."""

    id: uuid.UUID | None
    assignment: VivaRefAssignment
    course: VivaRefCourse
    status: MyVivaStatus
    opens_at: datetime
    closes_at: datetime
    timings: MyVivaTimings
    submitted_at: datetime | None
    reopened: ReopenedInfo | None


class StudentVivaReviewers(BaseModel):
    lecturers: list[str]
    tutors: bool


class StudentVivaMicCheck(BaseModel):
    tries_left: int
    confirmed: bool
    last_transcript: str | None


class StudentVivaSubmitted(BaseModel):
    at: datetime
    questions: int
    follow_ups: int


class StudentVivaTimings(BaseModel):
    questions: int
    follow_ups_per_viva: int
    thinking_seconds: int
    answer_seconds: int
    standard_minutes: int
    longest_minutes: int


class StudentVivaOut(BaseModel):
    """GET /vivas/{id} and /vivas/current: the student's own viva (ST2 to ST5).
    Never includes scores or flags."""

    id: uuid.UUID
    state: str
    mode: Literal["voice", "text"]
    attempt: int
    assignment: VivaRefAssignment
    course: VivaCourseDetail
    closes_at: datetime
    reviewers: StudentVivaReviewers
    vertex_ai: bool
    consent: VivaConsent
    mic_check: StudentVivaMicCheck
    mic_check_sentence: str
    submitted: StudentVivaSubmitted | None
    survey_sent: bool
    timings: StudentVivaTimings


class VivaStartOut(BaseModel):
    """POST /vivas/{id}/start: the viva has started (or joined the queue in week 8)."""

    id: uuid.UUID
    state: Literal["waiting", "question_shown"]
    mode: Literal["voice", "text"]
    started_at: datetime


class VivaTabOut(BaseModel):
    """POST /vivas/{id}/attach: raw tab token sent back as X-Viva-Tab (M14)."""

    tab_token: str


BrowserEventType = Literal[
    "tab_hidden",
    "tab_visible",
    "blur",
    "focus",
    "fullscreen_exit",
    "reload",
]


class IntegrityEventIn(BaseModel):
    """One browser integrity event sent in a batch to POST /vivas/{id}/events (§11)."""

    model_config = ConfigDict(extra="forbid")

    type: BrowserEventType
    at: datetime
    turn_id: uuid.UUID | None = None
    detail: Annotated[dict[str, Any], AfterValidator(no_nul_in_json)] = Field(default_factory=dict)


class VivaEventsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    events: Annotated[list[IntegrityEventIn], Field(min_length=1, max_length=100)]


class SurveyAnswers(BaseModel):
    """Five-statement pilot fairness survey ratings (1 to 5, optional per item) (§11)."""

    model_config = ConfigDict(extra="forbid")

    q1: Annotated[int | None, Field(ge=1, le=5)] = None
    q2: Annotated[int | None, Field(ge=1, le=5)] = None
    q3: Annotated[int | None, Field(ge=1, le=5)] = None
    q4: Annotated[int | None, Field(ge=1, le=5)] = None
    q5: Annotated[int | None, Field(ge=1, le=5)] = None


class SurveyRequest(BaseModel):
    """POST /vivas/{id}/survey: optional fairness survey submitted once on ST5 (§11)."""

    model_config = ConfigDict(extra="forbid")

    answers: SurveyAnswers
    comment: Annotated[str, Field(max_length=1000), AfterValidator(no_nul)] | None = None

    @model_validator(mode="after")
    def _require_any_answer(self) -> "SurveyRequest":
        has_rating = any(
            value is not None
            for value in (
                self.answers.q1,
                self.answers.q2,
                self.answers.q3,
                self.answers.q4,
                self.answers.q5,
            )
        )
        has_comment = bool(self.comment and self.comment.strip())
        if not has_rating and not has_comment:
            raise ValueError("Provide at least one rating or a comment.")
        return self


class TurnCodeOut(BaseModel):
    """Code cited by a viva question or follow-up (guide §6.3)."""

    file_path: str
    start_line: int
    end_line: int
    snippet: str


class NextTurnOut(BaseModel):
    id: uuid.UUID
    kind: Literal["question", "follow_up"]
    index: int
    total: int
    text: str
    code: TurnCodeOut


class TurnTimingOut(BaseModel):
    thinking_seconds: int
    answer_seconds: int
    read_aloud_seconds: int
    shown_at: datetime
    answer_deadline: datetime
    seconds_left: int


class VivaQueueOut(BaseModel):
    position: int
    estimated_wait_seconds: int


class VivaNextOut(BaseModel):
    """GET /vivas/{id}/next: current or next turn with server deadlines (guide §6.3)."""

    session_id: uuid.UUID
    state: str
    turn: NextTurnOut | None
    timing: TurnTimingOut | None
    replays_left: int
    queue: VivaQueueOut | None
    paused_reason: str | None = None


class VivaAnswerOut(BaseModel):
    """POST /vivas/{id}/answers: transcribed answer for the turn (guide §6.3)."""

    turn_id: uuid.UUID
    transcript: str


# Follow-up decision (PBI-22) ----------------------------------------------------------------


class FollowUpDecision(BaseModel):
    """Strict follow_up_decision output: what to do after one answer (design section 9)."""

    model_config = ConfigDict(extra="forbid")

    action: Literal["next", "follow_up"]
    reason: Annotated[str, Field(min_length=1, max_length=500)]
    follow_up_text: Annotated[str, Field(max_length=500)] = ""
    injection_attempt: bool = False


# Scoring (PBI-23) ----------------------------------------------------------------------------


class ScoreValue(BaseModel):
    """One criterion's value and the transcript quote it is based on."""

    model_config = ConfigDict(extra="forbid")

    value: Annotated[int, Field(ge=0, le=3)]
    evidence: Annotated[str, Field(max_length=2000)] = ""


class QuestionScores(BaseModel):
    """The three rubric criteria for one question (design section 9, M15)."""

    model_config = ConfigDict(extra="forbid")

    understanding: ScoreValue
    reasoning: ScoreValue
    ownership: ScoreValue


class QuestionScoring(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: Annotated[str, Field(min_length=1, max_length=64)]
    scores: QuestionScores
    confidence: Literal["low", "medium", "high"]


class ScoringResult(BaseModel):
    """Strict scoring output: one call per viva, after the last answer."""

    model_config = ConfigDict(extra="forbid")

    questions: Annotated[list[QuestionScoring], Field(min_length=1, max_length=20)]
    overall_note: Annotated[str, Field(max_length=1000)] = ""
