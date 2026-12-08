## What and why

<!-- One or two sentences: what this pull request changes and why. -->

**Feature / page IDs:** <!-- e.g. M19, ST4 -->

## Project plan

<!-- Copy the names from docs/project/project-plan.md. Not in the plan? Write "Not in the plan" as the task, say why, and tell the team lead. -->

**Task:** <!-- e.g. Week 5, Testing and ops: Docker Compose (PBI-03) -->

**Steps done in this PR:**

- <!-- copy each step you finished -->

**Steps of this task still left:** <!-- "None", or list them and say which PR or week will do them -->

**Different from the plan or design docs:** <!-- "Nothing", or what changed and why (scope, route, table, owner, week) -->

## How I tested it

<!-- Tests added, commands run, what you checked by hand. -->

## AI evidence

<!-- Only for pull requests that change a prompt, an AI call or the AI layer. Otherwise write "Not an AI change" and delete the rest. Use fixture repos and demo data only. Never paste keys, real student data, prompt text sent to a provider, or full transcripts. -->

**Prompt and version:** <!-- e.g. question_generation.v2 (was v1), or "No prompt change" -->

**Real-model run:** <!-- Provider and model used, which fixture repo, and how many runs. "Fake provider only" if you did not run a real model, and say why. -->

**Sample output:** <!-- 2-3 representative outputs (e.g. questions or scores), trimmed. Point out one bad one if you saw any. -->

**Prompt regression tests:** <!-- promptfoo result: passed / failed / not run, and why if not run -->

**Numbers from LLMCall:** <!-- Calls, tokens in/out, average latency, failures and fallbacks for your test runs -->

**Validator result (question generation only):** <!-- Questions generated, how many were regenerated or dropped -->

## Checklist

- [ ] Tests added or updated, and CI is green
- [ ] Works in the local Docker setup
- [ ] Migration included if models changed, and it runs up cleanly on a fresh database
- [ ] `openapi.json` and generated types updated if the API changed (engineering guide 6.4)
- [ ] Design docs updated if behaviour changed
- [ ] Steps done here are ticked in `docs/project/project-plan.md`, and the task too if this finishes its last step
- [ ] New pages pass the axe checks
- [ ] AI changes: "AI evidence" filled in from a real-model run on demo data
- [ ] No secrets, real student data or personal data in code, tests, logs or screenshots
