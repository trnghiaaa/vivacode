# VivaCode

See [docs/engineering-guide.md](docs/engineering-guide.md) for development rules and [docs/design/README.md](docs/design/README.md) for the design specification.

## Local quick start

1. Create `.env` from `.env.example`:

   ```bash
   cp .env.example .env
   ```

2. Generate the three required secrets with the Python standard library and set `SESSION_SECRET`, `TOKEN_ENCRYPTION_KEY`, and `CRON_SECRET` in `.env` (for the Docker setup, `docker-compose.yml` overrides `DATABASE_URL`, `SMTP_HOST`, and `SMTP_PORT` automatically; those three `.env` entries are only needed when running the backend outside Docker per `docs/engineering-guide.md` §1.4):

   ```bash
   # SESSION_SECRET and CRON_SECRET (run once for each)
   docker compose run --rm --no-deps backend python -c "import secrets; print(secrets.token_urlsafe(48))"

   # TOKEN_ENCRYPTION_KEY (32-byte URL-safe base64 key)
   docker compose run --rm --no-deps backend python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
   ```

   If host port `5432` is already in use, you can override the Postgres host port by setting `DB_PORT` (for example `DB_PORT=5433`) in `.env` (it is Compose-only and intentionally omitted from `.env.example`).

3. Build and start Postgres, Mailpit, backend, and frontend:

   ```bash
   docker compose up --build -d
   ```

   On every start the backend applies the database migrations and runs `python -m vivacode.seed`, so every laptop has the same demo accounts. Sign in with any of them; the password for all of them is `VivaCode-Demo-2026`:

   | Role | Email | Name |
   | --- | --- | --- |
   | Lecturer | `lecturer@vivacode.test` | Demo Lecturer (owns the course) |
   | Tutor | `tutor@vivacode.test` | Demo Tutor |
   | Student | `student1@vivacode.test` to `student5@vivacode.test` | An Nguyen, Binh Tran, Giang Vo (students 1, 2 and 5, Team 1); Chi Le, Dung Pham (students 3 and 4, Team 2) |

   The seed also creates the demo course `DEMO101` with the assignment "Team project", two teams with a sample repo each, their questions, one finished viva and one open one. Each student starts at a different step: see [docs/demo-data.md](docs/demo-data.md). Running it again never undoes what you changed in the app, but it gives the demo accounts their password and role back, clears a sign-in lockout and opens the viva window again if it has closed. If the seed fails, it prints a warning in the backend log and the server starts anyway. To start again from an empty database: `docker compose down -v && docker compose up -d`.

   If the app does not load, run `docker compose logs backend`.

   After a change to `frontend/package-lock.json`, renew the anonymous `node_modules` volume with:

   ```bash
   docker compose up --build -V
   ```

4. Local URLs:

   - Frontend: http://localhost:3000/login
   - Backend API docs: http://localhost:8000/api/v1/docs
   - Mailpit inbox: http://localhost:8025
