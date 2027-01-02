# Non-functional requirements, security, privacy and fairness

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 14. Non-functional requirements

| Quality | Requirement | How we check it |
| --- | --- | --- |
| Performance | Next question shown within 3 s after the transcript; transcript within 5 s; page loads under 2 s on a normal connection | Timing logs; Lighthouse |
| Analysis speed | 50,000-line repo analysed in under 5 minutes | Timed import job on a test repo |
| Reliability | A viva survives a page refresh, closed tab or lost connection, and resumes at the same question with only the time left on the server's deadline | E2E test that reloads mid-viva |
| Audio safety | An answer's audio is kept in the browser until the server confirms the upload; failed uploads retry 3 times | E2E test with the network cut |
| Browser support | Latest Chrome, Edge and Firefox on desktop; Safari best effort | Manual test matrix in week 9 |
| Security | Role checks on every route; secure HTTP-only cookies; GitHub tokens encrypted at rest; secrets only in environment variables | Automated role tests; secret scanner in pre-commit and CI |
| Privacy | Names and emails never sent to AI; audio and transcripts deleted on the course retention date | Prompt tests; deletion job test |
| Accessibility | WCAG 2.1 AA contrast; full keyboard use; question always shown as text; captions of the student's own transcript | axe checks in Playwright |
| Maintainability | 80%+ test coverage on analysis, validator and viva state machine code; linting enforced in CI | pytest-cov report; CI |
| Portability | Whole system starts locally with `docker compose up` | Fresh-laptop test at each end-of-week check |
| Observability | Errors reported to Sentry; every AI call logged with tokens and latency; every request has an ID in the logs and the X-Request-ID header | Sentry dashboard; S9 monitor |
| Cost | No paid service required | Provider dashboards |
| Concurrency | 4 vivas at once with no AI errors shown to students; anyone beyond the cap waits in a queue | Load test with 20 simulated students |
| Time zones | All times stored in UTC and shown in Vietnam time (Asia/Ho_Chi_Minh); deadlines and viva windows checked on the server | Unit tests at the edges of each window |
| Recoverability | Nightly database backup, last 7 kept; a restore tested in week 8 | Restore drill into a scratch database |
| Capacity | One course at a time of up to 200 students and 50 teams. The 1 GB free storage holds about 350 standard vivas of audio, so it covers the pilot but not 5 years of courses; a real rollout needs paid or university storage. The 500 MB free database holds everything else | Seed a 200-student course; S9 monitor and the Supabase dashboard |

## 15. Security, privacy and fairness

Voice recordings and student code are personal data, so privacy is designed in rather than added later. We design with Vietnam's Personal Data Protection Law (in force since 1 January 2026) in mind, and confirm with the lecturer whether the pilot needs ethics approval.

### Data we collect and why

| Data | Why we need it | Who sees it | Sent to | Kept until |
| --- | --- | --- | --- | --- |
| Name, email, student ID | Accounts and invites | Lecturer, tutors | Resend (email only) | Not deleted automatically: the account and the course membership stay after the retention date ([section 20](13-risks-and-open-questions.md)) |
| Repository code | Authorship and questions | Lecturer, tutors | Groq | Course retention date (stored in `RepositoryFile`; temp clones deleted right after analysis) |
| Answer audio | Transcription and lecturer review | Lecturer, tutors | Groq Whisper | Course retention date |
| Transcripts, scores, flags | Review and decision | Lecturer, tutors | Groq (scoring) | Course retention date |
| Focus and timing events | Integrity flags | Lecturer, tutors | Nobody | Course retention date |
| Appeal notes and survey answers | Appeals (S19) and the fairness survey | Lecturer, tutors | Nobody | Course retention date |

**Other services that store or see data**

- **Supabase:** stores the database and the audio files, so it holds all of the data above.
- **Render and Vercel:** run the backend and frontend. Requests pass through them, and only short-lived logs are kept.
- **Sentry:** receives error reports. Sending personal data is switched off at the source (sentry-sdk 3's `data_collection`, which replaced `send_default_pii=False`: no user info, cookies, request bodies, query strings, stack-frame variables, database query values or AI inputs and outputs, and only a short allowlist of headers), and a filter removes names, emails, transcripts and code from messages before a report leaves the app (`backend/src/vivacode/monitoring.py`).
- **Resend:** receives each recipient's email address and the email text.
- **UptimeRobot:** only calls the health URL and sees no personal data.

### Consent

- Before the viva, the student sees a plain-language page: what is recorded (voice, transcript, timings, tab focus), which AI service processes it (Groq), who reviews it, and when it is deleted.
- The viva cannot start without the student ticking consent. Consent time and the text version shown are stored.
- Students who do not consent are listed for the lecturer, who arranges a normal in-person viva instead.
- The practice viva (S1) shows a short notice before it starts, because its audio is transcribed by Groq and then deleted.

### Privacy controls

- Names, emails and Git author details are removed from everything sent to an AI provider; prompts say "the author".
- A secret scanner removes API keys, passwords and tokens found in student code before it is sent to an AI provider.
- Groq Zero Data Retention is switched on for the production account.
- Audio is stored privately and played only through short-lived signed links (5 minutes).
- On the course's retention date a scheduled job deletes all course data; the owner can also still delete all course data early on purpose from Course settings (L4). This removes every viva with its turns (transcripts), decisions, appeal and answer audio, every question, and the stored repository analysis: `RepositoryFile` snapshots, `FunctionUnit` with its `Authorship` and `HotSpot` rows, `AnalysisFlag` and `GitAlias` rows. Each repository keeps its settings (URL, commit choice, exclude patterns) and goes back to `pending`. Question generation jobs are deleted and `vivas_opened_at` is cleared, so the lecturer can import and generate again; the timing stays locked (`settings_locked_at`). The course, its members, invites, assignments, teams, accommodations, the audit log and the email log stay.
- The owner or a co-owner can delete one student's data on request. This removes that student's vivas (with turns, decisions, appeals and audio), questions, `Authorship`, `HotSpot` and `AnalysisFlag` rows, and their `GitAlias` mappings. The team's shared `RepositoryFile` and `FunctionUnit` rows stay, and the student stays in the course and their team. It also works for a student who was removed from the course, for as long as any of these rows are left.
- Deletes wait for an answer being uploaded, and stop imports and question generation that would save the data again.
- A course, an assignment or a team can be deleted only under the rules in M2, so these deletes never remove a started viva.
- Temporary Git clones are deleted immediately after the import job finishes, so no clone is kept to delete later.
- Real student data never goes to Gemini's free tier.
- **Privacy notice:** a public page (P4) holds the full privacy text, linked from every invite, the consent page and the footer.
- **Student data requests (S15):** a student can download their own recordings and transcripts; deletion requests go to the lecturer, who uses Course settings (L4).
- **Backups expire too:** backups are kept for 7 days in a private repo, so database data deleted on the retention date, or on request, is gone from every backup within 7 days. Answer audio is stored in Supabase Storage and is not included in the nightly database backup.

### Security controls

- Passwords hashed with Argon2; session cookies are HTTP-only, Secure and SameSite. `COOKIE_SECURE=false` drops Secure only for local HTTP testing in Safari; it stays `true` everywhere else ([section 18](12-deployment.md)).
- Role and course membership checked on every API route, with automated tests.
- GitHub tokens are read-only, encrypted at rest and never shown again after saving.
- Repositories are cloned into a temporary folder, never executed, and deleted immediately after analysis. We only read files and Git history; analysed source snapshots and per-line blame emails are persisted in PostgreSQL (`RepositoryFile`) so authorship maps work without re-cloning and cascade-delete with the course or on retention expiry.
- Upload limits: audio files up to 5 MB, of audio types only.
- Rate limiting on sign-in, password reset and invite routes ([section 12](08-api.md)).
- Dependabot alerts on vulnerable libraries.
- Sessions expire after 8 hours without activity, which is longer than any viva plus its grace period; signing out ends every session for that user on the server.
- Passwords must be at least 10 characters and are checked against a list of common passwords.
- **One site for the browser:** the frontend calls `/api/...` on its own domain, and Next.js forwards those requests to the backend on Render. Session cookies stay first-party with `SameSite=Lax`, so no cross-site cookie settings are needed.
- **CSRF protection:** every request that changes data carries a CSRF token that must match a separate cookie (double-submit pattern), and the backend also checks the `Origin` header. This stops other websites from sending requests as a signed-in user.
- **CORS:** the backend accepts browser requests only from the frontend's own domain.
- **No public sign-up:** lecturer and tutor accounts exist only through the setup script or an invite (M1). If C8 is built, lecturers can also sign up with a university email address, and still see only the courses they create or are invited to.
- **Database access:** only the backend and the nightly backup job connect to the production database, with `DATABASE_URL` kept in Render and in the Actions secrets of the private backup repo. The owner of the team's Supabase account can also open it from the Supabase dashboard. Staff see data only through the app's role checks. The audit log is insert-only in the code: no route edits a row, and rows are deleted only together with a course in which no viva has ever started (M2), but the database itself does not enforce it.
- **Encryption at rest:** Supabase encrypts all customer data at rest with AES-256 and in transit with TLS ([Supabase Security](https://supabase.com/security)). Direct database connections only have to use SSL when [SSL enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement) is turned on in the project. Our nightly backups are encrypted separately ([section 18](12-deployment.md)).

### Fairness

- The AI never sets a grade. The lecturer decides, can override any score, and sees the evidence for every AI score.
- Every student gets the same question mix, timings and follow-up limits; accommodations and lecturer-approved shorter vivas (M5) are recorded and visible.
- Questions are about code the student owns (60% or more of the lines), and, if S4 is built later, students can claim pair-programmed code (S4 is not planned for this version).
- Integrity signals are flags with reasons, never penalties.
- Students practise first (S1), so the format is not a surprise.
- Vietnamese vivas (S2) help students less confident in English.
- Accents and speech differences can lower transcript accuracy. The lecturer can always play the original audio, and transcript errors must never lower a score on their own.
