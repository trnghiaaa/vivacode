import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Header, Query, UploadFile

from vivacode.api.deps import (
    READ_ERRORS,
    WRITE_ERRORS,
    AudioStorageDep,
    DbSession,
    MailerDep,
    StaffUser,
    StudentUser,
    get_app_settings,
)
from vivacode.config import Settings
from vivacode.errors import ErrorResponse
from vivacode.schemas.appeals import AppealRequest, VivaResult
from vivacode.schemas.reviews import (
    DecisionRequest,
    DecisionSaved,
    ResetVivaOut,
    ResetVivaRequest,
    ReviewScore,
    ScoreOverrideRequest,
    VivaReview,
)
from vivacode.schemas.vivas import (
    ConsentRequest,
    MicCheckConfirmOut,
    MicCheckOut,
    StudentVivaOut,
    SurveyRequest,
    VivaAnswerOut,
    VivaConsentOut,
    VivaEventsRequest,
    VivaNextOut,
    VivaQueueOut,
    VivaStartOut,
    VivaTabOut,
)
from vivacode.services import appeals as appeal_service
from vivacode.services import reviews as review_service
from vivacode.services import technical_problem as problem_service
from vivacode.services import vivas as viva_service
from vivacode.services.audio import read_audio_upload

router = APIRouter(prefix="/vivas", tags=["vivas"])


@router.get("/current", response_model=StudentVivaOut, responses=READ_ERRORS)
def get_current_viva(
    assignment: Annotated[uuid.UUID, Query()],
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> StudentVivaOut:
    """Return the signed-in student's current viva attempt for `assignment`."""
    return viva_service.get_current_viva(session, settings, user, assignment)


@router.get("/{viva_id}", response_model=StudentVivaOut, responses=READ_ERRORS)
def get_student_viva(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> StudentVivaOut:
    """Return the student's own viva for Consent through Submitted (ST2 to ST5)."""
    return viva_service.get_student_viva(session, settings, user, viva_id)


@router.post("/{viva_id}/consent", response_model=VivaConsentOut, responses=WRITE_ERRORS)
def give_consent(
    viva_id: uuid.UUID,
    payload: ConsentRequest,
    user: StudentUser,
    session: DbSession,
) -> VivaConsentOut:
    """Record consent to the consent text version shown (ST2, M9); the mic check follows.
    Refused with conflict when that version is out of date, and with
    viva_window_closed outside the viva window. Repeating it is safe."""
    return viva_service.give_consent(session, user, viva_id, payload)


@router.post(
    "/{viva_id}/decline-consent",
    response_model=VivaConsentOut,
    responses=WRITE_ERRORS,
)
def decline_consent(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    mailer: MailerDep,
) -> VivaConsentOut:
    """The student does not consent (ST2); the course lecturers are emailed.
    Repeating it is safe, and the student can still consent later while the
    window is open."""
    return viva_service.decline_consent(session, mailer, user, viva_id)


@router.post(
    "/{viva_id}/mic-check",
    response_model=MicCheckOut,
    responses=WRITE_ERRORS | {413: {"model": ErrorResponse}},
)
def mic_check(
    viva_id: uuid.UUID,
    upload: Annotated[UploadFile, File(alias="file")],
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> MicCheckOut:
    """Transcribe one mic-check clip; recordings are discarded after transcription."""
    audio, content_type, filename = read_audio_upload(upload)
    return viva_service.transcribe_mic_check(
        session,
        settings,
        user,
        viva_id,
        audio,
        filename=filename,
        content_type=content_type,
    )


@router.post(
    "/{viva_id}/mic-check/confirm",
    response_model=MicCheckConfirmOut,
    responses=WRITE_ERRORS,
)
def confirm_mic_check(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
) -> MicCheckConfirmOut:
    """Store the student's confirmation that the transcript looks correct."""
    return viva_service.confirm_mic_check(session, user, viva_id)


@router.post("/{viva_id}/attach", response_model=VivaTabOut, responses=WRITE_ERRORS)
def attach_tab(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
) -> VivaTabOut:
    """Make this tab the active one for the viva; returns a tab token for X-Viva-Tab (M14)."""
    return viva_service.attach_tab(session, user, viva_id)


@router.post("/{viva_id}/start", response_model=VivaStartOut, responses=WRITE_ERRORS)
def start_viva(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> VivaStartOut:
    """Start the viva after consent and mic check; locks assignment settings on first start."""
    return viva_service.start_viva(session, user, viva_id, tab_token=x_viva_tab)


@router.get(
    "/{viva_id}/queue",
    response_model=VivaQueueOut,
    responses=READ_ERRORS | {409: {"model": ErrorResponse}},
)
def get_queue(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> VivaQueueOut:
    """Place in the waiting queue and estimated wait (M19, guide §6.3)."""
    return viva_service.get_queue_status(session, user, viva_id, tab_token=x_viva_tab)


@router.get(
    "/{viva_id}/next",
    response_model=VivaNextOut,
    responses=READ_ERRORS | {409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def next_turn(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    settings: Annotated[Settings, Depends(get_app_settings)],
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> VivaNextOut:
    """Return the current or next turn with server deadlines (guide §6.3)."""
    return viva_service.get_next_turn(
        session,
        user,
        viva_id,
        tab_token=x_viva_tab,
        follow_up_decider=viva_service.make_follow_up_decider(settings),
    )


@router.post(
    "/{viva_id}/answers",
    response_model=VivaAnswerOut,
    responses=WRITE_ERRORS | {413: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
def submit_answer(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    audio_storage: AudioStorageDep,
    settings: Annotated[Settings, Depends(get_app_settings)],
    turn_id: Annotated[uuid.UUID, Form()],
    audio: Annotated[UploadFile, File()],
    speech_start_ms: Annotated[int | None, Form()] = None,
    pauses_ms: Annotated[str | None, Form()] = None,
    clicked_line: Annotated[int | None, Form()] = None,
    click_ms: Annotated[int | None, Form()] = None,
    saved_before_reload: Annotated[bool, Form()] = False,
    recorded_at: Annotated[datetime | None, Form()] = None,
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> VivaAnswerOut:
    """Upload and transcribe a turn's audio answer; idempotent on `turn_id`."""
    parsed_pauses = viva_service.parse_pauses_ms(pauses_ms)
    return viva_service.submit_answer(
        session,
        settings,
        audio_storage,
        user,
        viva_id,
        turn_id=turn_id,
        audio_upload=audio,
        speech_start_ms=speech_start_ms,
        pauses_ms=parsed_pauses,
        clicked_line=clicked_line,
        click_ms=click_ms,
        saved_before_reload=saved_before_reload,
        recorded_at=recorded_at,
        tab_token=x_viva_tab,
    )


@router.post("/{viva_id}/events", status_code=204, responses=WRITE_ERRORS)
def record_events(
    viva_id: uuid.UUID,
    payload: VivaEventsRequest,
    user: StudentUser,
    session: DbSession,
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> None:
    """Record a batch of browser integrity events during an open viva."""
    viva_service.record_events(session, user, viva_id, payload, tab_token=x_viva_tab)


@router.post("/{viva_id}/technical-problem", status_code=204, responses=WRITE_ERRORS)
def report_technical_problem(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    mailer: MailerDep,
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> None:
    """Report a technical problem (S18, ST4): the running viva pauses and the course's
    lecturers are emailed; staff then continue or reset it. An answer still being recorded
    is not kept. Repeating it while the viva is paused is safe and sends no second email."""
    problem_service.report_technical_problem(session, mailer, user, viva_id, tab_token=x_viva_tab)


@router.post("/{viva_id}/finish", status_code=204, responses=WRITE_ERRORS)
def finish_viva(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
    mailer: MailerDep,
    x_viva_tab: Annotated[str | None, Header(alias="X-Viva-Tab")] = None,
) -> None:
    """Submit the viva, queue scoring, and notify lecturers who opted into emails."""
    viva_service.finish_viva(session, mailer, user, viva_id, tab_token=x_viva_tab)


@router.post("/{viva_id}/survey", status_code=204, responses=WRITE_ERRORS)
def submit_survey(
    viva_id: uuid.UUID,
    payload: SurveyRequest,
    user: StudentUser,
    session: DbSession,
) -> None:
    """Submit the optional fairness survey once after finishing a viva (ST5)."""
    viva_service.submit_survey(session, user, viva_id, payload)


@router.get(
    "/{viva_id}/result",
    response_model=VivaResult,
    responses=READ_ERRORS | {409: {"model": ErrorResponse}},
)
def get_result(
    viva_id: uuid.UUID,
    user: StudentUser,
    session: DbSession,
) -> VivaResult:
    """The student's own result (S19, ST1): the decision, when it was made, and their
    appeal with its reply. Never scores, flags, the staff note or who decided. Refused
    with conflict while there is no decision, and once the attempt was reset."""
    return appeal_service.get_result(session, user, viva_id)


@router.post("/{viva_id}/appeal", response_model=VivaResult, responses=WRITE_ERRORS)
def send_appeal(
    viva_id: uuid.UUID,
    payload: AppealRequest,
    user: StudentUser,
    session: DbSession,
    mailer: MailerDep,
) -> VivaResult:
    """Send the one appeal note about the decision (S19, ST1); the course's lecturers are
    emailed. Refused with conflict without a decision, or when one was already sent."""
    return appeal_service.send_appeal(session, mailer, user, viva_id, payload)


@router.get("/{viva_id}/review", response_model=VivaReview, responses=READ_ERRORS)
def get_review(
    viva_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> VivaReview:
    """Everything the review page shows (L11): transcript with audio links,
    code, scores, flags, attempts, the decision with its `version`, and the appeal."""
    return review_service.get_review(session, user, viva_id)


@router.post("/{viva_id}/scores", response_model=ReviewScore, responses=WRITE_ERRORS)
def override_score(
    viva_id: uuid.UUID,
    payload: ScoreOverrideRequest,
    user: StaffUser,
    session: DbSession,
) -> ReviewScore:
    """Override one score of a submitted viva with a required note (M15, M16).
    The AI's score is kept; returns the score that now counts."""
    return review_service.override_score(session, user, viva_id, payload)


@router.post("/{viva_id}/decision", response_model=DecisionSaved, responses=WRITE_ERRORS)
def save_decision(
    viva_id: uuid.UUID,
    payload: DecisionRequest,
    user: StaffUser,
    session: DbSession,
    mailer: MailerDep,
) -> DecisionSaved:
    """Record or change the decision on a submitted viva (M16). Send the
    `version` from the review; an outdated one gets conflict. The student is emailed
    about the first decision and a new outcome."""
    return review_service.save_decision(session, mailer, user, viva_id, payload)


@router.post("/{viva_id}/continue", status_code=204, responses=WRITE_ERRORS)
def continue_viva(
    viva_id: uuid.UUID,
    user: StaffUser,
    session: DbSession,
) -> None:
    """Continue a paused viva with its remaining time (design §10, §12, M14, S18)."""
    review_service.continue_viva(session, user, viva_id)


@router.post("/{viva_id}/reset", response_model=ResetVivaOut, responses=WRITE_ERRORS)
def reset_viva(
    viva_id: uuid.UUID,
    payload: ResetVivaRequest,
    user: StaffUser,
    session: DbSession,
    mailer: MailerDep,
) -> ResetVivaOut:
    """Close this attempt as reset (read-only) and open a new attempt with unseen
    questions (design §5 M20, §10, §12)."""
    return review_service.reset_viva(session, mailer, user, viva_id, payload)
