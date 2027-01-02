"""Email text for each email in design section 5, "Emails the system sends".

Each function returns the subject, a plain-text body and an HTML body. Every
email ends with a link to the privacy notice (P4). Names and course titles come
from users, so the HTML version escapes them.

Week 5 has the emails sign-in needs: password reset, the two invites and
"invite accepted"; week 6 adds "student declined consent", week 7 "vivas
are open", week 10 "AI usage warning", "decision ready" and "appeal sent", and
week 11 "technical problem reported".
The owner of each later email adds its function here and its name to
`EMAIL_TEMPLATES` in `models/ops.py`.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape

INVITE_VALID_DAYS = 14
RESET_VALID_MINUTES = 60
# Vietnam time (UTC+7, no daylight saving), as the pages show it.
VIETNAM_TIME = timezone(timedelta(hours=7))


@dataclass(frozen=True)
class RenderedEmail:
    template: str
    subject: str
    text: str
    html: str


def _base(frontend_url: str) -> str:
    return frontend_url.rstrip("/")


def _render(
    *,
    template: str,
    frontend_url: str,
    subject: str,
    greeting: str,
    paragraphs: list[str],
    button_label: str | None = None,
    button_url: str | None = None,
    after_button: list[str] | None = None,
) -> RenderedEmail:
    privacy_url = f"{_base(frontend_url)}/privacy"
    after = after_button or []

    text_parts = [greeting, *paragraphs]
    if button_url:
        text_parts.append(f"{button_label}: {button_url}")
    text_parts.extend(after)
    text_parts.append(f"VivaCode. How we use your data: {privacy_url}")
    text = "\n\n".join(text_parts) + "\n"

    html_parts = [f"<p>{escape(greeting)}</p>"]
    html_parts.extend(f"<p>{escape(p)}</p>" for p in paragraphs)
    if button_url:
        html_parts.append(
            f'<p><a href="{escape(button_url, quote=True)}" '
            'style="display:inline-block;padding:10px 16px;border-radius:6px;'
            'background:#1f4fd1;color:#ffffff;text-decoration:none;font-weight:600">'
            f"{escape(button_label or '')}</a></p>"
            f'<p style="font-size:13px;color:#555555">Or copy this link: '
            f"{escape(button_url)}</p>"
        )
    html_parts.extend(f"<p>{escape(p)}</p>" for p in after)
    html_parts.append(
        '<hr style="border:none;border-top:1px solid #dddddd">'
        f'<p style="font-size:13px;color:#555555">VivaCode. '
        f'<a href="{escape(privacy_url, quote=True)}">How we use your data</a></p>'
    )
    html = (
        '<!doctype html><html><body style="font-family:Arial,Helvetica,sans-serif;'
        'font-size:15px;line-height:1.5;color:#1a1a1a;max-width:560px">'
        + "".join(html_parts)
        + "</body></html>"
    )
    return RenderedEmail(template=template, subject=subject, text=text, html=html)


def password_reset(*, frontend_url: str, display_name: str, token: str) -> RenderedEmail:
    """P3: link to choose a new password. Valid for 1 hour, single use."""
    url = f"{_base(frontend_url)}/reset-password?token={token}"
    return _render(
        template="password_reset",
        frontend_url=frontend_url,
        subject="Reset your VivaCode password",
        greeting=f"Hello {display_name},",
        paragraphs=[
            "Someone asked to reset the password for your VivaCode account. "
            f"The link works once, for {RESET_VALID_MINUTES} minutes.",
        ],
        button_label="Choose a new password",
        button_url=url,
        after_button=[
            "If you did not ask for this, ignore this email. Your password stays the same.",
        ],
    )


def student_invite(
    *,
    frontend_url: str,
    token: str,
    course_name: str,
    inviter_name: str | None,
) -> RenderedEmail:
    """M1: a lecturer invites a student to a course (P2)."""
    url = f"{_base(frontend_url)}/invite/{token}"
    who = inviter_name or "Your lecturer"
    return _render(
        template="student_invite",
        frontend_url=frontend_url,
        subject=f"Join {course_name} on VivaCode",
        greeting="Hello,",
        paragraphs=[
            f"{who} invited you to {course_name} on VivaCode, where you will take a "
            "short spoken viva about the code you wrote for your team project.",
            f"The link works once and expires in {INVITE_VALID_DAYS} days.",
        ],
        button_label="Accept the invite",
        button_url=url,
        after_button=["If you were not expecting this, you can ignore this email."],
    )


def staff_invite(
    *,
    frontend_url: str,
    token: str,
    course_name: str,
    inviter_name: str | None,
    role: str,
) -> RenderedEmail:
    """M1: a lecturer invites a tutor or another lecturer to a course (P2)."""
    url = f"{_base(frontend_url)}/invite/{token}"
    who = inviter_name or "A lecturer"
    article = "an" if role[:1].lower() in "aeiou" else "a"
    return _render(
        template="staff_invite",
        frontend_url=frontend_url,
        subject=f"Help run {course_name} on VivaCode",
        greeting="Hello,",
        paragraphs=[
            f"{who} invited you to join {course_name} on VivaCode as {article} {role}.",
            f"The link works once and expires in {INVITE_VALID_DAYS} days.",
        ],
        button_label="Accept the invite",
        button_url=url,
        after_button=["If you were not expecting this, you can ignore this email."],
    )


def invite_accepted(
    *,
    frontend_url: str,
    recipient_name: str,
    joined_name: str,
    course_name: str,
    course_id: str,
) -> RenderedEmail:
    """M1: tells the lecturer someone joined; sent only if switched on in L13."""
    url = f"{_base(frontend_url)}/courses/{course_id}/people"
    return _render(
        template="invite_accepted",
        frontend_url=frontend_url,
        subject=f"{joined_name} joined {course_name}",
        greeting=f"Hello {recipient_name},",
        paragraphs=[f"{joined_name} accepted your invite and joined {course_name}."],
        button_label="Open People and invites",
        button_url=url,
        after_button=["You can turn these emails off in Account."],
    )


def consent_declined(
    *,
    frontend_url: str,
    recipient_name: str,
    student_name: str,
    assignment_title: str,
    assignment_id: str,
    course_name: str,
) -> RenderedEmail:
    """M9: a student chose "I do not consent" on ST2; sent to the course lecturers."""
    url = f"{_base(frontend_url)}/assignments/{assignment_id}/vivas"
    return _render(
        template="consent_declined",
        frontend_url=frontend_url,
        subject=f"{student_name} did not consent to the viva for {assignment_title}",
        greeting=f"Hello {recipient_name},",
        paragraphs=[
            f"{student_name} chose not to consent to the recorded viva for "
            f"{assignment_title} in {course_name}.",
            "They can still consent while the viva window is open. If they don't, "
            "please arrange an in-person viva with them.",
        ],
        button_label="Open the vivas list",
        button_url=url,
    )


def _vietnam_time(value: datetime) -> str:
    return value.astimezone(VIETNAM_TIME).strftime("%d %b %Y, %H:%M") + " (Vietnam time)"


def vivas_open(
    *,
    frontend_url: str,
    student_name: str,
    assignment_title: str,
    course_name: str,
    viva_opens_at: datetime,
    viva_closes_at: datetime,
) -> RenderedEmail:
    """M8: the lecturer opened the student's viva (Open vivas on L5)."""
    url = f"{_base(frontend_url)}/home"
    return _render(
        template="vivas_open",
        frontend_url=frontend_url,
        subject=f"Your viva for {assignment_title} is open",
        greeting=f"Hello {student_name},",
        paragraphs=[
            f"Your spoken viva for {assignment_title} in {course_name} is ready. "
            "It asks about the code you wrote for your team project.",
            f"You can take it from {_vietnam_time(viva_opens_at)} "
            f"until {_vietnam_time(viva_closes_at)}.",
            "Take it somewhere quiet, on a computer with a microphone.",
        ],
        button_label="Open VivaCode",
        button_url=url,
    )


def viva_submitted(
    *,
    frontend_url: str,
    recipient_name: str,
    student_name: str,
    assignment_title: str,
    viva_id: str,
    course_name: str,
) -> RenderedEmail:
    """M10: a student finished their viva; sent to lecturers with viva_submitted enabled."""
    url = f"{_base(frontend_url)}/vivas/{viva_id}/review"
    return _render(
        template="viva_submitted",
        frontend_url=frontend_url,
        subject=f"{student_name} submitted the viva for {assignment_title}",
        greeting=f"Hello {recipient_name},",
        paragraphs=[
            f"{student_name} finished and submitted their viva for {assignment_title} "
            f"in {course_name}.",
            "Scoring has been queued and the viva will be ready to review shortly.",
        ],
        button_label="Open viva review",
        button_url=url,
        after_button=["You can turn these emails off in Account."],
    )


def viva_reopened(
    *,
    frontend_url: str,
    student_name: str,
    assignment_title: str,
    course_name: str,
    closes_at: datetime,
) -> RenderedEmail:
    """M20: staff reset the student's viva and the new attempt is open.

    Never includes `reset_reason`, `reset_by`, or `reset_type`.
    """
    url = f"{_base(frontend_url)}/home"
    return _render(
        template="viva_reopened",
        frontend_url=frontend_url,
        subject=f"Your viva for {assignment_title} has been reopened",
        greeting=f"Hello {student_name},",
        paragraphs=[
            f"Your spoken viva for {assignment_title} in {course_name} has been reopened "
            "with a new set of questions about the code you wrote.",
            f"You can take it until {_vietnam_time(closes_at)}.",
            "Take it somewhere quiet, on a computer with a microphone.",
        ],
        button_label="Open VivaCode",
        button_url=url,
    )


def decision_ready(
    *,
    frontend_url: str,
    student_name: str,
    assignment_title: str,
    course_name: str,
    changed: bool,
) -> RenderedEmail:
    """S19: the first decision on the student's viva, or a new outcome.

    Never says what was decided, by whom, or anything from the review: the student reads
    the decision on Student home, after signing in.
    """
    return _render(
        template="decision_ready",
        frontend_url=frontend_url,
        subject=(
            f"The decision on your viva for {assignment_title} has changed"
            if changed
            else f"The decision on your viva for {assignment_title} is ready"
        ),
        greeting=f"Hello {student_name},",
        paragraphs=[
            f"The decision on your viva for {assignment_title} in {course_name} has changed."
            if changed
            else f"Your viva for {assignment_title} in {course_name} has been reviewed.",
            "Sign in to VivaCode to see the decision.",
        ],
        button_label="Open VivaCode",
        button_url=f"{_base(frontend_url)}/home",
    )


def appeal_sent(
    *,
    frontend_url: str,
    recipient_name: str,
    student_name: str,
    assignment_title: str,
    course_name: str,
    viva_id: str,
) -> RenderedEmail:
    """S19: a student appealed the decision; sent to the owner and co-owners.

    Never includes the note: it is only shown on Viva review.
    """
    return _render(
        template="appeal_sent",
        frontend_url=frontend_url,
        subject=f"{student_name} sent an appeal for {assignment_title}",
        greeting=f"Hello {recipient_name},",
        paragraphs=[
            f"{student_name} sent an appeal note about the decision on their viva for "
            f"{assignment_title} in {course_name}.",
            "Any lecturer or tutor of the course can read it and reply once on the review page.",
        ],
        button_label="Open viva review",
        button_url=f"{_base(frontend_url)}/vivas/{viva_id}/review",
    )


def technical_problem(
    *,
    frontend_url: str,
    recipient_name: str,
    student_name: str,
    assignment_title: str,
    course_name: str,
    viva_id: str,
    question: int,
    act_before: datetime,
) -> RenderedEmail:
    """S18: a student reported a technical problem, which paused their viva; sent to the
    owner and co-owners."""
    return _render(
        template="technical_problem",
        frontend_url=frontend_url,
        subject=f"{student_name}'s viva for {assignment_title} is paused: technical problem",
        greeting=f"Hello {recipient_name},",
        paragraphs=[
            f"{student_name} reported a technical problem at question {question} of their viva "
            f"for {assignment_title} in {course_name}. The viva is paused.",
            "Any lecturer or tutor of the course can continue it, with the time that was left, "
            "or reset it. The report does not count against the student.",
            f"Please do this before {_vietnam_time(act_before)}. After that, the viva is "
            "submitted with the answers it has.",
        ],
        button_label="Open viva review",
        button_url=f"{_base(frontend_url)}/vivas/{viva_id}/review",
    )


def ai_usage_warning(
    *,
    frontend_url: str,
    recipient_name: str,
    model: str,
    provider: str,
    percent: int,
    limit: str,
    amount: str,
    resets_at: datetime,
) -> RenderedEmail:
    """S9: an AI model reached 80% of a daily limit; sent to every lecturer.

    Every lecturer gets the same numbers, so it never names a course or a student.
    `limit` is "request", "token" or "audio"; `amount` is "6.9 of 8 hours".
    """
    url = f"{_base(frontend_url)}/usage"
    lead = f"{model} ({provider}) has used {percent}% of today's {limit} limit"
    return _render(
        template="ai_usage_warning",
        frontend_url=frontend_url,
        subject=lead,
        greeting=f"Hello {recipient_name},",
        paragraphs=[
            f"{lead}: {amount}.",
            f"At 100%, {provider} can refuse more requests until the limit resets on "
            f"{_vietnam_time(resets_at)}.",
        ],
        button_label="Open AI usage",
        button_url=url,
        after_button=["You get this email at most once a day for each AI model."],
    )
