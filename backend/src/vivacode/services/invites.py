"""Course invites: send, staff-invite, resend, copy link, preview, and accept (M1, P2)."""

import logging
import math
import secrets
import threading
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from vivacode.config import Settings
from vivacode.email import Mailer, templates
from vivacode.email.templates import RenderedEmail
from vivacode.errors import AppError
from vivacode.models import Course, CourseMember, EmailLog, Invite, User
from vivacode.schemas.invites import (
    AcceptInviteRequest,
    InviteCourseSummary,
    InviteLink,
    InvitePreview,
    SendInvitesRequest,
    SendInvitesResponse,
    StaffInviteRequest,
)
from vivacode.services.auth import (
    validate_display_name_error,
    verify_user_password_with_lockout,
)
from vivacode.services.courses import get_course
from vivacode.services.password_reset import hash_token
from vivacode.services.passwords import hash_password, validate_password_error

logger = logging.getLogger(__name__)

INVITE_TTL = timedelta(days=14)
INVITES_PER_COURSE_PER_HOUR = 100
INVITE_RATE_WINDOW = timedelta(hours=1)
INVITE_EMAIL_TEMPLATES: tuple[str, ...] = ("student_invite", "staff_invite")

_in_flight_lock = threading.Lock()
_in_flight_invites: dict[uuid.UUID, int] = {}


def reset_in_flight_invites() -> None:
    """Clear in-flight per-course invite reservations (for test isolation)."""
    with _in_flight_lock:
        _in_flight_invites.clear()


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _not_found() -> AppError:
    return AppError("not_found", "Not found.")


def generate_invite_token() -> tuple[str, str]:
    """Return `(raw_token, sha256_hex_digest)` for a single-use invite link."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_token(raw)


def _reserve_course_invite_quota(
    session: Session,
    course_id: uuid.UUID,
    requested_count: int,
    current_time: datetime,
    *,
    lock_course: bool = True,
    allow_partial: bool = False,
) -> int:
    """Lock the course row briefly (if requested), check 100/hour quota, and reserve slots."""
    if lock_course:
        session.execute(
            select(Course.id).where(Course.id == course_id).with_for_update()
        ).scalar_one()
    cutoff = current_time - INVITE_RATE_WINDOW
    recent_times = list(
        session.scalars(
            select(EmailLog.sent_at)
            .where(
                EmailLog.course_id == course_id,
                EmailLog.template.in_(INVITE_EMAIL_TEMPLATES),
                EmailLog.sent_at >= cutoff,
            )
            .order_by(EmailLog.sent_at.asc())
        ).all()
    )

    with _in_flight_lock:
        in_flight = _in_flight_invites.get(course_id, 0)
        available = INVITES_PER_COURSE_PER_HOUR - len(recent_times) - in_flight
        if (allow_partial and available <= 0) or (
            not allow_partial and available < requested_count
        ):
            if recent_times:
                oldest = recent_times[0]
                retry_after = max(
                    1,
                    math.ceil((oldest + INVITE_RATE_WINDOW - current_time).total_seconds()),
                )
            else:
                retry_after = 1
            session.rollback()
            raise AppError(
                "rate_limited",
                "Too many invites sent for this course. Please wait before sending more.",
                headers={"Retry-After": str(retry_after)},
            )
        granted = min(requested_count, available) if allow_partial else requested_count
        _in_flight_invites[course_id] = in_flight + granted
        return granted


def _release_in_flight(course_id: uuid.UUID, count: int = 1) -> None:
    if count <= 0:
        return
    with _in_flight_lock:
        remaining = _in_flight_invites.get(course_id, 0) - count
        if remaining <= 0:
            _in_flight_invites.pop(course_id, None)
        else:
            _in_flight_invites[course_id] = remaining


def _deliver_emails(
    session: Session,
    mailer: Mailer,
    course_id: uuid.UUID,
    pending_emails: list[tuple[uuid.UUID, str, RenderedEmail]],
) -> int:
    """Send prepared emails outside any Course lock and persist one EmailLog per send."""
    delivered = 0
    remaining = len(pending_emails)
    try:
        for invite_id, to_email, rendered in pending_emails:
            try:
                log_row = mailer.send(
                    session,
                    to=to_email,
                    email=rendered,
                    related_id=invite_id,
                    course_id=course_id,
                )
                session.commit()
                if log_row.status == "sent":
                    delivered += 1
            finally:
                remaining -= 1
                _release_in_flight(course_id, 1)
    finally:
        if remaining > 0:
            _release_in_flight(course_id, remaining)
    return delivered


def send_student_invites(
    session: Session,
    mailer: Mailer,
    actor: User,
    course_id: uuid.UUID,
    payload: SendInvitesRequest,
    *,
    now: datetime | None = None,
) -> SendInvitesResponse:
    """Create or rotate invites for students in `course_id` and email them (L3)."""
    course, _ = get_course(session, actor, course_id, "write")
    current_time = now if now is not None else _utc_now()
    target_course_id = course.id
    course_name = course.name
    inviter_name = actor.display_name
    unique_ids = list(dict.fromkeys(payload.student_ids))

    # Phase 1: Lock Course before reading invites/users so concurrent sends serialize cleanly.
    session.execute(
        select(Course.id).where(Course.id == target_course_id).with_for_update()
    ).scalar_one()

    rows = session.execute(
        select(User, CourseMember)
        .join(CourseMember, CourseMember.user_id == User.id)
        .where(
            CourseMember.course_id == target_course_id,
            CourseMember.role == "student",
            CourseMember.user_id.in_(unique_ids),
        )
        .execution_options(populate_existing=True)
    ).all()
    if len(rows) != len(unique_ids):
        session.rollback()
        raise _not_found()

    by_user_id = {user.id: (user, member) for user, member in rows}
    ordered_students = [by_user_id[uid][0] for uid in unique_ids]
    emails = [u.email for u in ordered_students]

    existing_invites = session.scalars(
        select(Invite)
        .where(
            Invite.course_id == target_course_id,
            Invite.role == "student",
            Invite.used_at.is_(None),
            Invite.email.in_(emails),
        )
        .order_by(Invite.updated_at.desc(), Invite.created_at.desc(), Invite.id.desc())
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    open_by_email: dict[str, Invite] = {}
    for inv in existing_invites:
        open_by_email.setdefault(inv.email, inv)

    targets = [
        student
        for student in ordered_students
        if student.password_hash is None or student.email in open_by_email
    ]
    if not targets:
        session.rollback()
        return SendInvitesResponse(sent=0)

    granted = _reserve_course_invite_quota(
        session,
        target_course_id,
        len(targets),
        current_time,
        lock_course=False,
        allow_partial=True,
    )
    targets = targets[:granted]
    prepared: list[tuple[Invite, str]] = []
    try:
        expires_at = current_time + INVITE_TTL
        for student in targets:
            raw_token, token_hash = generate_invite_token()
            existing = open_by_email.get(student.email)
            if existing is not None:
                existing.token_hash = token_hash
                existing.expires_at = expires_at
                existing.invited_by = actor.id
                existing.updated_at = current_time
                invite = existing
            else:
                invite = Invite(
                    course_id=target_course_id,
                    email=student.email,
                    role="student",
                    token_hash=token_hash,
                    invited_by=actor.id,
                    expires_at=expires_at,
                    created_at=current_time,
                    updated_at=current_time,
                )
                session.add(invite)
            prepared.append((invite, raw_token))
        session.flush()
        pending_emails = [
            (
                invite.id,
                invite.email,
                templates.student_invite(
                    frontend_url=mailer.frontend_url,
                    token=raw_token,
                    course_name=course_name,
                    inviter_name=inviter_name,
                ),
            )
            for invite, raw_token in prepared
        ]
        session.commit()
    except Exception:
        _release_in_flight(target_course_id, len(targets))
        raise

    # Phase 2: Send emails outside any DB lock/transaction.
    delivered = _deliver_emails(
        session,
        mailer,
        target_course_id,
        pending_emails,
    )
    logger.info("Sent student invites course_id=%s count=%d", target_course_id, delivered)
    return SendInvitesResponse(sent=delivered)


def create_staff_invite(
    session: Session,
    mailer: Mailer,
    actor: User,
    course_id: uuid.UUID,
    payload: StaffInviteRequest,
    *,
    now: datetime | None = None,
) -> SendInvitesResponse:
    """Invite a co-owner lecturer or a tutor to `course_id` by email (L3)."""
    course, _ = get_course(session, actor, course_id, "write")
    current_time = now if now is not None else _utc_now()

    target_course_id = course.id
    course_code = course.code
    course_name = course.name
    course_owner_id = course.owner_id
    inviter_name = actor.display_name

    # Phase 1: Lock Course, verify quota, re-check conflicts under lock, create/rotate Invite.
    _reserve_course_invite_quota(session, target_course_id, 1, current_time)
    try:
        existing_user = session.scalar(select(User).where(User.email == payload.email))
        if existing_user is not None:
            is_member = existing_user.id == course_owner_id or bool(
                session.scalar(
                    select(CourseMember.id).where(
                        CourseMember.course_id == target_course_id,
                        CourseMember.user_id == existing_user.id,
                    )
                )
            )
            if is_member:
                raise AppError("conflict", f"This person is already in {course_code}.")
            if existing_user.role == "student":
                raise AppError(
                    "validation_error",
                    "Invalid request.",
                    fields={"email": "This email belongs to a student account."},
                )
            if payload.role == "lecturer" and existing_user.role == "tutor":
                raise AppError(
                    "conflict",
                    "This email belongs to a tutor account and cannot be invited as a lecturer.",
                )

        existing_invite = session.scalar(
            select(Invite)
            .where(
                Invite.course_id == target_course_id,
                Invite.email == payload.email,
                Invite.role.in_(("lecturer", "tutor")),
                Invite.used_at.is_(None),
            )
            .order_by(Invite.updated_at.desc(), Invite.created_at.desc(), Invite.id.desc())
            .limit(1)
        )
        if existing_invite is not None and existing_invite.expires_at > current_time:
            raise AppError(
                "conflict",
                "An invite has already been sent for this course. Use Resend instead.",
            )

        raw_token, token_hash = generate_invite_token()
        expires_at = current_time + INVITE_TTL
        if existing_invite is not None:
            existing_invite.role = payload.role
            existing_invite.token_hash = token_hash
            existing_invite.invited_by = actor.id
            existing_invite.expires_at = expires_at
            existing_invite.updated_at = current_time
            invite = existing_invite
        else:
            invite = Invite(
                course_id=target_course_id,
                email=payload.email,
                role=payload.role,
                token_hash=token_hash,
                invited_by=actor.id,
                expires_at=expires_at,
                created_at=current_time,
                updated_at=current_time,
            )
            session.add(invite)
        session.flush()
        invite_id = invite.id
        pending_emails = [
            (
                invite_id,
                invite.email,
                templates.staff_invite(
                    frontend_url=mailer.frontend_url,
                    token=raw_token,
                    course_name=course_name,
                    inviter_name=inviter_name,
                    role=payload.role,
                ),
            )
        ]
        session.commit()
    except Exception:
        _release_in_flight(target_course_id, 1)
        raise

    # Phase 2: Send email outside any DB lock/transaction.
    delivered = _deliver_emails(
        session,
        mailer,
        target_course_id,
        pending_emails,
    )
    logger.info(
        "Sent staff invite course_id=%s invite_id=%s count=%d",
        target_course_id,
        invite_id,
        delivered,
    )
    return SendInvitesResponse(sent=delivered)


def _check_not_already_course_member(
    session: Session,
    *,
    course_id: uuid.UUID,
    course_owner_id: uuid.UUID,
    course_code: str,
    email: str,
    invite_role: str,
) -> None:
    """Reject resend/link if `email` already belongs to an active member of `course_id`."""
    existing_user = session.scalar(
        select(User).where(User.email == email).execution_options(populate_existing=True)
    )
    if existing_user is None:
        return
    if existing_user.id == course_owner_id:
        session.rollback()
        raise AppError("conflict", f"This person is already in {course_code}.")
    member = session.scalar(
        select(CourseMember)
        .where(
            CourseMember.course_id == course_id,
            CourseMember.user_id == existing_user.id,
        )
        .execution_options(populate_existing=True)
    )
    if member is None:
        return
    # Student-stub carve-out: POST /courses/{id}/members pre-creates a student CourseMember
    # and passwordless User before invite acceptance.
    if (
        invite_role == "student"
        and member.role == "student"
        and existing_user.password_hash is None
    ):
        return
    session.rollback()
    raise AppError("conflict", f"This person is already in {course_code}.")


def resend_invite(
    session: Session,
    mailer: Mailer,
    actor: User,
    invite_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> SendInvitesResponse:
    """Rotate token and expiry on an unused invite and re-send its email (L3)."""
    invite = session.get(Invite, invite_id)
    if invite is None:
        raise _not_found()
    course, _ = get_course(session, actor, invite.course_id, "write")
    if invite.used_at is not None:
        raise AppError("conflict", "This invite has already been accepted.")

    target_course_id = course.id
    course_code = course.code
    course_owner_id = course.owner_id
    course_name = course.name
    inviter_name = actor.display_name
    current_time = now if now is not None else _utc_now()
    _reserve_course_invite_quota(session, target_course_id, 1, current_time)
    try:
        locked_invite = session.execute(
            select(Invite)
            .where(Invite.id == invite_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if locked_invite is None:
            session.rollback()
            raise _not_found()
        if locked_invite.used_at is not None:
            session.rollback()
            raise AppError("conflict", "This invite has already been accepted.")

        _check_not_already_course_member(
            session,
            course_id=target_course_id,
            course_owner_id=course_owner_id,
            course_code=course_code,
            email=locked_invite.email,
            invite_role=locked_invite.role,
        )

        raw_token, token_hash = generate_invite_token()
        locked_invite.token_hash = token_hash
        locked_invite.expires_at = current_time + INVITE_TTL
        locked_invite.invited_by = actor.id
        locked_invite.updated_at = current_time

        rendered = (
            templates.student_invite(
                frontend_url=mailer.frontend_url,
                token=raw_token,
                course_name=course_name,
                inviter_name=inviter_name,
            )
            if locked_invite.role == "student"
            else templates.staff_invite(
                frontend_url=mailer.frontend_url,
                token=raw_token,
                course_name=course_name,
                inviter_name=inviter_name,
                role=locked_invite.role,
            )
        )
        pending_emails = [(locked_invite.id, locked_invite.email, rendered)]
        session.commit()
    except Exception:
        _release_in_flight(target_course_id, 1)
        raise

    delivered = _deliver_emails(
        session,
        mailer,
        target_course_id,
        pending_emails,
    )
    logger.info(
        "Resent invite course_id=%s invite_id=%s count=%d",
        target_course_id,
        invite_id,
        delivered,
    )
    return SendInvitesResponse(sent=delivered)


def create_invite_link(
    session: Session,
    settings: Settings,
    actor: User,
    invite_id: uuid.UUID,
    *,
    now: datetime | None = None,
) -> InviteLink:
    """Issue a fresh single-use link to copy, invalidating the earlier link (L3)."""
    invite = session.get(Invite, invite_id)
    if invite is None:
        raise _not_found()
    course, _ = get_course(session, actor, invite.course_id, "write")
    target_course_id = course.id
    course_code = course.code
    course_owner_id = course.owner_id

    locked_invite = session.execute(
        select(Invite)
        .where(Invite.id == invite_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ).scalar_one_or_none()
    if locked_invite is None:
        session.rollback()
        raise _not_found()
    if locked_invite.used_at is not None:
        session.rollback()
        raise AppError("conflict", "This invite has already been accepted.")

    _check_not_already_course_member(
        session,
        course_id=target_course_id,
        course_owner_id=course_owner_id,
        course_code=course_code,
        email=locked_invite.email,
        invite_role=locked_invite.role,
    )

    current_time = now if now is not None else _utc_now()
    raw_token, token_hash = generate_invite_token()
    locked_invite.token_hash = token_hash
    locked_invite.expires_at = current_time + INVITE_TTL
    locked_invite.invited_by = actor.id
    locked_invite.updated_at = current_time
    expires_at = locked_invite.expires_at
    session.commit()

    base = settings.frontend_url.rstrip("/")
    logger.info("Issued invite link invite_id=%s", invite_id)
    return InviteLink(url=f"{base}/invite/{raw_token}", expires_at=expires_at)


def get_invite_preview(
    session: Session,
    token: str,
    *,
    now: datetime | None = None,
) -> InvitePreview:
    """Return public invite metadata for Accept invite (P2), or 404 if unknown."""
    invite = session.scalar(select(Invite).where(Invite.token_hash == hash_token(token)))
    if invite is None:
        raise _not_found()
    course = session.get(Course, invite.course_id)
    if course is None:
        raise _not_found()

    current_time = now if now is not None else _utc_now()
    if invite.used_at is not None:
        status = "used"
    elif invite.expires_at <= current_time:
        status = "expired"
    else:
        status = "open"

    inviter = session.get(User, invite.invited_by) if invite.invited_by is not None else None
    if status == "open":
        existing_user = session.scalar(select(User).where(User.email == invite.email))
        preview_email = invite.email
        has_account = existing_user is not None and existing_user.password_hash is not None
    else:
        preview_email = ""
        has_account = False

    return InvitePreview(
        email=preview_email,
        role=invite.role,  # type: ignore[arg-type]
        status=status,
        has_account=has_account,
        course=InviteCourseSummary(id=course.id, code=course.code, name=course.name),
        inviter_name=inviter.display_name if inviter is not None else None,
    )


def _check_role_compatibility(invite_role: str, user_role: str) -> None:
    if invite_role == "student" and user_role != "student":
        raise AppError("conflict", "This invite is for a student account.")
    if invite_role in ("lecturer", "tutor") and user_role == "student":
        raise AppError("conflict", "This invite is for a staff account.")
    if invite_role == "lecturer" and user_role == "tutor":
        raise AppError("conflict", "This invite is for a lecturer account.")


def _ensure_course_membership(
    session: Session,
    *,
    course_id: uuid.UUID,
    user_id: uuid.UUID,
    role: str,
) -> None:
    existing_member = session.scalar(
        select(CourseMember).where(
            CourseMember.course_id == course_id,
            CourseMember.user_id == user_id,
        )
    )
    if existing_member is not None:
        if existing_member.role != role:
            session.rollback()
            raise AppError(
                "conflict",
                "This account already has a different role in this course.",
            )
        return
    try:
        with session.begin_nested():
            session.add(CourseMember(course_id=course_id, user_id=user_id, role=role))
            session.flush()
    except IntegrityError as exc:
        raced_member = session.scalar(
            select(CourseMember).where(
                CourseMember.course_id == course_id,
                CourseMember.user_id == user_id,
            )
        )
        if raced_member is not None and raced_member.role != role:
            session.rollback()
            raise AppError(
                "conflict",
                "This account already has a different role in this course.",
            ) from exc


def _finalize_invite_usage(
    session: Session,
    invite: Invite,
    user: User,
    current_time: datetime,
) -> tuple[str, str | None, str | None]:
    """Mark `invite` (and any sibling unused invites in the course) used and read notify target."""
    invite.used_at = current_time
    invite.accepted_user_id = user.id
    invite.updated_at = current_time

    session.execute(
        update(Invite)
        .where(
            Invite.course_id == invite.course_id,
            Invite.email == invite.email,
            Invite.id != invite.id,
            Invite.used_at.is_(None),
        )
        .values(used_at=current_time, accepted_user_id=user.id, updated_at=current_time)
    )

    course = session.get(Course, invite.course_id)
    assert course is not None
    recipient: User | None = (
        session.get(User, invite.invited_by) if invite.invited_by is not None else None
    )
    if recipient is None:
        recipient = session.get(User, course.owner_id)

    notify_email: str | None = None
    notify_name: str | None = None
    if recipient is not None:
        prefs = recipient.notification_prefs or {}
        if prefs.get("invite_accepted", True):
            notify_email = recipient.email
            notify_name = recipient.display_name

    return course.name, notify_email, notify_name


def accept_invite(
    session: Session,
    mailer: Mailer,
    token: str,
    payload: AcceptInviteRequest,
    *,
    now: datetime | None = None,
) -> User:
    """Accept an invite for a new or existing account without holding DB locks across Argon2."""
    current_time = now if now is not None else _utc_now()
    invite = session.scalar(select(Invite).where(Invite.token_hash == hash_token(token)))
    if invite is None:
        raise _not_found()
    if invite.used_at is not None or invite.expires_at <= current_time:
        raise AppError("conflict", "This invite link has expired or was already used.")

    invite_id = invite.id
    course_id = invite.course_id
    invite_email = invite.email
    invite_role = invite.role
    existing_user = session.scalar(select(User).where(User.email == invite_email))

    if existing_user is not None and existing_user.password_hash is not None:
        _check_role_compatibility(invite_role, existing_user.role)
        stored_hash = verify_user_password_with_lockout(
            session,
            existing_user.id,
            payload.password,
            action_label="Invite accept",
            now=current_time,
        )

        # Phase 3: Re-lock invite and user atomically.
        locked_invite = session.execute(
            select(Invite)
            .where(Invite.id == invite_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if (
            locked_invite is None
            or locked_invite.used_at is not None
            or locked_invite.expires_at <= current_time
        ):
            session.rollback()
            raise AppError("conflict", "This invite link has expired or was already used.")

        user = session.execute(
            select(User)
            .where(User.id == existing_user.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if user is None or user.password_hash != stored_hash:
            session.rollback()
            raise AppError("unauthenticated", "That password does not match this account.")

        user.failed_logins = 0
        user.locked_until = None
        user.last_login_at = current_time
        if user.email_verified_at is None:
            user.email_verified_at = current_time

        _ensure_course_membership(
            session,
            course_id=course_id,
            user_id=user.id,
            role=invite_role,
        )
        course_name, notify_email, notify_name = _finalize_invite_usage(
            session,
            locked_invite,
            user,
            current_time,
        )
        joined_name = user.display_name
        session.commit()
    else:
        fields: dict[str, str] = {}
        clean_name = (payload.display_name or "").strip()
        name_err = validate_display_name_error(payload.display_name)
        if name_err is not None:
            fields["display_name"] = name_err
        pw_err = validate_password_error(payload.password)
        if pw_err is not None:
            fields["password"] = pw_err
        if fields:
            raise AppError("validation_error", "Invalid invite details.", fields=fields)

        # Phase 2: Release DB connection/transaction before Argon2 runs.
        session.rollback()
        pw_hash = hash_password(payload.password)

        # Phase 3: Re-lock invite and user atomically.
        locked_invite = session.execute(
            select(Invite)
            .where(Invite.id == invite_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if (
            locked_invite is None
            or locked_invite.used_at is not None
            or locked_invite.expires_at <= current_time
        ):
            session.rollback()
            raise AppError("conflict", "This invite link has expired or was already used.")

        user = session.execute(
            select(User)
            .where(User.email == invite_email)
            .with_for_update()
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()

        if user is not None:
            if user.password_hash is not None:
                session.rollback()
                raise AppError(
                    "conflict",
                    "An account with this email already exists. Reload this page to sign in.",
                )
            _check_role_compatibility(invite_role, user.role)
            user.display_name = clean_name
            user.password_hash = pw_hash
            user.failed_logins = 0
            user.locked_until = None
            user.email_verified_at = current_time
            user.last_login_at = current_time
        else:
            user = User(
                email=invite_email,
                password_hash=pw_hash,
                role=invite_role,
                display_name=clean_name,
                email_verified_at=current_time,
                last_login_at=current_time,
            )
            try:
                with session.begin_nested():
                    session.add(user)
                    session.flush()
            except IntegrityError as exc:
                session.rollback()
                raise AppError(
                    "conflict",
                    "An account with this email already exists. Reload this page to sign in.",
                ) from exc

        _ensure_course_membership(
            session,
            course_id=course_id,
            user_id=user.id,
            role=invite_role,
        )
        course_name, notify_email, notify_name = _finalize_invite_usage(
            session,
            locked_invite,
            user,
            current_time,
        )
        joined_name = user.display_name
        session.commit()

    # Phase 4: Send invite_accepted notification email outside all DB locks.
    if notify_email is not None and notify_name is not None:
        mailer.send(
            session,
            to=notify_email,
            email=templates.invite_accepted(
                frontend_url=mailer.frontend_url,
                recipient_name=notify_name,
                joined_name=joined_name,
                course_name=course_name,
                course_id=str(course_id),
            ),
            related_id=invite_id,
            course_id=course_id,
        )
        session.commit()

    logger.info("Accepted invite invite_id=%s user_id=%s", invite_id, user.id)
    return user
