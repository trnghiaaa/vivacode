"""Redaction and secret scanning before student code reaches an AI prompt (PBI-86)."""

from vivacode.ai.redaction import (
    redact_code_text,
    redact_hotspot_payload,
    redact_source_content,
)


def test_redact_code_text_masks_emails_and_secrets() -> None:
    line = '# written by alice.student@example.edu, token="ghp_abc123"'
    redacted = redact_code_text(line)
    assert "alice.student@example.edu" not in redacted
    assert "ghp_abc123" not in redacted


def test_redact_code_text_masks_api_keys_and_private_keys() -> None:
    samples = [
        'GEMINI_API_KEY = "AIzaSyDemoSecretKey123456789012345"',
        'GROQ_KEY = "gsk_demo1234567890abcdef"',
        'OPENAI = "sk-proj1234567890abcdef"',
        'AWS_ID = "AKIAIOSFODNN7EXAMPLE"',
        'SLACK = "xoxb-1234567890-abcdef"',
        'api_key = "custom-plain-key-value"',
        "-----BEGIN " + "RSA PRIVATE KEY-----\nabc123\n-----END " + "RSA PRIVATE KEY-----",
    ]
    for sample in samples:
        redacted = redact_code_text(sample)
        assert redacted != sample
        for secret in (
            "AIzaSyDemoSecretKey123456789012345",
            "gsk_demo1234567890abcdef",
            "sk-proj1234567890abcdef",
            "AKIAIOSFODNN7EXAMPLE",
            "xoxb-1234567890-abcdef",
            "custom-plain-key-value",
            "abc123",
        ):
            assert secret not in redacted


def test_redact_code_text_masks_known_author_names_case_insensitively() -> None:
    line = "# Alice Nguyen wrote this; see ALICE NGUYEN's notes"
    redacted = redact_code_text(line, author_names=["Alice Nguyen"])
    assert "Alice Nguyen" not in redacted
    assert "ALICE NGUYEN" not in redacted
    assert redacted.count("the author") == 2


def test_redact_code_text_ignores_short_or_empty_names() -> None:
    line = "a = 1  # Al"
    redacted = redact_code_text(line, author_names=["Al", "", "  "])
    assert redacted == line


def test_redact_code_text_masks_individual_name_parts_and_ascii_folded_names() -> None:
    line = "// Binh fixed this after Trần reviewed it"
    redacted = redact_code_text(line, author_names=["Nguyễn Trần Thanh Bình"])
    assert "Binh" not in redacted
    assert "Trần" not in redacted
    assert redacted.count("the author") == 2


def test_redact_code_text_masks_github_noreply_username() -> None:
    line = "# Maintainer: BKRMIT (see github.com/BKRMIT/vivacode)"
    redacted = redact_code_text(
        line,
        author_names=["219499020+BKRMIT@users.noreply.github.com"],
    )
    assert "BKRMIT" not in redacted
    assert "219499020" not in redacted
    assert redacted.count("the author") == 2


def test_redact_code_text_guards_short_parts_and_common_identifiers() -> None:
    code = (
        "# Note by Tran about Le\n"
        "def compute(data, items):\n"
        "    return max(len(items), min(data))\n"
    )
    redacted = redact_code_text(
        code,
        author_names=["Max Tran", "Le An", "data.user@example.edu"],
    )
    assert "Tran" not in redacted
    # Short parts (<3 chars) and common code identifiers stay untouched.
    assert "def compute(data, items):" in redacted
    assert "return max(len(items), min(data))" in redacted
    assert "about Le" in redacted


def test_redact_code_text_leaves_ordinary_code_unchanged() -> None:
    line = "def process_order(order):\n    return order.total"
    assert redact_code_text(line) == line


def test_redact_source_content_preserves_line_count() -> None:
    source = '# Author: Bob Tran <bob@example.edu> api_key="secret123"\ndef run():\n    return 1\n'
    redacted = redact_source_content(source, author_names=["Bob Tran"])
    assert len(redacted.splitlines()) == 3
    assert "Bob Tran" not in redacted
    assert "bob@example.edu" not in redacted
    assert "secret123" not in redacted
    assert "the author" in redacted


def test_redact_hotspot_payload_redacts_numbered_lines_and_keeps_other_fields() -> None:
    hotspots = [
        {
            "file_path": "src/orders.py",
            "start_line": 1,
            "end_line": 2,
            "lines": {
                "1": "# Author: Bob Tran <bob.tran@example.edu>",
                "2": "def process_order(order): return order",
            },
        }
    ]

    redacted = redact_hotspot_payload(hotspots, author_names=["Bob Tran"])

    assert redacted[0]["file_path"] == "src/orders.py"
    assert redacted[0]["start_line"] == 1
    assert "Bob Tran" not in redacted[0]["lines"]["1"]
    assert "bob.tran@example.edu" not in redacted[0]["lines"]["1"]
    assert redacted[0]["lines"]["2"] == "def process_order(order): return order"


def test_redact_hotspot_payload_redacts_plain_snippet() -> None:
    hotspots = [{"file_path": "a.py", "snippet": "x = 'ghp_realtoken123456'"}]
    redacted = redact_hotspot_payload(hotspots)
    assert "ghp_realtoken123456" not in redacted[0]["snippet"]
