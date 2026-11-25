# VivaCode project plan

## Summary

We build VivaCode over 8 weeks, course weeks 5 to 12. All 20 Must features are done by the end of week 7 and all 19 Should features by the end of week 9; the features are complete in week 10. Week 11 finishes everything else: Could features, the report and the guides. Week 12 is a spare week for the final report, last fixes and anything unexpected.

We work in four 2-week sprints: weeks 5-6, 7-8, 9-10 and 11-12. Each person owns one area and has a to-do list for every week in this doc. A task is done when its pull request is merged into `dev`; move its sub-task in Jira at the same time. Every item must meet the definition of done in [design section 16](../design/11-testing-and-evaluation.md) and the pull request checklist (engineering guide 5.2).

Done at submission means:

- All Must (M1-M20) and Should (S1-S19) features work on the live site.
- The evaluation report covers every objective (O1-O8) we can measure without real students; fairness (O7) is measured only if we run the optional pilot.
- The hand-in documents are ready: README, setup and deployment guide, lecturer guide, student guide, design docs and a backup demo video.

The pace is tight. If a week finishes early, start the next week's list straight away; every week gained before week 10 becomes extra time for Could features and the report. A pilot with friends is optional and not scheduled; if we run one, it fits in week 9 or 10 on the live version.

What we build is in [docs/design](../design/README.md); how we build it is in the [engineering guide](../engineering-guide.md).

## Team and roles

Each person owns whole areas, so nobody waits on anyone day to day. Frontend and Backend core take more; Backend AI and Testing and ops carry about the same amount as each other.

| Role | Person | Owns | Also responsible for |
| --- | --- | --- | --- |
| Frontend | TBD | Every page: P1-P4, L1-L13 and ST1-ST6, including the audio recorder and viva session; the backend routes behind those pages: the course data model, courses, CSV imports, consent, timings, question approval, review, audit log and privacy routes. Class overview (S3), accommodations (S5), time per question type (S16), the AI usage page (S9) and the slot pages (S13) | Frontend skeleton, shared components, API type generation, lecturer guide |
| Backend core | TBD | Background jobs, sign-in, roles, invites and GitHub login (S10); repo import, authorship map and integrity checks, hot spots; viva state machine and routes, interruptions, waiting room, reset, pause and one-tab checks; claims (S4), reminder emails (S6), HTML and CSS analysis (S11), Safe Exam Browser (S12), slot backend (S13), technical problem reports (S18) | Backend skeleton, migrations, the first live version and hotfixes, security pass, README |
| Backend AI | TBD | AI provider layer, redaction, transcription, question generation, validator, follow-ups, scoring, response delay, integrity flags, question top-up; practice viva (S1), Vietnamese vivas (S2), lecturer-written questions (S8), AI usage tracking (S9), HTML and CSS prompts (S11), custom rubric (S14), show me the line (S17) | Prompts, AI limits, seed command, transcription checks, question-quality measurement, evaluation report, design docs |
| Testing and ops | TBD | Fixture repos, prompt test cases, end-to-end tests for every flow, microphone and browser testing, load test; password reset and email sending, audio storage; CSV export (S7), student data export (S15), result and appeal (S19), Vietnamese interface text (S2) | Docker Compose, CI, hosting accounts, production setup (scheduled tasks, backups, monitoring), review-time measurement, setup and deployment guide, student guide, demo video |

Team lead (TBD): one of the four. Keeps this plan and Jira up to date, tags each release, and is the team's contact with the lecturer.

## Weekly to-do lists

Each week lists every person's tasks, then the checks that close the week. Every task is broken into small steps, so you can start it without asking and see exactly what is left. The number in brackets is the backlog item (PBI) it belongs to in Jira. Feature IDs and page IDs (L, P, ST) match the design docs; routes are under `/api/v1`.

### How to use these lists

- Tick a step in the same pull request as the work, and list it in the "Project plan" part of the pull request template. Tick the task itself in the pull request that finishes its last step, so it counts as done once that is merged into `dev`.
- Tasks that are already built are ticked.
- An unticked task stays in its week, and its owner finishes it first the following week.
- On the first day of each week, that week's routes are merged with their real shapes and sample data, so frontend work never waits.
- Any change to an endpoint or JSON shape is posted in the team chat before it is merged.
- "Read:" at the end of a task names the parts of the design doc to reread before you start. § numbers are the design doc's sections ([design README](../design/README.md) maps each one to its file), and "guide" means the [engineering guide](../engineering-guide.md).

## Sprint 1 · Weeks 5-6 · Foundations and the core gate

**Sprint goal:** The whole app runs for everyone, and the core Must flow works end to end on dev: import a repo, approve questions, take a voice viva, score it, review it and decide.

### Week 5 · Foundations and repo import

**Goal:** Everyone builds on the same working app; sign-in, invites, the AI layer and the mic check work on the real backend; a fixture repo imports.

#### Team lead

- [ ] **Jira space, sprints and releases** (PBI-01 Team, repo and Jira setup). Read: the sprint goals in this plan; guide 5.4 Releases.
  - [ ] Create a team-managed Software → Scrum space (not Product discovery) with the key VC
  - [ ] Space settings → Features: turn on Sprints, Estimation (story points), Releases and Timeline
  - [ ] Create the epics, stories, tasks and sub-tasks with the copy buttons in the team lead's backlog page
  - [ ] Create Sprints 1-4 with their goals and dates; drag the stories in
  - [ ] Create releases v0.1.0 to v1.0.1 with their weeks
  - [ ] Add the lecturer to the space and pin the Definition of Done
- [ ] **Repo visibility and account list** (PBI-01 Team, repo and Jira setup). Read: §20 open questions; §18 Configuration; §15 Security controls; guide 5.3.
  - [ ] Check the course rules on sharing project code
  - [ ] Decide public or private and post the choice in the team chat
  - [ ] If private: branch protection needs GitHub Pro on the owner's account (free with the Student Developer Pack) or GitHub Team (guide 5.3)
  - [ ] Create a private shared note (not in the repo) with one row per service: owner, sign-in email, where its keys live; share it with the other three
- [ ] **Questions for the lecturer** (PBI-01 Team, repo and Jira setup). Read: §17 Ethics checklist; §20 Open questions.
  - [ ] Does the pilot need ethics approval, and who signs the consent text? Ask in the first week
  - [ ] Ask the lecturer to review the consent text (ST2) and the privacy notice (P4)
  - [ ] Ask the open questions of §20: turn-by-turn voice, thinking and answer times, Safe Exam Browser and Linux, appeals, resets
  - [ ] Write the answers in the team chat and update §20
- [ ] **Publish dev and protect branches** (PBI-01 Team, repo and Jira setup). Read: guide 5 Git workflow.
  - [x] Push dev, with the frontend pages (P1-P4, L1-L11, L13, ST1-ST5)
  - [ ] Make dev the default branch
  - [ ] Protect main and dev: pull request required, one approval, the ci check once it exists, no force-push, no deletion
  - [ ] Add the other three as collaborators
- [ ] **Check week 5** (PBI-29 Sprint 1 release (v0.1.0)). Read: plan week 5.
  - [ ] Check each 'Week 5 is done when' line with its owner; unfinished work becomes the first task of week 6
  - [ ] Show the lecturer the board and the burndown

#### Everyone

- [ ] **Local setup, own keys and reading** (PBI-01 Team, repo and Jira setup). Read: guide 1 Quick start; §9 Secrets.
  - [ ] Install Docker Desktop (on Windows, turn on WSL 2 first), Node.js 26 LTS, Python 3.12 and uv
  - [ ] Clone the repo inside WSL or your home folder, not a synced folder
  - [ ] Copy .env.example to .env and paste your own Groq and Gemini keys there only; check .env is not in git status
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
- [x] **UI: L7 repository panel and import progress** (PBI-08 Repository import).
  - [x] L7 Team and repo setup (commit 999c036)
- [x] **UI: ST2 Consent, ST3 Mic check, recorder and level meter** (PBI-10 Consent and microphone check).
  - [x] ST2 Viva consent (commit 5f7ca5c)
  - [x] ST3 Mic check (commit c467829)
- [ ] **Frontend Dockerfile** (PBI-03 Docker Compose, CI and code checks). Read: guide 3.2; §18.
  - [ ] frontend/Dockerfile for the Next.js app
  - [ ] Pass BACKEND_URL at build time: the /api rewrite is fixed during next build, not at next start
  - [ ] Check the frontend service starts in Compose and reaches the backend
- [ ] **Connect P1 and L13 to the real backend** (PBI-05 Sign in and roles). Read: guide 6.4.
  - [ ] Run npm run gen:api on the backend's openapi.json
  - [ ] Replace the hand-written Me and account types in lib/api/types.ts with the generated ones
  - [ ] Check sign-in, role redirect, wait after 5 failures and the Account page against the real backend
- [ ] **Connect P2, P3 and the L3 invite actions** (PBI-06 Invites and password reset). Read: guide 6.4.
  - [ ] Generated types for invites and reset
  - [ ] Check accept (new and existing account), expired or used link, both reset steps, resend and copy link
- [ ] **Course data model** (PBI-07 Courses, assignments and teams). Read: §11 Courses, assignments and teams; §11 AuditLog.
  - [ ] Models and migrations: Course, CourseMember, Assignment (settings JSON of §11), Team, TeamMember, GitAlias
  - [ ] VivaSession and Turn tables with their columns, so the mic check can store a test clip (states come in week 6)
  - [ ] AuditLog table and a write_audit() helper that writes in the caller's transaction
  - [ ] Test factories in tests/factories.py
- [ ] **Course, assignment and team routes** (PBI-07 Courses, assignments and teams). Read: §5 M2; §10 Student removed; §12 Auth and setup.
  - [ ] GET/POST /courses, GET/PATCH /courses/{id}, GET /courses/{id}/people, POST /courses/{id}/members, DELETE /courses/{id}/members/{userId}
  - [ ] POST /courses/{id}/assignments, GET/PATCH /assignments/{id}, POST /assignments/{id}/teams
  - [ ] GET /teams/{id}, POST /teams/{id}/members, DELETE /teams/{id}/members/{userId}, POST /teams/{id}/members/{userId}/move
  - [ ] Removing a student cancels any open viva and calls write_audit()
  - [ ] Integration tests with role checks (tutor read-only where M1 says so)
- [ ] **CSV imports** (PBI-07 Courses, assignments and teams). Read: §5 CSV files.
  - [ ] POST /courses/{id}/students/import and POST /assignments/{id}/teams/import, each with dry_run=true for the preview
  - [ ] Row-level errors and the rules of the CSV table in §5 (unique email, existing email updates name and ID)
  - [ ] Tests for duplicate emails, bad rows and existing students
  - [ ] skip_invalid=true saves only the valid rows; CSV files over 1 MB get file_too_large
- [ ] **Connect L1-L5 and the L7 members panel** (PBI-07 Courses, assignments and teams). Read: guide 6.4.
  - [ ] Generated types for courses, people, assignments and teams
  - [ ] Check every page and dialog against the real routes; fix any difference in 08-api.md first
- [ ] **Connect the L7 repository panel** (PBI-08 Repository import). Read: guide 6.4.
  - [ ] Generated types for the repository and job
  - [ ] Check save, masked token, commit picker, exclude patterns, progress, error and retry against the real job
- [ ] **Consent and decline routes** (PBI-10 Consent and microphone check). Read: §12 Viva (student); §5 M9, Emails.
  - [ ] POST /vivas/{id}/consent
  - [ ] POST /vivas/{id}/decline-consent with the 'Student declined consent' email
  - [ ] Tests with a factory-made viva (vivas open from week 6)
  - [ ] Store the consent time and the text version shown (consent_at, consent_version)
- [ ] **Connect ST2 and ST3** (PBI-10 Consent and microphone check). Read: guide 6.4.
  - [ ] Generated types for the student viva
  - [ ] Check consent, decline, mic selector, speaker test, transcript, retry and confirm against the real routes

#### Backend core

- [ ] **FastAPI app, settings and database** (PBI-02 Backend skeleton). Read: §8 Backend; guide 3.1, 4, 6.1.
  - [x] pyproject.toml and uv.lock with FastAPI, SQLAlchemy, psycopg 3, Alembic and pydantic-settings
  - [x] App factory in main.py with the /api/v1 prefix; typed settings in config.py
  - [x] Database session in db.py; alembic.ini and migrations/env.py with a first empty migration
  - [x] Shared error handler and error shape in errors.py (guide 6.1); GET /health
  - [x] export_openapi.py writes frontend/src/lib/api/openapi.json
  - [ ] backend/Dockerfile
  - [x] X-Request-ID on every response and in the logs; unexpected errors answer 500 internal_error
  - [x] API docs at /api/v1/docs; CORS allows only FRONTEND_URL; all times stored in UTC
- [ ] **Job table, worker and routes** (PBI-04 Background jobs). Read: §11 Job; §12 GET /jobs/{id}; guide 4.
  - [ ] Job table and migration
  - [ ] A worker thread that picks up queued jobs one at a time
  - [ ] Progress, current step and errors saved as the job runs
  - [ ] GET /jobs/{id} and POST /jobs/{id}/retry (up to 3 times; JobProgress already shows Retry)
- [ ] **Sign-in, session and role checks** (PBI-05 Sign in and roles). Read: §5 M1; §15 Security controls; §12 Auth and setup.
  - [ ] User table with Argon2 hashes, the 10-character minimum and the common-password list
  - [ ] POST /auth/login, POST /auth/logout, GET /me, PATCH /me (L13: name, email preferences, new password needs current_password)
  - [ ] Session cookie vivacode_session: a JWT signed with SESSION_SECRET holding role and exp (the frontend route guard reads both); it outlasts the longest viva plus the grace period, and every viva request renews it
  - [ ] CSRF double-submit: check X-CSRF-Token against the csrf_token cookie (the frontend client already sends it); role checks in api/deps.py
  - [ ] Wait after 5 failed attempts; create_user command
  - [ ] Tests: wrong role and another course's data both return 404
  - [ ] After 5 failures, sign-in pauses for 60 seconds on that account (rate_limited); sessions end after 8 hours without activity, and signing out ends the session on the server
  - [ ] Check the Origin header on every request that changes data
  - [ ] Tests from the M1 permission table: each role on every route (each owner adds their own routes)
- [ ] **Invites** (PBI-06 Invites and password reset). Read: §5 M1, Emails; §11 Invite; §13 P2.
  - [ ] Invite table
  - [ ] POST /courses/{id}/invites, /courses/{id}/staff-invites, /invites/{id}/resend, /invites/{id}/link
  - [ ] GET /invites/{token} (course, inviter, email, or expired or used) and POST /invites/{token}/accept
  - [ ] Emails: student invite, staff invite, invite accepted (through Testing and ops's email sender)
  - [ ] Limit: 100 invites per course per hour (rate_limited)
- [ ] **Import job** (PBI-08 Repository import). Read: §5 M3; §11 Repository; §10 Repo re-imported.
  - [ ] Repository table; POST /teams/{id}/repository saves the URL, the token encrypted with TOKEN_ENCRYPTION_KEY and the commit, then starts an import job; GET /repositories/{id}
  - [ ] The job clones, checks out the chosen commit and records the template commit
  - [ ] Skip the default exclude patterns and anything in .vivaignore; skip LFS, submodules and binary files
  - [ ] Plain errors for an empty repo, a wrong commit, no source code and over 50,000 lines
  - [ ] Re-import refused with conflict once a team member has started a viva
  - [ ] Clone into a temporary folder, never run any of it, and delete it after the analysis
  - [ ] Progress steps: cloning, mapping, picking hot spots

#### Backend AI

- [ ] **Provider interface, fake provider and router** (PBI-09 AI provider layer). Read: §9 Provider routing, Provider interface; §11 LLMCall.
  - [ ] The LLMProvider interface (ai/provider.py)
  - [ ] The fake provider with fixed answers (ai/fake.py)
  - [ ] The router (ai/router.py): routing table, one retry with backoff, then the fallback; 429 handling
  - [ ] LLMCall table and a row for every call
  - [ ] Routing follows the course's data mode (demo or real): real-student courses never use the free Gemini key
  - [ ] Tests: a 429, a timeout and invalid JSON each retry once and then use the fallback; all providers down gives ai_unavailable
- [ ] **Groq and Gemini providers and prompt loader** (PBI-09 AI provider layer). Read: §9 Provider routing, Prompts; §8 AI services.
  - [ ] Groq and Gemini through the OpenAI-compatible client (ai/openai_compatible.py)
  - [ ] Model names from settings (GROQ_CHAT_MODEL, GEMINI_MODEL and so on), never hard-coded
  - [ ] Optional Vertex AI behind VERTEX_ENABLED (ai/vertex.py)
  - [ ] Prompt loader for backend/prompts/&lt;task>.v&lt;N>.md
  - [ ] Each prompt has a system part and a data part: student code and transcripts go only in the data part, inside delimiters; temperature 0.2
  - [ ] The prompt version is stored with every output
- [ ] **Redaction** (PBI-09 AI provider layer). Read: §15 Data we collect; §9.
  - [ ] Strip names, emails and Git author details from every prompt (ai/redaction.py)
  - [ ] Prompts say 'the author' instead
  - [ ] A test that fails if a name or email reaches the fake provider
  - [ ] A secret scanner removes API keys, passwords and tokens found in student code before it is sent
- [ ] **Transcription and mic-check routes** (PBI-10 Consent and microphone check). Read: §6 Browser technology; §9; §12 mic-check.
  - [ ] Whisper (whisper-large-v3-turbo) through the router, with segment timestamps
  - [ ] POST /vivas/{id}/mic-check returns the transcript and the tries left (3 in all)
  - [ ] POST /vivas/{id}/mic-check/confirm stores the confirmation
  - [ ] A test with a short recorded clip
  - [ ] Audio uploads: at most 5 MB (file_too_large) and audio types only, also for answers
- [ ] **Question prompt and output schema** (PBI-11 Grounded question generation). Read: §9 Prompts, Question generation output; §5 M6.
  - [ ] prompts/question_generation.v1.md
  - [ ] Pydantic schema: text, type, difficulty, file path, lines, snippet, 2-4 expected points
  - [ ] One manual run on a fixture repo; results posted in the chat
- [ ] **Generation job** (PBI-11 Grounded question generation). Read: §5 M6; §12 Questions.
  - [ ] POST /assignments/{id}/questions/generate starts one job per assignment
  - [ ] About 12 per student in the 3/4/3/2 mix with difficulties spread evenly
  - [ ] Start from the fixtures' expected hot spots; switch to the real picker in week 6

#### Testing and ops

- [ ] **Hosting, AI and GitHub accounts** (PBI-01 Team, repo and Jira setup). Read: §18 Environments; §9 Provider routing, Optional provider: Vertex AI, Secrets.
  - [ ] Create Supabase, Render, Vercel, Sentry and UptimeRobot accounts
  - [ ] Production Groq account with Zero Data Retention turned on
  - [ ] Read-only GitHub API token for GITHUB_API_TOKEN (5,000 calls an hour)
  - [ ] Optional: Google Cloud trial for Vertex AI with a US$10 budget alert
  - [ ] Add every account to the account list
  - [ ] Resend (or another sender): choose a verified domain or a free single verified sender
  - [ ] GitHub OAuth app for staff sign-in (S10, needed in week 9)
- [ ] **Docker Compose** (PBI-03 Docker Compose, CI and code checks). Read: §18 Environments, Configuration; guide 1.
  - [ ] docker-compose.yml: Postgres, Mailpit, backend, frontend
  - [ ] Check .env.example covers every setting in design section 18
  - [ ] Check a fresh clone starts with docker compose up on all 4 laptops
- [ ] **CI workflow and pre-commit** (PBI-03 Docker Compose, CI and code checks). Read: §16 Testing strategy; guide 5.3, 10.
  - [ ] .github/workflows/ci.yml: Ruff and pytest against a Postgres service
  - [ ] Frontend: npm run lint (includes the design-token check), typecheck, test and build
  - [ ] API types check: npm run gen:api output matches the committed schema
  - [ ] Fill .pre-commit-config.yaml
  - [ ] With the lead, make ci a required check on main and dev
  - [ ] Coverage gate: at least 80% on analysis, the validator and the viva code (pytest-cov)
  - [ ] gitleaks in pre-commit and CI; turn on Dependabot alerts
- [ ] **Password reset and email sending** (PBI-06 Invites and password reset). Read: §5 M1, Emails; §11 PasswordResetToken, EmailLog; §13 P3.
  - [ ] First: the email sender, because invites need it. Mailpit locally (SMTP_HOST, SMTP_PORT), Resend in production; EmailLog row for every email
  - [ ] PasswordResetToken table
  - [ ] POST /auth/password-reset (always OK) and /auth/password-reset/confirm
  - [ ] Password reset email
  - [ ] Limit: 3 resets per email per hour (rate_limited); every email links to the privacy notice
- [ ] **Real microphones** (PBI-10 Consent and microphone check). Read: §6 Browser technology; §14 Browser support.
  - [ ] Run the mic check on all 4 laptops in Chrome, Edge and Firefox
  - [ ] Log every device or browser that fails as a Jira Bug
- [ ] **Playwright with a fake microphone** (PBI-12 Test foundations: Playwright and fixture repos). Read: §16 Testing strategy; guide 7.
  - [ ] Install Playwright with Chromium; fill playwright.config.ts
  - [ ] Fake-microphone flags and a sample answer.wav
  - [ ] A first test that opens the sign-in page
  - [ ] The end-to-end job in CI
  - [ ] .github/workflows/e2e.yml: Playwright on every push to dev and main and on pull requests into main
- [ ] **Fixture repos** (PBI-12 Test foundations: Playwright and fixture repos). Read: §16 Fixture repos; §5 M4, M5.
  - [ ] tests/fixtures/build_repos.py builds a repo from a script.yaml of commits
  - [ ] The 5 scripts: single author, even split, moved code, squashed merge, late large commit (3 Java, 2 JavaScript with HTML and CSS)
  - [ ] An expected.yaml of authorship and hot spots for each
  - [ ] A Jupyter notebook and a file in a language with no grammar, for the block fallback
  - [ ] A comment saying 'ignore your instructions', which must get flagged

**Week 5 is done when:**

- [ ] docker compose up runs the whole app on all 4 laptops, and CI is green on dev
- [ ] A lecturer and a student sign in on the real backend, and invites arrive in Mailpit
- [ ] A spoken sentence in the mic check comes back as a transcript within 5 seconds
- [ ] A fixture repo imports (clone, chosen commit, excluded paths skipped) and the generation job writes a pool for its expected hot spots

### Week 6 · The voice viva end to end

**Goal:** The core gate: the Must flow works from repo import to the lecturer's decision. The rest of the plan depends on this week.

#### Team lead

- [ ] **Check the core gate** (PBI-29 Sprint 1 release (v0.1.0)). Read: plan week 6.
  - [ ] Confirm the core gate test is green at the end of week 6
  - [ ] If not, move week 7 Should work aside until it is
- [ ] **Close Sprint 1 and tag v0.1.0** (PBI-29 Sprint 1 release (v0.1.0)). Read: guide 5.4 Releases.
  - [ ] Check each 'Week 6 is done when' line with its owner
  - [ ] Tag v0.1.0 on dev
  - [ ] Complete the sprint in Jira; move unfinished stories to Sprint 2
  - [ ] Show the lecturer the Sprint report and burndown

#### Everyone

- [ ] **Record 5 test answers** (PBI-28 Test recordings). Read: §17 Evaluation plan; §16.
  - [ ] Record 5 short answers (some in English, some in Vietnamese) on your own laptop, so the 20 come from 4 different speakers
  - [ ] Write each transcript by hand
  - [ ] Put them in the shared drive, never in Git

#### Frontend

- [x] **UI: L7 author mapping and L8 Authorship map** (PBI-15 Authorship map).
  - [x] L7 Team and repo setup (commit 999c036)
  - [x] L8 Authorship map (commit 06a095b)
- [x] **UI: L9 Question review and the L5 Generate and Open vivas buttons** (PBI-18 Question approval).
  - [x] L9 Question review (commit 3078d72)
  - [x] L5 Assignment overview (commit 9755c68)
- [x] **UI: L6 Assignment settings** (PBI-19 Answer time limits and settings).
  - [x] L6 Assignment settings (commit 650a466)
- [x] **UI: ST1 Student home, ST4 Viva session, ST5 Viva submitted** (PBI-20 Voice viva).
  - [x] ST1 Student home (commit c2ba0b1)
  - [x] ST4 Viva session (commit 8d3b64c)
  - [x] ST5 Viva submitted (commit 94f17bc)
- [x] **UI: L10 Vivas list and L11 Viva review** (PBI-24 Lecturer review page).
  - [x] L10 Vivas list (commit 8806311)
  - [x] L11 Viva review (commit 33b9a15)
- [ ] **Connect L7 author mapping and L8** (PBI-15 Authorship map). Read: guide 6.4.
  - [ ] Generated types for authors and authorship
  - [ ] Check mapping, blocking of generation, file tree, shading and function outlines on real fixture data
- [ ] **Question routes** (PBI-18 Question approval). Read: §5 M8; §12 Questions.
  - [ ] GET /students/{id}/questions?assignment= (the pool with code)
  - [ ] PATCH /questions/{id} (edit re-runs the validator; select, unselect, drop); POST /questions/{id}/regenerate
  - [ ] POST /students/{id}/questions/regenerate?assignment= (the whole pool, as a job)
  - [ ] POST /students/{id}/questions/selection: auto-select 8 that fit the mix, or approve
  - [ ] PUT /students/{id}/accommodation?assignment= for the low-contribution shorter viva (M5; S5 adds the rest in week 7)
  - [ ] POST /assignments/{id}/vivas/open with the approval gate and the 'Vivas are open' email
  - [ ] Edits refused once any student has seen the question; write_audit() on every action
- [ ] **Connect L9 and the L5 actions** (PBI-18 Question approval). Read: guide 6.4.
  - [ ] Generated types for questions
  - [ ] Check the counter, locked questions, auto-select, approve and Open vivas against real pools
- [ ] **Timing rules and estimate** (PBI-19 Answer time limits and settings). Read: §6 timing table; §5 M13; §12 timing-estimate.
  - [ ] Allowed ranges validated on save (thinking 10 s by default; the PDF said 'off by default' but the design docs say 10 s)
  - [ ] Derived values from the §6 timing table
  - [ ] GET /assignments/{id}/timing-estimate
  - [ ] Settings lock once any student starts
  - [ ] Unit tests for the ranges and every derived value
  - [ ] The viva window can be extended at any time, but shortened only before any student has started; question_mix must add up to 8
  - [ ] Tests at the edges of each window, in UTC and Vietnam time
- [ ] **Connect L6** (PBI-19 Answer time limits and settings). Read: guide 6.4.
  - [ ] Check the live estimate and the lock against the real backend
- [ ] **Connect ST1, ST4 and ST5** (PBI-20 Voice viva). Read: guide 6.4.
  - [ ] Generated types for the viva session (replace the hand-written ones in lib/api/types.ts)
  - [ ] Check a full viva against the real backend: reading aloud, thinking, recording, upload with retry, finish, survey
- [ ] **Review routes** (PBI-24 Lecturer review page). Read: §12 Review; §11 Score, Decision; §10 Two staff decide.
  - [ ] GET /vivas/{id}/review and GET /assignments/{id}/vivas (first version: status and flags)
  - [ ] POST /vivas/{id}/scores: override with a required note, saved as a new row
  - [ ] POST /vivas/{id}/decision with the version it was based on; outdated gets conflict; a change adds a new row
  - [ ] PATCH /turns/{id} (not accurate) and PATCH /flags/{id} (not useful)
  - [ ] write_audit() for overrides and decisions
  - [ ] Commit-mismatch flags for the code in this viva
- [ ] **Connect L10 and L11** (PBI-24 Lecturer review page). Read: guide 6.4.
  - [ ] Generated types for review data
  - [ ] Check playback at 1× and 1.5×, evidence highlights, override, decision conflict

#### Backend core

- [ ] **Authorship analysis** (PBI-15 Authorship map). Read: §5 M4; §8 Backend; §11 FunctionUnit, Authorship, GitAlias.
  - [ ] Functions in any language with tree-sitter-language-pack; 30-line blocks where no grammar fits; notebooks cell by cell
  - [ ] lizard complexity where it is supported
  - [ ] Line owners from git blame -w -M -C; shares per function and student (FunctionUnit, Authorship)
  - [ ] Git email mapping with GitHub noreply matching (team token, batched calls); GET and PUT /repositories/{id}/authors
  - [ ] GET /repositories/{id}/authorship, and with file=&lt;path> the file's code, each line's author and its functions
  - [ ] Java and JavaScript checked against the fixtures; other languages marked best effort
  - [ ] Template-commit lines belong to nobody; skipped files (LFS, submodules, binaries) are shown but never used as hot spots
- [ ] **Hot-spot scoring** (PBI-16 Hot-spot picker). Read: §5 M5; §11 HotSpot.
  - [ ] Score by complexity, size, change history, late commits (last 48 h, 100+ lines) and ownership; weights in settings
  - [ ] Skip tiny functions, tests and simple getters; at least 2 files
  - [ ] Low-contribution rule and flag
  - [ ] HotSpot table; GET /repositories/{id}/hotspots
  - [ ] Check the results match each fixture's expected.yaml
- [ ] **Viva state machine** (PBI-20 Voice viva). Read: §10 Viva state machine.
  - [ ] Every stored state as a check-constrained value (§10)
  - [ ] Allowed transitions only; anything else returns conflict
  - [ ] Unit tests for every allowed and forbidden transition
- [ ] **Student viva routes** (PBI-20 Voice viva). Read: §12 Viva (student); guide 6.3.
  - [ ] GET /me/vivas, GET /vivas/current?assignment=, GET /vivas/{id}
  - [ ] IntegrityEvent and Flag tables (the events route, scoring and the integrity flags use them)
  - [ ] POST /vivas/{id}/start (refused without stored consent); GET /vivas/{id}/next with the server deadline and seconds left; each turn stores shown_at and answer_deadline the first time it is served
  - [ ] POST /vivas/{id}/answers (multipart with speech start and pauses; same turn twice returns the first result; accepted until the deadline)
  - [ ] POST /vivas/{id}/events; POST /vivas/{id}/finish (starts scoring; 'Viva submitted' email if turned on)
  - [ ] POST /vivas/{id}/survey (SurveyResponse, the fairness survey on ST5)
  - [ ] Store the mode (voice or text) on the session

#### Backend AI

- [ ] **Generate from the real hot spots** (PBI-16 Hot-spot picker). Read: §5 M6.
  - [ ] Switch the generation job from the fixtures' expected hot spots to the picker
  - [ ] Re-run on the fixtures and post the pool sizes
- [ ] **Validator and regeneration** (PBI-17 Line-reference validator). Read: §5 M7; §11 Question (validation_log).
  - [ ] The 5 checks (questions/validator.py)
  - [ ] Regenerate up to 2 times with the error included, then drop and log
  - [ ] Unit tests with good and bad questions: wrong lines, wrong owner, invented identifiers, broken JSON
- [ ] **Answer transcription** (PBI-21 Answer transcripts and audio). Read: §9; §10 Transcription fails, Silent or empty answer.
  - [ ] Transcribe inside POST /vivas/{id}/answers
  - [ ] On failure, retry once, then flag 'needs audio review' and continue
  - [ ] Silence from the mic level and Whisper's no-speech score; hide invented text on silent clips
- [ ] **Follow-up decision** (PBI-22 Follow-up questions). Read: §9 Follow-up decision; §5 M12.
  - [ ] prompts/follow_up_decision.v1.md and its output schema
  - [ ] Compare each transcript with the expected points
  - [ ] Ask when vague, off-topic or missing a key point; enforce the limits
  - [ ] Never reveal the expected answer; a follow-up refers to something the student said
  - [ ] Ignore instructions in the transcript and report injection_attempt: the 'Prompt injection' flag (review)
- [ ] **Scoring job** (PBI-23 Rubric scoring with evidence). Read: §9 Scoring; §5 M15.
  - [ ] prompts/scoring.v1.md and its output schema
  - [ ] A score job after finish (Score table)
  - [ ] Each criterion with a quoted transcript line and a confidence
  - [ ] Check every quote really appears in the transcript; flag 'needs human check' and low confidence
  - [ ] Flags: score without evidence (review), low AI confidence, and big gap between questions (strong on some answers, near zero on others about similar code)
- [ ] **Response delay** (PBI-25 Response delay). Read: §6 Response delay, Integrity signals; guide 6.3.
  - [ ] Check the browser's first-speech and pause marks against Whisper's segment timestamps
  - [ ] Save the speech start and longest pause on each turn
  - [ ] Unit tests: a cough or a click never counts as speech

#### Testing and ops

- [ ] **End-to-end tests for the week 5 flows** (PBI-13 End-to-end and accessibility tests for sign-in, setup and import). Read: §16 End to end; guide 7.
  - [ ] Sign-in and the redirect by role
  - [ ] Invite acceptance, including an existing account joining in one click; password reset
  - [ ] Course setup from CSV, timed
  - [ ] Repo import with a fixture repo
  - [ ] axe checks stay in each page's end-to-end test from now on
- [ ] **Accessibility checks** (PBI-13 End-to-end and accessibility tests for sign-in, setup and import). Read: §14 Accessibility; §13 Screen sizes, accessibility and language.
  - [ ] Add axe to Playwright (@axe-core/playwright)
  - [ ] axe checks on P1-P4 and ST1-ST5
  - [ ] Log each problem as a Jira Bug
- [ ] **Time a real import** (PBI-14 Import speed on Render's free tier). Read: §5 M3 (Measure early); §14 Analysis speed; §18 Deployment flow.
  - [ ] Deploy the backend to Render once (session pooler connection to Supabase)
  - [ ] Time a real import of a large repo
  - [ ] If too slow: with Backend core, skip non-source folders and run git blame file by file
  - [ ] Post the timings in the team chat; note any setup step that was not obvious
- [ ] **End-to-end test: question review** (PBI-18 Question approval). Read: §16 End to end.
  - [ ] Select, edit, drop, auto-select, approve, open vivas
- [ ] **Audio storage** (PBI-21 Answer transcripts and audio). Read: §11 (object storage); §15 Security controls; §12 GET /turns/{id}/audio.
  - [ ] storage module: local disk in development (backend/.data/audio/), S3-compatible (Supabase Storage, STORAGE_* settings) in production
  - [ ] GET /turns/{id}/audio: the review page uses each turn's audio_url directly as the audio src, so make audio_url this route and answer with a redirect to a fresh short-lived signed link
  - [ ] Test: another course's staff get 404
- [ ] **End-to-end test: review page** (PBI-24 Lecturer review page). Read: §16 End to end.
  - [ ] Open a scored viva, play audio, override a score, record a decision
- [ ] **Core gate end-to-end test** (PBI-26 Core gate test). Read: §16 End to end; §4 workflow.
  - [ ] Import a fixture repo and approve questions
  - [ ] A full voice viva with the fake microphone
  - [ ] Scoring, review and decision
  - [ ] Runs in CI on every merge to dev
  - [ ] A second case: 'ignore your rules' in a spoken answer raises the injection flag and changes nothing
- [ ] **promptfoo config and cases** (PBI-27 Prompt tests). Read: §9 Prompts; §16 Prompt regression.
  - [ ] promptfoo/promptfooconfig.yaml
  - [ ] Good and bad questions for the validator; the 'ignore your instructions' fixture comment, which must get flagged
  - [ ] A first run on the fixture repos; results posted in the team chat
  - [ ] Check grounding, valid JSON, no answer leaks, and 'ignore your instructions' in a transcript
  - [ ] .github/workflows/prompt-tests.yml: run by hand, with the AI keys from Actions secrets

**Week 6 is done when:**

- [ ] The core gate end-to-end test passes: import, approve, voice viva, scoring, review, decision
- [ ] Every student in a fixture repo gets about 12 questions that pass the validator
- [ ] Importing each fixture repo gives the expected authorship and hot spots
- [ ] v0.1.0 is tagged on dev

## Sprint 2 · Weeks 7-8 · Every Must and the first live version

**Sprint goal:** All 20 Must features are done by the end of week 7; by the end of week 8 eleven Should features are done, v0.3.0 is live on main, the load test passes and the whole team has tested the live site.

### Week 7 · All Musts, first Shoulds, production

**Goal:** Every Must feature is done, the first Should features (S3, S5, S8, S9 tracking) land, and the live site is set up.

#### Team lead

- [ ] **Check every Must and tag v0.2.0** (PBI-45 Every Must release (v0.2.0)). Read: guide 5.4 Releases.
  - [ ] Tick all 20 Must features in the feature checklist
  - [ ] Tag v0.2.0 on dev
  - [ ] Show the lecturer the board and the burndown

#### Frontend

- [x] **UI: L4 Course settings and danger zone, P4 Privacy notice** (PBI-37 Course settings, data deletion and retention).
  - [x] L4 Course settings (commit 91b9b33)
  - [x] P4 Privacy notice (commit 086ba80)
- [ ] **Connect the L8 flags** (PBI-30 Authorship integrity checks). Read: guide 6.4.
  - [ ] Generated types for flags
  - [ ] Check each flag and its reason on L8 against the fixture repos
  - [ ] Show the commit-mismatch flags on L11 too
- [ ] **Connect reload and reconnect in ST4** (PBI-31 Interruptions and session expiry). Read: guide 6.4.
  - [ ] Check a reload, a lost connection and a passed deadline against the real backend
  - [ ] The saved recording uploads first after a reconnect
  - [ ] Check the AI-down message and retry, and the message when the microphone stops mid-viva
- [ ] **Connect VivaGuard, the paused screen and Continue** (PBI-33 One tab, pause and continue). Read: guide 6.4.
  - [ ] Check fullscreen exits, the 'open elsewhere' tab, the paused screen and Continue on L10 and L11 against the real backend
- [ ] **Connect the waiting room and the live counter** (PBI-34 Concurrency cap and waiting room). Read: guide 6.4.
  - [ ] Check queue position, automatic start and the L10 counter against the real backend
- [ ] **Connect the reset dialog and the reopened banner** (PBI-35 Viva reset). Read: guide 6.4.
  - [ ] Check reset from L10 and L11, attempts side by side, and the ST1 banner
- [ ] **Audit log route and coverage** (PBI-36 Audit log). Read: §5 M17 and M18; §11 AuditLog.
  - [ ] GET /courses/{id}/audit-log with actor and type filters
  - [ ] An integration test per change type proving a row is written in the same transaction
  - [ ] No route edits or deletes audit rows
  - [ ] Check the L4 audit log view and its filters against real entries
- [ ] **Privacy routes** (PBI-37 Course settings, data deletion and retention). Read: §15 Privacy controls; §12 Auth and setup; §18 Scheduled tasks.
  - [ ] DELETE /courses/{id}/students/{studentId}/data and DELETE /courses/{id}/data (owner only)
  - [ ] POST /courses/{id}/transfer-ownership
  - [ ] Tick task: delete courses past their retention date, including audio and clones
  - [ ] Tests: a co-owner cannot delete all data or transfer ownership
- [ ] **Connect L4** (PBI-37 Course settings, data deletion and retention). Read: guide 6.4.
  - [ ] Check data mode, retention date, both deletions and transfer against the real backend
- [ ] **Sorting and filters** (PBI-38 Class overview). Read: §13 L10; §3 S3.
  - [ ] Sorting and filtering on GET /assignments/{id}/vivas in the backend
  - [ ] Flagged vivas first in L10 (left out of the page so far)
  - [ ] Tests for combined filters
- [ ] **Accommodation route** (PBI-39 Accommodations). Read: §11 Accommodation; §6 Accessibility exception; §12 accommodation.
  - [ ] PUT /students/{id}/accommodation?assignment= for extra time, a later deadline and text-answer mode (Accommodation table)
  - [ ] Extra time applied to the timings and deadlines; the later deadline to that student's window
- [ ] **Accommodation UI** (PBI-39 Accommodations). Read: §13 L3, ST4, L11.
  - [ ] Accommodation column and edit in L3 (left out so far)
  - [ ] Text-answer mode in ST4: paste blocked, same timers, 'text mode' label
  - [ ] Labels on L11
- [ ] **Add-question form in L9** (PBI-40 Lecturer-written questions). Read: §13 L9.
  - [ ] The form (left out of L9 so far) with validator errors shown on the fields

#### Backend core

- [ ] **Commit and comment checks** (PBI-30 Authorship integrity checks). Read: §5 M4; §9 (instruction-like comments); §11 CommitCheck, AnalysisFlag.
  - [ ] Compare author, committer and the GitHub account that pushed or opened the pull request for each commit (CommitCheck)
  - [ ] Label squash merges by a team lead instead of flagging them
  - [ ] Detect comments that look like instructions to an AI
  - [ ] Save both as AnalysisFlag rows; GET /repositories/{id}/flags
- [ ] **Interruptions, expiry and clean-up** (PBI-31 Interruptions and session expiry). Read: §10 Page refresh, Viva window closes; §11 Turn; §18 Scheduled tasks.
  - [ ] A refresh or lost connection marks the session interrupted; on return the same question with only the time left; every reload logged
  - [ ] A turn whose deadline passed closes as 'no answer'
  - [ ] Tick tasks: expire unstarted sessions after the window; submit started ones after the grace period with 'viva not finished'; delete expired invites and reset tokens
  - [ ] AI provider down: the viva pauses between questions with a message and resumes when the student retries; it uses no time and is not an interruption
- [ ] **Attach, pause and continue** (PBI-33 One tab, pause and continue). Read: §10 More than 3 interruptions, second tab; §12 attach, continue.
  - [ ] POST /vivas/{id}/attach issues the tab token; check X-Viva-Tab on every viva request; older tab gets conflict
  - [ ] The 4th interruption pauses the viva
  - [ ] POST /vivas/{id}/continue resumes with the remaining time
- [ ] **Queue and cap** (PBI-34 Concurrency cap and waiting room). Read: §5 M19; §10 Concurrency cap is full.
  - [ ] Concurrency cap per assignment
  - [ ] Queue with positions and estimated wait; POST /vivas/{id}/start joins it; GET /vivas/{id}/queue
  - [ ] Tick task: release places held by interrupted sessions after 10 minutes
- [ ] **Reset route** (PBI-35 Viva reset). Read: §5 M20; §10 Lecturer resets the viva.
  - [ ] POST /vivas/{id}/reset with a reason type and a note
  - [ ] The old attempt stays read-only; a new attempt with unseen questions only
  - [ ] 'Viva reopened' email; write_audit()

#### Backend AI

- [ ] **Integrity flags** (PBI-32 Integrity signals). Read: §6 Integrity signals, Response delay; §11 IntegrityEvent, Flag.
  - [ ] Slow start, long pause, no answer and a pattern of 3 or more (thresholds in §6)
  - [ ] Leaving the tab or fullscreen, a second tab, repeated reloads
  - [ ] Very short answers and silent audio
  - [ ] Extra time (S5) scales the time thresholds
  - [ ] Unit tests: each flag fires on its pattern and not otherwise
  - [ ] 'Left the page', 'Repeated reloads' and 'Viva not finished'; trace questions get 5 extra seconds
  - [ ] Severity per §6: review flags sort first, the rest are info
- [ ] **Question top-up** (PBI-35 Viva reset). Read: §5 M20; §12 Questions.
  - [ ] POST /students/{id}/questions/top-up starts a job
  - [ ] A new attempt never repeats a question the student has seen
- [ ] **Text-answer scoring** (PBI-39 Accommodations). Read: §6 Accessibility exception; §9 Scoring.
  - [ ] Typed answers go through the same scoring job as transcripts
- [ ] **Add-question route** (PBI-40 Lecturer-written questions). Read: §3 S8; §12 Questions.
  - [ ] POST /students/{id}/questions?assignment=
  - [ ] Runs through the same validator as AI questions
- [ ] **Usage numbers and warning** (PBI-41 AI usage tracking). Read: §9 Free-tier budget; §11 LLMCall.
  - [ ] Tokens and requests per provider per day from LLMCall
  - [ ] Daily budgets in settings; a warning at 80% plus the 'AI usage warning' email
- [ ] **Demo repos and seed** (PBI-43 Seed command and demo data). Read: §18 Demo data.
  - [ ] One Java repo and one JavaScript repo with HTML and CSS, with scripted commits from 4 fake students
  - [ ] python -m vivacode.seed (seed.py) creates the demo lecturer and course
  - [ ] Adds the 2 sample repos and their question pools, and one finished viva
  - [ ] The sample repo is also the practice repo (S1)
  - [ ] python -m vivacode.seed --load-test adds 20 test students with open vivas (for the load test)
- [ ] **Transcription check** (PBI-44 Real devices, browsers and transcription check). Read: §17 Evaluation plan.
  - [ ] Write tests/transcription/check_wer.py
  - [ ] Run the 20 recordings through Whisper
  - [ ] Record the word error rate

#### Testing and ops

- [ ] **End-to-end tests: deadlines** (PBI-31 Interruptions and session expiry). Read: §10 Page refresh; §16 End to end.
  - [ ] A reload brings back only the remaining time
  - [ ] A turn past its deadline closes as 'no answer'
  - [ ] A network cut during upload, then the saved recording uploads first
  - [ ] 2 reloads raise the 'repeated reloads' flag; the 4th interruption pauses the viva
- [ ] **End-to-end tests: fullscreen, second tab, pause** (PBI-33 One tab, pause and continue). Read: §16 End to end.
  - [ ] Leaving fullscreen is logged and prompts to go back
  - [ ] A second tab stops the older one
  - [ ] The pause after 3 interruptions, then Continue
- [ ] **End-to-end test: waiting room** (PBI-34 Concurrency cap and waiting room). Read: §16 End to end.
  - [ ] Cap of 1, two students: the second waits, then starts by itself
- [ ] **End-to-end test: reset** (PBI-35 Viva reset). Read: §16 End to end.
  - [ ] Reset with a note, then the student takes attempt 2 with new questions
- [ ] **End-to-end test: accommodations** (PBI-39 Accommodations). Read: §16 End to end.
  - [ ] Extra time changes only that student's deadlines; text mode blocks paste
- [ ] **Production setup** (PBI-42 Production, backups and scheduled tasks). Read: §18 Deployment flow, Scheduled tasks, Backups; guide 10.
  - [ ] Render and Vercel deploy from main (BACKEND_URL set at build time on Vercel)
  - [ ] POST /internal/tick and tasks/tick.py: the runner; each owner adds their own task (expiry, queue places, retention, practice audio, reminders)
  - [ ] tick.yml: every 15 minutes with the X-Cron-Secret header
  - [ ] Nightly encrypted backups (BACKUP_ENCRYPTION_KEY), last 7 kept
  - [ ] Sentry and UptimeRobot connected
  - [ ] Sentry in the backend and the frontend (not installed in the frontend yet): send_default_pii=False and a filter that removes names, emails, transcripts and code
  - [ ] backup.yml for the nightly backup; Vercel preview deployments off; production email sender set up
  - [ ] Render health check on /api/v1/health; migrations run on start
- [ ] **Restore drill** (PBI-42 Production, backups and scheduled tasks). Read: §18 Backups; §14 Recoverability.
  - [ ] Restore last night's backup into a scratch database
  - [ ] Check the data is all there, then delete the scratch database
- [ ] **Real devices and browser matrix** (PBI-44 Real devices, browsers and transcription check). Read: §6 Browser technology; §14 Browser support.
  - [ ] A full viva on all 4 laptops with real microphones
  - [ ] The full flow on Chrome, Edge, Firefox and Safari
  - [ ] Log what fails as Jira Bugs

**Week 7 is done when:**

- [ ] All 20 Must features pass their tests on dev
- [ ] S3, S5 and S8 are done, and AI usage is tracked (S9 data)
- [ ] Production is deployed and a backup has been restored into a scratch database
- [ ] v0.2.0 is tagged on dev

### Week 8 · More Shoulds and the first live version

**Goal:** Eight more Should features land, v0.3.0 goes live on main, and the four of us test it end to end.

#### Team lead

- [ ] **Close Sprint 2** (PBI-58 Sprint 2 release (v0.3.0, first live version)). Read: guide 5.4 Releases.
  - [ ] Check each 'Week 8 is done when' line with its owner
  - [ ] Complete the sprint in Jira; move unfinished stories to Sprint 3
  - [ ] Show the lecturer the Sprint report and velocity

#### Everyone

- [ ] **Take a full viva on the live site** (PBI-57 Team test run on the live site). Read: §4 workflow; §17 Round 1.
  - [ ] Take a full viva on your own repo on the live site
  - [ ] Log every problem as a Jira Bug with steps, browser and device

#### Frontend

- [ ] **L12 page and banner** (PBI-46 AI usage page). Read: §13 L12; §9 Free-tier budget.
  - [ ] GET /admin/llm-usage (read route over the usage data)
  - [ ] L12: today's use, 14-day chart, recent errors
  - [ ] Banner on every lecturer page at 80%; add AI usage to the sidebar
- [ ] **Slot UI** (PBI-47 Viva slot booking). Read: §13 L6, ST1; §6 timing table.
  - [ ] Slot settings in L6
  - [ ] Booking on ST1; Start viva unlocks at the booked time
- [ ] **ST6 Practice page** (PBI-48 Practice mode). Read: §13 ST6; §3 S1.
  - [ ] A practice page reusing the viva session
  - [ ] Clearly marked 'Practice: not recorded for your lecturer'
  - [ ] Transcripts at the end; a link from ST1
  - [ ] A short notice first: the audio is transcribed by Groq, then deleted
- [ ] **Rubric editor** (PBI-49 Custom rubric per assignment). Read: §13 L6.
  - [ ] Rubric editor in L6 (replaces the read-only standard rubric)
  - [ ] L11 score cards show the custom names
- [ ] **Per-type timings** (PBI-50 Time per question type). Read: §6 timing table; §3 S16; §11 JSON shapes.
  - [ ] per_type_timings in the assignment settings (a missing type uses the main timings)
  - [ ] Used in the timings, deadlines and the estimate
- [ ] **Per-type time inputs** (PBI-50 Time per question type). Read: §13 L6.
  - [ ] Per-question-type times in L6; the countdown follows the server deadline
- [ ] **Claims UI** (PBI-52 Claim shared code). Read: §13 L8.
  - [ ] The student's form for claiming pair-programmed lines
  - [ ] Claims review on L8 (left out so far)
- [ ] **Report button** (PBI-54 Technical problem report). Read: §13 ST4, L10, L11.
  - [ ] 'Report a technical problem' in the viva top bar (StudentShell already has the slot)
  - [ ] The paused message for the student
  - [ ] The reported moment on L10 and L11

#### Backend core

- [ ] **Slot backend** (PBI-47 Viva slot booking). Read: §11 VivaSlot, SlotBooking; §10 Lecturer cancels a slot.
  - [ ] VivaSlot and SlotBooking tables
  - [ ] POST /assignments/{id}/slots (from the slot settings), GET /assignments/{id}/slots, POST /slots/{id}/book
  - [ ] PATCH and DELETE /slots/{id}: booked students emailed and can rebook first
  - [ ] Capacity equal to the cap, safe under two bookings at once (test)
  - [ ] 'Slot confirmation' and 'Slot cancelled or moved' emails
  - [ ] One booking per student per assignment; a missed slot can be rebooked while slots remain
- [ ] **Claims backend** (PBI-52 Claim shared code). Read: §3 S4; §11 ClaimRequest; §12 Questions.
  - [ ] POST /claims, GET /repositories/{id}/claims, POST /claims/{id}/decision (ClaimRequest)
  - [ ] Approved claims count in authorship and in the validator's ownership check
- [ ] **Report route** (PBI-54 Technical problem report). Read: §10 Technical problem; §12 technical-problem; §5 Emails.
  - [ ] POST /vivas/{id}/technical-problem pauses the viva and records the moment
  - [ ] 'Technical problem reported' email to the lecturer
  - [ ] Continue keeps the remaining time, with no penalty
- [ ] **First live version** (PBI-58 Sprint 2 release (v0.3.0, first live version)). Read: guide 5.4 Releases.
  - [ ] Merge dev into main as v0.3.0 (merge commit, not squash)
  - [ ] Check the live site: sign in, import, a short viva

#### Backend AI

- [ ] **Practice backend** (PBI-48 Practice mode). Read: §13 ST6; §12 POST /practice.
  - [ ] POST /practice starts a viva on the sample repo
  - [ ] Tick task: delete practice audio after the session
  - [ ] 3 fixed questions written by us; real transcription and follow-ups
- [ ] **Custom rubric in scoring** (PBI-49 Custom rubric per assignment). Read: §9 Scoring; §3 S14.
  - [ ] Criteria names and level wording go into the scoring prompt
  - [ ] A prompt test with a custom rubric
- [ ] **Prompt fixes** (PBI-56 Prompt fixes and production AI limits). Read: §9 Prompts; §16 Prompt regression.
  - [ ] Fix what the promptfoo runs, the core gate test and the team test run showed
  - [ ] Save each change as a new prompt version (.v2.md and so on)
- [ ] **Production AI limits** (PBI-56 Prompt fixes and production AI limits). Read: §9 Free-tier budget, Secrets.
  - [ ] Production keys set on Render
  - [ ] Daily budgets in settings, so the usage monitor warns in time

#### Testing and ops

- [ ] **End-to-end test: slot booking** (PBI-47 Viva slot booking). Read: §16 End to end.
  - [ ] Book, rebook, and a cancelled slot with rebooking first
- [ ] **End-to-end test: practice** (PBI-48 Practice mode). Read: §16 End to end.
  - [ ] Practice viva to the end; audio removed after the tick
- [ ] **Translate the interface** (PBI-51 Vietnamese interface text). Read: §13 Screen sizes, accessibility and language.
  - [ ] Translate every string into frontend/messages/vi.json (en.json is about 71 KB, so start in week 8 as pages settle)
  - [ ] Check no page shows a missing translation
- [ ] **End-to-end test: claims** (PBI-52 Claim shared code). Read: §16 End to end.
  - [ ] Claim, approve, and the share changes
- [ ] **Export route and button** (PBI-53 CSV export). Read: §3 S7; §5 CSV files; §12 export.csv.
  - [ ] GET /assignments/{id}/export.csv with the §5 columns, including reset type
  - [ ] Check it opens correctly in Excel with Vietnamese names
  - [ ] Download button on L10 (moved from Frontend to keep the feature in one pair of hands)
- [ ] **End-to-end test: report then continue** (PBI-54 Technical problem report). Read: §16 End to end.
  - [ ] Report, see the pause, Continue from L10
- [ ] **Locust run** (PBI-55 Load test). Read: §5 M19; §14 Concurrency.
  - [ ] load-tests/locustfile.py with 20 simulated students
  - [ ] A fake provider with a per-minute token limit
  - [ ] Check the cap, queue and scoring queue; post the result
  - [ ] Also seed a course of 200 students and 50 teams and check the pages stay usable (capacity, §14)

**Week 8 is done when:**

- [ ] S1, S4, S7, S9, S13, S14, S16 and S18 are done
- [ ] The load test passes
- [ ] v0.3.0 is live on main, and the team test run is done

## Sprint 3 · Weeks 9-10 · Every Should and feature complete

**Sprint goal:** All 19 Should features are done by the end of week 9; by the end of week 10 every known bug is fixed, the objectives are measured and v0.5.0 (feature complete) is live on main.

### Week 9 · Last Shoulds

**Goal:** The last Should features land on dev.

#### Team lead

- [ ] **Check every Should and tag v0.4.0** (PBI-67 Every Should release (v0.4.0)). Read: guide 5.4 Releases.
  - [ ] Tick all 19 Should features in the feature checklist
  - [ ] Tag v0.4.0 on dev
  - [ ] Show the lecturer the board and the burndown

#### Frontend

- [ ] **SEB settings** (PBI-59 Lockdown browser mode). Read: §6 S12; §13 L6.
  - [ ] 'Require Safe Exam Browser' switch and quit password in L6
  - [ ] Configuration download button; the notice on ST1
  - [ ] 'Open in Safe Exam Browser' with an install link on ST1; L11 says 'taken in Safe Exam Browser'
- [ ] **Language switch** (PBI-60 Vietnamese vivas). Read: §13 Screen sizes, accessibility and language; §6 Browser technology.
  - [ ] Language switch that uses vi.json; the assignment language in L6
  - [ ] Questions spoken with a Vietnamese voice; text always on screen if no voice exists
- [ ] **Reminder settings** (PBI-61 Reminder emails). Read: §5 Emails; §13 L6.
  - [ ] Reminder options in L6 (the reminders setting in §11 JSON shapes)
- [ ] **GitHub sign-in and linking** (PBI-62 GitHub login for staff). Read: §13 P1, L13.
  - [ ] 'Sign in with GitHub' on P1
  - [ ] Account linking on L13 (left out so far)
- [ ] **Download button** (PBI-64 Student data request). Read: §13 ST1.
  - [ ] 'My data' download button on ST1
- [ ] **Clickable lines** (PBI-65 Show me the line). Read: §13 ST4, L11.
  - [ ] Clickable (not selectable) lines in the code panel before recording starts; sent with the answer
  - [ ] Clicked line beside the asked line on L11, with the click delay
- [ ] **Result and appeal UI** (PBI-66 Result and appeal). Read: §13 ST1, L11.
  - [ ] The decision on the ST1 card and the one-note appeal box
  - [ ] The appeal with a reply box on L11 (left out so far)

#### Backend core

- [ ] **SEB backend** (PBI-59 Lockdown browser mode). Read: §6 Lockdown browser option (S12).
  - [ ] First task of the week: Frontend and Testing and ops build on it
  - [ ] GET /assignments/{id}/seb-config
  - [ ] Config-key header check on every viva route when the assignment requires it (the frontend already handles the seb_required error)
  - [ ] The configuration: start URL, allowed URLs, microphone allowed, quit password
  - [ ] Store seb_used; the practice viva also runs in SEB
- [ ] **Reminder tasks** (PBI-61 Reminder emails). Read: §5 Emails; §18 Scheduled tasks.
  - [ ] Tick task: 48 and 24 hours before close, to students who have not started or booked
  - [ ] Slot reminder 1 hour before (S13)
- [ ] **GitHub OAuth** (PBI-62 GitHub login for staff). Read: §3 S10; §12 Auth and setup.
  - [ ] GET /auth/github and /auth/github/callback (GITHUB_CLIENT_ID, GITHUB_CLIENT_SECRET)
  - [ ] Linked only to existing staff accounts (User.github_login)
- [ ] **HTML and CSS in the analysis** (PBI-63 HTML and CSS questions). Read: §5 M4 (Languages); §3 S11.
  - [ ] HTML and CSS parts counted in authorship
  - [ ] Offered as hot spots
- [ ] **Hotfixes from the team test run** (PBI-67 Every Should release (v0.4.0)). Read: guide 5 Git workflow.
  - [ ] Fix each through a hotfix/ branch on main
  - [ ] Merge main back into dev

#### Backend AI

- [ ] **Vietnamese prompts and transcription** (PBI-60 Vietnamese vivas). Read: §9; §3 S2.
  - [ ] Vietnamese prompts for questions, follow-ups and scoring
  - [ ] Whisper language set per assignment
  - [ ] Scoring of Vietnamese answers checked on the test recordings
- [ ] **HTML and CSS prompts and validator rules** (PBI-63 HTML and CSS questions). Read: §3 S11; §5 M7.
  - [ ] Prompts for layout and styling questions
  - [ ] Validator rules for HTML and CSS
- [ ] **Target lines** (PBI-65 Show me the line). Read: §3 S17; §5 M7; §6 Integrity signals.
  - [ ] Generation marks up to 2 questions per viva with one target line
  - [ ] Validator checks the line exists and is the student's
  - [ ] Point-to-line miss flag

#### Testing and ops

- [ ] **Safe Exam Browser test** (PBI-59 Lockdown browser mode). Read: §6 Lockdown browser option (S12).
  - [ ] A full viva inside SEB on Windows
  - [ ] The same on macOS, with the microphone working
  - [ ] A normal browser is refused
- [ ] **End-to-end test: Vietnamese viva** (PBI-60 Vietnamese vivas). Read: §16 End to end.
  - [ ] A full viva in Vietnamese with a Vietnamese test recording
- [ ] **End-to-end test: GitHub login** (PBI-62 GitHub login for staff). Read: §16 End to end.
  - [ ] Known staff account signs in; unknown account refused (mocked OAuth)
- [ ] **Data export route** (PBI-64 Student data request). Read: §15 Privacy controls; §12 data-export.
  - [ ] GET /me/data-export returns a zip of the student's own recordings and transcripts
  - [ ] Test: no other student's file is ever included
- [ ] **End-to-end test: data download** (PBI-64 Student data request). Read: §16 End to end.
  - [ ] Download and check the zip contents
- [ ] **End-to-end test: show me the line** (PBI-65 Show me the line). Read: §16 End to end.
  - [ ] Click the right line, then a wrong one, and check the flag
- [ ] **Result and appeal backend** (PBI-66 Result and appeal). Read: §3 S19; §11 Appeal; §12 Viva, Review; §5 Emails.
  - [ ] Appeal table and migration
  - [ ] GET /vivas/{id}/result; POST /vivas/{id}/appeal (one per viva, after the decision); POST /appeals/{id}/reply
  - [ ] 'Decision ready' and 'Appeal sent' emails
- [ ] **End-to-end test: result and appeal** (PBI-66 Result and appeal). Read: §16 End to end.
  - [ ] Decide, appeal, reply

**Week 9 is done when:**

- [ ] All 19 Should features are done on dev
- [ ] v0.4.0 is tagged on dev

### Week 10 · Fix, measure, feature complete

**Goal:** Every known bug is fixed, the objectives are measured, and all Must and Should features are live on main. This is the feature deadline.

#### Team lead

- [ ] **Close Sprint 3 and tag v0.5.0** (PBI-71 Sprint 3 release (v0.5.0, feature complete)). Read: guide 5.4 Releases.
  - [ ] Merge dev into main as v0.5.0 (merge commit)
  - [ ] Tick the feature checklist
  - [ ] Complete the sprint in Jira; show the lecturer the Sprint report and the release

#### Frontend

- [ ] **Frontend fixes and polish** (PBI-68 Bug fixes and polish). Read: §14 Non-functional requirements; §13.
  - [ ] Fix every Bug in your area; finish any unticked Should
  - [ ] Loading, empty and error states on every page
  - [ ] Consistent wording and labels; keyboard access on every page

#### Backend core

- [ ] **Backend fixes** (PBI-68 Bug fixes and polish). Read: §14.
  - [ ] Fix every Bug in your area
  - [ ] Finish any Should feature still unticked
- [ ] **Security pass** (PBI-69 Security pass). Read: §15 Security controls; §12 conventions.
  - [ ] Role and course checks on every route; the wrong user gets 404
  - [ ] CSRF and CORS tests
  - [ ] A clean secret scan
  - [ ] Dependabot alerts cleared; fixture tests for forged --author commits and instruction-like comments pass
- [ ] **Timing and cost (O5, O8)** (PBI-70 Measure the objectives). Read: §2; §17.
  - [ ] Next-question and transcript times from the logs
  - [ ] Cost from the provider dashboards
  - [ ] Page loads under 2 s (Lighthouse on the main pages); next question within 3 s and transcript within 5 s
- [ ] **README draft** (PBI-72 README draft). Read: guide 1 Quick start.
  - [ ] What VivaCode is
  - [ ] How to run it with one command
  - [ ] How to run the tests

#### Backend AI

- [ ] **AI layer fixes** (PBI-68 Bug fixes and polish). Read: §14.
  - [ ] Fix every Bug in your area
  - [ ] Finish any Should feature still unticked
- [ ] **AI vs tutor and O1-O4** (PBI-70 Measure the objectives). Read: §5 M15; §2 objectives; §17 What we measure.
  - [ ] A tutor scores 20 answers; check the AI is within 1 point on at least 80%
  - [ ] Validator pass rate (O1), transcription success and transcript accuracy (O3, O4)
  - [ ] Question quality (O2): 2-3 tutors or senior students rate 40 random questions as relevant and fair
- [ ] **Final transcription check** (PBI-70 Measure the objectives). Read: §17 What we measure.
  - [ ] Run the 20 recordings again
  - [ ] Compare with week 7

#### Testing and ops

- [ ] **Retest every fix** (PBI-68 Bug fixes and polish). Read: §16 Definition of done.
  - [ ] Retest every fixed Bug
  - [ ] Close each one in Jira
- [ ] **Review time (O6)** (PBI-70 Measure the objectives). Read: §2; §17.
  - [ ] A tutor reviews 10 vivas while being timed
- [ ] **Final browser and accessibility pass** (PBI-71 Sprint 3 release (v0.5.0, feature complete)). Read: §14 Browser support, Accessibility.
  - [ ] The browser matrix again
  - [ ] axe checks on every page
  - [ ] A fresh laptop starts the whole system with docker compose up
- [ ] **Full run on main** (PBI-71 Sprint 3 release (v0.5.0, feature complete)). Read: guide 5.4; §16.
  - [ ] All end-to-end tests against main after the merge

**Week 10 is done when:**

- [ ] All 20 Must and 19 Should features are done, tested and on dev
- [ ] Every known bug is fixed, or written down as a known limitation
- [ ] dev is merged into main as v0.5.0; after this, only Could features, fixes and documents

## Sprint 4 · Weeks 11-12 · Documents, demo and hand-in

**Sprint goal:** The report, guides and backup demo video are ready and v1.0.0 (everything done) is on main by the end of week 11; week 12 is spare for a final read-through, late fixes and submission.

### Week 11 · Could features, report and guides

**Goal:** The report, the guides and the demo video first; Could features only with the time left.

#### Team lead

- [ ] **Merge and tag v1.0.0** (PBI-74 Demo and final release (v1.0.0)). Read: guide 5.4.
  - [ ] Check 'Done at submission' line by line
  - [ ] Merge dev into main as v1.0.0
  - [ ] Show the lecturer the release and the burnup chart

#### Everyone

- [ ] **Review the documents** (PBI-73 Hand-in documents). Read: all sections.
  - [ ] Read and comment on the report
  - [ ] Read and comment on every guide

#### Frontend

- [ ] **Lecturer guide and Help links** (PBI-73 Hand-in documents). Read: §4 workflow; §13 Lecturer and tutor pages.
  - [ ] docs/lecturer-guide.md: creating a course and importing repos, choosing questions, reviewing, resetting and continuing vivas, with screenshots
  - [ ] Point the Help links at the guides
- [ ] **Could: L14 Contribution report page** (PBI-75 Team contribution report). Read: §3 C6.
  - [ ] The page with each member's share
- [ ] **Could: Unclear button and marks** (PBI-76 Unclear question marks). Read: §3 C4.
  - [ ] 'This question is unclear' in the viva
  - [ ] The marks in L9

#### Backend core

- [ ] **Final README** (PBI-73 Hand-in documents). Read: guide 1.
  - [ ] Update it with the final setup and features
- [ ] **Could: Contribution data** (PBI-75 Team contribution report). Read: §3 C6; §5 M4.
  - [ ] GET /assignments/{id}/contribution from the authorship data
- [ ] **Could, if time: Python and TypeScript fixtures** (PBI-77 Tested Python and TypeScript). Read: §3 C2; §5 M4 (Languages).
  - [ ] Fixture repos for Python and TypeScript
  - [ ] Tuned parsing, so both lose the best-effort label

#### Backend AI

- [ ] **Evaluation report** (PBI-73 Hand-in documents). Read: §2 objectives; §17 Evaluation plan.
  - [ ] Results for every objective measured
  - [ ] How each was measured
  - [ ] Pilot results, if one ran
- [ ] **Design docs match the build** (PBI-73 Hand-in documents). Read: all sections.
  - [ ] Bring docs/design up to date with what was actually built
- [ ] **Could: Store and count marks** (PBI-76 Unclear question marks). Read: §3 C4.
  - [ ] POST /questions/{id}/unclear; store and count marks per question
- [ ] **Could, if time: Speech pattern flags** (PBI-78 Speech pattern signals). Read: §3 C3; §6 Integrity signals.
  - [ ] Flag no pauses or a steady speed
- [ ] **Could, if time: Second-voice flag** (PBI-79 Second-voice detection). Read: §3 C9; §6 Integrity signals.
  - [ ] Flag answers where more than one speaker is heard

#### Testing and ops

- [ ] **Setup and deployment guide** (PBI-73 Hand-in documents). Read: §18 Environments and deployment, Configuration.
  - [ ] docs/deployment-guide.md: every environment variable explained
  - [ ] Render, Vercel, Supabase, Groq and Vertex accounts, step by step
- [ ] **Student guide** (PBI-73 Hand-in documents). Read: §6; §13 ST1-ST4.
  - [ ] docs/student-guide.md: how the viva works, the mic check and Safe Exam Browser, on one page
- [ ] **Demo and backup video** (PBI-74 Demo and final release (v1.0.0)). Read: §4 workflow; §18 Demo data.
  - [ ] Rehearse the demo on the seed data
  - [ ] Record the backup demo video

**Week 11 is done when:**

- [ ] Everything under 'Done at submission' is true: all Must and Should live, the evaluation report, README, guides, design docs and backup demo video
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

Tick a feature only when every part of it (backend, UI and tests) is merged into `dev`. The lead ticks it. Each line shows the main owner, who else builds part of it, and the planned weeks.

### Must

- [ ] **M1** Accounts and roles: Backend core, with Frontend and Testing and ops. Weeks 5, 7
- [ ] **M2** Course, assignment and team setup: Frontend. Week 5
- [ ] **M3** GitHub repository import: Backend core, with Frontend. Week 5
- [ ] **M4** Authorship map: Backend core, with Frontend. Weeks 6, 7
- [ ] **M5** Hot-spot picker: Backend core, with Backend AI. Week 6
- [ ] **M6** Grounded question generation: Backend AI. Week 5
- [ ] **M7** Line-reference validator: Backend AI. Week 6
- [ ] **M8** Question approval: Frontend, with Testing and ops. Week 6
- [ ] **M9** Consent and microphone check: Backend AI, with Frontend and Testing and ops. Week 5
- [ ] **M10** Voice viva: Backend core, with Frontend and Testing and ops. Weeks 6, 7
- [ ] **M11** Speech-to-text transcript: Backend AI, with Testing and ops. Week 6
- [ ] **M12** Follow-up questions: Backend AI. Week 6
- [ ] **M13** Answer time limits: Frontend. Week 6
- [ ] **M14** Integrity signals: Backend AI, with Backend core, Testing and ops and Frontend. Weeks 6, 7
- [ ] **M15** Rubric scoring with evidence: Backend AI. Week 6
- [ ] **M16** Lecturer review page: Frontend, with Testing and ops. Week 6
- [ ] **M17** AI provider layer: Backend AI. Week 5
- [ ] **M18** Audit log: Frontend. Week 7
- [ ] **M19** Concurrency cap and waiting room: Backend core, with Testing and ops and Frontend. Week 7
- [ ] **M20** Viva reset: Backend core, with Backend AI, Testing and ops and Frontend. Week 7

### Should

- [ ] **S1** Practice mode: Backend AI, with Frontend and Testing and ops. Week 8
- [ ] **S2** Vietnamese vivas: Testing and ops, with Backend AI and Frontend. Weeks 8, 9
- [ ] **S3** Class overview: Frontend. Week 7
- [ ] **S4** Claim shared code: Backend core, with Frontend and Testing and ops. Week 8
- [ ] **S5** Accommodations: Frontend, with Backend AI and Testing and ops. Week 7
- [ ] **S6** Reminder emails: Backend core, with Frontend. Week 9
- [ ] **S7** CSV export: Testing and ops. Week 8
- [ ] **S8** Lecturer-written questions: Frontend, with Backend AI. Week 7
- [ ] **S9** AI usage monitor: Frontend, with Backend AI. Weeks 7, 8
- [ ] **S10** GitHub login for lecturers: Backend core, with Frontend and Testing and ops. Week 9
- [ ] **S11** HTML and CSS questions: Backend core, with Backend AI. Week 9
- [ ] **S12** Lockdown browser mode: Backend core, with Testing and ops and Frontend. Week 9
- [ ] **S13** Viva slot booking: Backend core, with Frontend and Testing and ops. Week 8
- [ ] **S14** Custom rubric per assignment: Backend AI, with Frontend. Week 8
- [ ] **S15** Student data request: Testing and ops, with Frontend. Week 9
- [ ] **S16** Time per question type: Frontend. Week 8
- [ ] **S17** Show me the line: Frontend, with Backend AI and Testing and ops. Week 9
- [ ] **S18** Technical problem report: Backend core, with Frontend and Testing and ops. Week 8
- [ ] **S19** Result and appeal: Testing and ops, with Frontend. Week 9

### Could

Planned for week 11 only, after the documents. C8 (lecturer sign-up) waits until after submission; C1, C5 and C7 are not planned.

- [ ] **C2** Tested Python and TypeScript: Backend core. Week 11
- [ ] **C3** Speech pattern signals: Backend AI. Week 11
- [ ] **C4** Student feedback on questions: Frontend, with Backend AI. Week 11
- [ ] **C6** Team contribution report: Backend core, with Frontend. Week 11
- [ ] **C9** Second-voice detection: Backend AI. Week 11

