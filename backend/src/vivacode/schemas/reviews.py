"""Viva review shapes for staff: the Vivas list (L10) and Viva review (L11)."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from vivacode.schemas.common import no_nul

VivaRowStatus = Literal[
    "not_started",
    "waiting",
    "in_progress",
    "interrupted",
    "paused",
    "submitted",
    "reviewed",
    "expired",
    "declined",
    "cancelled",
]
DecisionOutcome = Literal["accept", "needs_follow_up", "concern"]
Criterion = Literal["understanding", "reasoning", "ownership"]
PausedReason = Literal["interruptions", "technical_problem"]


# A reviewer's note: optional on a decision, required on a score override.
Note = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=2000), AfterValidator(no_nul)
]
RequiredNote = Annotated[Note, StringConstraints(min_length=1)]
ResetType = Literal["technical", "second_chance"]
ResetNote = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=500),
    AfterValidator(no_nul),
]


def _require_timezone(value: datetime | None) -> datetime | None:
    if value is not None and value.tzinfo is None:
        raise ValueError("Must include a timezone.")
    return value


AwareDatetime = Annotated[datetime, AfterValidator(_require_timezone)]


class StudentRef(BaseModel):
    id: uuid.UUID
    name: str


class Averages(BaseModel):
    """Average of the question scores per criterion, 0 to 3 (M15)."""

    understanding: float
    reasoning: float
    ownership: float


class FlagCounts(BaseModel):
    review: int
    info: int


class Paused(BaseModel):
    """Why a paused viva stopped, and at which question."""

    reason: PausedReason
    question: int


class TechnicalProblem(BaseModel):
    """One report of a technical problem (S18): information for staff, never a flag."""

    question: int
    # Seconds after the viva started.
    at_seconds: float
    # The time left on the open question; null when none was open.
    seconds_left: int | None
    # From the report until the student was back; null until then.
    paused_seconds: int | None


class VivaRow(BaseModel):
    """One student's viva on the Vivas list (L10): their latest attempt."""

    # The viva session; null for a student whose viva has not been opened.
    id: uuid.UUID | None
    student: StudentRef
    team: str | None
    status: VivaRowStatus
    # 1 for a first viva; 2 and up after a reset (M20).
    attempt: int
    started_at: datetime | None
    duration_seconds: int | None
    # Null until the viva is scored (M15). Leaves out questions with no score yet.
    averages: Averages | None
    flags: FlagCounts
    decision: DecisionOutcome | None
    # The student appealed the decision and nobody has replied yet (S19).
    appeal_waiting: bool
    paused: Paused | None
    can_reset: bool
    can_continue: bool


class LiveCounts(BaseModel):
    in_progress: int
    waiting: int
    paused: int


class VivaList(BaseModel):
    """GET /assignments/{id}/vivas: every student's viva and the live counts."""

    items: list[VivaRow]
    live: LiveCounts


class Override(BaseModel):
    by: str
    note: str
    at: datetime


class ReviewScore(BaseModel):
    """One criterion's score for one question (M15), with the AI's evidence and any override."""

    # The score row that counts. Send it back as `based_on_id` with an override.
    id: uuid.UUID
    criterion: Criterion
    # The score that counts, 0 to 3: the override if there is one, else the AI's.
    score: int
    ai_score: int
    # The rubric's wording for `score`, or why the AI gave none.
    level_text: str
    # The AI's confidence; null when it gave no score for the question (`ai_score` is
    # then a 0 that means nothing, and counts in no average until a person scores it).
    confidence: Literal["low", "medium", "high"] | None
    # The quoted transcript words; null when the AI gave none (needs a human check).
    quote: str | None
    overridden: Override | None


class ReviewTurn(BaseModel):
    """One spoken (or typed) answer: to the question, or to a follow-up (M12)."""

    id: uuid.UUID
    kind: Literal["answer", "follow_up"]
    # The follow-up's question; null for the main answer.
    question: str | None
    # Where the answer starts in the viva, and how long it is.
    offset_seconds: float
    audio_seconds: float
    # GET /turns/{id}/audio; null without a recording (no answer, or text mode).
    audio_url: str | None
    transcript: str
    not_accurate: bool


class ReviewCode(BaseModel):
    path: str
    first_line: int
    text: str


class ReviewQuestion(BaseModel):
    # 1 for the first question asked.
    index: int
    type: Literal["explain", "why", "what_if", "trace"]
    text: str
    file_path: str
    start_line: int
    end_line: int
    code: ReviewCode
    turns: list[ReviewTurn]
    scores: list[ReviewScore]


class ReviewFlag(BaseModel):
    """A viva flag (M14) or an analysis flag (M4), linked to its moment when it has one."""

    id: uuid.UUID
    kind: Literal["review", "info"]
    title: str
    description: str
    question: int | None
    at_seconds: float | None
    # Whether staff marked it "not useful" (PATCH /flags/{id}). Null for an
    # analysis flag, which can't be marked.
    not_useful: bool | None


class AssignmentRef(BaseModel):
    id: uuid.UUID
    title: str


class CourseCodeRef(BaseModel):
    id: uuid.UUID
    code: str


class ResetInfo(BaseModel):
    type: Literal["technical", "second_chance"]
    note: str
    by: str


class Attempt(BaseModel):
    id: uuid.UUID
    number: int
    started_at: datetime | None
    # Set on an attempt that was reset, saying why (M20).
    reset: ResetInfo | None


class DecisionOut(BaseModel):
    value: DecisionOutcome
    note: str
    by: str
    at: datetime


class AppealReply(BaseModel):
    text: str
    by: str
    at: datetime


class ReviewAppeal(BaseModel):
    """The student's appeal (S19), with the reply once someone has sent it."""

    # For POST /appeals/{id}/reply.
    id: uuid.UUID
    text: str
    sent_at: datetime
    reply: AppealReply | None


class Position(BaseModel):
    """This viva's place in the assignment's list, for Previous and Next viva."""

    index: int
    total: int
    previous_id: uuid.UUID | None
    next_id: uuid.UUID | None


class VivaReview(BaseModel):
    """GET /vivas/{id}/review: everything the review page (L11) shows."""

    id: uuid.UUID
    student: StudentRef
    team: str | None
    assignment: AssignmentRef
    course: CourseCodeRef
    status: VivaRowStatus
    mode: Literal["voice", "text"]
    started_at: datetime | None
    duration_seconds: int | None
    averages: Averages | None
    questions: list[ReviewQuestion]
    flags: list[ReviewFlag]
    # Every attempt of this student's viva, newest first.
    attempts: list[Attempt]
    decision: DecisionOut | None
    # Send it back with a decision; an outdated one gets conflict.
    version: int
    appeal: ReviewAppeal | None
    paused: Paused | None
    # Every report in this attempt, also after Continue.
    technical_problems: list[TechnicalProblem]
    can_reset: bool
    can_continue: bool
    position: Position


class DecisionRequest(BaseModel):
    """POST /vivas/{id}/decision: the decision, a note, and the `version` from
    the review it was based on."""

    model_config = ConfigDict(extra="forbid")

    decision: DecisionOutcome
    note: Note = ""
    version: Annotated[int, Field(ge=0)]


class ScoreOverrideRequest(BaseModel):
    """POST /vivas/{id}/scores: a human score for one criterion of one question,
    with a required note. `question` is the question's `index` on the review, and
    `based_on_id` the `id` of the score the reviewer saw; an outdated one gets conflict."""

    model_config = ConfigDict(extra="forbid")

    question: Annotated[int, Field(ge=1)]
    criterion: Criterion
    score: Annotated[int, Field(ge=0, le=3)]
    note: RequiredNote
    based_on_id: uuid.UUID


class DecisionSaved(BaseModel):
    decision: DecisionOut
    # The new version, for a later change.
    version: int


class TurnChange(BaseModel):
    """PATCH /turns/{id}: mark a transcript "not accurate", or clear the mark."""

    model_config = ConfigDict(extra="forbid")

    not_accurate: bool


class TurnOut(BaseModel):
    id: uuid.UUID
    not_accurate: bool


class FlagChange(BaseModel):
    """PATCH /flags/{id}: mark a flag "not useful", or clear the mark."""

    model_config = ConfigDict(extra="forbid")

    not_useful: bool


class FlagOut(BaseModel):
    id: uuid.UUID
    not_useful: bool


class ResetVivaRequest(BaseModel):
    """POST /vivas/{id}/reset: close this attempt and open a new one (M20)."""

    model_config = ConfigDict(extra="forbid")

    type: ResetType
    note: ResetNote
    closes_at: AwareDatetime | None = None


class ResetVivaOut(BaseModel):
    """Result of POST /vivas/{id}/reset: the new attempt, its close time, and whether
    unseen questions still need to be selected and approved on L9 before opening."""

    id: uuid.UUID
    attempt: int
    closes_at: datetime
    needs_questions: bool
