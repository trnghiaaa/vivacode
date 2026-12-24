from vivacode.questions.validator import (
    QuestionValidationContext,
    SourceFile,
    validate_question,
)

CONTENT = """public void chargeOrder(Order order) {
    String key = order.getId();
    gateway.charge(order, key);
}"""
SNIPPET = """public void chargeOrder(Order order) {
    String key = order.getId();
    gateway.charge(order, key);
}"""
QUESTION = {
    "text": "Why does chargeOrder use order.getId() as the gateway key?",
    "type": "why",
    "difficulty": "medium",
    "file_path": "src/ChargeService.java",
    "start_line": 1,
    "end_line": 4,
    "snippet": SNIPPET,
    "expected_points": ["It makes retries idempotent.", "The gateway can recognize a duplicate."],
}


def _context(
    *,
    line_emails: tuple[str | None, ...] = ("student@example.edu",) * 3 + (None,),
    shared_ranges: dict[str, tuple[tuple[int, int], ...]] | None = None,
    low_contribution: bool = False,
) -> QuestionValidationContext:
    return QuestionValidationContext(
        files={"src/ChargeService.java": SourceFile(CONTENT, line_emails)},
        student_emails=frozenset({"student@example.edu"}),
        claimed_ranges={},
        shared_ranges=shared_ranges or {},
        low_contribution=low_contribution,
    )


def test_valid_grounded_question_passes_all_five_checks() -> None:
    result = validate_question(QUESTION, _context())

    assert result.valid
    assert [check.check for check in result.checks] == [
        "file_exists",
        "snippet_matches_lines",
        "lines_owned_by_student",
        "identifiers_exist",
        "valid_question_shape",
    ]
    assert all(check.ok for check in result.checks)


def test_wrong_lines_fail_exact_snippet_check() -> None:
    question = {**QUESTION, "start_line": 2, "end_line": 3}

    result = validate_question(question, _context())

    assert not result.valid
    assert result.checks[1].check == "snippet_matches_lines"
    assert result.checks[1].ok is False


def test_wrong_owner_fails_ownership_check() -> None:
    context = _context(line_emails=("other@example.edu",) * 4)

    result = validate_question(QUESTION, context)

    assert not result.valid
    assert result.checks[2].check == "lines_owned_by_student"
    assert result.checks[2].ok is False


def test_invented_identifier_fails_identifier_check() -> None:
    question = {
        **QUESTION,
        "text": "Why does inventedChargeOrder use order.getId() as the gateway key?",
    }

    result = validate_question(question, _context())

    assert not result.valid
    assert result.checks[3].check == "identifiers_exist"
    assert result.checks[3].ok is False


def test_backticked_call_present_in_source_passes_identifier_check() -> None:
    question = {**QUESTION, "text": "What does `chargeOrder()` do with the gateway key?"}

    result = validate_question(question, _context())

    assert result.checks[3].check == "identifiers_exist"
    assert result.checks[3].ok is True


def test_plain_words_before_parentheses_are_not_code_identifiers() -> None:
    question = {**QUESTION, "text": "What happens (step by step) before the loop?"}

    result = validate_question(question, _context())

    assert result.checks[3].check == "identifiers_exist"
    assert result.checks[3].ok is True


def test_backticked_phrase_is_not_treated_as_code() -> None:
    question = {**QUESTION, "text": "What does `the loop` do with the gateway key?"}

    result = validate_question(question, _context())

    assert result.checks[3].ok is True


def test_backticked_invented_call_still_fails_identifier_check() -> None:
    question = {**QUESTION, "text": "What does `refundOrder()` do with the gateway key?"}

    result = validate_question(question, _context())

    assert result.checks[3].ok is False


def test_snippet_with_different_indentation_still_matches() -> None:
    reindented = (
        "public void chargeOrder(Order order) {\r\n"
        "\tString key = order.getId();\n"
        "  gateway.charge(order, key);   \n"
        "}\n"
    )
    question = {**QUESTION, "snippet": reindented}

    result = validate_question(question, _context())

    assert result.checks[1].check == "snippet_matches_lines"
    assert result.checks[1].ok is True


def test_snippet_with_changed_code_still_fails() -> None:
    changed_code = SNIPPET.replace("getId", "getKey")
    changed_spacing = SNIPPET.replace("charge(order, key)", "charge(order,  key)")

    for snippet in (changed_code, changed_spacing):
        result = validate_question({**QUESTION, "snippet": snippet}, _context())

        assert result.checks[1].ok is False


def test_extra_expected_points_are_trimmed_to_four() -> None:
    points = [f"Point {number}." for number in range(1, 7)]

    result = validate_question({**QUESTION, "expected_points": points}, _context())

    assert result.valid
    assert result.question is not None
    assert result.question.expected_points == points[:4]


def test_a_single_expected_point_still_fails_the_shape_check() -> None:
    result = validate_question({**QUESTION, "expected_points": ["Only one."]}, _context())

    assert not result.valid
    assert result.checks[0].check == "valid_question_shape"


def test_broken_json_fails_shape_check_without_echoing_input() -> None:
    result = validate_question('{"text":"private student code', _context())

    assert not result.valid
    assert len(result.checks) == 1
    assert result.checks[0].check == "valid_question_shape"
    assert result.checks[0].ok is False
    assert "private student code" not in result.checks[0].detail


def test_low_contribution_uses_thirty_percent_ownership_threshold() -> None:
    context = _context(
        line_emails=(
            "student@example.edu",
            "student@example.edu",
            "other@example.edu",
            "other@example.edu",
        ),
        low_contribution=True,
    )

    result = validate_question(QUESTION, context)

    assert result.checks[2].ok


def test_shared_hotspot_range_uses_thirty_percent_threshold_without_low_contribution_flag() -> None:
    context = _context(
        line_emails=(
            "student@example.edu",
            "student@example.edu",
            "other@example.edu",
            "other@example.edu",
        ),
        shared_ranges={"src/ChargeService.java": ((1, 4),)},
        low_contribution=False,
    )

    result = validate_question(QUESTION, context)

    assert result.valid
    assert result.checks[2].ok


def test_shared_hotspot_range_below_thirty_percent_fails() -> None:
    context = _context(
        line_emails=(
            "student@example.edu",
            "other@example.edu",
            "other@example.edu",
            "other@example.edu",
        ),
        shared_ranges={"src/ChargeService.java": ((1, 4),)},
        low_contribution=False,
    )

    result = validate_question(QUESTION, context)

    assert not result.valid
    assert result.checks[2].check == "lines_owned_by_student"
    assert result.checks[2].ok is False


def test_non_shared_lines_still_require_sixty_percent_when_other_range_is_shared() -> None:
    context = _context(
        line_emails=(
            "student@example.edu",
            "student@example.edu",
            "other@example.edu",
            "other@example.edu",
        ),
        shared_ranges={"src/ChargeService.java": ((10, 20),)},
        low_contribution=False,
    )

    result = validate_question(QUESTION, context)

    assert not result.valid
    assert result.checks[2].check == "lines_owned_by_student"
    assert result.checks[2].ok is False
