import pytest
from pydantic import ValidationError

from vivacode.schemas.repositories import CommitChoice, SaveRepositoryRequest


def test_save_repository_request_normalizes_valid_payload() -> None:
    req = SaveRepositoryRequest.model_validate(
        {
            "url": "  HTTPS://GitHub.com/Example-Org/Shop-App.git/  ",
            "token": "  ghp_exampleToken123  ",
            "commit": {"kind": "hash", "value": "  ABCDEF1234  "},
            "template_commit": "  0123456789ABCDEF  ",
            "exclude_patterns": ["  vendor/ ", "", "vendor/", "docs/*.pdf  "],
        }
    )

    assert req.url == "https://github.com/Example-Org/Shop-App.git"
    assert req.token == "ghp_exampleToken123"
    assert req.commit.kind == "hash"
    assert req.commit.value == "abcdef1234"
    assert req.template_commit == "0123456789abcdef"
    assert req.exclude_patterns == ["vendor/", "docs/*.pdf"]


def test_save_repository_request_token_omitted_vs_empty_string() -> None:
    omitted = SaveRepositoryRequest.model_validate(
        {
            "url": "https://github.com/org/repo",
            "commit": {"kind": "before_deadline", "value": None},
        }
    )
    cleared = SaveRepositoryRequest.model_validate(
        {
            "url": "https://github.com/org/repo",
            "token": "",
            "commit": {"kind": "before_deadline", "value": None},
        }
    )

    assert omitted.token is None
    assert cleared.token == ""


@pytest.mark.parametrize(
    "bad_url",
    [
        "http://github.com/org/repo",
        "https://gitlab.com/org/repo",
        "https://github.com/org",
        "https://github.com/org/repo/tree/main",
        "https://github.com/../repo",
        "https://github.com/org/..",
        "https://user:pass@github.com/org/repo",
    ],
)
def test_save_repository_request_rejects_invalid_github_urls(bad_url: str) -> None:
    with pytest.raises(ValidationError) as exc_info:
        SaveRepositoryRequest.model_validate(
            {
                "url": bad_url,
                "commit": {"kind": "before_deadline", "value": None},
            }
        )

    assert any(err["loc"] == ("url",) for err in exc_info.value.errors())


def test_commit_choice_reports_errors_on_value_field() -> None:
    with pytest.raises(ValidationError) as missing_exc:
        CommitChoice.model_validate({"kind": "branch", "value": "   "})
    assert missing_exc.value.errors()[0]["loc"] == ("value",)

    with pytest.raises(ValidationError) as non_null_exc:
        CommitChoice.model_validate({"kind": "before_deadline", "value": "main"})
    assert non_null_exc.value.errors()[0]["loc"] == ("value",)

    with pytest.raises(ValidationError) as bad_hash_exc:
        CommitChoice.model_validate({"kind": "hash", "value": "not-hex!"})
    assert bad_hash_exc.value.errors()[0]["loc"] == ("value",)

    with pytest.raises(ValidationError) as dash_ref_exc:
        CommitChoice.model_validate({"kind": "branch", "value": "--upload-pack=evil"})
    assert dash_ref_exc.value.errors()[0]["loc"] == ("value",)


def test_save_repository_request_rejects_whitespace_only_token_and_extra_fields() -> None:
    with pytest.raises(ValidationError) as token_exc:
        SaveRepositoryRequest.model_validate(
            {
                "url": "https://github.com/org/repo",
                "token": "   ",
                "commit": {"kind": "before_deadline", "value": None},
            }
        )
    assert any(err["loc"] == ("token",) for err in token_exc.value.errors())

    with pytest.raises(ValidationError) as extra_exc:
        SaveRepositoryRequest.model_validate(
            {
                "url": "https://github.com/org/repo",
                "commit": {"kind": "before_deadline", "value": None},
                "unexpected": True,
            }
        )
    assert any(err["loc"] == ("unexpected",) for err in extra_exc.value.errors())
