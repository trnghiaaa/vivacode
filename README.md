# VivaCode

VivaCode is a web app that reads a team's Git history, maps who wrote each function, generates grounded oral exam (viva) questions about each student's own code and runs a short spoken viva in the browser. It gives lecturers transcripts, audio recordings, rubric scores with transcript evidence, and integrity flags. The AI never sets a grade, the lecturer reviews the evidence and always makes the final decision.

**Live preview:** <https://vivacode.vercel.app/>

The live site runs the latest release from `main`, so it can be behind what this README describes. After a quiet period the server needs about a minute to wake up, so reload if the first request fails. The demo password below is for local use only.

## How it works

1. **Course, team and viva setup:** Lecturers create a course and assignment, then add tutors, students and teams through email invites, shareable links or CSV imports. Before vivas open, they configure the viva window, concurrency cap and time limits (10 s thinking, 90 s answer by default).

2. **Repository import and authorship analysis:** A lecturer links each team's public or private GitHub repository at a chosen commit. A background job clones the repo without ever executing student code, skipping starter templates and excluded files. It maps Git authors to students (using automatic GitHub noreply matching plus manual review) and computes per-function `git blame` authorship. It then picks 4–6 hot spots per student by complexity, size, churn, late commits and ownership. It also flags author/pusher mismatches, late pushes and instruction-like comments.

3. **Grounded question generation and approval:** VivaCode generates roughly 12 questions per student across four types (`explain`, `why`, `what_if`, `trace`) at three difficulty levels, each citing specific files and lines. A validator verifies that every cited file, snippet, identifier and student owner matches the repository and failed questions are regenerated or dropped. Staff then review, edit or drop items to approve 8 questions per student before opening vivas.

4. **Consent, mic check and waiting room:** Before starting, students review what data is collected, record their consent and pass a short microphone check. If the assignment's concurrency cap is full, they wait in a live queue until a slot opens.

5. **Spoken viva with safeguards:** Vivas run fullscreen in a single browser tab on laptops or desktops. Each question appears alongside its code snippet and is read aloud. After the thinking countdown, the student answers by voice under a server-enforced deadline. Answers are transcribed automatically, with up to 2 AI follow-ups per question (6 per viva). VivaCode tracks reloads (pausing after repeated interruptions until staff resume it) and logs flags for slow starts, long pauses, tab or fullscreen exits, second tabs, silent audio and prompt injection attempts.

6. **Scoring, review and administration:** After submission, VivaCode scores **Understanding**, **Reasoning** and **Ownership**, backing each score with a transcript quote and flagging any score above 0 that has none. Lecturers can list the class with flagged vivas first, play back audio, inspect transcripts and flags, override scores with a note and record the final decision. They can also reset a viva to a new attempt with unseen questions or export results to CSV. Every sensitive action is recorded in an audit log, alongside daily AI usage monitoring and data deletion or retention controls.

**Stack:** Next.js 16 / TypeScript (`frontend/`), FastAPI / Python 3.12 / SQLAlchemy 2.0 (`backend/`), PostgreSQL 17, Mailpit and Docker Compose.

## Quick start (one command)

### Prerequisites

- **Docker Desktop** (on Windows, turn on WSL 2 and clone the repo inside WSL, not under `C:\`, or file watching and Git line endings cause problems)
- Optional on the host: **Node.js 26 LTS**, **Python 3.12**, and **uv** (for frontend unit/end-to-end tests, API type generation and pre-commit hooks)

### 1. Create `.env`

```bash
cp .env.example .env
```

`.env.example` sets `LLM_PROVIDER_OVERRIDE=fake` by default, so you do not need any AI API keys to run VivaCode locally.

### 2. Generate the three required secrets

Set `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, and `CRON_SECRET` in `.env`. For the Docker setup, `docker-compose.yml` overrides `DATABASE_URL`, `SMTP_HOST`, and `SMTP_PORT` automatically. Those three `.env` entries are only needed when running the backend outside Docker per [docs/engineering-guide.md](docs/engineering-guide.md) §1.4.

```bash
# SESSION_SECRET and CRON_SECRET (run once for each)
docker compose run --rm --no-deps backend python -c "import secrets; print(secrets.token_urlsafe(48))"

# TOKEN_ENCRYPTION_KEY (32-byte URL-safe base64 key)
docker compose run --rm --no-deps backend python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
```

If host port `5432` is already in use, override the Postgres host port by setting `DB_PORT` (for example `DB_PORT=5433`) in `.env` (it is Compose-only and intentionally omitted from `.env.example`).

### 3. Start everything

If you will run the frontend or end-to-end tests, install their packages first: `cd frontend && npm ci && cd ..`. On Linux and WSL, starting Docker first can create `frontend/node_modules` owned by root, and `npm ci` then fails.

```bash
docker compose up --build -d
```

This builds and starts Postgres, Mailpit, the backend and the frontend in the background.

Useful Docker commands:

- Follow logs: `docker compose logs -f backend frontend` (if the app does not load, check `docker compose logs backend`)
- Stop all services: `docker compose down`
- Reset the database and demo data from scratch: `docker compose down -v && docker compose up -d`
- After a change to `frontend/package-lock.json`, renew the anonymous `node_modules` volume: `docker compose up --build -V`

### Local URLs

- Frontend: http://localhost:3000 (open via `localhost`, not `127.0.0.1:3000`, so the CSRF `Origin` check passes)
- Backend API docs: http://localhost:8000/api/v1/docs
- Mailpit inbox: http://localhost:8025

### Demo accounts and data

On startup, the backend applies database migrations and seeds the database (`python -m vivacode.seed`) with the following demo accounts. The password for all of them is `VivaCode-Demo-2026`:

| Role | Email | Name |
| --- | --- | --- |
| Lecturer | `lecturer@vivacode.test` | Demo Lecturer (owns the course) |
| Tutor | `tutor@vivacode.test` | Demo Tutor |
| Student | `student1@vivacode.test` to `student5@vivacode.test` | An Nguyen, Binh Tran, Giang Vo (students 1, 2 and 5, Team 1); Chi Le, Dung Pham (students 3 and 4, Team 2) |

The seed also creates the demo course `DEMO101` with the assignment "Team project", two teams with a sample repo each, their questions, one finished viva and one open one. Each student starts at a different step: see [docs/demo-data.md](docs/demo-data.md). Running it again never undoes what you changed in the app, but it gives the demo accounts their password and role back, clears a sign-in lockout, and opens the viva window again if it has closed. If the seed fails, it prints a warning in the backend log and the server starts anyway.

## Running the tests

Automated tests use the fake AI provider (`LLM_PROVIDER_OVERRIDE=fake`), so no paid AI keys are needed.

### Backend (unit, integration and coverage gate)

With Docker Compose running (integration tests run against a real Postgres database):

```bash
docker compose exec backend pytest
```

Run the coverage gate (minimum 80% on `analysis/`, `questions/validator.py`, and `viva/`):

```bash
docker compose exec backend pytest --cov=vivacode --cov-report=term-missing
docker compose exec backend coverage report --fail-under=80 \
  --include="src/vivacode/analysis/*,src/vivacode/questions/validator.py,src/vivacode/viva/*"
```

### Frontend (unit tests, lint and typecheck)

These run on your machine, not in Docker, so they need Node.js 26:

```bash
cd frontend
npm ci                            # once, and after package-lock.json changes
npm test
npm run lint
npm run typecheck
```

`npm run lint` runs ESLint and the design-token check (`npm run lint:tokens`).

If `npm ci` fails with a permission error on Linux or WSL, Docker created the folder first. From the repo root, run `sudo chown -R "$USER" frontend/node_modules` and try again.

### End-to-end tests (Playwright with fake microphone)

Keep the stack running with `docker compose up -d`, then:

```bash
cd frontend
npm ci                            # once, if you haven't already
npx playwright install chromium   # once
npm run test:e2e
npm run test:e2e:report           # open the HTML report
```

### Pre-commit hooks and secret scan

Run hooks on the files you changed:

```bash
uvx pre-commit run --files <changed-files>
```

On macOS/Linux you can also install hooks once (`uv tool install pre-commit && pre-commit install`) and run `pre-commit run --all-files`.

### Prompt regression and load tests

See [docs/engineering-guide.md](docs/engineering-guide.md) §7.3 for running `promptfoo` prompt evaluations and the `locust` load test.

## Repository layout and documentation

```text
vivacode/
├── backend/                  # FastAPI app, SQLAlchemy models, Alembic migrations, prompts, and pytest suite
├── frontend/                 # Next.js app, shared UI components, Vitest unit tests, and Playwright e2e tests
├── promptfoo/                # Prompt regression test configs and validator cases
├── load-tests/               # Locust load-test scripts
├── docs/                     # Design specification, engineering guide, UI style guide, and project docs
├── .github/                  # GitHub Actions workflows (CI, e2e, prompt tests, tick, backups) and PR template
├── docker-compose.yml        # Local stack: Postgres, Mailpit, backend, and frontend
├── .env.example              # Environment variable template
└── .pre-commit-config.yaml   # Formatting, linting, and secret-scan hooks
```

### Documentation

- [docs/engineering-guide.md](docs/engineering-guide.md): setup details, repo conventions, Git workflow, API type sync, testing, and CI/deployment
- [docs/deployment-guide.md](docs/deployment-guide.md): how to put your own copy online step by step, with every environment variable
- [docs/design/README.md](docs/design/README.md): full design specification index
- [docs/ui-style-guide.md](docs/ui-style-guide.md): visual design tokens, typography and component rules
- [docs/demo-data.md](docs/demo-data.md): what is in the seeded demo course and how to use it
- [docs/project/project-plan.md](docs/project/project-plan.md): weekly plan and feature checklist
- [docs/bug.md](docs/bug.md) and [docs/fix-later.md](docs/fix-later.md): known bugs and planned follow-ups
