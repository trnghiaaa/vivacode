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
from types import SimpleNamespace

import httpx
import yaml
from checks import scores as check_scores
from prompts import BACKEND_SEED, _sent_by
from prompts import scoring as quality_prompt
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


def demo_questions(words: int | None, part: slice) -> list[ScoringQuestion]:
    return [
        ScoringQuestion(
            question_id=uuid.uuid5(COURSE, str(index)),
            text=question["text"],
            snippet=question["snippet"],
            expected_points=question["expected_points"],
            transcript=answer(index, words),
        )
        for index, question in list(enumerate(QUESTIONS))[part]
    ]


def scoring_messages(words: int | None, part: slice = slice(None)) -> list:
    questions = demo_questions(words, part)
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


QUALITY = next(
    test["vars"] | {"fixture": "even_split", "student": "binh"}
    for test in yaml.safe_load(open("viva.yaml", encoding="utf-8"))["tests"]
    if "viva" in test["vars"]
)
ALL, FIRST, SECOND = slice(None), slice(0, 4), slice(4, 8)
# (what, part, words, effort)
CASES = {
    "openai/gpt-oss-20b": [
        *[("demo", ALL, None, "low")] * 8,
        *[("demo", ALL, None, "medium")] * 5,
    ],
    "openai/gpt-oss-120b": [
        *[("demo", ALL, None, "low")] * 4,
        *[("demo", ALL, None, "medium")] * 4,
    ],
}
# Normal thinking gets a higher limit: at Groq's default the answer is cut off.
MEDIUM_MAX_TOKENS = 5000


def repaired(content: str) -> tuple[str, int]:
    """The answer with a `confidence` found inside `scores` moved out, and how many were."""
    try:
        data = json.loads(content)
        moved = 0
        for question in data["questions"]:
            if "confidence" in question["scores"]:
                question.setdefault("confidence", question["scores"].pop("confidence"))
                moved += 1
    except (ValueError, KeyError, TypeError):
        return content, 0
    return json.dumps(data), moved


def demo_report(content: str, words: int | None, part: slice) -> str:
    """Totals beside the demo's own, and quotes the app cannot find in the answer."""
    parsed = ScoringResult.model_validate_json(content)
    questions = demo_questions(words, part)
    got = {q.question_id for q in parsed.questions}
    missing = [i for i, q in enumerate(questions) if str(q.question_id) not in got]
    if missing:
        return f"INCOMPLETE, missing {missing}"
    router = SimpleNamespace(complete=lambda *_, **__: SimpleNamespace(parsed=parsed))
    scored = score_viva(router, load_prompt("scoring"), questions, course_id=COURSE)
    totals = [sum(score.value for score in q.scores) for q in scored.questions]
    flags = [kind for q in scored.questions for kind, _ in q.flags]
    return f"totals={totals} demo={EXPECTED[part]} flags={flags}"


def measure(model: str) -> None:
    last: dict = {}

    def keep(response: httpx.Response) -> None:
        response.read()
        last["left"] = response.headers.get("x-ratelimit-remaining-tokens")
        last["limit"] = response.headers.get("x-ratelimit-limit-tokens")
        with contextlib.suppress(ValueError, AttributeError, LookupError, TypeError):
            data = response.json()
            last["code"] = (data.get("error") or {}).get("code")
            last["finish"] = data["choices"][0]["finish_reason"]
            last["reasoning"] = data["usage"]["completion_tokens_details"]["reasoning_tokens"]

    def effort_hook(request: httpx.Request) -> None:
        if last.get("effort") and request.url.path.endswith("completions"):
            body = json.loads(request.content) | {"reasoning_effort": last["effort"]}
            if last["effort"] == "medium":
                body["max_completion_tokens"] = MEDIUM_MAX_TOKENS
            data = json.dumps(body).encode()
            request.stream = httpx.ByteStream(data)
            request._content = data
            request.headers["content-length"] = str(len(data))

    client = httpx.Client(
        base_url=GROQ_BASE_URL.rstrip("/") + "/",
        timeout=120,
        event_hooks={"request": [effort_hook], "response": [keep]},
    )
    provider = OpenAICompatibleProvider(
        name="groq",
        base_url=GROQ_BASE_URL,
        api_key=os.environ["GROQ_API_KEY"],
        default_model=model,
        client=client,
    )
    for what, part, words, effort in CASES[model]:
        label = f"{model[11:]} | {what} {part.start or 0}-{part.stop or 'end'} | words={words or 'own'} | effort={effort or 'default'}"
        messages = (
            scoring_messages(words, part)
            if what == "demo"
            else json.loads(quality_prompt({"vars": QUALITY}))
        )
        for _ in range(4):
            last.update(effort=effort, finish=None, reasoning=None, code=None)
            started = time.monotonic()
            try:
                result = provider.complete("scoring", messages, ScoringResult)
            except ProviderError as exc:
                print(f"{label} | ERROR {exc.status_code} {last['code']}", flush=True)
                if exc.status_code in (401, 403, 404):
                    return
                if exc.status_code == 429:
                    time.sleep(min(exc.retry_after or 60, 60) + 1)
                    continue
                time.sleep(40)
                break
            seconds = time.monotonic() - started
            content, moved = repaired(result.content)
            try:
                ScoringResult.model_validate_json(result.content)
                strict = "accepted"
            except ValueError:
                strict = "REFUSED"
            try:
                if what == "demo":
                    report = demo_report(content, words, part)
                else:
                    checked = check_scores(
                        content, {"vars": QUALITY, "provider": {"label": "groq"}}
                    )
                    report = f"pass={checked['pass']} {checked['reason']}"
            except Exception as exc:  # noqa: BLE001
                report = f"{type(exc).__name__}: {str(exc)[:150]!r}"
            print(
                f"{label} | in={result.tokens_in} out={result.tokens_out} "
                f"(thinking={last['reasoning']}) total={(result.tokens_in or 0) + (result.tokens_out or 0)} "
                f"| {seconds:.1f}s | finish={last['finish']} | limit={last['limit']} | app={strict} moved={moved} | {report}",
                flush=True,
            )
            time.sleep(max(2, (7900 - int(last["left"] or 0)) / 130))
            break


if __name__ == "__main__":
    print("demo scores (out of 9):", list(enumerate(EXPECTED)))
    with ThreadPoolExecutor() as threads:
        list(threads.map(measure, sys.argv[1:]))
