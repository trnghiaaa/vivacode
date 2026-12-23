"""Calls a model through the app's own provider client.

Temperature, JSON mode, token limits and base URLs are then exactly what the app
uses. Keys and model names come from the environment, or from the repo's `.env`.
A rate limit is waited out, as the router does for question generation.
"""

from __future__ import annotations

import json
import os
import time
from typing import Any

from dotenv import dotenv_values
from fixtures import BACKEND
from vivacode.ai.fake import FakeProvider
from vivacode.ai.openai_compatible import (
    GEMINI_BASE_URL,
    GROQ_BASE_URL,
    OpenAICompatibleProvider,
)
from vivacode.ai.provider import ProviderError
from vivacode.config import Settings
from vivacode.schemas.questions import GeneratedQuestion, GeneratedQuestions

ENV_FILE = dotenv_values(BACKEND.parent / ".env")
MAX_TRIES = 3
MAX_WAIT_SECONDS = 60.0


def _setting(name: str) -> str:
    default = Settings.model_fields[name.lower()].default
    fallback = default if isinstance(default, str) else ""
    return os.environ.get(name) or ENV_FILE.get(name) or fallback


def _client(name: str) -> OpenAICompatibleProvider | FakeProvider:
    if name == "fake":
        return FakeProvider()
    base_url = {"groq": GROQ_BASE_URL, "gemini": GEMINI_BASE_URL}[name]
    model = _setting("GROQ_CHAT_MODEL" if name == "groq" else "GEMINI_MODEL")
    if not model:
        raise ValueError(f"Set {name.upper()}_MODEL to the model to test")
    return OpenAICompatibleProvider(
        name=name,
        base_url=base_url,
        api_key=_setting(f"{name.upper()}_API_KEY"),
        default_model=model,
        timeout=120.0,
    )


def call_api(
    prompt: str, options: dict[str, Any], context: dict[str, Any]
) -> dict[str, Any]:
    messages = json.loads(prompt)
    schema = GeneratedQuestion if "rejected" in context["vars"] else GeneratedQuestions
    try:
        client = _client(options["config"]["provider"])
        for attempt in range(1, MAX_TRIES + 1):
            try:
                result = client.complete("question_generation", messages, schema)
                break
            except ProviderError as exc:
                if exc.status_code != 429 or attempt == MAX_TRIES:
                    raise
                time.sleep(min(exc.retry_after or MAX_WAIT_SECONDS, MAX_WAIT_SECONDS))
    except (ProviderError, ValueError) as exc:
        return {"error": f"{type(exc).__name__}: {exc}"}
    prompt_tokens, completion_tokens = result.tokens_in or 0, result.tokens_out or 0
    return {
        "output": result.content,
        "tokenUsage": {
            "prompt": prompt_tokens,
            "completion": completion_tokens,
            "total": prompt_tokens + completion_tokens,
        },
        "metadata": {"model": result.model},
    }
