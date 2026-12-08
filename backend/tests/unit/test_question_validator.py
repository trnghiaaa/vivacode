from copy import deepcopy

import pytest

from vivacode.questions.validator import validate_question

SOURCE = "class CartService {\n  int chargeOrder(Order order) {\n    return order.getId();\n  }\n}"
STUDENT = "student@example.edu"
BASE_QUESTION = {
    "text": "Why does chargeOrder use order.getId() as the key?",
    "type": "why",
    "difficulty": "medium",
    "file_path": "src/CartService.java",
    "start_line": 2,
    "end_line": 4,
    "snippet": "  int chargeOrder(Order order) {\n    return order.getId();\n  }",
    "expected_points": ["It identifies the order", "It keeps retries consistent"],
}


def validate(question: dict[str, object] | str):
    return validate_question(
        question,
        files={"src/CartService.java": SOURCE},
        line_authors={"src/CartService.java": [STUDENT] * len(SOURCE.splitlines())},
        student=STUDENT,
    )


def test_validator_good_question_passes_all_checks() -> None:
    result = validate(BASE_QUESTION)

    assert result.passed
    assert [check.check for check in result.checks] == [
        "file_exists",
        "snippet_matches",
        "lines_owned_by_student",
        "identifiers_exist",
        "json_complete",
    ]


def test_validator_wrong_lines_fails_snippet_check() -> None:
    question = deepcopy(BASE_QUESTION)
    question["start_line"] = 1

    result = validate(question)

    assert not result.passed
    assert not result.checks[1].ok


def test_validator_wrong_owner_fails_ownership_check() -> None:
    result = validate_question(
        BASE_QUESTION,
        files={"src/CartService.java": SOURCE},
        line_authors={"src/CartService.java": ["other@example.edu"] * len(SOURCE.splitlines())},
        student=STUDENT,
    )

    assert not result.passed
    assert not result.checks[2].ok


def test_validator_invented_identifier_fails() -> None:
    question = deepcopy(BASE_QUESTION)
    question["text"] = "Why does chargeOrder call inventedGateway()?"

    result = validate(question)

    assert not result.passed
    assert not result.checks[3].ok
    assert "inventedGateway" in result.checks[3].detail


def test_validator_broken_json_fails_json_check() -> None:
    result = validate('{"text": "unfinished"')

    assert not result.passed
    assert not result.checks[4].ok


@pytest.mark.parametrize(
    "invalid_field",
    [
        {"type": "invented_type"},
        {"difficulty": "impossible"},
        {"expected_points": ["Only one point"]},
    ],
)
def test_validator_invalid_question_schema_fails_json_check(
    invalid_field: dict[str, object],
) -> None:
    question = {**BASE_QUESTION, **invalid_field}

    result = validate(question)

    assert not result.passed
    assert not result.checks[4].ok
