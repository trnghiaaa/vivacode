"""PBI-86: names, emails, and secrets never reach the AI provider and redacted
snippets still pass M7 line-reference validation."""

from decimal import Decimal

from sqlalchemy.orm import Session
from tests.factories import (
    add_course_member,
    add_team_member,
    create_assignment,
    create_course,
    create_function_unit,
    create_git_alias,
    create_repository,
    create_repository_file,
    create_team,
    create_user,
)

from vivacode.ai.fake import FakeProvider
from vivacode.ai.prompts import load_prompt
from vivacode.ai.router import LLMRouter
from vivacode.analysis.blame import encode_line_emails
from vivacode.config import Settings
from vivacode.models import HotSpot
from vivacode.questions.generator import generate_question_pool
from vivacode.services import questions as questions_service


def test_question_generation_redacts_names_emails_and_secrets_and_validates(
    db_session: Session,
    test_settings: Settings,
) -> None:
    lecturer = create_user(db_session, role="lecturer", password=None)
    course = create_course(db_session, owner=lecturer)
    assignment = create_assignment(db_session, course=course)
    student = create_user(
        db_session,
        role="student",
        display_name="Minh Tran",
        email="minh.tran@example.edu",
        password=None,
    )
    add_course_member(db_session, course=course, user=student, role="student")
    team = create_team(db_session, assignment=assignment)
    add_team_member(db_session, team=team, user=student)
    repository = create_repository(db_session, team=team, status="analysed")
    create_git_alias(
        db_session,
        team=team,
        user=student,
        git_email=student.email,
        git_name="An Nguyen",
    )

    source = (
        "# Written by An Nguyen / Minh Tran <minh.tran@example.edu>\n"
        'API_KEY = "AIzaSyDemoSecretKey123456789012345"\n'
        'TOKEN = "ghp_realsecret123456"\n'
        "def process_order(order):\n"
        "    return order.total\n"
    )
    create_repository_file(
        db_session,
        repository=repository,
        file_path="src/orders.py",
        language="python",
        line_count=5,
        content=source,
        line_emails=encode_line_emails([student.email] * 5),
    )
    unit = create_function_unit(
        db_session,
        repository=repository,
        file_path="src/orders.py",
        language="python",
        name="process_order",
        start_line=1,
        end_line=5,
    )
    db_session.add(
        HotSpot(
            function_id=unit.id,
            user_id=student.id,
            score=Decimal("0.900"),
            rank=1,
            signals={"ownership": 1.0},
        )
    )
    db_session.commit()

    sources = questions_service.student_sources(db_session, assignment.id, student.id)
    assert sources is not None and sources.hotspot_payload

    fake = FakeProvider()
    router = LLMRouter({"fake": fake}, session=db_session, settings=test_settings)
    results = generate_question_pool(
        router,
        load_prompt("question_generation"),
        sources.validation_context,
        sources.hotspot_payload,
        course_id=course.id,
    )

    # Nothing sensitive reaches the provider; "the author" replaces names.
    assert len(fake.calls) == 1
    sent_text = "\n".join(msg["content"] for _, messages, _ in fake.calls for msg in messages)
    for forbidden in (
        "An Nguyen",
        "Minh Tran",
        "minh.tran@example.edu",
        "AIzaSyDemoSecretKey123456789012345",
        "ghp_realsecret123456",
    ):
        assert forbidden not in sent_text
    assert "the author" in sent_text

    # Redacted lines still pass M7 check 2 (snippet_matches_lines) on attempt 1.
    assert len(results) == 12
    assert all(result.valid for result in results)
    assert all(result.attempts_used == 0 for result in results)

    # Saved Question rows keep the original unredacted code for students and lecturers (§15).
    prompt = load_prompt("question_generation")
    saved_rows = [
        questions_service.question_from_result(
            result,
            student_id=student.id,
            assignment_id=assignment.id,
            hotspot_id=questions_service.hotspot_id_for_question(result.question, sources.hotspots),
            prompt=prompt,
            original_files=sources.original_files,
        )
        for result in results
        if result.question is not None
    ]
    cited_line_1 = [row for row in saved_rows if row.start_line == 1]
    assert cited_line_1, "Expected at least one question citing line 1 with name/key."
    for row in cited_line_1:
        assert "An Nguyen" in row.snippet
        assert "Minh Tran" in row.snippet
        assert "the author" not in row.snippet
        if row.end_line >= 2:
            assert "AIzaSyDemoSecretKey123456789012345" in row.snippet
            assert "[REDACTED" not in row.snippet
