# Fix later

Things that work for now but must be revisited: placeholder values that wait for a table or feature that doesn't exist yet, and small decisions worth a second look. Each entry says what to change and when. Remove an entry once its fix is merged into `dev`. Bugs go in [bug.md](bug.md) instead.

## Placeholders until other tables exist

Added with the course, assignment and team routes (PBI-07, week 5). Each spot has a short comment in the code.

### Team pipeline and question status on Assignment overview (L5)

- **Fix when:** the Question table and the week 7 viva routes are merged (question pool work and PBI-20).
- **Now:** in `GET /assignments/{id}`, `repo_added`, `analysed`, `authors_mapped` and import `failed_job` come from `Repository`, `Job` and `GitAlias`, while `questions_generated`, `questions_approved`, `vivas_done` and `reviewed` stay `not_started`, `generate_job` stays null, and each student has `question_status: "waiting"`, `questions_approved: false` and `questions_selected: 0`.
- **Change:** work out the remaining pipeline steps from questions and vivas; fill in `generate_job` and each student's question status.
- **Where:** `backend/src/vivacode/services/assignments.py`, `assignment_detail()`.

### Progress counts on Course overview (L2) and Assignment overview (L5)

- **Fix when:** the Question table is merged.
- **Now:** `repos_imported` counts analysed repositories, while "questions approved" always counts 0 done; its total (students in teams) is real.
- **Where:** `backend/src/vivacode/services/courses.py`, `assignment_progress()`.

### Moving a student "before questions are generated" (M2)

- **Fix when:** the Question table is merged.
- **Now:** a move is refused once the student has started a viva, which can only happen after their questions exist, so it allows some moves it should refuse. `questions_generated` on `GET /teams/{id}` is always false.
- **Change:** refuse the move (409) once the student has questions for the assignment, and set `questions_generated` from the Question table.
- **Where:** `backend/src/vivacode/services/teams.py`, `move_member()` and `get_team_detail()`.

## CI and tooling

Added with the CI workflow and pre-commit hooks (PBI-03, week 5).

### Prettier is not a pre-commit hook yet

- **Fix when:** any time; one formatting-only pull request by the Frontend owner, best before more frontend work piles up in week 6.
- **Now:** engineering guide 10.1 and the design stack table list Prettier, but the frontend has no `.prettierrc`, and turning the hook on now would reformat about 180 frontend files.
- **Change:** add `frontend/.prettierrc` and a Prettier hook (frontend files only) to `.pre-commit-config.yaml`, run it over every file in that one pull request, then remove the "Prettier is not a hook yet" sentence from guide 10.1.
- **Where:** `.pre-commit-config.yaml`, `frontend/.prettierrc` (new), `docs/engineering-guide.md` (10.1, the `ci.yml` row).

### CI tool versions don't follow the Dockerfiles

- **Fix when:** any time; low priority.
- **Now:** CI sets `NODE_VERSION: "26"`, which picks up the newest 26.x, while `frontend/Dockerfile` pins `node:26.13.1-slim`. CI's `UV_VERSION` copies the uv version in `backend/Dockerfile` by hand, and Dependabot updates only the Dockerfiles, so the two drift apart after its first update.
- **Change:** pin `NODE_VERSION` to the same full version as the frontend Dockerfile, and update `NODE_VERSION` and `UV_VERSION` whenever a Dependabot pull request changes the Dockerfiles (or read both from a file the Dockerfiles also use).
- **Where:** `.github/workflows/ci.yml`, the top-level `env`.

### pre-commit itself is not pinned in CI

- **Fix when:** any time; low priority.
- **Now:** the hooks job runs `uvx pre-commit`, so every CI run uses the newest pre-commit release. The hook versions are pinned in `.pre-commit-config.yaml`, but a new pre-commit release could still change behaviour between runs.
- **Change:** use `uvx pre-commit@<version>` in both hook steps, matching the version the team installs with `uv tool install`.
- **Where:** `.github/workflows/ci.yml`, hooks job, both `uvx pre-commit` steps.

### next dev writes an untracked frontend/AGENTS.md

- **Fix when:** any time; one small frontend pull request.
- **Now:** since Next.js 16.4, `npm run dev` creates `frontend/AGENTS.md` (a block of notes about the Next.js version) and adds it back whenever it is deleted. It shows up as untracked in everyone's `git status`, and someone will commit it by accident.
- **Change:** either turn it off with `agentRules: false` in `next.config.ts`, or add `AGENTS.md` to `frontend/.gitignore`. Turning it off is simpler.
- **Where:** `frontend/next.config.ts`, or `frontend/.gitignore`.

## Demo data

Added with the shared demo seed (PBI-03, week 6).

### The demo viva window is never moved forward

- **Fix when:** before the demo (week 10), or with the full seed (week 9, PBI-43).
- **Now:** the seed creates the demo assignment once, with its viva window open from yesterday to 21 days after the first seed. A later start never moves it, so on a database seeded in week 6 the window is closed by the week 11 demo and the student pages refuse to start a viva.
- **Change:** on every run, move the window forward while it is still the seed's assignment and no viva has started (or reset only the dates), or document `docker compose down -v` before the demo.
- **Where:** `backend/src/vivacode/seed.py`, `seed_demo_data()`.

### A demo email that already exists keeps its own role

- **Fix when:** any time; low priority, with the full seed (week 9, PBI-43).
- **Now:** if a demo email already belongs to an account with a different role (say `tutor@vivacode.test` was registered as a student), the seed keeps that account's role but gives it a course membership with the demo role, so the two disagree.
- **Change:** set the account's role to the demo role, or skip the membership and print a warning.
- **Where:** `backend/src/vivacode/seed.py`, `_ensure_user()` and `_ensure_member()`.

### The seed docstring names the wrong file

- **Fix when:** any time; next change to `seed.py`.
- **Now:** the module docstring says Docker Compose runs the seed from `docker-compose.yml`. It is the dev stage `CMD` in `backend/Dockerfile`.
- **Change:** point the docstring at `backend/Dockerfile`.
- **Where:** `backend/src/vivacode/seed.py`, module docstring.

## End-to-end tests

Added with the end-to-end tests for sign-in and invites (PBI-13, week 6).

### Repo import has no end-to-end test yet

- **Fix when:** the team has a public GitHub repo for fixtures (week 6, Testing and ops: "End-to-end tests for sign-in, setup and import", PBI-13).
- **Now:** the running app only clones `https://github.com/owner/repo` URLs, and on purpose its git calls ignore every `GIT_*` variable and global git config and allow only https (`analysis/clone.py`, `_build_git_env()`), so a test cannot point an import at a fixture repo on disk. Import is covered by the backend tests, which use the `_clone_source_resolver` test hook, but not through L7 in the browser.
- **Change:** push one fixture (`single_author`, built by `backend/tests/fixtures/build_repos.py`) to a small public repo the team owns, then add `frontend/tests/e2e/repo-import.spec.ts`: import it on L7 at its last commit and check the authorship on L8 against its `expected.yaml`. Leave the clone rules as they are: an offline switch would loosen a security check in Backend core's code for the sake of a test.
- **Where:** `frontend/tests/e2e/`, `docs/project/project-plan.md` (week 6, PBI-13).

## Background jobs

Added with the job table and worker (PBI-04, week 5).

### Startup recovery assumes one backend instance

- **Fix when:** only if we ever run more than one backend instance or Uvicorn worker.
- **Now:** on start, `recover_running_jobs()` marks every `running` job as failed, assuming it was left behind by a crash. A second instance would fail jobs the first is still running. Guide 4.1 says to run one instance.
- **Change:** add a heartbeat: running jobs update a timestamp regularly, and recovery fails only jobs whose timestamp is older than a set limit, checked on a timer rather than only at startup.
- **Where:** `backend/src/vivacode/jobs/worker.py`, `recover_running_jobs()` and `_run_loop()`; `JobContext` in `backend/src/vivacode/jobs/handlers.py`.

## Password reset and email

Added with password reset and email sending (PBI-06, week 5).

### Reset response time shows whether an account exists

- **Fix when:** before the first live version (week 8).
- **Now:** for a real account, `POST /auth/password-reset` waits while the email is handed to Resend or Mailpit, often a few hundred milliseconds; for an unknown email it returns almost at once. Timing the request tells someone which emails have accounts, although the route always answers 204. Sign-in already prevents this kind of leak by checking a dummy password hash for unknown emails.
- **Change:** save the reset token and commit, then send the email after the response (for example with FastAPI `BackgroundTasks` and its own database session for the `EmailLog` row), so both cases return in about the same time. Add a test that the route answers before the email is sent.
- **Where:** `backend/src/vivacode/services/password_reset.py`, `request_password_reset()`, and `backend/src/vivacode/api/auth.py`, `request_password_reset()`.

### Reset limit lives in memory

- **Fix when:** together with "Startup recovery assumes one backend instance" above, if we ever run more than one backend instance or Uvicorn worker.
- **Now:** the limit of 3 reset requests per email per hour is counted in the backend process. With one instance that is enough; a restart clears the counts, which at worst allows a few extra emails.
- **Change:** count recent requests in the database instead, for example `EmailLog` rows with template `password_reset` for that address in the last hour.
- **Where:** `backend/src/vivacode/services/rate_limit.py` and `backend/src/vivacode/services/password_reset.py`, `new_reset_limiter()` and `request_password_reset()`.

### Production email has no verified sender yet

- **Fix when:** before the first live version (week 8, "Production setup", PBI-42), since invites and password reset must reach real students. The week 6 step "Resend (or another sender)" (PBI-01) waits on this.
- **Now:** the backend sends production email only through `ResendBackend`. Resend sends only from a verified domain; without one it can only email the account owner, so invites and reset links would never arrive.
- **Change:** get a domain and verify it in Resend (add its DNS records), then set `EMAIL_FROM` to an address on that domain and `RESEND_API_KEY` on Render. A cheap domain costs a few dollars a year; check the GitHub Student Developer Pack first, which may include one free for the first year. Choosing a single-sender service instead would need a new email backend, which belongs to Backend core. Tick the PBI-01 step once it's done.
- **Where:** the Resend dashboard and Render's environment variables; `backend/src/vivacode/config.py` (`email_from`, `resend_api_key`) and `backend/src/vivacode/email/backends.py` (`ResendBackend`) only if the sender changes.

## Invites

Added with invites (PBI-06, week 5).

### In-flight invite count lives in memory

- **Fix when:** together with "Startup recovery assumes one backend instance" above, if we ever run more than one backend instance or Uvicorn worker.
- **Now:** the 100 per course per hour limit counts `EmailLog` rows, plus invites committed but not yet emailed, which are kept in a dictionary in the backend process (`_in_flight_invites`). With one instance that is enough; a second instance wouldn't see the first one's in-flight invites, so both together could go slightly over 100.
- **Change:** count in-flight invites in the database instead, for example by writing the `EmailLog` row as `pending` before sending and updating it after, so the count is the `EmailLog` rows alone.
- **Where:** `backend/src/vivacode/services/invites.py`, `_reserve_course_invite_quota()`, `_release_in_flight()` and `_deliver_emails()`.

### Students who already have an account are never told they were added

- **Fix when:** decide before the first live version (week 8), since that is when students have accounts from more than one course.
- **Now:** adding a student whose email already has an account (from another course) makes them a member at once, shown as `joined` on People (L3). `POST /courses/{id}/invites` skips them, so they get no email and only see the course the next time they sign in. Design M1 says someone with an account "joins with one click after signing in", which implies they get an invite.
- **Option:** keep it and change design M1 to say existing accounts join straight away, or send these students a short "you were added to <course>" email when they are added (a new email template), or send them a normal invite and make them a member only when they accept.
- **Where:** `backend/src/vivacode/services/courses.py`, `add_student()` and the CSV import; `backend/src/vivacode/services/invites.py`, `send_student_invites()`; `docs/design/02-features.md` (M1).

## Fixture repos

Added with the fixture repos (PBI-12, week 5). Each `expected.yaml` holds the answers the analysis must match exactly, so the decisions below are baked into the tests until Backend core confirms or changes them. The fixtures' README lists the first three under "Decisions the fixtures make".

### Can best-effort blocks be hot spots?

- **Fix when:** before the hot-spot scoring merges (week 7, Backend core: "Hot-spot scoring", PBI-16).
- **Now:** design M5 doesn't say whether a 30-line block from a language with no grammar can be a hot spot. `single_author/expected.yaml` lists `legacy/ReportExport.vb#block` under `allowed_extra`, so the fixture passes either way.
- **Change:** decide yes or no and record it in design M5 (and remove the open question in design section 20). Then move the block into `required` or drop `allowed_extra` from `single_author/expected.yaml`.
- **Where:** `backend/tests/fixtures/repos/single_author/expected.yaml` (`hotspots.an`), `docs/design/02-features.md` (M5), `docs/design/13-risks-and-open-questions.md` (section 20).

### "Top 4–6 hot spots" means every candidate when a student has 4–6

- **Fix when:** before the hot-spot scoring merges (week 7, PBI-16). The week 6 generation job also starts from these expected hot spots.
- **Now:** design M5 says "the top 4–6 per student" without saying how many of 4–6 to pick. The fixtures read it as "all of them when a student owns 4–6 candidates", so each expected set is exact and doesn't depend on the weights. Lan, Giang and Hoa have 5 candidates and Minh has 6, so a picker that always takes 4 fails `late_large_commit` and `squashed_merge`, and one that always takes 5 fails `late_large_commit`.
- **Change:** Backend core decides the rule (for example "all candidates up to 6, at least 4"), records it in design M5 (and removes the open question in design section 20), and the fixtures are adjusted if the rule differs.
- **Where:** `backend/tests/fixtures/repos/*/expected.yaml` (`hotspots`), `backend/tests/fixtures/repos/README.md` ("Decisions the fixtures make"), `docs/design/02-features.md` (M5).

### Low contribution is decided at analysis time in the fixtures

- **Fix when:** before the hot-spot scoring merges (week 7, PBI-16, step "Low-contribution rule and flag").
- **Now:** design M5 raises Low contribution when fewer than 8 valid questions can be built, which is only known after question generation and validation. The fixtures raise it in the analysis when a student owns no candidate functions (Khanh in `squashed_merge`). `test_fixture_hotspots_are_owned_candidates_in_two_files()` also assumes the hot spots are exactly the owned candidates. It ignores M5's fallback to shared functions where the student wrote at least 30%, and it passes only because no fixture has a student with fewer than 4 owned candidates and a 30% share in a shared function.
- **Change:** decide where the flag is raised: by the picker when a student has fewer than 4 candidates even after the fallback, by the validator when fewer than 8 questions survive, or both. Update the fixtures and the design M5 wording to match. Add a student who needs the 30% fallback (for example, give `even_split`'s Binh only 3 owned candidates; he has 44% of the shared `Cart.total`), and make the test include shared functions where a student with fewer than 4 owned candidates has 30% or more.
- **Where:** `backend/tests/unit/test_fixture_repos.py`, `test_fixture_hotspots_are_owned_candidates_in_two_files()`; `backend/tests/fixtures/repos/squashed_merge/expected.yaml` (`analysis_flags`); `docs/design/02-features.md` (M5).

### No fixture has a forged `--author` commit

- **Fix when:** before the commit checks are written (week 9, Backend core: "Commit and comment checks", PBI-30).
- **Now:** every commit in every fixture has `mismatch: false`. Design section 16 (Security row) expects the fixture repos to show that forged `--author` commits get flagged, and the commit checks need one to test against.
- **Change:** add a commit whose author is one student and whose committer is a teammate (not GitHub), for example a `c5` in `even_split` with author Chi and committer Binh, with `mismatch: true` in `expected.yaml`. Also add a test in `test_fixture_repos.py` that a commit with `mismatch: true` has an author email that differs from its committer email and a committer that isn't GitHub.
- **Where:** `backend/tests/fixtures/repos/even_split/script.yaml` and `expected.yaml` (`commits`), `backend/tests/unit/test_fixture_repos.py`.

### Fixture GitHub logins may be real accounts

- **Fix when:** before the noreply matching is written (week 9, Backend core: "GitHub noreply matching", PBI-30).
- **Now:** the scripts use plain logins (`binhtran`, `chile-dev`, `giangho`, `hoadang`, `khanhbui` and others) and the noreply ID `81234567`, which may belong to real GitHub users. Nothing calls the GitHub API with them yet.
- **Change:** rename them to logins that are clearly fake, such as `fixture-binh`, and update the matching noreply email (`<id>+<login>@users.noreply.github.com`) in both `script.yaml` and `expected.yaml`. The noreply matching tests must mock the GitHub API and never call it with fixture data.
- **Where:** `backend/tests/fixtures/repos/*/script.yaml` (`authors`), `backend/tests/fixtures/repos/even_split/expected.yaml` (`authors.binh`).

## Timing rules

Added with the timing rules and estimate (PBI-19, week 6).

### The viva start route must lock the settings

- **Fix when:** the student viva routes merge (week 7, Backend core: "Student viva routes", `POST /vivas/{id}/start`).
- **Now:** `PATCH /assignments/{id}` refuses timing and question mix changes, and shortening the window, once `Assignment.settings_locked_at` is set, but nothing sets it yet. Until a viva can start, nothing needs locking.
- **Change:** when the first student starts a viva, set `settings_locked_at` in the same transaction, after loading the assignment with `get_assignment(..., for_update=True)` (or `session.get(Assignment, id, with_for_update=True)`), as `update_assignment()` already does. Then a settings change and the first start can't interleave. Add a test that starting a viva sets it once and later starts leave it unchanged.
- **Where:** the start service behind `POST /vivas/{id}/start`; `backend/src/vivacode/services/assignments.py`, `get_assignment()`.

## Repository import

Added with the repository import job (PBI-08, week 6).

### The viva start route must set `started_at`

- **Fix when:** the student viva routes merge (week 7, Backend core: "Student viva routes", `POST /vivas/{id}/start`), alongside "The viva start route must lock the settings" above.
- **Now:** `POST /teams/{id}/repository` and `POST /jobs/{id}/retry` refuse re-importing a team's repository once any team member has `VivaSession.started_at IS NOT NULL`, so never-started `expired` sessions do not block re-import. Nothing sets `started_at` yet, so the guard never fires in production until `/start` is built.
- **Change:** in `POST /vivas/{id}/start`, set `VivaSession.started_at` when the student clicks Start viva — including when the session enters `waiting` because the concurrency cap is full (design sections 11 and 12) — and add a test that re-importing the team's repository is refused after `/start`.
- **Where:** the start service behind `POST /vivas/{id}/start`; `backend/src/vivacode/services/courses.py`, `has_team_started_viva()`; `backend/src/vivacode/services/repositories.py`; `backend/src/vivacode/services/jobs.py`.

### The hot-spot import step does nothing yet

- **Fix when:** the hot-spot scoring merges (week 7, Backend core: "Hot-spot scoring", PBI-16).
- **Now:** the `mapping` step (PBI-15) runs `git blame`, function extraction, and persists `RepositoryFile`, `GitAlias`, `FunctionUnit`, and `Authorship` rows, leaving `FunctionUnit.complexity = None` and `FunctionUnit.churn = 0`. The `picking_hot_spots` step still logs "Picking hot spots." and creates no `HotSpot` rows.
- **Change:** run `lizard` complexity, `git log -L` churn, and hot-spot scoring on `checkout.path` in the `picking_hot_spots` step, updating `FunctionUnit.complexity` / `churn` and replacing the team's old `HotSpot` rows atomically on success.
- **Where:** `backend/src/vivacode/services/repositories.py`, `make_import_job_handler()`, `run_import_job()` (the `picking_hot_spots` hook point).

### `tree-sitter-language-pack` is pinned to `<1.0`

- **Fix when:** only if we ever need a grammar added in `1.x` and pre-fetch grammars during the Docker build.
- **Now:** `tree-sitter-language-pack` is pinned to `>=0.13,<1.0` (`0.13.0` in `uv.lock`). Versions `1.0.0+` switched to downloading grammars on demand at runtime, which would break offline tests, CI, and Render's ephemeral disk. `.github/dependabot.yml` already skips semver-major updates.
- **Change:** if bumping to `1.x` in the future, pre-download/cache the required grammars inside `backend/Dockerfile` so runtime never fetches grammars over the network.
- **Where:** `backend/pyproject.toml`, `backend/uv.lock`, `backend/Dockerfile`.

### No size limit on the clone

- **Fix when:** "Time a real import" (week 8, PBI-14 Import speed on Render's free tier), or earlier if an import fills the disk.
- **Now:** the import clones the full history with only a 120-second timeout (`CLONE_TIMEOUT_SECONDS`). The 50,000-line limit is checked after the clone, so a repository with a very large history or large files can fill the temporary disk before it is refused.
- **Change:** refuse repositories over a set size before or during the clone, for example by reading the size from the GitHub API first, or by watching the temporary folder's size and stopping git when it passes a limit. Show a plain error like the 50,000-line one.
- **Where:** `backend/src/vivacode/analysis/clone.py`, `import_and_inspect_repo()` and `_run_git()`.

### Retry stays on L7 after the last import retry

- **Fix when:** the Job shape is next changed, or if lecturers find the refused Retry confusing in testing (week 9).
- **Now:** the Job schema has no attempt count, so L7 cannot tell that a failed import has used its 3 retries. Retry stays visible; clicking it gets `409 conflict` "This job has reached the maximum of 3 retries.", which L7 shows under the error. Re-import still works.
- **Change:** add `retries_left` (or `attempts`) to the `Job` schema, regenerate the API types, and on L7 hide Retry when none are left, with a line pointing to Re-import. L5's failed-job Retry can use the same field.
- **Where:** `backend/src/vivacode/schemas/common.py` (`Job`), `backend/src/vivacode/services/jobs.py`, `job_to_schema()`; `frontend/src/features/teams/team-repository.tsx`, `ImportProgress`.

### Extra time counts as 0 in the grace period

- **Fix when:** the `Accommodation` table is merged (week 7, Frontend: "Question routes", `PUT /students/{id}/accommodation`). If S5 extra time stays unplanned, keep 0 and close this entry.
- **Now:** design section 6 says the grace period is the longest viva with the largest extra time among the assignment's students, plus 15 minutes. `timing_estimate()` passes `max_extra_time_pct=0`, so the grace period ignores extra time.
- **Change:** pass the largest `Accommodation.extra_time_pct` for the assignment (0 when there is none). Use the same value wherever the grace period decides when a started viva is closed (the "Viva not finished" scheduled task).
- **Where:** `backend/src/vivacode/services/assignments.py`, `timing_estimate()`; `backend/src/vivacode/viva/timing.py`, `grace_minutes()`.

### Suggested cap uses estimated token numbers

- **Fix when:** after the load test (week 9, Testing and ops: "Locust run", PBI-55), or once the AI usage page (S9) shows real tokens per follow-up call.
- **Now:** the suggested cap assumes an 8,000 tokens-per-minute limit (the low end in design M19), about 1,875 tokens per follow-up call (15,000 tokens over 8 calls, design section 9), one call per turn, and uses half the limit as headroom. Those numbers give 4 with the default timings, as the design says, but nobody has measured them.
- **Change:** set `PROVIDER_TOKENS_PER_MINUTE`, `TOKENS_PER_FOLLOW_UP_CALL` and the headroom share from the load test or S9 numbers, and update the expected caps in `tests/unit/test_timing.py`. If the cap should follow the provider in use (Vertex AI allows far more), read the limit from config instead.
- **Where:** `backend/src/vivacode/viva/timing.py`, the constants above `suggested_cap()`.

### Per-type timings (S16) are not in the estimate

- **Fix when:** only if S16 (time per question type) is built; it is not planned.
- **Now:** the estimate and every derived value use the main thinking and answer times for every turn. `per_type_timings` is stored and locked like the other timings, and is empty by default.
- **Change:** work out each question's turn from its type's timings (follow-ups use the timing of the question they follow), using the stored `question_mix` to count types, in `longest_viva_seconds()`. Let the estimate route take per-type timings too.
- **Where:** `backend/src/vivacode/viva/timing.py`, `turn_seconds()` and `longest_viva_seconds()`; `backend/src/vivacode/services/assignments.py`, `timing_estimate()`.

## Authorship map

Added with the authorship analysis (PBI-15, week 6).

### L8 shows no hot spots until their route exists

- **Fix when:** the hot-spot scoring merges with `GET /repositories/{id}/hotspots` (week 7, Backend core: "Hot-spot scoring", PBI-16). No Frontend task connects it yet, so do it in the same pull request or add a step to "Generate from the real hot spots".
- **Now:** L8 doesn't call `GET /repositories/{id}/hotspots` and passes `hotSpots={null}`, so a student's panel says "Hot spots are not picked yet." `HotSpot` in `types.ts` is still hand-written.
- **Change:** load the hot spots with the overview, pass them to `AuthorshipMap`, and switch `HotSpot` to the generated type (check its `signals` against the real schema).
- **Where:** `frontend/src/app/(staff)/teams/[teamId]/authorship/page.tsx`, `AuthorshipContent()`; `frontend/src/lib/api/types.ts`, `HotSpot`.

### L8 shows no flags until their route exists

- **Fix when:** "Connect the L8 flags" (week 9, Frontend, PBI-30), once `GET /repositories/{id}/flags` is on dev.
- **Now:** L8 doesn't call `GET /repositories/{id}/flags` and passes `flags={[]}`, so no flags show. `AnalysisFlag` in `types.ts` is still hand-written.
- **Change:** load the flags with the overview, pass them to `AuthorshipMap`, and switch `AnalysisFlag` to the generated type.
- **Where:** `frontend/src/app/(staff)/teams/[teamId]/authorship/page.tsx`, `AuthorshipContent()`; `frontend/src/lib/api/types.ts`, `AnalysisFlag`.

### Lines from ignored Git emails still count in a function's share

- **Fix when:** before the hot-spot scoring merges (week 7, Backend core: "Hot-spot scoring", PBI-16), since ownership decides which functions can be hot spots.
- **Now:** a function's share is a student's lines divided by all its non-template lines, including lines from ignored or unmapped Git emails, which belong to nobody. A function with 4 lines from a student and 4 from an ignored bot is 50%, so it is shared, not owned. `test_compute_unit_shares_counts_all_non_template_lines_and_60_percent_boundary()` asserts this. Design M4 doesn't say which is meant.
- **Option:** keep it and say so in design M4, or leave ignored emails out of the total like template lines (unmapped emails stay in, because they must be mapped or ignored before questions are generated). The L8 file shares should follow the same rule.
- **Where:** `backend/src/vivacode/analysis/blame.py`, `compute_unit_shares()`; `backend/src/vivacode/services/authorship.py`, `_compute_file_shares()`; `docs/design/02-features.md` (M4).

### A Git email is auto-matched only the first time it is found

- **Fix when:** before the first live version (week 8), or earlier if a student joins a team after its repository was imported.
- **Now:** an import maps a new Git email to the team member with the same email. An email found by an earlier import keeps its old mapping, so if it was unmapped because the student had not joined the team yet, a re-import leaves it unmapped and the lecturer has to map it by hand on L7.
- **Change:** on re-import, also auto-match existing aliases that are still unmapped and not ignored (never change a mapping or ignore the lecturer set), and add a test that adds a member between two imports.
- **Where:** `backend/src/vivacode/services/authorship.py`, `persist_authorship_analysis()`.

### No fixture has an annotated Java method

- **Fix when:** any time; low priority, next time a fixture changes (for example with the hot-spot scoring, week 7, PBI-16).
- **Now:** the analysis starts a Java method at its signature line and leaves annotations above it out, which matches the fixtures README rule. Only a unit test checks this (`test_languages_and_functions.py`, the `Order.java` source with `@Override`); the fixtures still avoid annotations, so the five fixture repos never test it.
- **Change:** add one annotated method (for example an `@Override toString()`) to a Java fixture, with its `start_line` on the signature in `expected.yaml`, and change the README line "the fixtures avoid them".
- **Where:** `backend/tests/fixtures/repos/*/script.yaml` and `expected.yaml` (`functions`), `backend/tests/fixtures/repos/README.md` ("Decisions the fixtures make").

### L8 initials assume the given name comes last

- **Fix when:** decide before the demo (week 10), or when the demo seed's names are settled.
- **Now:** each student's one-letter badge in the L8 code gutter and student list is the first letter of the last word of their name, which suits Vietnamese order ("Nguyen Van An" → "A"). Names written given name first, like the fixtures' and the demo seed's "Binh Tran", show the family name instead ("T"), and two students who share a family name show the same letter. Colours still tell students apart.
- **Option:** keep it and write demo names family name first, or take the initial from a field the student sets, or show two letters when two members' initials clash.
- **Where:** `frontend/src/features/teams/authorship-map.tsx`, `initialOf()`.

## Consent

Added with the consent and decline routes (PBI-10, week 6).

### Consent version waits for the lecturer to review the text

- **Fix when:** the lecturer has reviewed the consent text (week 5, Team lead: "Ask the lecturer to review the consent text (ST2) and the privacy notice (P4)"), and again whenever the ST2 text changes.
- **Now:** `CONSENT_VERSION` is `2026-11-v1`, the version of the ST2 text written in week 5. `POST /vivas/{id}/consent` refuses any other version with `conflict`. Nothing ties the constant to the text, so a text change without a new version would store consent to text the student never read.
- **Change:** when the text changes, change `vivaConsent` in `frontend/messages/en.json` and `CONSENT_VERSION` in the same pull request (for example to `2026-12-v2`). `GET /vivas/{id}` (week 7) must return `CONSENT_VERSION` as `consent.version`, so the page always sends the current one.
- **Where:** `backend/src/vivacode/viva/consent.py`, `frontend/messages/en.json` (`vivaConsent`).

### Withdrawing consent after giving it

- **Fix when:** decide before the first live version (week 8).
- **Now:** declining is allowed only from `ready` and `consent`. A student who consented and is on the mic check (`mic_check`) gets `conflict` from `POST /vivas/{id}/decline-consent`; they can only leave the page. The design doesn't say whether consent can be withdrawn before the viva starts.
- **Option:** keep it, and say so in design section 10, or allow declining from `mic_check` too (clear `consent_at`, `consent_version` and the mic check, and email the lecturers as for any decline). After the viva starts, withdrawing would mean deleting the recordings, which is the student data deletion (L4).
- **Where:** `backend/src/vivacode/viva/state_machine.py`, `DECLINE_FROM`; `docs/design/06-viva-state-machine.md` ("Student does not consent").

### Consent hooks still type their answer as the full viva

- **Fix when:** "Connect ST2 and ST3" (week 6, Frontend, PBI-10).
- **Now:** `useGiveConsent()` and `useDeclineConsent()` type their response as `StudentViva`, but both routes return the smaller `VivaConsentOut` (`id`, `state`, `consent: {version, given_at}`). Nothing reads the response (both hooks reload the viva), so nothing breaks.
- **Change:** use the generated `VivaConsentOut` type from `schema.d.ts` in both hooks.
- **Where:** `frontend/src/lib/api/vivas.ts`, `useGiveConsent()` and `useDeclineConsent()`.

## AI provider layer

Added with the AI provider layer (PBI-09, week 5).

### Provider clients are never closed

- **Fix when:** the first code that calls `get_router()` for each request or job (question generation, PBI-11).
- **Now:** every `get_router(session)` call builds new Groq and Gemini providers, and each one opens its own `httpx.Client`. Nothing calls `close()`, so open connections pile up until Python's garbage collector frees them.
- **Change:** build the providers once per process (for example a cached function keyed on the settings) and give each new `LLMRouter` the shared providers, or close them when the request or job ends.
- **Where:** `backend/src/vivacode/ai/router.py` (`get_router()`), `backend/src/vivacode/ai/openai_compatible.py` (`OpenAICompatibleProvider.close()`).

### The question generation prompt is a placeholder

- **Fix when:** "Question prompt and output schema" (PBI-11, week 6).
- **Now:** `prompts/question_generation.v1.md` is a two-line test prompt ("Return a concise response.") so the prompt loader has a real file to load. It has no rules and no output format.
- **Change:** replace it with the real prompt from design section 9 (Question generation output). Nothing has used v1 yet, so it can be rewritten as v1 rather than added as v2.
- **Where:** `backend/prompts/question_generation.v1.md`.

### Coding errors look like an AI outage

- **Fix when:** before the first live version (week 8), or sooner if a real bug hides behind `ai_unavailable`.
- **Now:** `LLMRouter.complete()` catches `ValueError` and `TypeError` along with provider errors. A bug in our code, such as a wrong argument, is logged as a failed attempt, falls through to the fallback, and ends as `ai_unavailable` instead of an error with a stack trace.
- **Change:** catch only `ProviderError`, `httpx.HTTPError`, `TimeoutError` and pydantic's `ValidationError` (invalid JSON). Have the providers raise `ProviderError` for setup problems that should still fall back, such as an empty model name, and let every other error raise.
- **Where:** `backend/src/vivacode/ai/router.py` (`LLMRouter.complete()`), `backend/src/vivacode/ai/openai_compatible.py` (`complete()`), `backend/src/vivacode/ai/vertex.py` (`complete()`).

## Worth a second look

### Pages loaded only on the server don't renew the session

- **Found:** PBI-05, connecting P1 and L13 to the backend, week 5.
- **What:** `GET /me` renews the 8-hour sliding session cookie, but server components call it through `serverGet()`, which drops the backend's `Set-Cookie`. Only calls from the browser renew the session. Most pages also load data in the browser, so this rarely matters, but someone who only opens server-loaded pages, such as Account, is signed out 8 hours after their last browser call.
- **Option:** pass the renewed cookie on from the server (a route handler or the route guard in `src/proxy.ts` can set cookies; a server component can't), or have the staff and student shells make one `GET /me` from the browser on load. Check with Backend core first that 8 hours from the last browser call is acceptable before changing anything.
- **Backend core note:** 8 hours from the last browser API call is acceptable (server-loaded staff/account views don't run live vivas, and every live viva call renews the cookie from the browser); ready for Frontend to close if agreed.
- **Where:** `frontend/src/lib/api/server.ts` (`serverGet()`), `frontend/src/lib/auth/current-user.ts` (`loadSignedInUser()`).
