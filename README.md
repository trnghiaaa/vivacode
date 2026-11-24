# VivaCode

See [docs/engineering-guide.md](docs/engineering-guide.md) for development rules and [docs/design/README.md](docs/design/README.md) for the design specification.

## Local quick start

1. Create `.env` from `.env.example`:

   ```bash
   cp .env.example .env
   ```

2. Generate the three required secrets with the Python standard library and add them to `.env` (along with `DATABASE_URL` and Mailpit settings per `docs/engineering-guide.md` §1.2):

   ```bash
   # SESSION_SECRET and CRON_SECRET (run once for each)
   docker compose run --rm --no-deps backend python -c "import secrets; print(secrets.token_urlsafe(48))"

   # TOKEN_ENCRYPTION_KEY (32-byte URL-safe base64 key)
   docker compose run --rm --no-deps backend python -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"
   ```

3. Build and start Postgres, Mailpit, backend, and frontend:

   ```bash
   docker compose up --build -d
   docker compose exec backend alembic upgrade head
   docker compose exec backend python -m vivacode.seed
   ```

   Note: `python -m vivacode.seed` is currently a no-op stub until week 7.

   After a change to `frontend/package-lock.json`, renew the anonymous `node_modules` volume with:

   ```bash
   docker compose up --build -V
   ```

4. Local URLs:

   - Frontend: http://localhost:3000/login
   - Backend API docs: http://localhost:8000/api/v1/docs
   - Mailpit inbox: http://localhost:8025
