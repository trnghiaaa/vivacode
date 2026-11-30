""".env.example lists every setting in config.py, and nothing else (design section 18).

The file is the checklist for setting up Render (engineering guide 10.2), so a
setting missing from it would be missing in production.
"""

import re
from pathlib import Path

import pytest

from vivacode.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[3] / ".env.example"
# Frontend settings live in Vercel; .env.example shows them commented out.
FRONTEND_ONLY = {"BACKEND_URL", "NEXT_PUBLIC_SENTRY_DSN"}
_KEY_RE = re.compile(r"^#?\s*([A-Z][A-Z0-9_]*)=", re.MULTILINE)


@pytest.mark.skipif(not ENV_EXAMPLE.is_file(), reason="repo root not mounted (backend container)")
def test_env_example_lists_every_backend_setting() -> None:
    listed = set(_KEY_RE.findall(ENV_EXAMPLE.read_text(encoding="utf-8")))
    expected = {name.upper() for name in Settings.model_fields}

    assert expected - listed == set(), "add these to .env.example"
    assert listed - expected - FRONTEND_ONLY == set(), "add these to config.py or remove them"
