# Setup and deployment guide

How to run VivaCode on a laptop, and how to put your own copy of it online with free accounts. To develop it, read the [engineering guide](engineering-guide.md) as well.

| Part | Runs on | Why |
| --- | --- | --- |
| Frontend (Next.js) | Vercel | Builds `frontend/` and forwards every `/api` call to the backend, so the browser only talks to one site |
| Backend (FastAPI) | Render, as a Docker web service | Also runs the background jobs, so it must be one instance with one worker |
| Database and recordings | Supabase (Postgres and Storage) | |
| AI | Groq | Speech to text, questions, follow-ups and scoring |
| Email | Resend | Render's free plan blocks the SMTP ports |
| Scheduled tasks | GitHub Actions | A free Render server sleeps, so it can't run its own timer |
| Nightly backup | GitHub Actions, in a separate private repository | Anyone signed in to GitHub can download the files a public repository's workflows save |

## 1. Run it on a laptop

You need Docker Desktop and Git. Follow "Quick start" in the [README](../README.md): copy `.env.example` to `.env`, fill in the local values and run `docker compose up`. The first start creates the tables and the demo accounts. With `LLM_PROVIDER_OVERRIDE=fake` no AI key is needed.

## 2. Before you deploy

- A GitHub account that owns the repository (your own fork is fine). With a **private** repo, Vercel's free plan only deploys commits made by the owner of the Vercel account; a public repo has no such limit.
- In a fork, GitHub keeps the workflows off until you turn them on: open the **Actions** tab and enable them. Until then the scheduled tasks don't run, and nothing warns you.
- A password manager or another private place for the keys. Never put them in Git, a chat or a screenshot.
- Python 3 on your laptop, to generate three secrets (on Windows outside WSL, type `python` instead of `python3`):

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # run twice: SESSION_SECRET, CRON_SECRET
python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"   # TOKEN_ENCRYPTION_KEY
```

Use new values for production, not the ones from your laptop. Keep `TOKEN_ENCRYPTION_KEY` safe: it encrypts the GitHub tokens that lecturers save, and they can't be read without it.

Create the accounts in the order below, because each step needs a value from the one before.

## 3. Supabase: database and recordings

1. Create a project in a region near your students, on **Postgres 17**. The backup uses that version. Choose a database password with **only letters and digits**: a character such as `@` breaks the connection string unless it is percent-encoded.
2. **Connection string:** open Connect and copy the **Session pooler** string. The direct one uses IPv6 on the free plan, which Render can't reach. Change its start from `postgresql://` to `postgresql+psycopg://` and put in the database password. This is `DATABASE_URL`.
3. **SSL:** in the database settings, turn on SSL enforcement.
4. **Recordings:** under Storage, create a **private** bucket. Its name is `STORAGE_BUCKET`. In the Storage settings turn on the S3 connection, then create an access key:
   - the endpoint shown there is `STORAGE_ENDPOINT` (`https://<project>.storage.supabase.co/storage/v1/s3`)
   - the project's region is `STORAGE_REGION`; any other value makes uploads fail
   - the key's two parts are `STORAGE_KEY_ID` and `STORAGE_SECRET`

A free project pauses after a week without use. Open its dashboard to start it again.

## 4. Groq

1. Create a Groq account for production only, and turn on **Zero Data Retention** in its data controls.
2. Create an API key: `GROQ_API_KEY`. Keep the three `GROQ_*_MODEL` values from `.env.example`.
3. Read your account's limits at <https://console.groq.com/settings/limits> and put them in `AI_DAILY_BUDGETS`, as JSON on one line (the example is in `.env.example`). Lecturers then get a warning at 80% of a limit.

At about 30,000 tokens for one viva, Groq's free plan covers about 5 to 6 vivas a day.

The code also supports Gemini and Vertex AI, but we don't use them and haven't tested them. Section 10 says what to do with their settings.

## 5. Resend and GitHub

**Email.** Resend only sends to other people from a domain you own.

1. Add your domain in Resend, and add the DNS records it shows at your domain's registrar. Wait until it says Verified.
2. Create an API key: `RESEND_API_KEY`.
3. Set `EMAIL_FROM` to an address on that domain, for example `VivaCode <noreply@example.com>`.

Some university mail filters remove email from a new domain. Send a test to a university address before you invite students. Lecturers can always copy an invite link by hand.

**GitHub token.** Create a fine-grained personal access token with read-only access to public repositories. This is `GITHUB_API_TOKEN`. Without it GitHub allows only 60 calls an hour, which a few imports use up.

## 6. Render: the backend

1. Create a **Web Service** from the repository, in the region nearest the database.
2. Settings:

| Setting | Value |
| --- | --- |
| Branch | `main` |
| Root directory | `backend` |
| Language | Docker |
| Instances | 1 (never more: the background jobs and some limits assume one) |
| Health check path | `/api/v1/health` |
| Docker command | Leave empty. The image applies the database migrations, then starts the server |

3. Add the environment variables from section 10. Set `FRONTEND_URL` to the address the frontend will have, for example `https://vivacode.vercel.app`, and correct it after the next step if Vercel gives you another one.
4. Deploy, then open `https://<your-service>.onrender.com/api/v1/health`. It should answer `{"status":"ok","database":"ok"}`. If the service doesn't start, its log names the variable that is missing or wrong, without printing the value.

## 7. Vercel: the frontend

1. Import the repository, with root directory `frontend` and production branch `main`.
2. Set `BACKEND_URL` to the Render address, with no slash at the end. It is read **when the site is built**, so redeploy after changing it.
3. Turn preview deployments off: Settings, Build and Deployment, Ignored Build Step, "Only build production". A preview would use the production database.
4. Deploy. If the address differs from `FRONTEND_URL` on Render, change it there: the backend refuses requests from any other address.

## 8. Create the first lecturer

There is no public sign-up. Run this on your laptop from the repo folder, with `docker compose up` running. It needs a Bash terminal, so on Windows use WSL. It writes to the **production** database:

```bash
read -rs DATABASE_URL && export DATABASE_URL    # paste the production DATABASE_URL and press Enter; nothing shows
docker compose exec -e DATABASE_URL backend python -m vivacode.create_user --role lecturer
unset DATABASE_URL
```

It asks for the email, the name and the password. This way the database password never lands in your shell history. This lecturer creates the courses and invites everyone else from the People page.

For a public demo you can add the demo data after the team test run: run the same commands with `python -m vivacode.seed --ask-password` in place of `python -m vivacode.create_user --role lecturer`. Never leave out `--ask-password`: from a laptop, the seed would use the password published in the README. Demo accounts can't receive email, so don't send them invites or password resets. Afterwards, "Delete all course data" in the demo course's settings removes its vivas, questions and analysis, but the demo accounts and the course itself stay, and running the seed again doesn't bring the content back.

Then check the live site:

- [ ] Sign in, create a course and invite yourself as a student; the email arrives
- [ ] Ask for a password reset; the email arrives
- [ ] Import a small public repository and generate questions
- [ ] Take a short viva with a real microphone, and play the recording on the review page

## 9. GitHub Actions: scheduled tasks and backups

Secrets and variables are in a repository's Settings, under Secrets and variables, Actions.

**Scheduled tasks.** In the VivaCode repository, set:

| Name | Kind | Value |
| --- | --- | --- |
| `PRODUCTION_API_URL` | Secret | The Render address |
| `CRON_SECRET` | Secret | The same as on Render |
| `TICK_ENABLED` | Variable | `true`, once the other two are set |
| `GROQ_API_KEY` | Secret | Only for the prompt tests, which are started by hand |

The Tick workflow then runs every 15 minutes: it closes overdue vivas, frees places in the waiting room and deletes data past its retention date. Each run also wakes the Render server, which uses up most of its free hours in a month.

Two things stop it without an error, so look at the Actions tab now and then:

- In a fork, workflows are off until you enable them (section 2).
- In a **public** repository, GitHub turns scheduled workflows off after 60 days with no activity in the repository. Turn Tick on again from its page in the Actions tab.

**Backups.** Run these from a separate **private** repository, because they hold student data:

1. Create a private repository and add [this workflow](https://github.com/trnghiaaa/vivacode/blob/0799326a758d16e7e52e9824981656955af2c84b/.github/workflows/backup.yml) to it as `.github/workflows/backup.yml`. Give access only to people who may see student data.
2. Set two secrets there: `DATABASE_URL`, the same as on Render, and `BACKUP_ENCRYPTION_KEY`, a new random value made like `SESSION_SECRET`. Keep a copy of the key: without it no backup can be restored.
3. Run the workflow once by hand and check that the run has an artifact. Without the secrets it passes but saves nothing.
4. Restore that file into an empty database ([engineering guide 10.3](engineering-guide.md)).

It runs every night and keeps 7 days of encrypted files. The recordings are not in the backup.

**Monitoring (optional).** Create a Python project in Sentry and set its DSN as `SENTRY_DSN` on Render. Reports carry no names, emails, transcripts or code. In UptimeRobot, add a **Keyword** monitor for `/api/v1/health` every 5 minutes, with the keyword `"database":"ok"` and an alert when the keyword does not exist. (The health page refuses `HEAD` requests, so use this type, which reads the page.) It also keeps the server awake, so turn it on only for the days you run vivas and pause it on the others.

## 10. Every environment variable

Set these on Render. "Required" means the backend doesn't start without it, or the feature named doesn't work.

| Variable | Required | What it is |
| --- | --- | --- |
| `DATABASE_URL` | Yes | The Postgres connection string, starting with `postgresql+psycopg://` |
| `SESSION_SECRET` | Yes | Random secret for sign-in sessions |
| `TOKEN_ENCRYPTION_KEY` | Yes | Fernet key (32 bytes, URL-safe base64) that encrypts saved GitHub tokens |
| `CRON_SECRET` | Yes | Random secret the scheduled tasks send with each call |
| `FRONTEND_URL` | Yes | The address people open, with no path. Used for links in emails and to refuse requests from other sites. Default `http://localhost:3000` |
| `COOKIE_SECURE` | No | Keep `true` online. `false` only for plain HTTP on a laptop |
| `SIGNUP_EMAIL_DOMAINS` | No | Not used yet. Leave empty |
| `STORAGE_ENDPOINT` | Online | S3 address for the recordings. Required online: without it, recordings can't be saved |
| `STORAGE_REGION`, `STORAGE_BUCKET`, `STORAGE_KEY_ID`, `STORAGE_SECRET` | With `STORAGE_ENDPOINT` | The bucket and its access key |
| `GROQ_API_KEY` | For AI | Groq key for speech to text, questions, follow-ups and scoring |
| `GROQ_CHAT_MODEL` | No | Main model. Default `openai/gpt-oss-120b` |
| `GROQ_FALLBACK_MODEL` | No | Used when the main one fails. Default `openai/gpt-oss-20b` |
| `GROQ_STT_MODEL` | No | Speech to text. Default `whisper-large-v3-turbo` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | No | Not used, leave empty |
| `LLM_PROVIDER_OVERRIDE` | No | **Leave empty online.** `fake` replaces the AI with fixed answers, for laptops and tests |
| `FAKE_TOKENS_PER_MINUTE` | No | Only for the load test. `0` is no limit |
| `AI_DAILY_BUDGETS` | No | Daily limits per model, as JSON on one line. Empty means no warnings |
| `VERTEX_ENABLED` | No | Not used, keep `false` |
| `GOOGLE_CLOUD_PROJECT`, `GOOGLE_CLOUD_LOCATION`, `VERTEX_MODEL`, `GOOGLE_APPLICATION_CREDENTIALS` | No | Not used, leave empty |
| `GITHUB_API_TOKEN` | Recommended | Read-only token for the GitHub API |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | No | Not used yet (GitHub sign-in is not built) |
| `RESEND_API_KEY` | For email | Resend key. Without it, or `SMTP_HOST`, no email is sent |
| `EMAIL_FROM` | For email | The sender, on your verified domain |
| `SMTP_HOST`, `SMTP_PORT` | Laptop only | Mailpit, which catches every email. Leave empty online |
| `SENTRY_DSN` | No | Error reports. Empty turns them off |
| `HOTSPOT_WEIGHT_COMPLEXITY`, `HOTSPOT_WEIGHT_LINES`, `HOTSPOT_WEIGHT_CHURN`, `HOTSPOT_WEIGHT_LATE_COMMIT`, `HOTSPOT_WEIGHT_OWNERSHIP` | No | How much each signal counts when choosing code to ask about. Default `1.0`; at least one must be above 0 |

On Vercel there is one: `BACKEND_URL`, the Render address. `NEXT_PUBLIC_SENTRY_DSN` is in `.env.example` too, but the frontend doesn't send error reports yet.

## 11. Updates and problems

**Updating.** Merge into `main`. Vercel and Render deploy it, and the backend applies any new migrations when it starts. If a migration fails, Render keeps the old version running. Deploy when no viva is in progress.

| What you see | Likely cause |
| --- | --- |
| The first visit is slow or shows a 502 | The free Render server was asleep. Wait a minute and reload. Open the site a few minutes before a viva session |
| Every form fails, but pages load | `FRONTEND_URL` on Render is not exactly the address in the browser |
| The site can't reach the backend | `BACKEND_URL` on Vercel is missing or wrong, or the site was not redeployed after it changed |
| The backend doesn't start | The Render log lists each invalid variable |
| The health page says the database is `unreachable` | The Supabase project is paused, or `DATABASE_URL` is not the session pooler string |
| Recordings fail to upload | `STORAGE_ENDPOINT` is empty, or `STORAGE_REGION` is not the project's region |
| Overdue vivas stay open, or the waiting room stops moving | Tick is off: see section 9 |
| Emails don't arrive | The domain isn't verified in Resend, or a mail filter removed them. Resend's log shows which |
| "The AI service is busy right now" | The Groq limit for the minute or the day is used up, or the key is wrong |
