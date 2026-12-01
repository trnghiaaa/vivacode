# Fix later

Things that work for now but must be revisited: placeholder values that wait for a table or feature that doesn't exist yet, and small decisions worth a second look. Each entry says what to change and when. Remove an entry once its fix is merged into `dev`. Bugs go in [bug.md](bug.md) instead.

## Placeholders until other tables exist

Added with the course, assignment and team routes (PBI-07, week 5). Each spot has a short comment in the code.

### Invite status on People (L3)

- **Fix when:** the Invite table and invite routes are merged (PBI-06, Backend core).
- **Now:** `invite_status` is `joined` if the account has a password and `not_sent` otherwise; `invite_id` and `invite_sent_at` are always null. Staff are always `joined`, and staff invited but not yet accepted don't appear.
- **Change:** read the latest Invite row for each person, so `sent` appears and the invite id and date are filled in; list pending staff invites in `staff`.
- **Where:** `backend/src/vivacode/services/courses.py`, `_course_student()` and `get_people()`.

### Repository and import job on Team and repo setup (L7)

- **Fix when:** the Repository and Job tables are merged (PBI-08 and PBI-04, Backend core).
- **Now:** `GET /teams/{id}` always returns `repository: null` and `import_job: null`.
- **Change:** return the team's repository (never its token) and its latest import job.
- **Where:** `backend/src/vivacode/services/teams.py`, `get_team_detail()`.

### Team pipeline and question status on Assignment overview (L5)

- **Fix when:** the Repository, Job and Question tables are merged (PBI-08, PBI-04, and the question pool work).
- **Now:** in `GET /assignments/{id}`, every pipeline step is `not_started`, `failed_job` and `generate_job` are null, and each student has `question_status: "waiting"`, `questions_approved: false` and `questions_selected: 0`.
- **Change:** work out each step from the repository, import job, author mapping, questions and vivas; fill in the failed and generate jobs and each student's question status.
- **Where:** `backend/src/vivacode/services/assignments.py`, `assignment_detail()`.

### Progress counts on Course overview (L2) and Assignment overview (L5)

- **Fix when:** the Repository and Question tables are merged.
- **Now:** "repos imported" and "questions approved" always count 0 done; their totals (teams, students in teams) are real.
- **Where:** `backend/src/vivacode/services/courses.py`, `assignment_progress()`.

### Moving a student "before questions are generated" (M2)

- **Fix when:** the Question table is merged.
- **Now:** a move is refused once the student has started a viva, which can only happen after their questions exist, so it allows some moves it should refuse. `questions_generated` on `GET /teams/{id}` is always false.
- **Change:** refuse the move (409) once the student has questions for the assignment, and set `questions_generated` from the Question table.
- **Where:** `backend/src/vivacode/services/teams.py`, `move_member()` and `get_team_detail()`.

## Worth a second look

### Generated type name for the course list

- **Found:** PBI-07, week 5.
- **What:** `GET /courses` returns `Page[CourseSummary]`, which FastAPI names `Page_CourseSummary_` in `openapi.json` and `schema.d.ts`. It works, but the name is awkward to use in the frontend.
- **Option:** keep it, or add a named subclass (for example `class CoursePage(Page[CourseSummary])`) before the frontend starts using the generated types in week 6.

### Course access check lives in the service, not a dependency

- **Found:** PBI-07, week 5.
- **What:** the docstring in `api/deps.py` had planned a `require_course_member` dependency for course-scoped routes. Instead, routes check course access in the service with `services.courses.require_course_access`, because assignment and team routes have no course id in their path. The docstring now says so.
- **Option:** tell Backend core, so later routes (questions, vivas, review) use the same helper.

### Postgres version must match Supabase

- **Fix when:** the Supabase project is created (week 6, Testing and ops: "Hosting, AI and GitHub accounts", PBI-01).
- **Now:** local Docker uses `postgres:16-alpine` and the design doc says PostgreSQL 16, but nobody has checked which version Supabase runs. The CI workflow (PBI-03) is meant to use the same image as Docker Compose.
- **Change:** check the Supabase Postgres version (Project Settings → Infrastructure, or `select version();` in the SQL editor). If it isn't 16, change Docker Compose and CI to that version, update the design doc, and have everyone run `docker compose down -v` once, because a version 16 data volume won't start on a newer version.
- **Where:** `docker-compose.yml` (the `db` image), `.github/workflows/ci.yml` (the `postgres` service image), `docs/design/04-architecture-and-stack.md` (the "PostgreSQL 16" row in the stack table).
