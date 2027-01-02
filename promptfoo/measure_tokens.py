"""How many tokens real follow-up and scoring calls use, on the demo viva (PBI-23).

Sends the app's own prompts for the demo questions, with answers of three lengths.
Prints numbers only. One thread for each model: Groq limits each model separately.
"""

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
ANSWERS = [
    " ".join(answer["text"] for answer in entry["answers"])
    for entry in json.loads((BACKEND_SEED / "viva.json").read_text("utf-8"))["questions"]
]


def answer(index: int, words: int | None) -> str:
    """The demo answer, made longer with the other demo answers up to `words` words."""
    if words is None:
        return ANSWERS[index]
    text = " ".join(ANSWERS[(index + step) % len(ANSWERS)] for step in range(len(ANSWERS)))
    return " ".join(text.split()[:words])


def scoring_messages(words: int | None) -> list:
    questions = [
        ScoringQuestion(
            question_id=uuid.uuid5(COURSE, str(index)),
            text=question["text"],
            snippet=question["snippet"],
            expected_points=question["expected_points"],
            transcript=answer(index, words),
        )
        for index, question in enumerate(QUESTIONS)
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
    provider = OpenAICompatibleProvider(
        name="groq",
        base_url=GROQ_BASE_URL,
        api_key=os.environ["GROQ_API_KEY"],
        default_model=model,
        client=client,
    )
    cases = [("follow_up_decision", i, w, None) for i, w in ((0, None), (1, None), (5, None))]
    cases += [("follow_up_decision", 2, w, None) for w in (150, 300, 500)]
    cases += [("scoring", 0, w, None) for w in (None, 150, 300)]
    cases += [("scoring", 0, w, "low") for w in (None, 150, 300)]
    for task, index, words, effort in cases:
        last["effort"] = effort
        scoring = task == "scoring"
        messages = scoring_messages(words) if scoring else follow_up_messages(index, words)
        for _ in range(3):
            started = time.monotonic()
            try:
                result = provider.complete(
                    task, messages, ScoringResult if scoring else FollowUpDecision
                )
            except ProviderError as exc:
                print(model, task, words, effort, "error", exc.status_code, exc.retry_after, exc)
                time.sleep(min(exc.retry_after or 60, 60) + 1)
                continue
            seconds = time.monotonic() - started
            try:
                parsed = json.loads(result.content)
                rows = len(parsed["questions"]) if scoring else parsed["action"]
            except (ValueError, KeyError):
                rows = "invalid"
            total = (result.tokens_in or 0) + (result.tokens_out or 0)
            print(
                f"{model} | {task} | words={words or 'demo'} | effort={effort or 'default'} | "
                f"in={result.tokens_in} out={result.tokens_out} "
                f"(reasoning={last.get('reasoning')}) total={total} | {seconds:.1f}s | "
                f"limit={last['limit']} left={last['left']} | answer={rows}",
                flush=True,
            )
            time.sleep(50 if scoring else 8)
            break


if __name__ == "__main__":
    with ThreadPoolExecutor() as threads:
        list(threads.map(measure, sys.argv[1:]))
