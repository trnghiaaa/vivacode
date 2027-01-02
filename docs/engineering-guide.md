# VivaCode Engineering Guide

How we build VivaCode: the repository layout, how to run it, the rules for code, Git and the database, and the shared contracts frontend and backend build against. **What** we build is in the design docs ([`docs/design/`](design/README.md)); this guide covers **how**. If the two ever disagree, the design docs win for behaviour, and this guide wins for code layout and process. Fix the one that is wrong in the same pull request.

Every team member should read sections 1–5 before their first pull request.

---

## 1. Quick start

### 1.1 Install once

| Tool | Version | Why |
| --- | --- | --- |
| Git | Any recent | Version control |
| Docker Desktop (with WSL 2 on Windows) | Any recent | Runs Postgres, Mailpit, backend and frontend with one command |
| Node.js | 26 LTS | Frontend, type generation, promptfoo |
| Python | 3.12 | Backend outside Docker, pre-commit hooks |
| uv | Latest | Python package and virtual-environment manager for the backend |

Windows users: clone the repo **inside WSL** (for example `~/code/vivacode`), not under `C:\`, or file watching and Git line endings will cause problems.

### 1.2 First run

```bash
git clone <repo-url> vivacode && cd vivacode
cp .env.example .env                 # then set the local values in the table below
docker compose up --build -d         # Postgres, Mailpit, backend, frontend, in the background
```

Follow the logs with `docker compose logs -f backend frontend`.

On every start the backend container applies the migrations (`alembic upgrade head`) and runs the seed command (`python -m vivacode.seed`) before it starts the server, so every laptop has the same database schema and the same demo accounts. Use these accounts in meetings and demos instead of making your own; the password for all of them is `VivaCode-Demo-2026`:

| Role | Email | Name |
| --- | --- | --- |
| Lecturer | `lecturer@vivacode.test` | Demo Lecturer (owns the course) |
| Tutor | `tutor@vivacode.test` | Demo Tutor |
| Student | `student1@vivacode.test` to `student5@vivacode.test` | An Nguyen, Binh Tran, Giang Vo (students 1, 2 and 5, Team 1); Chi Le, Dung Pham (students 3 and 4, Team 2) |

The seed also creates the demo course `DEMO101` (demo mode), the assignment "Team project" with its viva window open, two teams with a sample repo each, their question pools, one finished viva and one open one. [demo-data.md](demo-data.md) says where each student starts and how to use and change the data. The seed is safe to run again: it creates only the accounts, course and teams that are missing, gives the demo accounts their password and role back, clears a sign-in lockout, and moves the closing date 21 days ahead once the viva window has closed. The repos, questions and vivas are added once, all or nothing, while the assignment has none and the teams still have their first members; after that a restart never changes them. It does not find the course, assignment and teams by name, so renaming them in a demo creates nothing new on the next start: the course is the demo lecturer's first course, the assignment is that course's first assignment, and the teams are created only while the assignment has none. The password is published here on purpose and protects only local and CI data; outside a laptop (a `FRONTEND_URL` that is not localhost) the seed refuses it and asks for one with `--ask-password`. On container start the seed runs with `--on-start`, so it never stops the server: outside a laptop, or when seeding fails, it prints a warning in the backend log and the server starts anyway.

`.env.example` lists every setting from [design section 18](design/12-deployment.md), with secrets empty and defaults (model names, `VERTEX_ENABLED=false`) filled in. Docker Compose passes the repo-root `.env` to the backend, and `config.py` reads the same file when the backend runs outside Docker. For local development, set these and leave the rest as they are:

| Setting | Local value | Why |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://vivacode:vivacode@db:5432/vivacode` | The `db` service in Docker Compose (use `127.0.0.1` instead of `db` outside Docker: on Windows `localhost` can resolve to IPv6 first and hang, because Compose binds only to `127.0.0.1`) |
| `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, `CRON_SECRET` | Generate each with the command below | Any random value works locally; never reuse production values |
| `FRONTEND_URL` | `http://localhost:3000` | Links in emails and the CORS rule |
| `LLM_PROVIDER_OVERRIDE` | `fake` | Every AI call uses the fake provider: free, offline and repeatable. Clear it only when you need real answers |
| `SMTP_HOST`, `SMTP_PORT` | `mailpit`, `1025` | Emails go to Mailpit instead of real inboxes (`127.0.0.1` outside Docker) |
| `EMAIL_FROM` | `VivaCode <noreply@localhost>` | Sender shown in Mailpit |
| `STORAGE_*` | Empty | Empty `STORAGE_ENDPOINT` stores audio on local disk in `backend/.data/audio/` (ignored by Git) |
| `GROQ_API_KEY`, `GITHUB_API_TOKEN` | Your own keys, only when needed | The fake provider and local fixture repos need neither. Leave `GEMINI_API_KEY` and the Vertex AI settings as they are: VivaCode uses only Groq |
| `BACKEND_URL` (frontend) | Set by `docker-compose.yml` to `http://backend:8000` | Where the `/api` rewrite forwards. Running the frontend outside Docker, put `BACKEND_URL=http://localhost:8000` in `frontend/.env.local` |

Generate secrets with:

```bash
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"   # TOKEN_ENCRYPTION_KEY (32-byte URL-safe base64 Fernet key)
python3 -c "import secrets; print(secrets.token_urlsafe(48))"                               # SESSION_SECRET, CRON_SECRET
```

Then open:

| URL | What |
| --- | --- |
| http://localhost:3000 | Frontend (sign in with a demo account from the table above; never open it at 127.0.0.1:3000, or the Origin check rejects every form) |
| http://localhost:8000/api/v1/docs | Backend API docs (FastAPI) |
| http://localhost:8025 | Mailpit inbox: every email the app sends locally lands here |
| localhost:5432 | Postgres (user, password and database are all `vivacode`, set in `docker-compose.yml`) |

Install the Git hooks once per clone:

```bash
uv tool install pre-commit && pre-commit install
```

### 1.3 Everyday commands

| Task | Command |
| --- | --- |
| Start everything | `docker compose up` |
| Stop everything | `docker compose down` (add `-v` to also wipe the local database) |
| Backend tests | `docker compose exec backend pytest` |
| Frontend unit tests | `cd frontend && npm test` |
| End-to-end tests | `cd frontend && npm run test:e2e` (stack must be running) |
| Lint and format everything | `pre-commit run --all-files` |
| Check for hard-coded colours | `cd frontend && npm run lint:tokens` (also part of `npm run lint`) |
| New database migration | `docker compose exec backend alembic revision --autogenerate -m "short description"` |
| Apply migrations | `docker compose exec backend alembic upgrade head` |
| Regenerate API types | See 6.4 (two commands) |
| Create a lecturer account | `docker compose exec backend python -m vivacode.create_user --role lecturer` |
| Reset demo data | `docker compose down -v && docker compose up -d` (the backend migrates and seeds again on start) |
| Fix a locked or changed demo account | `docker compose exec backend python -m vivacode.seed` |

### 1.4 Running the backend outside Docker (optional)

Faster reloads and easier debugging. Keep Postgres and Mailpit in Docker:

```bash
docker compose up -d db mailpit
cd backend
uv sync                               # creates .venv from uv.lock
uv run alembic upgrade head
uv run uvicorn vivacode.main:app --reload --port 8000
```

Set `DATABASE_URL` and `SMTP_HOST` in `.env` to `127.0.0.1` instead of the Docker service names when you do this. Running `uv run pytest` outside Docker works the same way: it reads `DATABASE_URL` and creates its own `vivacode_test` database.

---

## 2. Accounts, keys and who owns them

Every key lives in `.env` on laptops, in the hosting dashboard in production, or in GitHub Actions secrets. **Never in Git.** Each person uses their own development keys; production keys belong to the shared team accounts below.

| Service | Used for | Set up by | Where the key lives |
| --- | --- | --- | --- |
| GitHub organisation | Repo and Actions | Team lead | — |
| GitHub personal access token (team account, read-only) | `GITHUB_API_TOKEN`: noreply matching and authorship check | One owner | `.env` (dev), Render (prod) |
| GitHub OAuth app | `GITHUB_CLIENT_ID` / `SECRET` for GitHub login (S10, only if built) | One owner | Render |
| Groq | Chat models and Whisper | Everyone (own key for dev); one shared prod account with Zero Data Retention on | `.env`, Render |
| Gemini (AI Studio) | Not used: VivaCode uses only Groq. The code still supports it | — | — |
| Google Cloud (Vertex AI) | Not used: VivaCode uses only Groq. The code still supports it | — | — |
| Supabase | Production Postgres and audio storage | One owner | Render (`DATABASE_URL`, `STORAGE_*`) |
| Render | Backend hosting | One owner | — |
| Vercel | Frontend hosting | One owner | — |
| Resend (+ email domain) | Production email | One owner | Render |
| Sentry | Error reports | One owner | Render, Vercel |
| UptimeRobot | Health checks on pilot and demo days | One owner | — |

Keep a private, shared list of which person owns which account. Do not put it in the repo.

---

## 3. Repository structure

One repository (a "monorepo") holds the frontend, backend, tests, prompts and docs.

```text
vivacode/
├── backend/                      # FastAPI app (Python 3.12)
│   ├── src/vivacode/             # the Python package (see 3.1)
│   ├── migrations/               # Alembic: env.py and versions/
│   ├── prompts/                  # versioned AI prompt files (see 8.2)
│   ├── seed/                     # demo repos, questions and viva for `python -m vivacode.seed` (demo-data.md)
│   ├── tests/                    # pytest: unit/, integration/, fixtures/, transcription/ (see 7)
│   ├── alembic.ini
│   ├── pyproject.toml            # dependencies, Ruff, pytest and coverage settings
│   ├── uv.lock
│   └── Dockerfile
├── frontend/                     # Next.js app (TypeScript)
│   ├── src/                      # see 3.2
│   ├── public/
│   ├── tests/e2e/                # Playwright tests and fake microphone audio
│   ├── messages/                 # en.json, vi.json (interface text, S2)
│   ├── next.config.ts            # includes the /api rewrite to the backend
│   ├── package.json
│   ├── package-lock.json
│   ├── tsconfig.json
│   ├── vitest.config.ts
│   ├── playwright.config.ts
│   ├── eslint.config.mjs
│   └── Dockerfile                # local Docker Compose only; Vercel builds on its own
├── promptfoo/                    # prompt regression tests (run on demand)
│   ├── promptfooconfig.yaml      # question generation with real models
│   ├── viva.yaml                 # follow-ups and scoring with real models
│   └── validator.yaml            # good and bad questions for the validator, no key needed
├── load-tests/                   # Locust scripts
│   └── locustfile.py
├── docs/
│   ├── design/                   # project design docs (the "what")
│   ├── engineering-guide.md      # this file (the "how")
│   ├── bug.md                    # known bugs not fixed yet (see 5.2)
│   ├── fix-later.md              # placeholders and decisions to revisit (see 5.2)
│   ├── lecturer-guide.md
│   ├── student-guide.md
│   └── deployment-guide.md
├── .github/
│   ├── workflows/                # ci.yml, e2e.yml, prompt-tests.yml, tick.yml
│   ├── pull_request_template.md
│   └── dependabot.yml
├── docker-compose.yml
├── .env.example                  # every setting from design section 18, secrets left empty
├── .pre-commit-config.yaml
├── .gitignore                    # includes .env, backend/.data/, node_modules/, .venv/
└── README.md
```

### 3.1 Backend package (`backend/src/vivacode/`)

The package is organised by **layer**, and inside the domain layer by **feature area**.

```text
vivacode/
├── main.py              # creates the FastAPI app, mounts routers under /api/v1, starts the job worker
├── config.py            # Settings (pydantic-settings): every environment variable, typed
├── db.py                # engine, session factory, get_session dependency
├── errors.py            # AppError and the error codes from design section 12
├── create_user.py       # `python -m vivacode.create_user`
├── seed.py              # `python -m vivacode.seed`: demo accounts, course and teams; seed_repos.py, seed_content.py
│                        #   and seed_load_test.py add the repos, questions and vivas, and the load test;
│                        #   seed_large_course.py adds a course with 200 students
├── repo_builder.py      # builds a Git repo from scripted commits (demo repos and test fixtures)
├── export_openapi.py    # `python -m vivacode.export_openapi` writes openapi.json for the frontend
│
├── api/                 # HTTP layer: thin routers, one file per path prefix in design section 12
│   ├── deps.py          #   current user, role checks, CSRF check, SEB header check
│   ├── auth.py  me.py  invites.py  courses.py  assignments.py  teams.py  repositories.py  jobs.py
│   ├── students.py  questions.py  claims.py  vivas.py  turns.py  flags.py  slots.py  practice.py
│   ├── admin.py         #   /admin/llm-usage
│   ├── internal.py      #   /internal/tick
│   └── health.py
├── schemas/             # Pydantic request and response models, one file per area
├── models/              # SQLAlchemy models, one file per area
│   └── users.py  courses.py  repos.py  questions.py  vivas.py  reviews.py  ops.py
├── services/            # business rules and transactions, one file per area
│
├── analysis/            # repo import and authorship (M3, M4, M5)
│   ├── clone.py  blame.py  functions.py  complexity.py  hotspots.py
│   ├── languages.py     #   tree-sitter-language-pack, 30-line block fallback, notebooks (.ipynb)
│   ├── excludes.py      #   default exclude patterns plus .vivaignore
│   ├── integrity.py     #   commit author / committer / pusher checks
│   ├── comments.py      #   instruction-like comment detection
│   └── github_api.py
├── questions/           # generation, validation, selection (M6–M8)
│   └── generator.py  validator.py  selection.py
├── viva/                # the voice viva (M9–M14, M19, M20)
│   ├── state_machine.py #   states and allowed transitions (design section 10)
│   ├── timing.py        #   derived values: viva length, slot length, grace period, suggested cap
│   ├── deadlines.py     #   server-side turn deadlines, reloads, pause and continue
│   ├── response_delay.py #  speech start and pauses checked against Whisper timestamps
│   ├── queue.py         #   concurrency cap and waiting room
│   └── integrity.py     #   turns browser events into flags
├── scoring/             # rubric scoring and evidence checks (M15)
│   └── scorer.py
├── ai/                  # every AI call goes through here (M17, design section 9)
│   ├── provider.py      #   LLMProvider protocol
│   ├── openai_compatible.py  vertex.py  fake.py
│   ├── router.py        #   routing table, retries, fallback, LLMCall logging
│   ├── prompts.py       #   loads backend/prompts/<task>.v<N>.md
│   └── redaction.py     #   strips names, emails and secrets before any AI call
├── jobs/                # background work stored in the Job table
│   └── worker.py  handlers.py
├── tasks/               # scheduled tasks run by /internal/tick
│   └── tick.py
├── email/               # sending (Resend or SMTP) and templates
├── storage/             # audio files: local disk in dev, S3-compatible in prod
└── audit/               # writes AuditLog entries
```

**Dependency rules** (CI does not check these, reviewers do):

- `api/` calls `services/`. Routers never run SQL queries or call AI directly.
- `services/` uses `models/`, the domain packages (`analysis/`, `questions/`, `viva/`, `scoring/`) and `ai/`.
- Domain packages never import from `api/` or `services/`.
- Only `ai/` talks to AI providers. Only `storage/` touches audio files. Only `email/` sends email.

### 3.2 Frontend (`frontend/src/`)

```text
src/
├── app/
│   ├── (public)/                 # P1–P4: login, invite/[token], reset-password, privacy; no-access
│   ├── (staff)/                  # L1–L13: courses, assignments, teams, vivas/[vivaId]/review, usage, account
│   ├── (student)/                # ST1–ST6: home, viva/[vivaId]/(consent|mic-check|done), practice
│   ├── layout.tsx
│   └── not-found.tsx
├── proxy.ts                      # route guard by session and role (Next.js 16 "proxy", formerly middleware)
├── components/
│   ├── ui/                       # shadcn/ui components (generated, then owned by us)
│   └── …                         # shared components from design section 13 (AppShell, CodeViewer, AudioRecorder…)
├── features/                     # page-specific components and hooks, one folder per area
│   └── viva/  review/  questions/  authorship/  courses/  …
├── lib/
│   ├── api/                      # openapi.json, generated schema.d.ts, typed client, query hooks, server.ts
│   ├── audio/                    # recorder, IndexedDB buffer (idb-keyval), level meter
│   ├── auth/                     # routing rules (who can open which page) and the session cookie reader
│   ├── i18n/                     # next-intl setup
│   └── time.ts                   # UTC ↔ Vietnam time formatting
└── styles/globals.css            # Tailwind
```

Folder names under `app/` are the routes in the design's page list ([section 13](design/09-frontend.md)). Route groups in brackets do not appear in the URL.

### 3.3 Naming rules

| Thing | Rule | Example |
| --- | --- | --- |
| Python modules, functions, variables | `snake_case` | `build_authorship_map()` |
| Python classes | `PascalCase` | `VivaSession`, `LLMProvider` |
| Database tables | Model name in `snake_case`, singular | `viva_session`, `llm_call` |
| TypeScript files | `kebab-case.ts(x)` | `audio-recorder.tsx` |
| React components | `PascalCase` | `AudioRecorder` |
| React hooks | `useSomething` | `useVivaState` |
| API paths | Plural nouns, `kebab-case` | `/vivas/{id}/decline-consent` |
| JSON fields (both directions) | `snake_case` | `start_line`, `queue_position` |
| Environment variables | `UPPER_SNAKE_CASE` | `GROQ_API_KEY` |
| Prompt files | `<task>.v<N>.md` | `question_generation.v3.md` |
| Migrations | `YYYYMMDD_HHMM_<slug>.py` (set in `alembic.ini`) | `20261120_1405_add_viva_slot.py` |
| Git branches | See 5.1 | `feat/M19-waiting-room` |

The frontend keeps API field names in `snake_case` exactly as generated. Do not convert them to camelCase, so a field has one name everywhere. The same names are used in the database, the Pydantic schemas and the AI output models (for example `file_path`, never `file`).

---

## 4. How the code works

### 4.1 Backend essentials

- **Sync, not async.** Endpoints and SQLAlchemy are synchronous (FastAPI runs them in a thread pool). Our slow work is Git and AI calls, which run in background jobs anyway, and sync code is easier to write and debug for the whole team.
- **Database:** SQLAlchemy 2.0 typed models (`Mapped[...]`), the `psycopg` (v3) driver, one session per request from `get_session`. Services commit; routers never do.
- **Sign-in and sessions:** passwords are hashed with Argon2 (pwdlib). Signing in sets the `vivacode_session` cookie, holding a JWT signed with `SESSION_SECRET` (PyJWT). The JWT must include `role` (`lecturer`, `tutor` or `student`) and `exp`, because the frontend route guard reads both. The cookie is HTTP-only, Secure and `SameSite=Lax`. Chrome, Edge and Firefox accept Secure cookies on `http://localhost`, so local development works without HTTPS; use one of them for local testing. Only for Safari on local HTTP, set `COOKIE_SECURE=false` in `.env`; it must stay `true` everywhere else.
- **CSRF:** the backend also sets a readable `csrf_token` cookie on any response that lacks it. A public page such as Sign in makes no API call before its first POST, so when the cookie is missing the frontend client calls `GET /health` first to get one. Every request that changes data must send the same value in the `X-CSRF-Token` header, and its `Origin` must be `FRONTEND_URL`. Both checks live in `api/deps.py` and apply to every non-GET route except `/internal/tick`, which uses `CRON_SECRET` instead.
- **Settings:** every environment variable is a typed field in `config.py`. Code never reads `os.environ` directly.
- **Errors:** raise `AppError(code, message)` from services. A single handler turns it into the shared error shape and HTTP status (6.1). Unexpected exceptions return `500` with code `internal_error` and are sent to Sentry.
- **Time:** always `datetime.now(UTC)`; database columns are `timestamptz`. Convert to Vietnam time only in the frontend, except in emails and the CSV export.
- **Background jobs:** `jobs/worker.py` starts one thread on app start. It claims queued rows from the `Job` table with `SELECT … FOR UPDATE SKIP LOCKED` every 2 seconds, so two processes never take the same job. On startup it marks any job left `running` as failed, so it assumes **one** backend instance: run Uvicorn with **one worker** on Render's free tier. Each job writes `progress` and a short `log`. Handlers must set their own timeouts on Git and AI calls, because one stuck job blocks the worker.
- **Scheduled tasks:** `tasks/tick.py` holds the tasks listed in [design section 18](design/12-deployment.md). `POST /api/v1/internal/tick` runs them; GitHub Actions calls it every 15 minutes with the secret in an `X-Cron-Secret` header, and the route returns `404` when it does not match `CRON_SECRET`. Every task must be safe to run twice. To add one, write a function `(session, now) -> int` in `tasks/tick.py` with `@tick_task("name")` on it: it changes what is due and returns how many rows it changed. Never commit inside a task: each runs in its own savepoint, so a task that fails is rolled back and logged while the others still run, and the route commits once at the end. A task that deletes audio gets the store from `tick.audio_storage()`; it deletes the rows first, then the audio, and leaves the commit to `run_tick()`, so a storage failure rolls the rows back. The AI usage warning (S9) is the one exception: it sends email, so `run_tick()` runs it after that commit, where a slow mail server holds no locks, and it commits after each email, so a crash can't send them all again. Run them locally with `curl -X POST -H "X-Cron-Secret: <your CRON_SECRET>" http://localhost:8000/api/v1/internal/tick`.
- **Viva state machine:** all state changes go through `viva/state_machine.py`, which checks that the transition is allowed and raises `conflict` otherwise. Never set `VivaSession.state` anywhere else.
- **Audit log:** any change to a question, score, decision, author mapping or reset calls `write_audit(...)` from `vivacode.audit` in the same transaction. A new kind of change also needs a line in `AUDIT_PAIRS` (`services/audit_log.py`) and a case in `test_audit_log.py`.
- **Logging:** standard `logging`, one logger per module (`logging.getLogger(__name__)`). Never log transcripts, code snippets, audio keys, emails or tokens.

### 4.2 AI calls

- Call AI only through the router: `router = get_router(session)` from `ai/router.py`, then `router.complete(task, messages, schema, course_id=..., prompt_version=...)`. Pass `course_id` so the router can pick providers by the course's data mode; without it, the router uses the real-student routing. Tasks are `question_generation`, `follow_up_decision` and `scoring`. Transcription uses `router.transcribe(audio, language, course_id=..., audio_seconds=...)`: pass the length from `measure_seconds()` (`viva/audio_length.py`), so the audio counts on the AI usage page (S9).
- The router picks the provider from the course's data mode and `VERTEX_ENABLED` ([design section 9](design/05-ai-design.md)), retries once on 429, timeout or invalid JSON, falls back, and logs each attempt's task, provider, model, usage, latency and outcome in `LLMCall` (never prompt or response content).
- Pass a Pydantic model as `schema` to get validated output. Never parse AI JSON by hand.
- `PromptLoader` reads versioned Markdown with `## System` then `## Data`; put exactly one `{{data}}` marker in the Data section. `Prompt.build_messages(data)` wraps untrusted input in `<STUDENT_DATA>` delimiters. Pass `prompt.version_label` to the router so the selected version is included in the result and `LLMCall`.
- `OpenAICompatibleProvider.groq(settings)` and `.gemini(settings)` use configured model names and a temperature of `0.2`. Vertex is selected only when `VERTEX_ENABLED=true`; its service-account file and project/location must be configured.
- Everything sent to a provider goes through `ai/redaction.py` first (names, emails, Git author details, secrets).
- `LLM_PROVIDER_OVERRIDE=fake` makes every call use `ai/fake.py`. Set it in your local `.env` (1.2); CI and the test suite always set it.

### 4.3 Frontend essentials

- **Server components by default.** Add `"use client"` only for interactive parts: forms, the viva page, audio, polling.
- **Data in client components:** TanStack Query hooks in `lib/api/` wrap the typed client and call `/api/...`, so the browser sends the session cookie itself. Pages never call `fetch` directly.
- **Data in server components** (for example code highlighted with Shiki on the server): use `lib/api/server.ts`, which calls `BACKEND_URL` directly and forwards the incoming request's cookies. Never cache these responses between users.
- **Route guard:** `src/proxy.ts` checks the session cookie and role before a page loads ([design section 13](design/09-frontend.md)). Its `matcher` skips `/api`, `/_next` and static files, so API calls and assets are never redirected. It reads the role from the cookie without checking the signature, because it only decides which page to show; the backend checks the session and role on every API call. Who can open which page is in `lib/auth/routes.ts`. The wrong role sees `/no-access` at the same address, with status 403.
- **API calls go to `/api/...` on the same site.** `next.config.ts` rewrites `/api/:path*` to `BACKEND_URL`. The client adds the `X-CSRF-Token` header (read from the `csrf_token` cookie) to every request that changes data.
- **Forms:** React Hook Form + Zod. Keep Zod rules in line with the backend's Pydantic models.
- **Viva page:** a `useReducer` state machine that mirrors the server. On load and reconnect it asks `GET /vivas/{id}/next` for the real state; the server always wins.
- **Audio:** `lib/audio/` records with MediaRecorder (WebM/Opus, MP4/AAC on Safari), saves each answer to IndexedDB before uploading, and deletes it only after the server confirms.
- **Text:** all interface text comes from `messages/en.json` (and `vi.json` for S2) through next-intl. No hard-coded user-facing strings.
- **Times:** display with `lib/time.ts` in `Asia/Ho_Chi_Minh`; send UTC ISO strings to the API.
- **Accessibility:** use shadcn/ui components, label every control, keep everything reachable by keyboard.

---

## 5. Git workflow

### 5.1 Branches

We use two long-lived branches:

| Branch | What it holds | Deploys to |
| --- | --- | --- |
| `main` | Released versions only. Always working | Production (Vercel and Render deploy every merge) |
| `dev` | Everything finished so far, merged together and tested | Nothing; tested by CI and the end-to-end tests |

```mermaid
gitGraph
  commit id: "start"
  branch dev
  checkout dev
  branch feat/M3-repo-import
  commit id: "import"
  checkout dev
  merge feat/M3-repo-import
  branch feat/M6-question-pool
  commit id: "pool"
  checkout dev
  merge feat/M6-question-pool
  checkout main
  merge dev tag: "v0.2.0"
  checkout dev
  branch fix/ST4-upload-retry
  commit id: "fix"
  checkout dev
  merge fix/ST4-upload-retry
  checkout main
  merge dev tag: "v1.0.0"
```

*Work branches merge into `dev`; `dev` merges into `main` only when a version goes live.*

- **Every piece of work** starts from `dev` on a short-lived branch, and goes back into `dev` through a pull request.
- **`dev` into `main`** only when a version has to go live: for the pilot (end of sprint 2, week 8), when every feature is done (end of sprint 3, week 10) and when everything is done (sprint 4, week 11), as 5.4 and the project plan set out. Open a pull request from `dev` to `main`, check that the end-to-end tests on `dev` are green, and have the whole team agree.
- **Urgent production fix** (for example during the pilot): branch from `main` as `hotfix/<short-description>`, open a pull request into `main`, then merge `main` back into `dev` straight away so the fix is not lost.
- Never push to `main` or `dev` directly.
- Branch name: `<type>/<id>-<short-description>`, where `<id>` is a feature or page ID from the design docs.

| Type | Use for | Example |
| --- | --- | --- |
| `feat` | New behaviour | `feat/M19-waiting-room` |
| `fix` | Bug fix | `fix/ST4-upload-retry` |
| `test` | Tests only | `test/M7-validator-cases` |
| `docs` | Docs only | `docs/design-api-errors` |
| `refactor` | Code change with no behaviour change | `refactor/ai-router` |
| `chore` | Tooling, dependencies, CI | `chore/upgrade-next` |
| `hotfix` | Urgent fix to production, from `main` | `hotfix/upload-timeout` |

Start a branch and keep it up to date:

```bash
git switch dev && git pull
git switch -c feat/M19-waiting-room
# …work and commit…
git pull --no-rebase origin dev     # before opening or updating the pull request (or --rebase, see below)
git push -u origin feat/M19-waiting-room
```

Bring in the latest `dev` either way you like: merge it (`git pull --no-rebase origin dev`) or rebase onto it (`git pull --rebase origin dev`). If you rebase a branch you already pushed, push with `git push --force-with-lease`. Never force-push `main` or `dev`.

Open the pull request **into `dev`** (GitHub suggests `main` by default, so change the base branch, or make `dev` the repo's default branch in Settings → General).

### 5.2 Pull requests

- One feature or fix per pull request.
- If your pull request leaves a placeholder (a value faked until a table or route exists), a temporary rule or a decision worth a second look, add an entry to [`docs/fix-later.md`](fix-later.md) in the same pull request, and remove the entry in the one that fixes it. A bug you find but don't fix goes in [`docs/bug.md`](bug.md).
- Fill in the template in `.github/pull_request_template.md`: what and why, feature IDs, what it does against the [project plan](project/project-plan.md) (task, steps done, steps left, differences), how you tested, and the checklist below.
- At least **one approval** from another team member, and all CI checks green.
- Work branches into `dev`: **create a merge commit**, never squash, so `dev` keeps every commit of the branch with its own message. Give the pull request a short title that names the feature ID, for example `Add waiting room (M19)`. Delete the branch after merging.
- `dev` into `main`: **create a merge commit**, never squash. Squashing would give `main` commits that `dev` does not have, and the next `dev` → `main` pull request would show conflicts.
- Merging `main` back into `dev` after a hotfix: also a merge commit.

**Pull request checklist** (includes the definition of done from [design section 16](design/11-testing-and-evaluation.md)):

- [ ] Tests added or updated, and CI is green
- [ ] Works in the local Docker setup
- [ ] Migration included if models changed, and it runs up cleanly on a fresh database
- [ ] `openapi.json` and generated types updated if the API changed (6.4)
- [ ] Design docs updated if behaviour changed
- [ ] Steps done here are ticked in `docs/project/project-plan.md`, and the task too if this finishes its last step
- [ ] New pages pass the axe checks
- [ ] AI changes: "AI evidence" filled in from a real-model run on demo data
- [ ] No secrets, real student data or personal data in code, tests, logs or screenshots

### 5.3 Protecting `main` and `dev`

Turn on branch protection (or a ruleset) for both `main` and `dev`: require a pull request, one approval and the `ci` checks; block force-pushes and deletion. On a **public** repo this is free. On a **private** repo it needs GitHub Pro (free for students through the GitHub Student Developer Pack, for a repo owned by that student's own account) or a GitHub Team plan for an organisation. Options if neither applies: make the repo public (check the course rules first; it also gives unlimited free Actions minutes, and nothing secret is ever in the repo), or follow the rules by agreement.

### 5.4 Releases

We work in four two-week sprints: sprint 1 is weeks 5–6, sprint 2 weeks 7–8, sprint 3 weeks 9–10 and sprint 4 weeks 11–12. Week 12 is spare.

The team lead tags one release at the end of each sprint, plus the hand-in candidate in week 11 so that the spare week stays free. Sprint 1 is tagged on `dev`; every later release is a `dev` → `main` merge, tagged on `main`. The core gate (week 7) and every Must done (week 9) are checks in the project plan, not tags.

| Tag | Sprint | Week | Branch | Milestone |
| --- | --- | --- | --- | --- |
| `v0.1.0` | 1 (end) | 6 | `dev` | A fixture repo imports, its authorship is mapped and every student gets a validated question pool |
| `v0.2.0` | 2 (end) | 8 | `main` | First live version: the core flow and its safeguards, for the team test run and the pilot |
| `v0.3.0` | 3 (end) | 10 | `main` | Feature complete: every Must feature plus S3, S7, S8, S9 and S19 |
| `v1.0.0` | 4 (middle) | 11 | `main` | Everything is done: documents, evaluation report and demo video, plus S18 and S5 if merged by 8 January 2027 |
| `v1.0.1` | 4 (end) | 12 | `main` | Only if a fix is made in the spare week, before submission |

---

## 6. Shared contracts

Frontend and backend build against these shapes from week 5. The full endpoint list is in [design section 12](design/08-api.md); these are the details every endpoint shares.

### 6.1 Errors

Every error response has this body:

```json
{ "error": { "code": "conflict", "message": "This viva is not waiting for an answer." } }
```

| Code | HTTP | When |
| --- | --- | --- |
| `validation_error` | 422 | Request body or query is invalid; `error.fields` maps each invalid field to a message, for example `{ "answer_seconds": "Must be between 45 and 120" }`. FastAPI's default 422 body is replaced by this shape |
| `unauthenticated` | 401 | No valid session |
| `not_found` | 404 | Missing, or exists but the user may not see it (never 403, so IDs cannot be probed) |
| `conflict` | 409 | Action does not fit the current state (for example the viva state) |
| `viva_window_closed` | 409 | Outside the viva window or grace period |
| `seb_required` | 403 | Assignment requires Safe Exam Browser and the header check failed |
| `csrf_failed` | 403 | Missing or mismatched `Origin` or `X-CSRF-Token` on a request that changes data |
| `rate_limited` | 429 | Too many requests: sign-in (60-second pause after 5 failures), password reset (3 per email per hour), invites (100 per course per hour) |
| `file_too_large` | 413 | An audio upload over 5 MB or a CSV over 1 MB |
| `ai_unavailable` | 503 | All AI providers failed after fallback |
| `internal_error` | 500 | Unexpected error (reported to Sentry) |

The message is safe to show to users. It never contains stack traces, SQL or personal data. Every response also carries an `X-Request-ID` header, written to the logs and Sentry; put it in bug reports.

### 6.2 Lists

```json
{ "items": [ … ], "total": 57, "page": 1, "page_size": 25 }
```

Query: `?page=1&page_size=25` (maximum 100) and `?sort=field` or `?sort=-field` for descending.

### 6.3 Key shapes for sprints 1 and 2 (weeks 5–8)

**Job** (`GET /jobs/{id}`, polled every 2 seconds):

```json
{
  "id": "6c1e…", "type": "import", "target_id": "a90b…", "status": "running",
  "progress": 40, "current_step": "mapping",
  "steps": ["cloning", "mapping", "picking_hot_spots"],
  "error": null
}
```

`type` is `import`, `generate`, `top_up`, `score` or `export`, and `status` is `queued`, `running`, `done` or `failed` ([design section 11](design/07-data-model.md)). `progress` is 0–100. `steps` is not stored: it is a fixed list per job type, defined next to the job's handler in `jobs/handlers.py`, and the job writes `current_step` as it moves through them. On `failed`, `error` holds a message that is safe to show; the technical detail stays in `log`, which the API does not return.

A job that saves student data calls `ctx.hold_course(session)` before its first write. It locks the course, so a privacy delete can't run in between, and ends the job if a delete has already stopped it.

**Question** (one item of `questions` in `GET /students/{id}/questions?assignment=`):

```json
{
  "id": "3f2c…", "type": "why", "difficulty": "medium",
  "text": "Why does chargeOrder pass order.getId() as the idempotency key to the gateway?",
  "file_path": "src/main/java/shop/payments/ChargeService.java", "start_line": 40, "end_line": 44,
  "code": { "path": "src/main/java/shop/payments/ChargeService.java", "first_line": 34, "text": "public Receipt chargeOrder(Order order) { …" },
  "expected_points": ["A retry after a timeout could charge the customer twice", "The key lets the gateway recognise a repeated request"],
  "source": "ai",
  "validator": { "passed": true, "message": null },
  "selected": true, "locked": false
}
```

`type` is `explain`, `why`, `what_if` or `trace`; `difficulty` is `easy`, `medium` or `hard`. `code` is the cited lines, or the hot-spot function around them, with a few lines either side; `first_line` is the file line number of its first line. `source` is `ai` for a generated question or `manual` for one staff wrote by hand (S8), which can't be regenerated. Dropped questions are not listed. `validator` is the latest validator run: when it failed, `message` is the first failed check's reason, and the question can't be selected. The stored `validation_log` keeps every run, one entry per check, named after the five M7 checks in order: `file_exists`, `snippet_matches_lines`, `lines_owned_by_student`, `identifiers_exist`, `valid_question_shape`. `locked` is true once a student has seen the question in a viva; it can then no longer be edited, dropped or replaced (M8). The pool around the questions also has the student, its status (`waiting`, `generating`, `needs_approval`, `approved`), the mix, `approved_at`, the low-contribution flag, `short_viva_questions` and the student's pool regeneration job.

**Next turn** (`GET /vivas/{id}/next`):

```json
{
  "session_id": "9a7d…", "state": "question_shown",
  "turn": {
    "id": "b21f…", "kind": "question", "index": 3, "total": 8,
    "text": "In ChargeService.java you wrote a retry loop. Why does it pass the order ID as the idempotency key?",
    "code": { "file_path": "src/main/java/shop/payments/ChargeService.java", "start_line": 40, "end_line": 44, "snippet": "…" }
  },
  "timing": {
    "thinking_seconds": 10, "answer_seconds": 90, "read_aloud_seconds": 10,
    "shown_at": "2026-11-20T02:13:30Z", "answer_deadline": "2026-11-20T02:15:20Z",
    "seconds_left": 90
  },
  "replays_left": 1,
  "queue": null
}
```

`state` uses the stored state values from [design section 10](design/06-viva-state-machine.md). `turn.kind` is `question` or `follow_up`. While waiting for a place: `"state": "waiting"`, `"turn": null` and `"queue": { "position": 2, "estimated_wait_seconds": 420 }`, the same `VivaQueueOut` object `GET /vivas/{id}/queue` returns (once promoted to `question_shown`, `GET /vivas/{id}/queue` returns `{ "position": 0, "estimated_wait_seconds": 0 }`). `timing` already includes any extra-time accommodation (S5) and per-type timings (S16), so the frontend never calculates times itself. `shown_at` is set by the server the first time it serves a turn and never moves. `answer_deadline` is `shown_at` plus `read_aloud_seconds` (0.4 seconds per word of the question, 3 to 30 seconds), any thinking time and `answer_seconds`; it never moves on normal turns or reloads, except when a paused viva is continued (`POST /vivas/{id}/continue` shifts any open turn's `answer_deadline` forward by `continue_time - paused_at`, capped at the viva grace deadline, and clears `paused_at`; the student's first `/attach` after that adds the time until they were back, with the same cap). After a reload, `/next` returns the same turn with a smaller `seconds_left`; the countdown runs to `answer_deadline`, never from the full limit. `replays_left` is currently a server constant (`1` while a turn is active) because replays are not stored on the server yet ([fix-later](fix-later.md)). Other `state` values the page must handle: `"interrupted"`, `"paused"` (with `"paused_reason": "interruptions"` or `"technical_problem"`, and `"turn": null`) and `"submitted"`.

**Answer upload** (`POST /vivas/{id}/answers`, `multipart/form-data`):

| Field | Type | Notes |
| --- | --- | --- |
| `turn_id` | string | The turn being answered |
| `audio` | file | `audio/webm` or `audio/mp4`, at most 5 MB |
| `speech_start_ms` | number | Browser's first-speech mark, in ms after recording started (end of the thinking time, or Start answering now), or `null` for no speech |
| `pauses_ms` | JSON string (number list) | JSON-encoded array of non-negative integers (each silence over 2 seconds inside the answer, in ms) |
| `clicked_line` | number | S17 only: the line the student clicked |
| `click_ms` | number | S17 only: ms from the question to the click |
| `saved_before_reload` | boolean | True when the audio is sent again from the browser's copy: after a reload, or on a retry after a failed upload or one refused as late |
| `recorded_at` | ISO 8601 UTC string (optional) | When recording started, by the server's clock (stored on `Turn.started_at`); required when uploading a `saved_before_reload` clip after `answer_deadline` |

Response: `{ "turn_id": "…", "transcript": "…" }`. The client shows the transcript for 3 seconds, then calls `/next`; the follow-up decision runs during that call, and the next turn's clock starts when it answers. The full order of calls is the diagram in [design section 6](design/03-voice-and-integrity.md). Uploading the same `turn_id` twice returns the first result (safe to retry).

The server stores `audio_seconds`, `speech_start_ms`, `longest_pause_ms` and, for S17, `clicked_line` and `click_ms` on the answer's `Turn` ([design section 11](design/07-data-model.md)). It checks `speech_start_ms` and the pauses against Whisper's segment timestamps, so a cough or a click does not count as speech, and it measures `audio_seconds` from the timestamps in the file (empty only when they can't be read). An upload is accepted until the turn's `answer_deadline` plus a few seconds for the network; a recording saved before a reload is accepted late if it was recorded before the deadline. After the deadline with nothing uploaded, the server closes the turn as "no answer". The **slow start**, **long pause**, **no answer** and **point-to-line miss** flags (M14, S17) come from these fields, never from the browser's clock.

**Integrity events** (`POST /vivas/{id}/events`, sent in batches):

```json
{ "events": [ { "type": "tab_hidden", "at": "2026-11-20T02:14:05Z" }, { "type": "tab_visible", "at": "2026-11-20T02:14:19Z" } ] }
```

Browser event types: `tab_hidden`, `tab_visible`, `blur`, `focus`, `fullscreen_exit`, plus `reload` (accepted for client compatibility and ignored). `POST /vivas/{id}/attach` is the single authoritative reload counter and writes `reload` events with `source="server"`. The backend also adds `second_tab`, `slow_start`, `long_pause`, `no_answer`, `line_miss`, `short_answer`, `silent_audio`, `second_voice` (C9), `injection`, `sharing_stopped` and `technical_problem` itself.

**One active tab.** The viva page calls `POST /vivas/{id}/attach` when it opens and sends the returned `tab_token` as `X-Viva-Tab` on every live viva request (`/start`, `/queue`, `/next`, `/answers`, `/events`, `/technical-problem`, `/finish`). Opening the viva somewhere else issues a new token; the older tab then gets `409 conflict` (logging at most one server `second_tab` event per session per minute on a started viva) and shows "This viva is open elsewhere".

### 6.4 Keeping API types in sync

The backend owns the API description; the frontend generates its types from it.

```bash
# after any API change, from the repo root
docker compose exec -T backend python -m vivacode.export_openapi > frontend/src/lib/api/openapi.json
cd frontend && npm run gen:api
```

`-T` matters: without it Docker adds terminal characters to the output and the JSON file breaks. `export_openapi` prints only the JSON (no log lines). Outside Docker, run `uv run python -m vivacode.export_openapi --output ../frontend/src/lib/api/openapi.json` from `backend/` instead of redirecting: on Windows a redirect writes CRLF line endings, so the file no longer matches what CI generates. In `package.json`, `gen:api` is `openapi-typescript src/lib/api/openapi.json -o src/lib/api/schema.d.ts`.

Commit both files. CI regenerates them and fails if they differ from what is committed, so the frontend can never silently fall behind the backend.

---

## 7. Testing

The full strategy is in [design section 16](design/11-testing-and-evaluation.md). This section is how to write and run the tests.

### 7.1 Backend (pytest)

```text
backend/tests/
├── conftest.py            # test database, app client, fake AI provider, factories
├── factories.py           # helpers that create users, courses, vivas…
├── unit/                  # pure logic: analysis, validator, state machine, timing, integrity rules
├── integration/           # API routes through the test client, with a real Postgres
└── fixtures/
    ├── build_repos.py     # builds the fixture Git repos from their scripts
    └── repos/<name>/      # script.yaml (commits to make) + expected.yaml (expected authorship and hot spots)
└── transcription/
    ├── check_wer.py       # word error rate check (7.3)
    ├── expected/          # hand-written transcripts
    └── audio/             # test recordings, copied in locally; ignored by Git
```

- **Fixture repos are generated, not committed.** Git cannot store a repository inside a repository cleanly, so each fixture is a `script.yaml` listing commits (author, date, files, contents). `build_repos.py` builds them into a temporary folder once per test session. The five fixtures are `single_author` (Java), `even_split` (Java), `moved_code` (Java), `squashed_merge` (JavaScript, HTML, CSS) and `late_large_commit` (JavaScript, HTML, CSS).
- **Database:** integration tests run against a real Postgres (Docker locally, a service container in CI). Each test runs in a transaction that is rolled back. Tests that need real commits, such as the job worker's `SKIP LOCKED` claim, empty the tables afterwards instead.
- **AI:** tests always use the fake provider. A test that needs a real provider is marked `@pytest.mark.real_ai`, and those are skipped unless you run `pytest -m real_ai` with keys set. CI never runs them.
- **Names:** `test_<what>_<condition>_<expected>`, for example `test_validator_invented_identifier_fails`.
- **Coverage:** at least 80% on the analysis, validator and viva state machine code ([design section 14](design/10-quality-security-privacy.md)), checked in CI:

```bash
docker compose exec backend pytest --cov=vivacode --cov-report=term-missing
docker compose exec backend coverage report --fail-under=80 \
  --include="src/vivacode/analysis/*,src/vivacode/questions/validator.py,src/vivacode/viva/*"
```

### 7.2 Frontend

- **Unit and component tests:** Vitest and React Testing Library, next to the file (`audio-recorder.test.tsx`). Run `npm test`.
- **End-to-end:** Playwright in `frontend/tests/e2e/`. Install Chromium once with `npx playwright install chromium`, start the stack with `docker compose up` (it seeds the demo accounts, which the tests sign in with) and the fake AI provider, then run `npm run test:e2e`; `npm run test:e2e:report` opens the report with a trace of each failed test. Tests run one at a time because they share the demo data. Helpers are in `tests/e2e/support/`: `AppApi` sets up data through the API as the demo lecturer (adding a student, sending an invite) with the same `Origin` and `X-CSRF-Token` headers the browser sends, and `Inbox` reads the emails in Mailpit (`E2E_MAILPIT_URL`, default `http://127.0.0.1:8025`) so a test opens invite and reset links the way a person would. A test that adds people uses a fresh `e2e-…@vivacode.test` email, never changes a demo account's password, and takes everyone it added out of the demo course at the end. A test that generates questions or opens vivas calls `courseWithImportedRepo()` (`support/course.ts`), which makes a course of its own with a new lecturer, one student with an account and the `single_author` fixture repo. A test that needs a viva under way uses `courseWithOpenViva()`, `prepareViva()` and `answerQuestion()` (`support/viva.ts`), and can shorten its timings or change the cap. A test that takes a viva calls `silenceSpeech(page)` (`support/speech.ts`) before the page opens, or the questions are read aloud through your speakers, and `sayInNextAnswer(page, text)` to choose what the fake AI hears in one answer. The app only clones GitHub addresses, so the fixture is imported by `python -m tests.fixtures.import_into_stack` inside the backend container, which runs the real import job on it. In CI, `.github/workflows/e2e.yml` starts the same stack and runs them on every push to `dev` and `main` and on pull requests into `main`; when it fails, download the `playwright-report` artifact.
- **Fake microphone:** `playwright.config.ts` launches Chromium with `--use-fake-ui-for-media-stream`, `--use-fake-device-for-media-stream` and `--use-file-for-fake-audio-capture=tests/e2e/fixtures/answer.wav`, so the voice viva runs without a real mic. `answer.wav` is a 7-second spoken sample answer (16 kHz mono); without it Chromium's fake mic only beeps, so the config stops with an error if the file is missing. `fake-microphone.spec.ts` checks the browser really hears it.
- **Accessibility:** each main page has an axe check in its end-to-end test: call `expectNoAxeViolations(page, "P2 Accept invite, new account")` from `tests/e2e/support/axe.ts` once the page has loaded, and again for each state worth checking (an error, a second step). It runs axe's WCAG 2.1 A and AA rules ([design section 14](design/10-quality-security-privacy.md)) and attaches the full report to the test. A problem already logged in [bug.md](bug.md) can go in `KNOWN_ISSUES` in the same file, so the tests stay green while it waits for a fix; remove it in the pull request that fixes it.
- **Design tokens:** `npm run lint:tokens` runs `scripts/check-design-tokens.mjs`, which fails on hard-coded colours outside `src/styles/globals.css` ([UI style guide](ui-style-guide.md), rule 1). Its own tests are in `scripts/check-design-tokens.test.mjs` and run with `npm test`.

### 7.3 Prompt and load tests

- **Prompt regression:** run before merging any change to `backend/prompts/` or to model names, and attach the summary to the pull request. From `promptfoo/`, with Node.js 26 and your own key in `.env`:

```bash
uv run --project ../backend npx promptfoo@0.128.0 eval --filter-providers groq   # or gemini
uv run --project ../backend npx promptfoo@0.128.0 eval -c viva.yaml --filter-providers groq
uv run --project ../backend npx promptfoo@0.128.0 eval -c validator.yaml         # no key needed
```

  The first sends the app's real prompt for one student of each fixture repo, through the app's own provider client, and checks the answers: valid JSON, at least 75% of the questions passing the validator on the first try, the requested mix, no question that gives away an expected point, and no effect from the 'ignore your instructions' comment in `even_split`. `--filter-providers fake` runs the same cases with no key, to check the set-up. The second (`viva.yaml`) sends made-up answers to the follow-up and scoring prompts: a follow-up only when one is needed, nothing given away, scores that quote the answer, and an 'ignore your instructions' in an answer that is reported and earns nothing. The third gives the validator good and bad questions, and checks that the comment in `even_split` is flagged. Filter the first two by provider, or all three run. On Windows, write `npx.cmd` instead of `npx`: uv can't start the plain name. `promptfoo view` opens the results. The hint check only compares words, so read the follow-up questions after each run. The same runs start by hand in GitHub Actions (`prompt-tests.yml`).
- **Load:** `uvx locust -f load-tests/locustfile.py --host http://127.0.0.1:8000 --headless -u 21 -r 21` against a local stack with `LLM_PROVIDER_OVERRIDE=fake`. It simulates 20 students taking vivas at once and a lecturer watching the Vivas list, at the pace of real students, so one run takes about an hour; it then prints PASS or FAIL for each check and exits with 1 if one failed. Before each run, `python -m vivacode.seed --load-test` in the backend container adds a separate course, `LOAD101`, with 20 students (`loadtest01@vivacode.test` to `loadtest20@vivacode.test`, the demo password) and open vivas, or deletes their vivas and opens new ones. In `.env`, set `COOKIE_SECURE=false`, because the script signs in over plain `http` and Python clients don't send secure cookies there, and `FAKE_TOKENS_PER_MINUTE=8000`, which makes the fake provider refuse calls over Groq's free limit, so the concurrency cap, waiting room and scoring queue are exercised. The fake has no fallback model, so the test is stricter than production. The script calls the backend directly, so it sends the `Origin` and `X-CSRF-Token` headers the way the browser does. To try a change to the script quickly, set `LOAD_TEST_SPEED=40` and multiply the token limit by 40 too; that doesn't count as a result. Run before the pilot.
- **Capacity:** `python -m vivacode.seed --large-course` in the backend container adds a course with 200 students in 50 teams, `LARGE101` (see [demo-data.md](demo-data.md)). Open the staff pages in it on a production build (`npm run build`, then `npx next start`): each should show its content in under 2 seconds.
- **Transcription check:** before the pilot (week 9) and after it (week 10), `docker compose exec backend python tests/transcription/check_wer.py` sends the 20 test recordings to Groq Whisper and prints the word error rate against the hand-written transcripts. Needs `GROQ_API_KEY`. The recordings are team members' voices: keep them in the team's private shared drive, not in Git, and copy them into `backend/tests/transcription/audio/` (ignored by Git) to run the check.

---

## 8. Database and AI prompts

### 8.1 Migrations

1. Change or add models in `models/`.
2. `alembic revision --autogenerate -m "add viva slot"`.
3. **Read the generated file.** Autogenerate misses some things (check constraints, renamed columns, data changes). Fix it by hand.
4. `alembic upgrade head`, then `alembic downgrade -1` and `upgrade head` again to prove it reverses.
5. Commit the model change and the migration in the same pull request.

Rules:

- Never edit a migration that is already on `dev` or `main`. Write a new one.
- If another migration reached `dev` after you branched, your migration and that one both follow the same parent, and `alembic upgrade head` fails with "multiple heads". Git does not show this as a conflict, and CI may have tested your pull request against an older `dev`. So before a pull request with a migration merges, merge `dev` into it and run `alembic heads`. If it lists two, change your own migration's `down_revision` to the revision that came from `dev`, then run `alembic upgrade head` again. Reviewers check this too.
- Fixed value lists (role, status, state, type) are text columns with a check constraint ([design section 11](design/07-data-model.md)). Adding a value means a migration that updates the constraint.
- Production runs `alembic upgrade head` on every deploy, so a broken migration breaks the deploy. Test on a fresh database first.

### 8.2 Prompts

- Prompts live in `backend/prompts/` as Markdown files named `<task>.v<N>.md`, with a **system** part and a **data** part separated by headings.
- To change a prompt, **copy it to the next version** (`v3` → `v4`), edit the copy, and switch the task's version constant in `ai/prompts.py`. Old versions stay so stored outputs can be traced back.
- Student code and transcripts go only into the data part, inside the delimiters the prompt defines. Never put them in the system part.
- Every prompt change needs a promptfoo run (7.3).

---

## 9. Adding a feature end to end

1. **Find the spec.** Look up the feature ID in [design section 3](design/01-overview-and-scope.md), its spec in section 5 or 6, its page in section 13, its endpoints in section 12 and its tables in section 11.
2. **Branch** from `dev`: `feat/<ID>-<short-name>` (5.1).
3. **Model and migration** if data changes (8.1).
4. **Schemas** in `schemas/` for request and response bodies.
5. **Service** in `services/` with the business rules, plus unit tests.
6. **Router** in `api/` with role checks from `api/deps.py`, plus integration tests (including a test that the wrong role gets `not_found`).
7. **Export the API description and regenerate types** (6.4).
8. **Frontend:** page under `app/`, components under `features/<area>/`, query hooks in `lib/api/`, text in `messages/en.json`, plus component tests.
9. **End-to-end test** if it adds or changes a user flow.
10. **Docs:** update the design docs if behaviour changed, and the lecturer or student guide if users see it.
11. **Pull request into `dev`** with the checklist (5.2).

---

## 10. CI and deployment

### 10.1 GitHub Actions workflows

| Workflow | Runs on | What it does |
| --- | --- | --- |
| `ci.yml` | Every pull request (one into `dev` that changes only `docs/` or the root `README.md` runs just the hooks and the secret scan) and every push to `main`, and by hand on `dev` about twice a week (pushes to `dev` are off for now to save Actions minutes, see `docs/fix-later.md`) | All pre-commit hooks (file hygiene, Ruff, gitleaks on the whole history), ESLint and the design-token check (`npm run lint`), TypeScript check, backend tests with a Postgres service container, a migration drift check and the coverage gate, frontend unit tests, the `openapi.json` and types up-to-date check, frontend build. Its last job, `ci`, passes only when every other job passed; branch protection requires that one check. Prettier is not a hook yet: adding it would reformat about 180 frontend files, so the Frontend owner adds it with a `.prettierrc` in one formatting-only pull request |
| `e2e.yml` | Every push to `main` and every pull request into `main`, and by hand on `dev` about twice a week (pushes to `dev` are off for now to save Actions minutes, see `docs/fix-later.md`) | Builds the stack with Docker Compose and runs Playwright with the fake microphone and fake AI |
| `prompt-tests.yml` | Manual (`workflow_dispatch`), with a choice of provider | The validator cases, then question generation, follow-ups and scoring on the fixture repos with the Actions secret `GROQ_API_KEY` or `GEMINI_API_KEY` (and the variable `GEMINI_MODEL`). The results are kept as an artifact for 14 days |
| `tick.yml` | Every 15 minutes (`cron`), and by hand | Calls `POST /api/v1/internal/tick` with the `X-Cron-Secret` header, using the Actions secrets `PRODUCTION_API_URL` (the Render backend's address) and `CRON_SECRET` (the same value as on Render). Retries for a minute while a sleeping server wakes. Runs only when the repository variable `TICK_ENABLED` is `true` (off until production is live), and does nothing and passes while either secret is missing |

### 10.2 Deploying

- **Frontend:** Vercel project with root directory `frontend/`, production branch `main`. Environment: `BACKEND_URL`, `NEXT_PUBLIC_SENTRY_DSN`. Turn **preview deployments off** (Settings → Build and Deployment → Ignored Build Step: "Only build production"). There is no test backend, so a preview of `dev` or a pull request would talk to production, and its address would fail the CSRF origin check anyway.
- **Backend:** Render web service from `backend/Dockerfile`, deploying `main`. Start command: `alembic upgrade head && uvicorn vivacode.main:app --host 0.0.0.0 --port $PORT --workers 1`. Health check path: `/api/v1/health`. No secret file is needed, because Vertex AI is not used.
- **Database:** Supabase. Use the **session pooler** connection string for `DATABASE_URL`, because the direct connection on Supabase's free plan is IPv6-only and Render connects over IPv4. Change the start of the copied string from `postgresql://` to `postgresql+psycopg://` so SQLAlchemy uses the psycopg 3 driver.
- **Audio storage:** Supabase Storage through its S3 connection. Create a **private** bucket (the backend only hands out signed links that last 5 minutes), turn on the S3 connection under Storage → Settings, and create an S3 access key there. `STORAGE_ENDPOINT` is the endpoint shown there (`https://<project>.storage.supabase.co/storage/v1/s3`), `STORAGE_REGION` the project's region (signing fails with any other), `STORAGE_BUCKET` the bucket's name, and `STORAGE_KEY_ID` and `STORAGE_SECRET` the access key. With `STORAGE_ENDPOINT` set, the backend refuses to start until the other four are set too.
- **Config:** every variable from `.env.example` ([design section 18](design/12-deployment.md)) is set in Render; `.env.example` is the checklist.

Full step-by-step setup goes in `docs/deployment-guide.md` (one of the documents to hand in).

### 10.3 Backups and restoring one

The backup runs in its own small **private** repo, [`vivacode-backups`](https://github.com/ngtt-binh/vivacode-backups), because this repo is public and anyone signed in to GitHub can download a public repo's workflow files. Ask its owner for access. Its `backup.yml` runs every night at 02:00 Vietnam time (and by hand from the Actions tab). It dumps only our tables (`--schema=public`) with Postgres 17's `pg_dump`, encrypts the file with GPG (AES-256) using `BACKUP_ENCRYPTION_KEY`, and stores it as a workflow artifact named `db-backup-<time>` that GitHub deletes after 7 days. That repo needs the Actions secrets `DATABASE_URL` (production's session-pooler string, as on Render) and `BACKUP_ENCRYPTION_KEY`; a run without them fails, so a green run always means there is a backup. Generate the key once with `python -c "import secrets; print(secrets.token_urlsafe(48))"` and keep a copy in the team vault: without it no backup can be restored.

To restore, download the artifact from the run's page, unzip it, then:

```bash
# 1. Decrypt (asks for BACKUP_ENCRYPTION_KEY)
gpg --decrypt --output vivacode.dump vivacode-<time>.dump.gpg

# 2. Restore into an empty database, never straight over production. --clean --if-exists
#    replaces the public schema the new database already has.
createdb -h <host> -U <user> restore_check
pg_restore -h <host> -U <user> --no-owner --no-privileges --clean --if-exists -d restore_check vivacode.dump
```

For the restore drill (design section 14), restore into a scratch database (locally: copy the file into the `db` container with `docker compose cp`, then run the two commands there with `-U vivacode`), compare the tables, the row counts of `user` and `course` and `alembic_version` with the source, and drop it. Delete the decrypted file afterwards: it holds real student data.

---

## 11. Security and data rules for developers

- **No secrets in Git**, ever: not in code, tests, fixtures, screenshots or pull request descriptions. The pre-commit secret scanner and CI catch most mistakes. If a key leaks, revoke it at the provider immediately and replace it; deleting the commit is not enough.
- **No real student data outside production.** Develop and test with seed data, fixture repos and your own repositories only. Never download pilot audio, transcripts or classmates' repos to a laptop.
- **Groq is the only AI provider.** Every course, demo or real, uses only Groq ([design section 9](design/05-ai-design.md)). Gemini and Vertex AI are not used: don't set their keys in production. Do not add code paths that bypass the router.
- **Don't log personal data:** no transcripts, code, emails, names, tokens or audio keys in logs or Sentry. Sentry collects no user info, bodies, cookies or stack-frame variables (`data_collection` in `monitoring.py`, sentry-sdk 3's replacement for `send_default_pii=False`), and `scrub_event` redacts every message before a report is sent. Unexpected errors are reported where they are caught (the 500 handler and the job worker), not from the logs
- **Check permissions in every route** with the helpers in `api/deps.py`, and add an integration test that another user gets `not_found`.
- **Student code is untrusted.** It is never executed: only read as text and Git history. Clone into a temporary folder and delete it afterwards.
