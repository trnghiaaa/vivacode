"""How many tokens real follow-up and scoring calls use, on the demo viva (PBI-23).

Sends the app's own prompts for the demo questions, with answers of three lengths.
Prints numbers only. One thread for each model: Groq limits each model separately.
"""

import contextlib
import json
import os
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
from prompts import BACKEND_SEED, _sent_by
from vivacode.ai.openai_compatible import GROQ_BASE_URL, OpenAICompatibleProvider
from vivacode.ai.prompts import load_prompt
from vivacode.ai.provider import ProviderError
from vivacode.schemas.vivas import FollowUpDecision, ScoringResult
from vivacode.scoring.scorer import ScoringQuestion, score_viva
from vivacode.viva.follow_up import FollowUpContext, decide_follow_up

COURSE = uuid.UUID(int=0)
POOL = json.loads((BACKEND_SEED / "questions.json").read_text("utf-8"))["students"]["student1"]
QUESTIONS = [entry for entry in POOL if entry["in_viva"]]
SCRIPT = json.loads((BACKEND_SEED / "viva.json").read_text("utf-8"))["questions"]
EXPECTED = [sum(value for value, _ in entry["scores"].values()) for entry in SCRIPT]
ANSWERS = [
    " ".join(answer["text"] for answer in entry["answers"])
    for entry in json.loads((BACKEND_SEED / "viva.json").read_text("utf-8"))["questions"]
]

NAMES = {f"q{i}": str(uuid.uuid5(COURSE, str(i))) for i in range(len(QUESTIONS))}


def answer(index: int, words: int | None) -> str:
    """The demo answer, made longer with the other demo answers up to `words` words."""
    if words is None:
        return ANSWERS[index]
    text = " ".join(ANSWERS[(index + step) % len(ANSWERS)] for step in range(len(ANSWERS)))
    return " ".join(text.split()[:words])


def scoring_messages(words: int | None, part: slice = slice(None)) -> list:
    questions = [
        ScoringQuestion(
            question_id=uuid.uuid5(COURSE, str(index)),
            text=question["text"],
            snippet=question["snippet"],
            expected_points=question["expected_points"],
            transcript=answer(index, words),
        )
        for index, question in list(enumerate(QUESTIONS))[part]
    ]
    return json.loads(
        _sent_by(lambda r: score_viva(r, load_prompt("scoring"), questions, course_id=COURSE))
    )


def follow_up_messages(index: int, words: int | None) -> list:
    question = QUESTIONS[index]
    return json.loads(
        _sent_by(
            lambda r: decide_follow_up(
                r,
                load_prompt("follow_up_decision"),
                FollowUpContext(
                    question["text"],
                    question["snippet"],
                    question["expected_points"],
                    answer(index, words),
                ),
                follow_ups_used_in_session=0,
                follow_ups_used_on_question=0,
                course_id=COURSE,
            )
        )
    )


def measure(model: str) -> None:
    last: dict = {}

    def keep(response: httpx.Response) -> None:
        response.read()
        last["limit"] = response.headers.get("x-ratelimit-limit-tokens")
        last["left"] = response.headers.get("x-ratelimit-remaining-tokens")
        last["status"] = response.status_code
        if response.status_code >= 400:
            with contextlib.suppress(ValueError, AttributeError):
                last["code"] = response.json().get("error", {}).get("code")
        if response.status_code == 200:
            usage = response.json().get("usage") or {}
            last["reasoning"] = (usage.get("completion_tokens_details") or {}).get(
                "reasoning_tokens"
            )

    def low(request: httpx.Request) -> None:
        if last.get("effort") and request.url.path.endswith("completions"):
            body = json.loads(request.content) | {"reasoning_effort": last["effort"]}
            data = json.dumps(body).encode()
            request.stream = httpx.ByteStream(data)
            request._content = data
            request.headers["content-length"] = str(len(data))

    client = httpx.Client(
        base_url=GROQ_BASE_URL.rstrip("/") + "/",
        timeout=120,
        event_hooks={"request": [low], "response": [keep]},
    )
    auth = {"Authorization": "Bearer " + os.environ["GROQ_API_KEY"]}
    provider = OpenAICompatibleProvider(
        name="groq",
        base_url=GROQ_BASE_URL,
        api_key=os.environ["GROQ_API_KEY"],
        default_model=model,
        client=client,
    )
    halves = (slice(0, 4), slice(4, 8))
    everything = slice(None)
    try:
        ids = [m["id"] for m in client.get("models", headers=auth).json()["data"]]
        print(model, "listed for this key:", model in ids)
    except (KeyError, ValueError):
        print(model, "the model list was refused")
    first, second = slice(0, 4), slice(4, 8)
    cases = [("scoring", part, None, "low") for part in (first, second, everything)] * 2
    for task, index, words, effort in cases:
        last["effort"] = effort
        scoring = task == "scoring"
        messages = scoring_messages(words, index) if scoring else follow_up_messages(index, words)
        for _ in range(3):
            started = time.monotonic()
            try:
                result = provider.complete(
                    task, messages, ScoringResult if scoring else FollowUpDecision
                )
            except ProviderError as exc:
                print(model, task, words, effort, "error", exc.status_code, last.get("code"), flush=True)
                if exc.status_code in (401, 403, 404):
                    return
                time.sleep(min(exc.retry_after or 60, 60) + 1)
                continue
            seconds = time.monotonic() - started
            try:
                if scoring:
                    parsed = ScoringResult.model_validate_json(result.content)
                    names = {value: int(key[1]) for key, value in NAMES.items()}
                    rows = [
                        (
                            names.get(q.question_id),
                            q.scores.understanding.value
                            + q.scores.reasoning.value
                            + q.scores.ownership.value,
                        )
                        for q in parsed.questions
                    ]
                else:
                    rows = json.loads(result.content)["action"]
            except (ValueError, KeyError) as exc:
                errors = getattr(exc, "errors", lambda: [])()
                rows = "REFUSED " + "; ".join(
                    f"{'.'.join(map(str, e['loc']))}: {e['type']} {str(e['input'])[:60]!r}"
                    for e in errors[:3]
                )
            total = (result.tokens_in or 0) + (result.tokens_out or 0)
            print(
                f"{model} | {task} | {index} | words={words or 'demo'} | effort={effort or 'default'} | "
                f"in={result.tokens_in} out={result.tokens_out} "
                f"(reasoning={last.get('reasoning')}) total={total} | {seconds:.1f}s | "
                f"limit={last['limit']} left={last['left']} | answer={rows}",
                flush=True,
            )
            time.sleep(25)
            break


if __name__ == "__main__":
    print("demo scores (out of 9):", list(enumerate(EXPECTED)))
    with ThreadPoolExecutor() as threads:
        list(threads.map(measure, sys.argv[1:]))
