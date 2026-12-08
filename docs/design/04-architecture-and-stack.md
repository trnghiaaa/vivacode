# System architecture and tech stack

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 7. System architecture

VivaCode is one frontend, one backend and a few hosted services. The backend owns all logic. Every AI request goes through the AI router, which picks Groq, Gemini or Vertex AI by task, data mode and settings.

```mermaid
flowchart TB
  subgraph FE["Frontend · Next.js on Vercel"]
    LP["Lecturer and tutor pages<br/>Setup, question approval, review, decisions"]
    SP["Student viva page<br/>Recording, timers, spoken questions, focus"]
  end

  subgraph BE["Backend · FastAPI on Render"]
    API["REST API<br/>Auth, roles, all routes"]
    VE["Viva engine<br/>State machine, follow-ups"]
    JW["Job worker<br/>Import and generate jobs"]
    RA["Repo analysis<br/>Git, tree-sitter, lizard"]
    AIR["AI router<br/>Routing, fallback, call log"]
    VAL["Validator and scorer<br/>Checks lines and quotes"]
  end

  PG[("PostgreSQL<br/>Supabase")]
  ST[("Audio storage<br/>Supabase Storage")]
  GROQ["Groq<br/>gpt-oss, Whisper"]
  GEM["Gemini<br/>Demo or Vertex AI"]
  GH["GitHub<br/>Read-only clone"]

  LP & SP -- "HTTPS: JSON and audio uploads" --> API
  API --> VE
  API --> JW
  JW --> RA
  VE --> AIR
  RA --> AIR
  AIR --> VAL
  API --> PG
  API --> ST
  RA --> GH
  AIR --> GROQ
  AIR -.-> GEM
  GROQ ~~~ GEM

  classDef accent stroke-width:2px;
  class AIR,GROQ accent;
```

*Every AI call goes through one router in the backend. The dashed line to Gemini means it is used only in demo mode or through Vertex AI.*

The browser talks only to the backend. The job worker runs repo imports, question generation and scoring in the background, so pages never wait on slow work. In tests, the AI router uses the fake provider instead of any real AI service.

### Key design decisions

| Decision | Why |
| --- | --- |
| One AI interface with a router | Switching providers or models is a config change; fallback happens in one place |
| Jobs stored in Postgres, run by an in-process worker | No extra queue service to host; enough for one repo at a time |
| Viva as a state machine stored in the database | Can resume after a refresh or lost connection, and every transition is testable |
| Turn-by-turn voice, not a live call | Simpler, cheaper, works on free tiers, and every answer can be replayed |
| Audio in object storage, not the database | Keeps the database small; signed links for playback |
| Prompts as versioned files | Reviewed and tested like code; each output records its prompt version |

## 8. Tech stack

The stack is two apps (a Next.js frontend and a FastAPI backend) and one database, all on free tiers. Python runs the backend because the code-analysis libraries (GitPython, tree-sitter, lizard) are strongest there. TypeScript runs the frontend because the viva needs browser audio APIs and a responsive UI.

We deliberately use no separate job queue service such as Redis. Jobs are stored in a Postgres table and run by a background worker inside the backend. That is one less service to host and debug, and our jobs are small (one repo at a time).

### Frontend

| Technology | Used for | Why we chose it |
| --- | --- | --- |
| Next.js (App Router) | Lecturer dashboard, review page, student viva page | Widely taught and documented; file-based routing; free hosting on Vercel |
| TypeScript | All frontend code | Catches type errors before runtime; shares API types with the backend |
| Tailwind CSS | Styling | Fast to build consistent layouts without writing CSS files |
| shadcn/ui (built on Radix UI) | Buttons, dialogs, tables, forms | Accessible components (keyboard and screen reader) that we own and can edit |
| TanStack Query | Fetching and caching API data, polling job progress | Handles loading, errors and refetching so we don't hand-write it |
| React Hook Form + Zod | Setup forms and validation | Less code for forms; the same rules check input on screen |
| Shiki | Syntax-highlighted code with line numbers and highlighted ranges | Same highlighting as VS Code; renders on the server, so it is light in the browser |
| openapi-typescript | Generates TypeScript types from the backend's API description | Frontend and backend can't drift apart silently |
| Browser audio APIs | Recording, speaking, mic meter, focus tracking | Built in and free; see [section 6](03-voice-and-integrity.md) |

Also on the frontend: **next-intl** for English and Vietnamese interface text (S2), and **idb-keyval**, a small wrapper for saving recorded audio in the browser's IndexedDB until the upload succeeds. [Section 13](09-frontend.md) describes every page.

### Backend

| Technology | Used for | Why we chose it |
| --- | --- | --- |
| Python 3.12 | All backend code | Best libraries for Git and code analysis (GitPython, tree-sitter, lizard) and first-class SDKs from every AI provider; quick to learn coming from Java and JavaScript |
| FastAPI | REST API | Fast to write; validates requests from type hints; generates API docs (OpenAPI) automatically |
| Pydantic v2 | Request, response and AI output models | One place defines the shape of data, including the AI's JSON, and rejects anything malformed |
| Uvicorn | Runs the FastAPI app | Standard, fast server for FastAPI |
| SQLAlchemy 2.0 | Database access | Mature, typed database layer; works with Postgres in production and in tests |
| Alembic | Database migrations | Every schema change is a versioned file, so all 4 laptops and production stay in step |
| openai (Python SDK) | Calls to Gemini and Groq | Both offer OpenAI-compatible endpoints, so one client works for both ([section 9](05-ai-design.md)) |
| google-genai (Python SDK) | Calls to Gemini through Vertex AI (optional) | Google's official SDK; signs in with a service account, which the OpenAI-style client cannot do |
| tenacity | Retries with backoff on AI and GitHub calls | Handles rate-limit (429) and timeout errors cleanly |
| GitPython + git command line | Cloning, `git blame`, `git log` | Direct access to the real Git history |
| tree-sitter with tree-sitter-language-pack | Finding function boundaries | Accurate parsing that tolerates code with errors; one package covers over 100 languages, with a 30-line block fallback for the rest |
| lizard | Cyclomatic complexity per function | Small, reliable, no setup |
| pwdlib (Argon2) + PyJWT | Password hashing, signed session tokens | Current recommended hashing; sessions in a secure, HTTP-only cookie |
| cryptography (Fernet) | Encrypting stored GitHub tokens | Simple symmetric encryption with a key from an environment variable |
| boto3 (S3 API) | Storing audio files | Works with Supabase Storage, Cloudflare R2 or AWS S3 by changing settings |
| Resend (Python SDK) | Invite and reminder emails | Free tier for small volumes; simple API; needs a verified sending domain ([section 18](12-deployment.md)) |

### Data and storage

| Technology | Used for | Why we chose it |
| --- | --- | --- |
| PostgreSQL 17 (the version Supabase runs) | All app data, plus the job table | Reliable, free to host, strong JSON support for AI outputs |
| Supabase (free tier) | Hosted Postgres and file storage for audio | Database and storage in one free project, with a dashboard to inspect data |

### AI services

| Service | Used for |
| --- | --- |
| Gemini API (Flash model, free tier) | Question generation and fallback, in demo mode only (our own and demo repos) |
| Groq API (gpt-oss-120b, free tier) | Follow-up decisions and rubric scoring in all modes; question generation for real student data |
| Groq Whisper (`whisper-large-v3-turbo`) | Speech to text for every answer |
| Fake provider (our own code) | All automated tests; no network, no cost |
| Vertex AI Gemini (optional, Google Cloud US$300 credit) | Question generation and scoring in all modes while the credit lasts; uses the google-genai SDK and a service account ([section 9](05-ai-design.md)) |

[Section 9](05-ai-design.md) explains the split and the fallback rules.

### Testing and quality

| Technology | Used for | Why we chose it |
| --- | --- | --- |
| pytest + pytest-cov | Backend unit and integration tests, coverage | Python standard; simple fixtures for test repos |
| httpx / FastAPI TestClient | API tests | Calls the API in-process, no server needed |
| Vitest + React Testing Library | Frontend component tests | Fast, works with Next.js and TypeScript |
| Playwright | End-to-end tests in a real browser | Can fake a microphone with a recorded audio file, so the voice viva is testable |
| promptfoo | Prompt regression tests against real models | Checks grounding, JSON validity and answer leaks when prompts or models change |
| Ruff, ESLint, Prettier | Linting and formatting | One consistent style across 4 people, enforced automatically |
| pre-commit | Runs linters and a secret scanner before each commit | Stops style errors and leaked API keys before they reach GitHub |
| Locust | Load testing many vivas at once | Load scripts written in Python, like the backend |

### DevOps and hosting

| Technology | Used for | Why we chose it |
| --- | --- | --- |
| Docker + Docker Compose | Running backend, frontend and Postgres locally with one command | Same setup on every laptop |
| GitHub Actions | CI: lint, tests, build on every pull request | Free for student repos; built into GitHub |
| Vercel (free tier) | Hosting the frontend | Made by the Next.js team; deploys on every push |
| Render (free tier) | Hosting the backend as a Docker web service | Free, deploys from GitHub; note it sleeps after inactivity ([section 18](12-deployment.md)) |
| Sentry (free tier) | Error reports from frontend and backend | See crashes during the pilot without asking students |
| Mailpit | Catching emails in local development | Test invites and reminders without sending real email |
| UptimeRobot (free) | Health checks and keep-awake pings | Avoids the cold start during vivas; alerts on downtime |
| pg_dump in GitHub Actions | Nightly database backups | Supabase's free plan has no daily backups |
