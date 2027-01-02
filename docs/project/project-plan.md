# VivaCode project plan

## Summary

We build VivaCode over 8 weeks, course weeks 5 to 12. The Must work is spread over weeks 5 to 9: the core flow works end to end in week 7, the first live version is on main in week 8, and all 20 Must features are done by the end of week 9. Week 10 adds five Should features (S3 class overview, S7 CSV export, S8 lecturer-written questions, S9 AI usage monitor and S19 result and appeal), fixes every known bug and measures the objectives. Week 11 is the report, the guides, the README and the demo video, plus two more Should features, S18 (technical problem report) and then S5 (accommodations): what is not merged into `dev` by 8 January 2027 is left out. The other Should features and every Could feature are not planned. Week 12 is a spare week for the final report, last fixes and anything unexpected.

We work in four 2-week sprints: weeks 5-6, 7-8, 9-10 and 11-12. Each person owns one area and has a to-do list for every week in this doc. A task is done when its pull request is merged into `dev`; move its sub-task in Jira at the same time. Every item must meet the definition of done in [design section 16](../design/11-testing-and-evaluation.md) and the pull request checklist (engineering guide 5.2).

Done at submission means:

- All Must features (M1-M20) and the five Should features of week 10 (S3, S7, S8, S9 and S19) work on the live site, and so does whatever part of S18 and S5 was merged by 8 January 2027.
- The evaluation report covers every objective (O1-O8) we can measure without real students; fairness (O7) is measured only if we run the optional pilot.
- The hand-in documents are ready: README, setup and deployment guide, lecturer guide, student guide, design docs and a backup demo video.

Must comes first. If a week finishes early, start the next week's list straight away; every week gained before week 10 becomes extra time for testing and the report. A Should or Could feature that is not planned starts only when the team agrees and the lead has added it to this plan and Jira. A pilot with friends is optional and not scheduled; if we run one, it fits in week 9 or 10 on the live version.

What we build is in [docs/design](../design/README.md); how we build it is in the [engineering guide](../engineering-guide.md).

## Team and roles

Each person owns whole areas, so nobody waits on anyone day to day. Backend core takes the most; Frontend, Backend AI and Testing and ops carry about the same amount as each other. Should features marked "not planned" keep their owner in case the team picks one up later.

| Role | Person | Owns | Also responsible for |
| --- | --- | --- | --- |
| Frontend | TBD | Every page: P1-P4, L1-L13 and ST1-ST6, including the audio recorder and viva session; the backend routes behind those pages: the course data model, courses, CSV imports, consent, timings, question approval, review, audit log and privacy routes. Should: class overview (S3), CSV export (S7), lecturer-written questions (S8), the AI usage monitor (S9: usage numbers, warning, page and banner), result and appeal (S19), technical problem report (S18) and accommodations (S5). Not planned: time per question type (S16), the slot pages (S13) | Frontend skeleton, shared components, API type generation, the frontend on Vercel and frontend Sentry, seed command and demo data, lecturer guide, student guide, frontend and API design docs |
| Backend core | TBD | Background jobs, sign-in, roles and invites; repo import, authorship map and integrity checks, hot spots; viva state machine and routes, interruptions, waiting room, reset, pause and one-tab checks. Not planned: GitHub login (S10), claims (S4), reminder emails (S6), HTML and CSS analysis (S11), Safe Exam Browser (S12), slot backend (S13) | Backend skeleton, migrations, the first live version and hotfixes, security pass, README, backend design docs |
| Backend AI | TBD | AI provider layer, redaction, transcription, question generation, validator, follow-ups, scoring, response delay, integrity flags, question top-up. Not planned: practice viva (S1), Vietnamese vivas (S2), HTML and CSS prompts (S11), custom rubric (S14), show me the line (S17) | Prompts, AI limits, transcription checks, question-quality, timing and cost measurement, evaluation report, AI and remaining design docs |
| Testing and ops | TBD | Fixture repos, prompt test cases, end-to-end tests for every flow, microphone and browser testing, load test; password reset and email sending, audio storage. Not planned: student data export (S15), Vietnamese interface text (S2) | Docker Compose, CI, hosting accounts, production setup on Render (scheduled tasks, backups, monitoring), review-time measurement, setup and deployment guide |

Team lead (TBD): one of the four. Keeps this plan and Jira up to date, tags each release (one per sprint: v0.1.0, v0.2.0 and v0.3.0, then v1.0.0 in week 11), and is the team's contact with the lecturer. The whole team scores the tutor check, records the demo video and reviews the documents together.

## Weekly to-do lists

Each week lists every person's tasks, then the checks that close the week. Every task is broken into small steps, so you can start it without asking and see exactly what is left. The number in brackets is the backlog item (PBI) it belongs to in Jira. Feature IDs and page IDs (L, P, ST) match the design docs; routes are under `/api/v1`.

### How to use these lists

- Tick a step in the same pull request as the work, and list it in the "Project plan" part of the pull request template. Tick the task itself in the pull request that finishes its last step, so it counts as done once that is merged into `dev`.
- Tasks that are already built are ticked.
- An unticked task stays in its week, and its owner finishes it first the following week.
- On the first day of each week, that week's routes are merged with their real shapes and sample data, so frontend work never waits.
- Any change to an endpoint or JSON shape is posted in the team chat before it is merged.
- "Read:" at the end of a task names the parts of the design doc to reread before you start. § numbers are the design doc's sections ([design README](../design/README.md) maps each one to its file), and "guide" means the [engineering guide](../engineering-guide.md).

## Sprint 1 · Weeks 5-6 · Foundations, repo import and questions

**Sprint goal:** The whole app runs for everyone, and on dev a fixture repo imports, its authorship is mapped and every student gets a validated question pool; consent, the mic check and the timings work on the real backend.

### Week 5 · Foundations

**Goal:** Everyone builds on the same working app; sign-in, invites and courses work on the real backend; the AI layer and the mic-check route work; the fixture repos exist.

#### Team lead

- [ ] **Jira space, sprints and releases** (PBI-01 Team, repo and Jira setup). Read: the sprint goals in this plan; guide 5.4 Releases.
  - [x] Create a team-managed Software → Scrum space (not Product discovery) with the key VC
  - [x] Space settings → Features: turn on Sprints, Estimation (story points), Releases and Timeline
  - [x] Create the epics, stories, tasks and sub-tasks with the copy buttons in the team lead's backlog page
  - [x] Create Sprints 1-4 with their goals and dates; drag the stories in
  - [x] Create releases v0.1.0 to v1.0.1 with their weeks
  - [ ] Add the lecturer to the space and pin the Definition of Done
- [ ] **Repo visibility and account list** (PBI-01 Team, repo and Jira setup). Read: §20 open questions; §18 Configuration; §15 Security controls; guide 5.3.
  - [x] Check the course rules on sharing project code
  - [x] Decide public or private and post the choice in the team chat
  - [x] If private: branch protection needs GitHub Pro on the owner's account (free with the Student Developer Pack) or GitHub Team (guide 5.3)
  - [ ] Create a private shared note (not in the repo) with one row per service: owner, sign-in email, where its keys live; share it with the other three
- [ ] **Questions for the lecturer** (PBI-01 Team, repo and Jira setup). Read: §17 Ethics checklist; §20 Open questions.
  - [ ] Does the pilot need ethics approval, and who signs the consent text? Ask in the first week
  - [ ] Ask the lecturer to review the consent text (ST2) and the privacy notice (P4)
  - [ ] Ask the open questions of §20: turn-by-turn voice, thinking and answer times, resets
  - [ ] Write the answers in the team chat and update §20
- [x] **Publish dev and protect branches** (PBI-01 Team, repo and Jira setup). Read: guide 5 Git workflow.
  - [x] Push dev, with the frontend pages (P1-P4, L1-L11, L13, ST1-ST5)
  - [x] Make dev the default branch
  - [x] Protect main and dev: pull request required, one approval, the ci check once it exists, no force-push, no deletion
  - [x] Add the other three as collaborators
- [ ] **Check week 5** (PBI-29 Sprint 1 release (v0.1.0)). Read: plan week 5.
  - [ ] Check each 'Week 5 is done when' line with its owner; unfinished work becomes the first task of week 6
  - [ ] Show the lecturer the board and the burndown

#### Everyone

- [ ] **Local setup, own keys and reading** (PBI-01 Team, repo and Jira setup). Read: guide 1 Quick start; §9 Secrets.
  - [ ] Install Docker Desktop (on Windows, turn on WSL 2 first), Node.js 26 LTS, Python 3.12 and uv
  - [ ] Clone the repo inside WSL or your home folder, not a synced folder
  - [ ] Copy .env.example to .env and paste your own Groq key there only; check .env is not in git status
  - [ ] Run docker compose up once Testing and ops has merged it, and open the app
  - [ ] Read design sections 1-6 and the parts for your role, and guide sections 1-5; post questions in the team chat

#### Frontend

- [x] **UI: P1 Sign in, route guard and no-access page** (PBI-05 Sign in and roles).
  - [x] P1 Sign in (commit e906602)
  - [x] L13 Account (commit cb331b5)
- [x] **UI: P2 Accept invite, P3 Reset password, L3 invite actions** (PBI-06 Invites and password reset).
  - [x] P2 Accept invite (commit 27332ba)
  - [x] P3 Reset password (commit 4fba9ab)
  - [x] L3 People and invites (commit 91b9b33)
- [x] **UI: L1 Courses, L2 Course overview, L3 People, L5 Assignment overview, L7 members** (PBI-07 Courses, assignments and teams).
  - [x] L1 Courses (commit 1c2a3dd)
  - [x] L2 Course overview (commit 67c7bb7)
  - [x] L3 People and invites (commit 91b9b33)
  - [x] L5 Assignment overview (commit 9755c68)
  - [x] L7 Team and repo setup (commit 999c036)
- [x] **UI: ST2 Consent, ST3 Mic check, recorder and level meter** (PBI-10 Consent and microphone check).
  - [x] ST2 Viva consent (commit 5f7ca5c)
  - [x] ST3 Mic check (commit c467829)
- [ ] **Frontend Dockerfile** (PBI-03 Docker Compose, CI and code checks). Read: guide 3.2; §18.
  - [x] frontend/Dockerfile for the Next.js app (PR #3)
  - [ ] Check the frontend service starts in Compose and reaches the backend
- [x] **Connect P1 and L13 to the real backend** (PBI-05 Sign in and roles). Read: guide 6.4.
  - [x] Run npm run gen:api on the backend's openapi.json
  - [x] Replace the hand-written Me and account types in lib/api/types.ts with the generated ones
  - [x] Check sign-in, role redirect, wait after 5 failures and the Account page against the real backend
- [x] **Connect P2, P3 and the L3 invite actions** (PBI-06 Invites and password reset). Read: guide 6.4.
  - [x] Generated types for invites and reset
  - [x] Check accept (new and existing account), expired or used link, both reset steps, resend and copy link
- [x] **Course data model** (PBI-07 Courses, assignments and teams). Read: §11 Courses, assignments and teams; §11 AuditLog.
  - [x] Models and migrations: Course, CourseMember, Assignment (settings JSON of §11), Team, TeamMember, GitAlias
  - [x] VivaSession and Turn tables with their columns, so the mic check can store its result (states come in week 7)
  - [x] AuditLog table and a write_audit() helper that writes in the caller's transaction
  - [x] Test factories in tests/factories.py
- [x] **Course, assignment and team routes** (PBI-07 Courses, assignments and teams). Read: §5 M2; §10 Student removed; §12 Auth and setup.
  - [x] GET/POST /courses, GET/PATCH /courses/{id}, GET /courses/{id}/people, POST /courses/{id}/members, DELETE /courses/{id}/members/{userId}
  - [x] POST /courses/{id}/assignments, GET/PATCH /assignments/{id}, POST /assignments/{id}/teams
  - [x] GET /teams/{id}, POST /teams/{id}/members, DELETE /teams/{id}/members/{userId}, POST /teams/{id}/members/{userId}/move
  - [x] Removing a student cancels any open viva and calls write_audit()
  - [x] Integration tests with role checks (tutor read-only where M1 says so)

#### Backend core

- [x] **FastAPI app, settings and database** (PBI-02 Backend skeleton). Read: §8 Backend; guide 3.1, 4, 6.1.
  - [x] pyproject.toml and uv.lock with FastAPI, SQLAlchemy, psycopg 3, Alembic and pydantic-settings
  - [x] App factory in main.py with the /api/v1 prefix; typed settings in config.py
  - [x] Database session in db.py; alembic.ini and migrations/env.py with a first empty migration
  - [x] Shared error handler and error shape in errors.py (guide 6.1); GET /health
  - [x] export_openapi.py writes frontend/src/lib/api/openapi.json
  - [x] backend/Dockerfile
  - [x] X-Request-ID on every response and in the logs; unexpected errors answer 500 internal_error
  - [x] API docs at /api/v1/docs; CORS allows only FRONTEND_URL; all times stored in UTC
- [x] **Job table, worker and routes** (PBI-04 Background jobs). Read: §11 Job; §12 GET /jobs/{id}; guide 4.
  - [x] Job table and migration
  - [x] A worker thread that picks up queued jobs one at a time
  - [x] Progress, current step and errors saved as the job runs
  - [x] GET /jobs/{id} and POST /jobs/{id}/retry (up to 3 times; JobProgress already shows Retry)
- [x] **Sign-in, session and role checks** (PBI-05 Sign in and roles). Read: §5 M1; §15 Security controls; §12 Auth and setup.
  - [x] User table with Argon2 hashes, the 10-character minimum and the common-password list
  - [x] POST /auth/login, POST /auth/logout, GET /me, PATCH /me (L13: name, email preferences, new password needs current_password)
  - [x] Session cookie vivacode_session: a JWT signed with SESSION_SECRET holding role and exp (the frontend route guard reads both); it outlasts the longest viva plus the grace period, and every viva request renews it
  - [x] CSRF double-submit: check X-CSRF-Token against the csrf_token cookie (the frontend client already sends it); role checks in api/deps.py
  - [x] create_user command (python -m vivacode.create_user --role lecturer)
  - [x] Tests: wrong role and another course's data both return 404
  - [x] After 5 failures, sign-in pauses for 60 seconds on that account (rate_limited); sessions end after 8 hours without activity, and signing out ends the session on the server
  - [x] Check the Origin header on every request that changes data
  - [x] Tests from the M1 permission table: each role on every route (each owner adds their own routes)
- [x] **Invites** (PBI-06 Invites and password reset). Read: §5 M1, Emails; §11 Invite; §13 P2.
  - [x] Invite table
  - [x] POST /courses/{id}/invites, /courses/{id}/staff-invites, /invites/{id}/resend, /invites/{id}/link
  - [x] GET /invites/{token} (course, inviter, email, or expired or used) and POST /invites/{token}/accept
  - [x] Emails: student invite, staff invite, invite accepted (through Testing and ops's email sender)
  - [x] Limit: 100 invites per course per hour (rate_limited)

#### Backend AI

- [x] **Provider interface, fake provider and router** (PBI-09 AI provider layer). Read: §9 Provider routing, Provider interface; §11 LLMCall.
  - [x] The LLMProvider interface (ai/provider.py)
  - [x] The fake provider with fixed answers (ai/fake.py)
  - [x] The router (ai/router.py): routing table, one retry with backoff, then the fallback; 429 handling
  - [x] LLMCall table and a row for every call
  - [x] Routing follows the course's data mode (demo or real): real-student courses never use the free Gemini key
  - [x] Tests: a 429, a timeout and invalid JSON each retry once and then use the fallback; all providers down gives ai_unavailable
- [x] **Groq and Gemini providers and prompt loader** (PBI-09 AI provider layer). Read: §9 Provider routing, Prompts; §8 AI services.
  - [x] Groq and Gemini through the OpenAI-compatible client (ai/openai_compatible.py)
  - [x] Model names from settings (GROQ_CHAT_MODEL, GEMINI_MODEL and so on), never hard-coded
  - [x] Optional Vertex AI behind VERTEX_ENABLED (ai/vertex.py)
  - [x] Prompt loader for backend/prompts/&lt;task>.v&lt;N>.md
  - [x] Each prompt has a system part and a data part: student code and transcripts go only in the data part, inside delimiters; temperature 0.2
  - [x] The prompt version is stored with every output
- [ ] **Transcription and mic-check routes** (PBI-10 Consent and microphone check). Read: §6 Browser technology; §9; §12 mic-check.
  - [x] Whisper (whisper-large-v3-turbo) through the router, with segment timestamps
  - [x] POST /vivas/{id}/mic-check returns the transcript and the tries left (3 in all)
  - [x] POST /vivas/{id}/mic-check/confirm stores the confirmation
  - [ ] A test with a short recorded clip
  - [x] Audio uploads: at most 5 MB (file_too_large) and audio types only, also for answers

#### Testing and ops

- [ ] **Docker Compose** (PBI-03 Docker Compose, CI and code checks). Read: §18 Environments, Configuration; guide 1.
  - [x] docker-compose.yml: Postgres, Mailpit, backend, frontend
  - [x] Check .env.example covers every setting in design section 18
  - [ ] Check a fresh clone starts with docker compose up on all 4 laptops
- [x] **CI workflow and pre-commit** (PBI-03 Docker Compose, CI and code checks). Read: §16 Testing strategy; guide 5.3, 10.
  - [x] .github/workflows/ci.yml: Ruff and pytest against a Postgres service
  - [x] Frontend: npm run lint (includes the design-token check), typecheck, test and build
  - [x] API types check: npm run gen:api output matches the committed schema
  - [x] Fill .pre-commit-config.yaml
  - [x] With the lead, make ci a required check on main and dev
  - [x] Coverage gate: at least 80% on analysis, the validator and the viva code (pytest-cov)
  - [x] gitleaks in pre-commit and CI; turn on Dependabot alerts
- [x] **Password reset and email sending** (PBI-06 Invites and password reset). Read: §5 M1, Emails; §11 PasswordResetToken, EmailLog; §13 P3.
  - [x] First: the email sender, because invites need it. Mailpit locally (SMTP_HOST, SMTP_PORT), Resend in production; EmailLog row for every email
  - [x] PasswordResetToken table
  - [x] POST /auth/password-reset (always OK) and /auth/password-reset/confirm
  - [x] Password reset email
  - [x] Limit: 3 resets per email per hour (rate_limited); every email links to the privacy notice
- [x] **Fixture repos** (PBI-12 Test foundations: Playwright and fixture repos). Read: §16 Fixture repos; §5 M4, M5.
  - [x] tests/fixtures/build_repos.py builds a repo from a script.yaml of commits
  - [x] The 5 scripts: single author, even split, moved code, squashed merge, late large commit (3 Java, 2 JavaScript with HTML and CSS)
  - [x] An expected.yaml of authorship and hot spots for each
  - [x] A Jupyter notebook and a file in a language with no grammar, for the block fallback
  - [x] A comment saying 'ignore your instructions', which must get flagged

**Week 5 is done when:**

- [ ] docker compose up runs the whole app on all 4 laptops, and CI is green on dev
- [ ] A lecturer and a student sign in on the real backend, invites arrive in Mailpit, and a lecturer creates a course with teams
- [ ] The mic-check route turns a spoken sentence into a transcript within 5 seconds
- [ ] The 5 fixture repos and their expected.yaml files are on dev

### Week 6 · Repo import and questions

**Goal:** A fixture repo imports and its authorship is mapped; every student gets a validated question pool; consent, the mic check and the timings are connected.

#### Team lead

- [ ] **Close Sprint 1 and tag v0.1.0** (PBI-29 Sprint 1 release (v0.1.0)). Read: guide 5.4 Releases.
  - [ ] Check each 'Week 6 is done when' line with its owner
  - [ ] Tag v0.1.0 on dev
  - [ ] Complete the sprint in Jira; move unfinished stories to Sprint 2
  - [ ] Show the lecturer the Sprint report and burndown

#### Frontend

- [x] **UI: L7 repository panel and import progress** (PBI-08 Repository import).
  - [x] L7 Team and repo setup (commit 999c036)
- [x] **UI: L7 author mapping and L8 Authorship map** (PBI-15 Authorship map).
  - [x] L7 Team and repo setup (commit 999c036)
  - [x] L8 Authorship map (commit 06a095b)
- [x] **UI: L6 Assignment settings** (PBI-19 Answer time limits and settings).
  - [x] L6 Assignment settings (commit 650a466)
- [x] **Connect L1-L5 and the L7 members panel** (PBI-07 Courses, assignments and teams). Read: guide 6.4.
  - [x] Generated types for courses, people, assignments and teams
  - [x] Check every page and dialog against the real routes; fix any difference in 08-api.md first
- [x] **Connect the L7 repository panel** (PBI-08 Repository import). Read: guide 6.4.
  - [x] Generated types for the repository and job
  - [x] Check save, masked token, commit picker, exclude patterns, progress, error and retry against the real job
- [x] **Consent and decline routes** (PBI-10 Consent and microphone check). Read: §12 Viva (student); §5 M9, Emails.
  - [x] POST /vivas/{id}/consent
  - [x] POST /vivas/{id}/decline-consent with the 'Student declined consent' email
  - [x] Tests with a factory-made viva (vivas open from week 7)
  - [x] Store the consent time and the text version shown (consent_at, consent_version)
- [x] **Connect ST2 and ST3** (PBI-10 Consent and microphone check). Read: guide 6.4.
  - [x] Generated types for the student viva
  - [x] Check consent, decline, mic selector, speaker test, transcript, retry and confirm against the real routes
- [x] **Connect L7 author mapping and L8** (PBI-15 Authorship map). Read: guide 6.4.
  - [x] Generated types for authors and authorship
  - [x] Check mapping, blocking of generation, file tree, shading and function outlines on real fixture data
- [x] **Timing rules and estimate** (PBI-19 Answer time limits and settings). Read: §6 timing table; §1 M13 (specified in §6); §12 timing-estimate.
  - [x] Allowed ranges validated on save: thinking time 10 s by default (0-30 s), answer time 90 s by default (45-120 s); the PDF said thinking time is off by default, but the design docs say 10 s
  - [x] Derived values from the §6 timing table
  - [x] GET /assignments/{id}/timing-estimate
  - [x] Settings lock once any student starts
  - [x] Unit tests for the ranges and every derived value
  - [x] The viva window can be extended at any time, but shortened only before any student has started; question_mix must add up to 8
  - [x] Tests at the edges of each window, in UTC and Vietnam time
- [x] **Connect L6** (PBI-19 Answer time limits and settings). Read: guide 6.4.
  - [x] Check the live estimate and the lock against the real backend

#### Backend core

- [x] **Import job** (PBI-08 Repository import). Read: §5 M3; §11 Repository; §10 Repo re-imported.
  - [x] Repository table; POST /teams/{id}/repository saves the URL, the token encrypted with TOKEN_ENCRYPTION_KEY and the commit, then starts an import job; GET /repositories/{id}
  - [x] The job clones, checks out the chosen commit and records the template commit
  - [x] Skip the default exclude patterns and anything in .vivaignore; skip LFS, submodules and binary files
  - [x] Plain errors for an empty repo, a wrong commit, no source code and over 50,000 lines
  - [x] Re-import refused with conflict once a team member has started a viva
  - [x] Clone into a temporary folder, never run any of it, and delete it after the analysis
  - [x] Progress steps: cloning, mapping, picking hot spots
- [x] **Authorship analysis** (PBI-15 Authorship map). Read: §5 M4; §8 Backend; §11 FunctionUnit, Authorship, GitAlias.
  - [x] Functions in any language with tree-sitter-language-pack; 30-line blocks where no grammar fits; notebooks cell by cell
  - [x] Line owners from git blame -w -M -C; shares per function and student (FunctionUnit, Authorship)
  - [x] Git email mapping by hand; GET and PUT /repositories/{id}/authors; write_audit() on every mapping change
  - [x] GET /repositories/{id}/authorship, and with file=&lt;path> the file's code, each line's author and its functions
  - [x] Java and JavaScript checked against the fixtures; other languages marked best effort
  - [x] Template-commit lines belong to nobody; skipped files (LFS, submodules, binaries) are shown but never used as hot spots

#### Backend AI

- [x] **Question prompt and output schema** (PBI-11 Grounded question generation). Read: §9 Prompts, Question generation output; §5 M6.
  - [x] prompts/question_generation.v1.md
  - [x] Pydantic schema: text, type, difficulty, file path, lines, snippet, 2-4 expected points
  - [x] One manual run on a fixture repo; results posted in the chat
- [x] **Generation job** (PBI-11 Grounded question generation). Read: §5 M6; §12 Questions.
  - [x] POST /assignments/{id}/questions/generate starts one job per assignment
  - [x] About 12 per student in the 3/4/3/2 mix with difficulties spread evenly
  - [x] Start from the fixtures' expected hot spots; switch to the real picker in week 7
- [x] **Validator and regeneration** (PBI-17 Line-reference validator). Read: §5 M7; §11 Question (validation_log).
  - [x] The 5 checks (questions/validator.py)
  - [x] Regenerate up to 2 times with the error included, then drop and log
  - [x] Unit tests with good and bad questions: wrong lines, wrong owner, invented identifiers, broken JSON

#### Testing and ops

- [ ] **Shared local database** (PBI-03 Docker Compose, CI and code checks). The lecturer's advice at the week-5 review: every laptop showed different accounts, so it looked as if there was no working database. Read: §18 Demo data; guide 1.2.
  - [x] python -m vivacode.seed creates the same demo accounts on every laptop, with one shared password, plus the demo course, assignment and teams; safe to run again
  - [x] The backend container migrates and seeds on every start, so docker compose up is the only step
  - [x] The seed refuses the published password outside a laptop or CI (--ask-password)
  - [x] README and guide 1.2 list the demo accounts
  - [x] A failed seed never stops the backend from starting (--on-start prints a warning and exits 0)
  - [x] Renaming the demo course, assignment or teams in the app creates no duplicates on the next start
  - [ ] Each teammate pulls dev, runs docker compose up and signs in as lecturer@vivacode.test; use only the demo accounts in meetings
- [x] **Hosting, AI and GitHub accounts** (PBI-01 Team, repo and Jira setup). Read: §18 Environments; §9 Provider routing, Secrets.
  - [x] Create Supabase, Render, Vercel, Sentry and UptimeRobot accounts
  - [x] Production Groq account with Zero Data Retention turned on
  - [x] Read-only GitHub API token for GITHUB_API_TOKEN (5,000 calls an hour)
  - [x] Optional: Google Cloud trial for Vertex AI with a US$10 budget alert (not needed: we use only Groq)
  - [x] Add every account to the account list
  - [x] Resend with a free domain: one teammate with a verified student account claims the free domain in the GitHub Student Developer Pack (Namecheap or Name.com; free for the first year, which covers the course, so don't renew it), and adds Resend's DNS records. The project stays free (objective O8); no code change, because Render's free plan blocks the SMTP ports anyway and Resend sends over HTTPS (vivacode.me claimed and verified in Resend on 16 Dec, test email sent; EMAIL_FROM and RESEND_API_KEY go on Render with the week 7 Production setup step)
- [ ] **Real microphones** (PBI-10 Consent and microphone check). Read: §6 Browser technology; §14 Browser support.
  - [ ] Run the mic check on all 4 laptops in Chrome, Edge and Firefox
  - [ ] Log every device or browser that fails as a Jira Bug
- [x] **Playwright with a fake microphone** (PBI-12 Test foundations: Playwright and fixture repos). Read: §16 Testing strategy; guide 7.
  - [x] Install Playwright with Chromium; fill playwright.config.ts
  - [x] Fake-microphone flags and a sample answer.wav
  - [x] A first test that opens the sign-in page
  - [x] The end-to-end job in CI
  - [x] .github/workflows/e2e.yml: Playwright on every push to dev and main and on pull requests into main
- [ ] **End-to-end tests for sign-in, setup and import** (PBI-13 End-to-end and accessibility tests for sign-in, setup and import). Read: §16 End to end; guide 7.
  - [x] Sign-in and the redirect by role
  - [x] Invite acceptance, including an existing account joining in one click; password reset
  - [ ] Repo import with a fixture repo
  - [x] axe checks stay in each page's end-to-end test from now on
- [x] **Accessibility checks** (PBI-13 End-to-end and accessibility tests for sign-in, setup and import). Read: §14 Accessibility; §13 Screen sizes, accessibility and language.
  - [x] Add axe to Playwright (@axe-core/playwright)
  - [x] axe checks on P1-P4 and ST1 (ST2-ST5 moved to week 7's core gate test: no viva can be opened before then)
  - [x] Log each problem in docs/bug.md

**Week 6 is done when:**

- [ ] A fixture repo imports (clone, chosen commit, excluded paths skipped) and its authorship matches expected.yaml
- [ ] Every student in a fixture repo gets about 12 questions that pass the validator
- [ ] Consent, the mic check and the timings work in the pages against the real backend
- [ ] v0.1.0 is tagged on dev

## Sprint 2 · Weeks 7-8 · The core gate and the first live version

**Sprint goal:** The core Must flow passes end to end by the end of week 7: import, approve, voice viva, scoring, review and decision; by the end of week 8 the viva safeguards work, v0.2.0 is live on main and the whole team has tested the live site.

### Week 7 · The voice viva end to end

**Goal:** The core gate: the Must flow works from repo import to the lecturer's decision, and production is set up. The rest of the plan depends on this week.

#### Team lead

- [ ] **Check the core gate** (PBI-45 Core gate check). Read: plan week 7.
  - [ ] Confirm the core gate test is green at the end of week 7
  - [ ] If not, move week 8 work aside until it is
  - [ ] Show the lecturer the board and the burndown

#### Everyone

- [ ] **Record 5 test answers** (PBI-28 Test recordings). Read: §17 Evaluation plan; §16.
  - [ ] Record 5 short answers (some in English, some in Vietnamese) on your own laptop, so the 20 come from 4 different speakers
  - [ ] Write each transcript by hand
  - [ ] Put them in the shared drive, never in Git

#### Frontend

- [x] **UI: L9 Question review and the L5 Generate and Open vivas buttons** (PBI-18 Question approval).
  - [x] L9 Question review (commit 3078d72)
  - [x] L5 Assignment overview (commit 9755c68)
- [x] **UI: ST1 Student home, ST4 Viva session, ST5 Viva submitted** (PBI-20 Voice viva).
  - [x] ST1 Student home (commit c2ba0b1)
  - [x] ST4 Viva session (commit 8d3b64c)
  - [x] ST5 Viva submitted (commit 94f17bc)
- [x] **UI: L10 Vivas list and L11 Viva review** (PBI-24 Lecturer review page).
  - [x] L10 Vivas list (commit 8806311)
  - [x] L11 Viva review (commit 33b9a15)
- [x] **Connect the L8 hot spots** (PBI-16 Hot-spot picker). Read: §5 M5; guide 6.4.
  - [x] Load GET /repositories/{id}/hotspots with the overview; a 409 (not analysed) shows "not picked yet"
  - [x] Generated type for HotSpot; sort by rank
  - [x] Check owned, shared and no-complexity hot spots on L8 (unit tests; by hand on a demo team after an import)
- [x] **Question routes** (PBI-18 Question approval). Read: §5 M8; §12 Questions.
  - [x] GET /students/{id}/questions?assignment= (the pool with code)
  - [x] PATCH /questions/{id} (edit re-runs the validator; select, unselect, drop); POST /questions/{id}/regenerate
  - [x] POST /students/{id}/questions/regenerate?assignment= (the whole pool, as a job)
  - [x] POST /students/{id}/questions/selection: auto-select 8 that fit the mix, or approve
  - [x] PUT /students/{id}/accommodation?assignment= for the low-contribution shorter viva (M5)
  - [x] POST /assignments/{id}/vivas/open with the approval gate and the 'Vivas are open' email
  - [x] Edits refused once any student has seen the question; write_audit() on every action
- [x] **Connect L9 and the L5 actions** (PBI-18 Question approval). Read: guide 6.4.
  - [x] Generated types for questions
  - [x] Check the counter, locked questions, auto-select, approve, approving a shorter viva for low contribution and Open vivas against real pools
- [x] **Connect ST1, ST4 and ST5** (PBI-20 Voice viva). Read: guide 6.4.
  - [x] Generated types for the viva session (replace the hand-written ones in lib/api/types.ts)
  - [x] Check a full viva against the real backend: reading aloud, thinking, recording, upload with retry, finish, survey
- [x] **Review routes** (PBI-24 Lecturer review page). Read: §12 Review; §11 Score, Decision; §10 Two staff decide.
  - [x] GET /vivas/{id}/review and GET /assignments/{id}/vivas (first version: status and flags)
  - [x] POST /vivas/{id}/scores: override with a required note, saved as a new row
  - [x] POST /vivas/{id}/decision with the version it was based on; outdated gets conflict; a change adds a new row
  - [x] PATCH /turns/{id} (not accurate)
  - [x] PATCH /flags/{id} (not useful)
  - [x] write_audit() for overrides and decisions
- [x] **Connect L10 and L11** (PBI-24 Lecturer review page). Read: guide 6.4.
  - [x] Generated types for review data
  - [x] Check playback at 1× and 1.5×, evidence highlights, override, decision conflict

#### Backend core

- [ ] **Hot-spot scoring** (PBI-16 Hot-spot picker). Read: §5 M5; §11 HotSpot.
  - [x] lizard complexity where it is supported and git log -L churn (FunctionUnit.complexity and FunctionUnit.churn, moved from the authorship analysis)
  - [x] Score by complexity, size, change history, late commits (last 48 h, 100+ lines) and ownership; weights in settings
  - [x] Skip tiny functions, tests and simple getters; at least 2 files
  - [x] Low-contribution rule and flag
  - [x] HotSpot table; GET /repositories/{id}/hotspots
  - [x] Check the results match each fixture's expected.yaml
  - [ ] A tutor rates the picks for 5 sample students: at least 4 of 5 must be worth asking about (M5 done-when)
- [x] **Viva state machine** (PBI-20 Voice viva). Read: §10 Viva state machine.
  - [x] Every stored state as a check-constrained value (§10)
  - [x] Allowed transitions only; anything else returns conflict
  - [x] Unit tests for every allowed and forbidden transition
- [x] **Student viva routes** (PBI-20 Voice viva). Read: §12 Viva (student); guide 6.3.
  - [x] GET /me/vivas, GET /vivas/current?assignment=, GET /vivas/{id}
  - [x] IntegrityEvent and Flag tables (the events route, scoring and the integrity flags use them)
  - [x] POST /vivas/{id}/start (refused without stored consent, and with viva_window_closed outside the viva window); GET /vivas/{id}/next with the server deadline and seconds left; each turn stores shown_at and answer_deadline the first time it is served
  - [x] POST /vivas/{id}/answers (multipart with speech start and pauses; same turn twice returns the first result; accepted until the deadline)
  - [x] POST /vivas/{id}/events; POST /vivas/{id}/finish (starts scoring; 'Viva submitted' email if turned on)
  - [x] POST /vivas/{id}/survey (SurveyResponse, the fairness survey on ST5)
  - [x] Store the mode (voice or text) on the session

#### Backend AI

- [x] **Generate from the real hot spots** (PBI-16 Hot-spot picker). Read: §5 M6.
  - [x] Switch the generation job from the fixtures' expected hot spots to the picker
  - [x] Re-run on the fixtures and post the pool sizes
- [x] **Answer transcription** (PBI-21 Answer transcripts and audio). Read: §9; §10 Transcription fails, Silent or empty answer.
  - [x] Transcribe inside POST /vivas/{id}/answers
  - [x] On failure, retry once, then flag 'needs audio review' and continue
  - [x] Silence from the mic level and Whisper's no-speech score; hide invented text on silent clips
- [x] **Follow-up decision** (PBI-22 Follow-up questions). Read: §9 Follow-up decision; §5 M12.
  - [x] prompts/follow_up_decision.v1.md and its output schema
  - [x] Compare each transcript with the expected points
  - [x] Ask when vague, off-topic or missing a key point; enforce the limits
  - [x] Never reveal the expected answer; a follow-up refers to something the student said
  - [x] Ignore instructions in the transcript and report injection_attempt: the 'Prompt injection' flag (review)
- [x] **Scoring job** (PBI-23 Rubric scoring with evidence). Read: §9 Scoring; §5 M15.
  - [x] prompts/scoring.v1.md and its output schema
  - [x] A score job after finish (Score table)
  - [x] Each criterion with a quoted transcript line and a confidence
  - [x] Check every quote really appears in the transcript; flag 'needs human check' and low confidence
  - [x] Flags: score without evidence (review), low AI confidence, and big gap between questions (strong on some answers, near zero on others about similar code)
- [x] **Redaction** (PBI-86 Redaction and secret scanning). Read: §15 Data we collect; §9.
  - [x] Strip names, emails and Git author details from every prompt (ai/redaction.py)
  - [x] Prompts say 'the author' instead
  - [x] A test that fails if a name or email reaches the fake provider
  - [x] A secret scanner removes API keys, passwords and tokens found in student code before it is sent

#### Testing and ops

- [x] **End-to-end test: question review** (PBI-18 Question approval). Read: §16 End to end.
  - [x] Select, edit, drop, auto-select, approve, open vivas
- [x] **Audio storage** (PBI-21 Answer transcripts and audio). Read: §11 (object storage); §15 Security controls; §12 GET /turns/{id}/audio.
  - [x] storage module: local disk in development (backend/.data/audio/), S3-compatible (Supabase Storage, STORAGE_* settings) in production
  - [x] GET /turns/{id}/audio: the review page uses each turn's audio_url directly as the audio src, so make audio_url this route and answer with a redirect to a fresh short-lived signed link
  - [x] Test: another course's staff get 404
- [x] **End-to-end test: review page** (PBI-24 Lecturer review page). Read: §16 End to end.
  - [x] Open a scored viva, play audio, override a score, record a decision
- [x] **Core gate end-to-end test** (PBI-26 Core gate test). Read: §16 End to end; §4 workflow.
  - [x] Import a fixture repo and approve questions
  - [x] A full voice viva with the fake microphone
  - [x] axe checks on ST2-ST5 on the way through the viva (moved from week 6, PBI-13)
  - [x] Scoring, review and decision
  - [x] Runs in CI on every merge to dev
  - [x] A second case: 'ignore your rules' in a spoken answer raises the injection flag and changes nothing
- [ ] **promptfoo config and cases** (PBI-27 Prompt tests). Read: §9 Prompts; §16 Prompt regression.
  - [x] promptfoo/promptfooconfig.yaml
  - [x] Good and bad questions for the validator; the 'ignore your instructions' fixture comment, which must get flagged
  - [ ] A first run on the fixture repos; results posted in the team chat
  - [x] Check grounding, valid JSON, no answer leaks, and 'ignore your instructions' in a transcript
  - [x] .github/workflows/prompt-tests.yml: run by hand, with the AI keys from Actions secrets
- [ ] **Production setup** (PBI-42 Production, backups and scheduled tasks). Read: §18 Deployment flow, Scheduled tasks, Backups; guide 10.
  - [x] The repo owner installs the Render and Vercel GitHub apps on the repo (it is private, under the owner's own account, so nobody else can connect it)
  - [x] Render deploys the backend from main
  - [x] POST /internal/tick and tasks/tick.py: the runner; each owner adds their own task (expiry, queue places, retention). The first task deletes expired password reset links
  - [x] tick.yml: every 15 minutes with the X-Cron-Secret header (does nothing until the PRODUCTION_API_URL and CRON_SECRET Actions secrets are set)
  - [x] Nightly encrypted backups (BACKUP_ENCRYPTION_KEY), last 7 kept (artifacts deleted after 7 days; dump, decrypt and restore rehearsed on the local database)
  - [ ] Sentry (backend) and UptimeRobot connected
  - [x] Sentry in the backend: send_default_pii=False and a filter that removes names, emails, transcripts and code (sentry-sdk 3: `data_collection` replaces send_default_pii; on once SENTRY_DSN is set in Render)
  - [ ] backup.yml for the nightly backup; production email sender set up (backup.yml runs in the private repo vivacode-backups, and the first production backup is saved; vivacode.me is verified in Resend and RESEND_API_KEY and EMAIL_FROM are set on Render; a test email from production is left)
  - [x] Render health check on /api/v1/health; migrations run on start

**Week 7 is done when:**

- [ ] The core gate end-to-end test passes: import, approve, voice viva, scoring, review, decision
- [ ] Hot spots match each fixture's expected.yaml, and the questions come from the real picker
- [ ] Production is deployed, with the tick task and nightly backups
- [ ] The test recordings are in the shared drive, and promptfoo has run on the fixture repos

### Week 8 · Viva safeguards and the first live version

**Goal:** Reloads, one tab, the waiting room, the integrity flags and CSV imports work, v0.2.0 goes live on main, and the four of us test it end to end.

#### Team lead

- [ ] **Close Sprint 2 and tag v0.2.0** (PBI-58 Sprint 2 release (v0.2.0, first live version)). Read: guide 5.4 Releases.
  - [ ] Check each 'Week 8 is done when' line with its owner
  - [ ] Tag v0.2.0 on main after the merge
  - [ ] Complete the sprint in Jira; move unfinished stories to Sprint 3
  - [ ] Show the lecturer the Sprint report and velocity

#### Everyone

- [ ] **Take a full viva on the live site** (PBI-57 Team test run on the live site). Read: §4 workflow; §17 Round 1.
  - [ ] Take a full viva on your own repo on the live site
  - [ ] Log every problem as a Jira Bug with steps, browser and device

#### Frontend

- [x] **UI: L4 Course settings and danger zone, P4 Privacy notice** (PBI-37 Course settings, data deletion and retention).
  - [x] L4 Course settings (commit 91b9b33)
  - [x] P4 Privacy notice (commit 086ba80)
- [x] **Connect reload and reconnect in ST4** (PBI-31 Interruptions and session expiry). Read: guide 6.4.
  - [x] Check a reload, a lost connection and a passed deadline against the real backend
  - [x] The saved recording uploads first after a reconnect
  - [x] Check the AI-down message and retry, and the message when the microphone stops mid-viva
- [x] **Connect VivaGuard, the paused screen and Continue** (PBI-33 One tab, pause and continue). Read: guide 6.4.
  - [x] Check fullscreen exits, the 'open elsewhere' tab, the paused screen and Continue on L10 and L11 against the real backend
- [x] **Connect the waiting room and the live counter** (PBI-34 Concurrency cap and waiting room). Read: guide 6.4.
  - [x] Check queue position, automatic start and the L10 counter against the real backend
- [x] **Privacy routes** (PBI-37 Course settings, data deletion and retention). Read: §15 Privacy controls; §12 Auth and setup; §18 Scheduled tasks.
  - [x] DELETE /courses/{id}/students/{studentId}/data and DELETE /courses/{id}/data (student delete: owner and co-owners; all data: owner only)
  - [x] POST /courses/{id}/transfer-ownership
  - [x] Tick task: delete courses past their retention date, including audio and clones
  - [x] Tests: a co-owner cannot delete all data or transfer ownership
- [x] **Connect L4** (PBI-37 Course settings, data deletion and retention). Read: guide 6.4.
  - [x] Check data mode, retention date, both deletions and transfer against the real backend
- [ ] **Frontend on Vercel and Sentry** (PBI-42 Production, backups and scheduled tasks). Read: §18 Deployment flow; guide 10.
  - [ ] Vercel deploys the frontend from main, with BACKEND_URL set at build time
  - [ ] Sentry in the frontend (not installed yet): send_default_pii=False and the same filter that removes names, emails, transcripts and code
  - [ ] Vercel preview deployments off
- [x] **CSV imports** (PBI-85 CSV imports). Read: §5 CSV files.
  - [x] POST /courses/{id}/students/import and POST /assignments/{id}/teams/import, each with dry_run=true for the preview
  - [x] Row-level errors and the rules of the CSV table in §5 (unique email, existing email updates the ID, and the name until the student has joined)
  - [x] Tests for duplicate emails, bad rows and existing students
  - [x] skip_invalid=true saves only the valid rows; CSV files over 1 MB get file_too_large

#### Backend core

- [x] **Interruptions, expiry and clean-up** (PBI-31 Interruptions and session expiry). Read: §10 Page refresh, Viva window closes; §11 Turn; §18 Scheduled tasks.
  - [x] A refresh marks the session interrupted; on return the same question with only the time left; every reload logged
  - [x] A turn whose deadline passed closes as 'no answer'
  - [x] Tick tasks: expire unstarted sessions after the window; submit started ones after the grace period with 'viva not finished'; delete expired invites and reset tokens
  - [x] AI provider down: the viva pauses between questions with a message and resumes when the student retries; it uses no time and is not an interruption
- [x] **Attach, pause and continue** (PBI-33 One tab, pause and continue). Read: §10 More than 3 interruptions, second tab; §12 attach, continue.
  - [x] POST /vivas/{id}/attach issues the tab token; check X-Viva-Tab on every viva request; older tab gets conflict
  - [x] The 4th interruption pauses the viva
  - [x] POST /vivas/{id}/continue resumes with the remaining time
- [x] **Queue and cap** (PBI-34 Concurrency cap and waiting room). Read: §5 M19; §10 Concurrency cap is full.
  - [x] Concurrency cap per assignment
  - [x] Queue with positions and estimated wait; POST /vivas/{id}/start joins it; GET /vivas/{id}/queue
  - [x] Tick task: release places held by interrupted sessions after 10 minutes
- [ ] **First live version** (PBI-58 Sprint 2 release (v0.2.0, first live version)). Read: guide 5.4 Releases.
  - [ ] Merge dev into main (merge commit, not squash)
  - [ ] Check the live site: sign in, import, a short viva

#### Backend AI

- [ ] **Response delay** (PBI-25 Response delay). Read: §6 Response delay, Integrity signals; guide 6.3.
  - [ ] Check the browser's first-speech and pause marks against Whisper's segment timestamps
  - [ ] Save the speech start and longest pause on each turn
  - [ ] Unit tests: a cough or a click never counts as speech
- [ ] **Integrity flags** (PBI-32 Integrity signals). Read: §6 Integrity signals, Response delay; §11 IntegrityEvent, Flag.
  - [ ] Slow start, long pause, no answer and a pattern of 3 or more (thresholds in §6)
  - [ ] Leaving the tab or fullscreen, a second tab, repeated reloads
  - [ ] Very short answers and silent audio
  - [ ] Unit tests: each flag fires on its pattern and not otherwise
  - [ ] 'Left the page', 'Repeated reloads' and 'Viva not finished'; trace questions get 5 extra seconds
  - [ ] Severity per §6: review flags sort first, the rest are info
- [ ] **Production AI limits** (PBI-58 Sprint 2 release (v0.2.0, first live version)). Read: §9 Free-tier budget, Secrets.
  - [ ] Production keys set on Render
  - [ ] Daily budgets in the production settings, ready for the usage monitor (S9) in week 10

#### Testing and ops

- [ ] **Time a real import** (PBI-14 Import speed on Render's free tier). Read: §5 M3 (Measure on production); §14 Analysis speed; §18 Deployment flow.
  - [ ] Use the production backend on Render (session pooler connection to Supabase)
  - [x] Backend core: log the time of each import step, and when the change history was skipped (#55)
  - [ ] Time a typical student repo and one close to 50,000 lines
  - [ ] If the large one takes over 5 minutes: agree on a larger machine, a lower line limit, or skipping blame for files that cannot become questions
  - [ ] Post the timings and peak memory in #55 and the team chat; note any setup step that was not obvious
- [ ] **End-to-end tests: deadlines** (PBI-31 Interruptions and session expiry). Read: §10 Page refresh; §16 End to end.
  - [x] A reload brings back only the remaining time
  - [x] A turn past its deadline closes as 'no answer'
  - [x] A network cut during upload, then the saved recording uploads first
  - [ ] 2 reloads raise the 'repeated reloads' flag; the 4th interruption pauses the viva
- [x] **End-to-end tests: fullscreen, second tab, pause** (PBI-33 One tab, pause and continue). Read: §16 End to end.
  - [x] Leaving fullscreen is logged and prompts to go back
  - [x] A second tab stops the older one
  - [x] The pause after 3 interruptions, then Continue
- [x] **End-to-end test: waiting room** (PBI-34 Concurrency cap and waiting room). Read: §16 End to end.
  - [x] Cap of 1, two students: the second waits, then starts by itself
- [ ] **Restore drill** (PBI-42 Production, backups and scheduled tasks). Read: §18 Backups; §14 Recoverability.
  - [ ] Restore last night's backup into a scratch database
  - [ ] Check the data is all there, then delete the scratch database
- [x] **End-to-end test: CSV course setup** (PBI-85 CSV imports). Read: §16 End to end; §5 CSV files.
  - [x] Course setup from CSV, timed: 3 teams of 4 in under 5 minutes
  - [x] Bad rows, duplicate emails and skip_invalid

**Week 8 is done when:**

- [ ] Reloads, a lost connection, a second tab, the pause and the waiting room pass their end-to-end tests
- [ ] Response delay and the integrity flags show on the review page, and a CSV course setup takes under 5 minutes
- [ ] A backup has been restored into a scratch database, and a real import has been timed on production
- [ ] v0.2.0 is live on main, and the team test run is done

## Sprint 3 · Weeks 9-10 · Every Must, five Shoulds and feature complete

**Sprint goal:** All 20 Must features are done by the end of week 9; by the end of week 10 S3, S7, S8, S9 and S19 are done, every known bug is fixed, the objectives are measured and v0.3.0 (feature complete) is live on main.

### Week 9 · Every Must

**Goal:** The last Must work lands: authorship checks, reset, audit log, load test, device and scoring checks; the team test run's problems are fixed.

#### Team lead

- [ ] **Check every Must** (PBI-67 Every Must check). Read: plan week 9.
  - [ ] Tick all 20 Must features in the feature checklist
  - [ ] Show the lecturer the board and the burndown

#### Everyone

- [ ] **Tutor check of the AI scores** (PBI-44 Real devices, browsers, transcription and scoring checks). Read: §5 M15; §17 What we measure.
  - [ ] Give the tutor 5 of your own answers from the team test run (20 in all), with transcript and audio but without the AI scores
  - [ ] Once the tutor has scored them on the rubric, compare the tutor's and the AI's scores for your 5 answers
  - [ ] Post your comparison in the team chat; the lead checks they differ by at most 1 point on at least 80% of the 20, and the evaluation report reuses the result

#### Frontend

- [x] **Connect the L8 flags** (PBI-30 Authorship integrity checks). Read: guide 6.4.
  - [x] Add the commit-mismatch flags for the code in this viva to GET /vivas/{id}/review
  - [x] Generated types for flags
  - [x] Check each flag and its reason on L8 against the fixture repos
  - [x] Show the commit-mismatch flags on L11 too
  - [x] Show late-push flags (late_push) with their reason on L8 and L11, next to the commit-mismatch flags
- [x] **Connect the reset dialog and the reopened banner** (PBI-35 Viva reset). Read: guide 6.4.
  - [x] Check reset from L10 and L11, a tab per attempt, and the ST1 banner
- [x] **Delete buttons for courses, assignments and teams** (PBI-07 Courses, assignments and teams). Read: §13 L4, L6 and L7; guide 6.4. Needs Backend core's delete routes (this week).
  - [x] Build the three buttons in §13 (Backend core adds them there with the rules from #84): delete course in the L4 danger zone, delete assignment on L6, delete team on L7
  - [x] Each one opens a confirmation that says what is deleted and that it cannot be undone; a course needs its code typed, like the other L4 deletes
  - [x] Show each button only to the roles the route allows, and show the route's reason when a delete is refused
  - [x] Generated types; after a delete, go back to the parent page (L1, L2 or L5) with its list refreshed
  - [x] Unit tests for the dialogs; check all three deletes against the real backend
- [x] **Five-year retention and logged date changes** (PBI-37 Course settings, data deletion and retention). Read: §5 M1 and M18; §11 Course; §13 L4; §15 Privacy controls. Needs the docs change from #84.
  - [x] Migration: new courses keep their data for 5 years by default; existing courses keep their date, because students were shown it when they consented
  - [x] PATCH /courses/{id}: only the owner can move the retention date earlier; co-owners can only move it later, so they cannot get round the owner-only "Delete all course data"
  - [x] write_audit() when the date changes, with the old and new date; add the pair to AUDIT_PAIRS
  - [x] L4: tell co-owners that only the owner can choose an earlier date, and show the route's error on the field
  - [x] Tests: the new default, owner and co-owner moving the date both ways, one audit row per change and none when the date stays the same
- [x] **Audit log route and coverage** (PBI-36 Audit log). Read: §5 M17 and M18; §11 AuditLog.
  - [x] GET /courses/{id}/audit-log with actor and type filters
  - [x] An integration test per change type proving a row is written in the same transaction
  - [x] No route edits or deletes audit rows
  - [x] Check the L4 audit log view and its filters against real entries
- [x] **Demo repos and seed** (PBI-43 Seed command and demo data). Read: §18 Demo data.
  - [x] One Java repo and one JavaScript repo with HTML and CSS, with scripted commits from 5 fake students
  - [x] python -m vivacode.seed (seed.py) creates the demo lecturer and course (done in week 6 with the shared local database: demo lecturer, tutor, 4 students, course DEMO101, assignment and 2 teams; student 5 joined Team 1 in week 9)
  - [x] Adds the 2 sample repos and their question pools, and one finished viva (what is in it and how to use it: docs/demo-data.md)
  - [x] python -m vivacode.seed --load-test adds 20 test students with open vivas (for the load test), in their own course LOAD101

#### Backend core

- [x] **Commit and comment checks** (PBI-30 Authorship integrity checks). Read: §5 M4; §9 (instruction-like comments); §11 CommitCheck, AnalysisFlag.
  - [x] Compare author, committer and the GitHub account that pushed or opened the pull request for each commit (CommitCheck)
  - [x] Label squash merges by a team lead instead of flagging them
  - [x] Record when GitHub received each commit's push (CommitCheck.pushed_at) and flag commits dated before the deadline but pushed after it (late_push); run it soon after the deadline, while GitHub still has the push history
  - [x] Detect comments that look like instructions to an AI
  - [x] Save all of them as AnalysisFlag rows; GET /repositories/{id}/flags
- [x] **GitHub noreply matching** (PBI-30 Authorship integrity checks). Read: §5 M4; §11 GitAlias.
  - [x] Match GitHub noreply emails to students through the API (team token, batched calls)
  - [x] Until this lands, lecturers map noreply emails by hand on L7
- [x] **Reset route** (PBI-35 Viva reset). Read: §5 M20; §10 Lecturer resets the viva.
  - [x] POST /vivas/{id}/reset with a reason type and a note
  - [x] The old attempt stays read-only; a new attempt with unseen questions only
  - [x] 'Viva reopened' email; write_audit()
- [x] **Delete course, assignment and team routes** (PBI-07 Courses, assignments and teams). Read: §5 M1 and M2; §12 Auth and setup; §15 Privacy controls.
  - [x] Agree the rules in #84 first, then add them to §5, §11, §12, §13, §15 and §20: these routes never delete a started viva, so assessment evidence is kept
  - [x] DELETE /courses/{id}: owner only; the course with its members, invites, assignments, teams and audit log (DELETE /courses/{id}/data keeps all of these); refused with conflict if any assignment has settings_locked_at set
  - [x] DELETE /assignments/{id}: owner and co-owners; the assignment with its teams, repositories, questions and unstarted vivas; refused with conflict if settings_locked_at is set
  - [x] DELETE /teams/{id}: owner and co-owners; the team with its members and repository, plus its students' questions and unstarted vivas for that assignment (these belong to the student and assignment, so deleting the team row alone leaves them); once settings_locked_at is set, only a team with no members and no repository
  - [x] Lock the course and its assignments before checking, and stop queued and running jobs, like services/privacy.py
  - [x] write_audit() on assignment and team deletes, with the title in `before`; add the pairs to AUDIT_PAIRS
  - [x] Integration tests: role checks, each refusal (also after all course data was deleted on L4), nothing left behind, other courses, assignments and teams untouched
- [ ] **Hotfixes from the team test run** (PBI-67 Every Must check). Read: guide 5 Git workflow.
  - [ ] Fix each through a hotfix/ branch on main
  - [ ] Merge main back into dev
- [x] **README draft** (PBI-72 README draft). Read: guide 1 Quick start.
  - [x] What VivaCode is
  - [x] How to run it with one command
  - [x] How to run the tests

#### Backend AI

- [ ] **Question top-up** (PBI-35 Viva reset). Read: §5 M20; §12 Questions.
  - [ ] POST /students/{id}/questions/top-up starts a job
  - [ ] A new attempt never repeats a question the student has seen
- [ ] **Transcription check** (PBI-44 Real devices, browsers, transcription and scoring checks). Read: §17 Evaluation plan.
  - [ ] Write tests/transcription/check_wer.py
  - [ ] Run the 20 recordings through Whisper
  - [ ] Record the word error rate
- [ ] **Prompt fixes** (PBI-56 Prompt fixes). Read: §9 Prompts; §16 Prompt regression.
  - [ ] Fix what the promptfoo runs, the core gate test and the team test run showed
  - [ ] Save each change as a new prompt version (.v2.md and so on)
- [ ] **Question quality rating (O2)** (PBI-70 Measure the objectives). Read: §2 objectives; §5 M6; §17 What we measure.
  - [ ] Question quality (O2): 2-3 tutors or senior students rate 40 random questions as relevant and fair
  - [ ] Post the result: at least 80% must be rated relevant and fair (M6 done-when); the evaluation report reuses it

#### Testing and ops

- [ ] **End-to-end test: reset** (PBI-35 Viva reset). Read: §16 End to end.
  - [ ] Reset with a note, then the student takes attempt 2 with new questions
- [ ] **Real devices and browser matrix** (PBI-44 Real devices, browsers, transcription and scoring checks). Read: §6 Browser technology; §14 Browser support.
  - [ ] A full viva on all 4 laptops with real microphones
  - [ ] The full flow on Chrome, Edge, Firefox and Safari
  - [ ] Log what fails as Jira Bugs
- [x] **Locust run** (PBI-55 Load test). Read: §5 M19; §14 Concurrency.
  - [x] load-tests/locustfile.py with 20 simulated students
  - [x] A fake provider with a per-minute token limit
  - [x] Check the cap, queue and scoring queue; post the result
  - [x] Also seed a course of 200 students and 50 teams and check the pages stay usable (capacity, §14)
- [ ] **Review time (O6)** (PBI-70 Measure the objectives). Read: §2; §17.
  - [ ] A tutor reviews 10 vivas while being timed

**Week 9 is done when:**

- [ ] All 20 Must features pass their tests on dev
- [ ] The load test passes
- [ ] The full flow works on all 4 laptops and the browser matrix; the word error rate and the tutor check are recorded
- [ ] The prompt fixes from the team test run are merged, and the lead has ticked all 20 Must features

### Week 10 · Five Shoulds, fix, measure, feature complete

**Goal:** S3, S7, S8, S9 and S19 land, every known bug is fixed, the objectives are measured, and v0.3.0 is live on main. This is the feature deadline for everything except S18 and S5 (week 11).

#### Team lead

- [ ] **Close Sprint 3 and tag v0.3.0** (PBI-71 Sprint 3 release (v0.3.0, feature complete)). Read: guide 5.4 Releases.
  - [ ] Merge dev into main as v0.3.0 (merge commit)
  - [ ] Tick S3, S7, S8, S9 and S19 in the feature checklist
  - [ ] Complete the sprint in Jira; show the lecturer the Sprint report and the release

#### Frontend

- [x] **Sorting and filters** (PBI-38 Class overview). Read: §13 L10; §3 S3.
  - [x] GET /assignments/{id}/vivas returns the whole class, flagged first; L10 filters and re-sorts in the browser, because the live counts, team list and "showing X of Y" cover every row
  - [x] Flagged first is L10's default order, and Previous and Next on L11 follow it
  - [x] Tests for combined filters
- [x] **Usage numbers and warning** (PBI-41 AI usage tracking). Read: §9 Free-tier budget; §11 LLMCall.
  - [x] Tokens and requests per provider per day from LLMCall
  - [x] A warning at 80% of the daily budgets set in week 8, plus the 'AI usage warning' email
- [x] **L12 page and banner** (PBI-46 AI usage page). Read: §13 L12; §9 Free-tier budget.
  - [x] GET /admin/llm-usage (read route over the usage data)
  - [x] L12: today's use, 14-day chart, recent errors
  - [x] Banner on every lecturer page at 80%; add AI usage to the sidebar
- [x] **Export route and button** (PBI-53 CSV export). Read: §3 S7; §5 CSV files; §12 export.csv.
  - [x] GET /assignments/{id}/export.csv with the §5 columns, including reset type
  - [x] Check it opens correctly in Excel with Vietnamese names
  - [x] Download button on L10 (moved from Frontend to keep the feature in one pair of hands)
- [x] **Lecturer-written questions** (PBI-40 Lecturer-written questions). Read: §5 M7, M8; §13 L9; §12 Questions.
  - [x] POST /students/{id}/questions?assignment= saves a question by hand, checked by the same validator as AI questions
  - [x] Add-question form on L9
  - [x] Tests: validator failures, permissions, and the end-to-end flow on L9
- [x] **Result and appeal** (PBI-66 Result and appeal). Read: §5 M16, Emails; §11 Appeal; §12 result, appeal and reply routes; §13 ST1, L11.
  - [x] Appeal table and migration; routes for the result, the appeal and the reply
  - [x] 'Decision ready' and 'Appeal sent' emails; the appeal column in the CSV export
  - [x] ST1 shows the decision, the appeal form and the reply; L11 shows the appeal with a reply box; L10 marks a viva whose appeal waits for a reply
  - [x] Tests: permissions, privacy deletes, and the end-to-end flow
- [ ] **Frontend fixes and polish** (PBI-68 Bug fixes and polish). Read: §14 Non-functional requirements; §13.
  - [ ] Fix every Bug in your area
  - [ ] Loading, empty and error states on every page
  - [ ] Consistent wording and labels; keyboard access on every page

#### Backend core

- [ ] **Backend fixes** (PBI-68 Bug fixes and polish). Read: §14.
  - [ ] Fix every Bug in your area
- [x] **Security pass** (PBI-69 Security pass). Read: §15 Security controls; §12 conventions.
  - [x] Role and course checks on every route; the wrong user gets 404
  - [x] CSRF and CORS tests
  - [x] A clean secret scan
  - [x] Dependabot alerts cleared; fixture tests for forged --author commits and instruction-like comments pass

#### Backend AI

- [ ] **AI layer fixes** (PBI-68 Bug fixes and polish). Read: §14.
  - [ ] Fix every Bug in your area
- [ ] **O1, O3 and O4 from the logs** (PBI-70 Measure the objectives). Read: §2 objectives; §17 What we measure.
  - [ ] Validator pass rate (O1), transcription success and transcript accuracy (O3, O4)
- [ ] **Timing and cost (O5, O8)** (PBI-70 Measure the objectives). Read: §2; §17.
  - [ ] Next-question and transcript times from the logs
  - [ ] Cost from the provider dashboards
  - [ ] Page loads under 2 s (Lighthouse on the main pages); next question within 3 s after the transcript, and transcript within 5 s
- [ ] **Final transcription check** (PBI-70 Measure the objectives). Read: §17 What we measure.
  - [ ] Run the 20 recordings again
  - [ ] Compare with week 9

#### Testing and ops

- [ ] **Retest every fix** (PBI-68 Bug fixes and polish). Read: §16 Definition of done.
  - [ ] Retest every fixed Bug
  - [ ] Close each one in Jira
- [ ] **Final browser and accessibility pass** (PBI-71 Sprint 3 release (v0.3.0, feature complete)). Read: §14 Browser support, Accessibility.
  - [ ] The browser matrix again
  - [x] axe checks on every page
  - [ ] A fresh laptop starts the whole system with docker compose up
- [ ] **Full run on main** (PBI-71 Sprint 3 release (v0.3.0, feature complete)). Read: guide 5.4; §16.
  - [ ] All end-to-end tests against main after the merge

**Week 10 is done when:**

- [ ] S3, S7, S8, S9 and S19 are done, tested and on dev
- [ ] Every known bug is fixed, or written down as a known limitation, and the security pass is clean
- [ ] The objectives are measured
- [ ] dev is merged into main as v0.3.0; after this, only S18, S5, fixes and documents

## Sprint 4 · Weeks 11-12 · Documents, demo and hand-in

**Sprint goal:** The report, guides and backup demo video are ready and v1.0.0 is on main by the end of week 11, with no new features except S18 and S5, merged by 8 January 2027 or left out; week 12 is spare for a final read-through, late fixes and submission.

### Week 11 · Report, guides and demo

**Goal:** The evaluation report, the guides, the README and the demo video. The only feature work is S18 and then S5, until 8 January 2027.

#### Team lead

- [ ] **Merge and tag v1.0.0** (PBI-74 Demo and final release (v1.0.0)). Read: guide 5.4.
  - [ ] On 8 January 2027, stop S18 and S5: leave out what is not merged, and write it down as a known limitation
  - [ ] Check 'Done at submission' line by line
  - [ ] Merge dev into main as v1.0.0
  - [ ] Show the lecturer the release and the burnup chart

#### Everyone

- [ ] **Review the documents** (PBI-73 Hand-in documents). Read: all sections.
  - [ ] Read and comment on the report
  - [ ] Read and comment on every guide
- [ ] **Demo and backup video** (PBI-74 Demo and final release (v1.0.0)). Read: §4 workflow; §18 Demo data.
  - [ ] Rehearse your part of the demo on the seed data
  - [ ] Record your part of the backup demo video

#### Frontend

- [x] **Technical problem report** (PBI-54 Technical problem report). Read: §10 Technical problem, Interruptions and pause; §5 M20, Emails; §12 technical-problem route; §13 ST4, L10, L11. Merged by 8 January 2027.
  - [x] POST /vivas/{id}/technical-problem pauses the viva, records the moment and emails the lecturers
  - [x] Report a technical problem button on ST4, with a confirmation; L10 and L11 show the moment, and it never counts against the student
  - [x] Tests: permissions, Continue keeps the remaining time, and the end-to-end flow
- [ ] **Accommodations** (PBI-39 Accommodations). Read: §6 Accessibility exception, Response delay; §11 Accommodation; §12 accommodation route; §13 L3, L11, ST4. Merged by 8 January 2027, after S18.
  - [ ] Set extra time, a later viva deadline and a note for one student on L3, with an audit log entry
  - [ ] L11 labels every accommodation
  - [ ] Text mode: typed answers on ST4 with paste blocked and the same timers, scored like transcripts (the first part to leave out if time runs short)
  - [ ] Tests: only that student's viva changes, permissions, and the end-to-end flow
- [ ] **Lecturer guide and Help links** (PBI-73 Hand-in documents). Read: §4 workflow; §13 Lecturer and tutor pages.
  - [ ] docs/lecturer-guide.md: creating a course and importing repos, choosing questions, reviewing, resetting and continuing vivas, with screenshots
  - [ ] Point the Help links at the guides
- [ ] **Student guide** (PBI-73 Hand-in documents). Read: §6; §13 ST1-ST4.
  - [ ] docs/student-guide.md: how the viva works and the mic check, on one page
- [ ] **Frontend and API design docs** (PBI-73 Hand-in documents). Read: §12; §13.
  - [ ] Bring the frontend (§13) and API (§12) sections up to date with what was built

#### Backend core

- [ ] **Final README** (PBI-73 Hand-in documents). Read: guide 1.
  - [ ] Update it with the final setup and features
- [ ] **Backend design docs** (PBI-73 Hand-in documents). Read: §8; §10; §11.
  - [ ] Bring the architecture (§8), viva state machine (§10) and data model (§11) sections up to date with what was built

#### Backend AI

- [ ] **Evaluation report** (PBI-73 Hand-in documents). Read: §2 objectives; §17 Evaluation plan.
  - [ ] Results for every objective measured
  - [ ] How each was measured
  - [ ] Pilot results, if one ran
- [ ] **AI and other design docs** (PBI-73 Hand-in documents). Read: §9; §16-17; the other design sections.
  - [ ] Bring the AI design (§9), testing and evaluation (§16-17) and the remaining design sections up to date with what was built
  - [ ] Read the whole of docs/design once more so the parts agree

#### Testing and ops

- [x] **Setup and deployment guide** (PBI-73 Hand-in documents). Read: §18 Environments and deployment, Configuration.
  - [x] docs/deployment-guide.md: every environment variable explained
  - [x] Render, Vercel, Supabase and Groq accounts, step by step (Vertex AI is not used)

**Week 11 is done when:**

- [ ] Everything under 'Done at submission' is true: all Must features and S3, S7, S8, S9 and S19 live, with the merged parts of S18 and S5, the evaluation report, README, guides, design docs and backup demo video
- [ ] dev is merged into main as v1.0.0

### Week 12 · Spare week

**Goal:** Spare week, no planned features: final read-through, late fixes, submit.

#### Team lead

- [ ] **Close Sprint 4** (PBI-80 Spare week: final polish and submission). Read: guide 5.4 Releases.
  - [ ] Tag v1.0.1 on main if a late fix was made
  - [ ] Complete the sprint in Jira
  - [ ] Show the lecturer the final burnup and velocity charts

#### Everyone

- [ ] **Final read-through and submission** (PBI-80 Spare week: final polish and submission). Read: plan week 12.
  - [ ] Polish the report and guides
  - [ ] Fix any late bug (v1.0.1 on main if needed)
  - [ ] Submit
  - [ ] If a pilot ran, delete its data once the report is submitted

**Week 12 is done when:**

- [ ] Any late fix is on main as v1.0.1
- [ ] Submitted; pilot data (if any) deleted after the report is in

## Feature checklist

Tick a feature only when every part of it (backend, UI and tests) is merged into `dev`. The lead ticks it. Each line shows the main owner, who else builds part of it, and the weeks that have work for it (including its tests). Every Must is done by the end of week 9.

### Must

- [ ] **M1** Accounts and roles: Backend core, with Frontend and Testing and ops. Weeks 5, 6, 8
- [ ] **M2** Course, assignment and team setup: Frontend. Weeks 5, 6, 8
- [ ] **M3** GitHub repository import: Backend core, with Frontend. Weeks 5, 6, 7, 8
- [ ] **M4** Authorship map: Backend core, with Frontend. Weeks 5, 6, 9
- [ ] **M5** Hot-spot picker: Backend core, with Backend AI. Weeks 5, 6, 7
- [ ] **M6** Grounded question generation: Backend AI. Weeks 6, 7, 9
- [ ] **M7** Line-reference validator: Backend AI. Weeks 6, 7
- [ ] **M8** Question approval: Frontend, with Testing and ops. Week 7
- [ ] **M9** Consent and microphone check: Backend AI, with Frontend and Testing and ops. Weeks 5, 6, 7
- [ ] **M10** Voice viva: Backend core, with Frontend and Testing and ops. Weeks 7, 8, 9
- [ ] **M11** Speech-to-text transcript: Backend AI, with Testing and ops. Weeks 5, 6, 7, 9
- [ ] **M12** Follow-up questions: Backend AI. Weeks 7, 9
- [ ] **M13** Answer time limits: Frontend. Week 6
- [ ] **M14** Integrity signals: Backend AI, with Backend core, Testing and ops and Frontend. Week 8
- [ ] **M15** Rubric scoring with evidence: Backend AI. Weeks 7, 9
- [ ] **M16** Lecturer review page: Frontend, with Testing and ops. Weeks 7, 8
- [ ] **M17** AI provider layer: Backend AI. Weeks 5, 7
- [x] **M18** Audit log: Frontend. Week 9
- [ ] **M19** Concurrency cap and waiting room: Backend core, with Testing and ops and Frontend. Weeks 8, 9
- [ ] **M20** Viva reset: Backend core, with Backend AI, Testing and ops and Frontend. Weeks 8, 9

### Should

S3, S7, S8, S9 and S19 are planned in week 10, and S18 and S5 in week 11, until 8 January 2027. The others are not planned: they stay in the backlog with Lowest priority and no sprint.

- [ ] **S1** Practice mode: Backend AI, with Frontend and Testing and ops. Not planned
- [ ] **S2** Vietnamese vivas: Testing and ops, with Backend AI and Frontend. Not planned
- [ ] **S3** Class overview: Frontend. Week 10
- [ ] **S4** Claim shared code: Backend core, with Frontend and Testing and ops. Not planned
- [ ] **S5** Accommodations: Frontend. Week 11
- [ ] **S6** Reminder emails: Backend core, with Frontend. Not planned
- [ ] **S7** CSV export: Frontend. Week 10
- [ ] **S8** Lecturer-written questions: Frontend. Week 10
- [ ] **S9** AI usage monitor: Frontend. Week 10
- [ ] **S10** GitHub login for lecturers: Backend core, with Frontend and Testing and ops. Not planned
- [ ] **S11** HTML and CSS questions: Backend core, with Backend AI. Not planned
- [ ] **S12** Lockdown browser mode: Backend core, with Testing and ops and Frontend. Not planned
- [ ] **S13** Viva slot booking: Backend core, with Frontend and Testing and ops. Not planned
- [ ] **S14** Custom rubric per assignment: Backend AI, with Frontend. Not planned
- [ ] **S15** Student data request: Testing and ops, with Frontend. Not planned
- [ ] **S16** Time per question type: Frontend. Not planned
- [ ] **S17** Show me the line: Frontend, with Backend AI and Testing and ops. Not planned
- [ ] **S18** Technical problem report: Frontend. Week 11
- [ ] **S19** Result and appeal: Frontend. Week 10

### Could

No Could feature is planned, and Sprint 4 has no feature work except S18 and S5. C8 (lecturer sign-up) waits until after submission; C1, C5 and C7 are not planned either.

- [ ] **C2** Tested Python and TypeScript: Backend core. Not planned
- [ ] **C3** Speech pattern signals: Backend AI. Not planned
- [ ] **C4** Student feedback on questions: Frontend, with Backend AI. Not planned
- [ ] **C6** Team contribution report: Backend core, with Frontend. Not planned
- [ ] **C9** Second-voice detection: Backend AI. Not planned
