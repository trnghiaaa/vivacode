# Environments and deployment

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 18. Environments and deployment

There are three environments. Each uses its own database and its own API keys, so testing never touches pilot data.

| Environment | Where it runs | Database and storage | AI | Purpose |
| --- | --- | --- | --- | --- |
| Local | Each laptop, `docker compose up` | Postgres and Mailpit (catches every email) in Docker; audio on local disk | Fake provider by default; own Groq key when needed | Daily development |
| CI | GitHub Actions | Postgres service container | Fake provider only | Tests on every pull request |
| Production | Vercel (frontend) + Render (backend) | Supabase Postgres + Supabase Storage | Team's production Groq key | Pilot, public demo, marking |

**Demo data.** One command, `python -m vivacode.seed`, creates a demo lecturer, a demo course in demo mode, 2 sample repos (one Java, one JavaScript with HTML and CSS) with scripted commits from 5 fake students, their question pools, and one finished viva to review. Each student starts at a different step, so most staff pages have something to show: viva submitted and waiting for a decision, viva open, questions waiting for review, questions approved but viva not open, and low contribution with no shorter viva approved yet. The same sample repo powers the practice viva (ST6) and the final demo. Locally the backend container runs the seed on every start, so every laptop has the same demo accounts (a demo tutor and 5 demo students as well as the lecturer) with one shared password; it refuses that published password anywhere but a laptop or CI.

### Deployment flow

1. A pull request runs lint, tests and a build in GitHub Actions.
2. Merging to `main` deploys automatically: Vercel builds the frontend, Render builds the backend Docker image.
3. On start, the backend runs `alembic upgrade head` to apply database migrations.
4. A health check at `/api/v1/health` must pass before Render switches traffic.

**Routing between the two hosts.** `next.config.ts` rewrites `/api/:path*` to the Render backend, so the browser only ever talks to the Vercel domain ([section 15](10-quality-security-privacy.md)).

**Email.** Invites, password resets and reminders need a sending service that can email students. Render's free plan blocks the SMTP ports (25, 465 and 587), so production email goes through Resend's HTTPS API. Resend sends to other people only from a domain we have verified, so we use `vivacode.me`, the free domain in the GitHub Student Developer Pack (on Namecheap, verified in Resend): free for its first year, which covers the course, and not renewed after it. That keeps the project at US$0 (O8). Invite links can always be copied by hand, so email never blocks a viva.

**Backups.** A GitHub Actions job runs `pg_dump` every night, encrypts the file and keeps the last 7 copies in private storage. The job runs in a small private repo of its own (`vivacode-backups`), because the main repo is public: each encrypted file is a workflow artifact there that GitHub deletes after 7 days. Production is set up in week 7, and a restore is tested once in week 8.

**Scheduled tasks.** Render's free server sleeps, so a timer inside the backend cannot be trusted. Instead, a GitHub Actions cron job calls `POST /api/v1/internal/tick` every 15 minutes with the `CRON_SECRET` header; the call also wakes the server. Each tick:

- sends due reminder and slot emails (S6, S13);
- expires unstarted sessions after the viva window, and submits started ones that are not finished by the end of the grace period, with a "viva not finished" flag;
- releases queue places held by interrupted sessions for more than 10 minutes (M19);
- deletes practice audio left from finished practice vivas (ST6);
- deletes expired invites and password reset tokens;
- deletes all data of courses past their retention date, including stored audio and repository snapshots (`RepositoryFile`); clones are never kept;
- emails every lecturer about an AI model at 80% or more of a daily limit, at most once a day per model (S9). This runs last, after the other tasks are saved.

Every task is safe to run twice, so a missed or repeated tick causes no harm.

### Configuration

All settings come from environment variables, listed in the committed `.env.example`:

```bash
# Core
DATABASE_URL=
SESSION_SECRET=
TOKEN_ENCRYPTION_KEY=
FRONTEND_URL=
COOKIE_SECURE=true           # set to false only for local HTTP (e.g. Safari on http://localhost)
CRON_SECRET=                 # checked by /internal/tick
SIGNUP_EMAIL_DOMAINS=        # C8 only: allowed university email domains, comma-separated

# Storage (Supabase Storage or any S3-compatible service)
STORAGE_ENDPOINT=
STORAGE_REGION=              # the Supabase project's region; signing fails with any other
STORAGE_BUCKET=
STORAGE_KEY_ID=
STORAGE_SECRET=

# AI providers
GROQ_API_KEY=
GROQ_CHAT_MODEL=openai/gpt-oss-120b
GROQ_FALLBACK_MODEL=openai/gpt-oss-20b
GROQ_STT_MODEL=whisper-large-v3-turbo
GEMINI_API_KEY=              # not used (section 9): leave empty
GEMINI_MODEL=
LLM_PROVIDER_OVERRIDE=       # set to "fake" for tests
AI_DAILY_BUDGETS=            # S9: daily limits per model, as JSON on one line (section 9); empty means no warnings

# GitHub
GITHUB_API_TOKEN=            # team token for the GitHub API (M3, M4)
GITHUB_CLIENT_ID=            # GitHub login (S10)
GITHUB_CLIENT_SECRET=

# Email
RESEND_API_KEY=
EMAIL_FROM=                  # production: VivaCode <noreply@vivacode.me>
SMTP_HOST=                   # local only: Mailpit
SMTP_PORT=

# Monitoring
SENTRY_DSN=

# Hot-spot weights (M5)
HOTSPOT_WEIGHT_COMPLEXITY=1.0
HOTSPOT_WEIGHT_LINES=1.0
HOTSPOT_WEIGHT_CHURN=1.0
HOTSPOT_WEIGHT_LATE_COMMIT=1.0
HOTSPOT_WEIGHT_OWNERSHIP=1.0
```

Extra settings for the Vertex AI provider, which the code supports but we don't use:

```bash
VERTEX_ENABLED=false
GOOGLE_CLOUD_PROJECT=
GOOGLE_CLOUD_LOCATION=
VERTEX_MODEL=
GOOGLE_APPLICATION_CREDENTIALS=/etc/secrets/vertex-sa.json   # Render secret file
```

**Frontend settings (Vercel):** `BACKEND_URL` (where `/api` requests are forwarded) and `NEXT_PUBLIC_SENTRY_DSN`.

**GitHub Actions secrets:** `CRON_SECRET` and `PRODUCTION_API_URL`, the production API address (for the scheduled tasks), and the AI keys used only by the on-demand prompt tests. `DATABASE_URL` and `BACKUP_ENCRYPTION_KEY` (for backups) are set only in the private backup repo.

### Free-tier limits to plan around

- **Render free web services sleep** after about 15 minutes without traffic and take about 30–60 seconds to wake. Before a demo or pilot session, open the site a few minutes early.
- **Supabase free projects pause** after 1 week without activity; use the app at least once a week, and check the dashboard before each pilot day.
- **Free AI limits reset daily** and change without notice; the S9 monitor warns when a model reaches 80% of a daily limit set in `AI_DAILY_BUDGETS`.
- Record a backup demo video in the final week, in case Wi-Fi or a service fails on the day.
- **Keep the backend awake on pilot and demo days** with the UptimeRobot monitor `VivaCode API`, which calls `/api/v1/health` every 5 minutes and emails the team if the backend or its database goes down. Turn it on a few minutes before people arrive, because a sleeping server takes up to a minute to answer, and pause it again afterwards: a server that is always awake uses about 720 to 744 of Render's 750 free hours a month.
