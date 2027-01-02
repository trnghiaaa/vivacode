# API design

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 12. API design

The backend exposes a JSON REST API under `/api/v1`. FastAPI publishes its OpenAPI description at `/api/v1/openapi.json`, and the frontend's TypeScript types are generated from it. Errors use one shape: `{"error": {"code": "...", "message": "..."}}`.

**Conventions for every route**

- **Auth:** a session cookie, plus an `X-CSRF-Token` header on every request that changes data ([section 15](10-quality-security-privacy.md)).
- **Times:** ISO 8601 in UTC, for example `2026-11-20T02:00:00Z`; the frontend shows Vietnam time.
- **Lists:** `?page=1&page_size=25` (maximum 100) and `?sort=field` or `?sort=-field`; responses include `items`, `total`, `page` and `page_size`.
- **Errors:** the shared error shape with these codes: `validation_error` (422, with a `fields` object naming each invalid field), `unauthenticated` (401), `not_found` (404, also used instead of 403), `conflict` (409, for example an action that does not fit the viva's current state), `viva_window_closed` (409), `seb_required` (403), `csrf_failed` (403, missing or mismatched `Origin` or `X-CSRF-Token` on a request that changes data), `rate_limited` (429), `ai_unavailable` (503), `internal_error` (500, unexpected errors, reported to Sentry). Messages are safe to show to users and never include stack traces or personal data.
- **More error codes:** `file_too_large` (413) for an audio file over 5 MB or a CSV over 1 MB.
- **Limits:** sign-in pauses for 60 seconds after 5 failures on one account; password reset allows 3 requests per email per hour; invites allow 100 emailed invites per course per hour (copying an invite link does not count). Going over returns `rate_limited`.
- **Request IDs:** every response carries an `X-Request-ID` header, also written to the logs and to Sentry, so a bug report can name the exact request.

### Auth and setup (lecturer, tutor)

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/auth/login` | Sign in; sets a secure session cookie and returns `Me` (`id`, `email`, `display_name`, `role`, `notification_prefs`) |
| POST | `/auth/logout` | Sign out; ends every session for this user on the server (on all devices) and clears the session cookie |
| GET | `/me` | Current user profile (`Me`: `id`, `email`, `display_name`, `role`, `notification_prefs`) and renews the sliding session cookie |
| POST | `/courses` | Create a course (includes data mode) |
| POST | `/courses/{id}/assignments` | Create an assignment with timing settings |
| POST | `/assignments/{id}/teams/import` | Import teams from CSV, placing students already in the course (L5). With `dry_run=true` it saves nothing and returns each row as create, join, move or no change, or its problems; with `skip_invalid=true` it saves only the valid rows |
| POST | `/courses/{id}/invites` | Create and email student invites; students who have already joined are skipped, and the response says how many were sent |
| POST | `/courses/{id}/students/import` | Import students from CSV (L3). With `dry_run=true` it saves nothing and returns each row as new, update or its problems; with `skip_invalid=true` it saves only the valid rows |
| POST | `/teams/{id}/repository` | Add repo URL, optional token, commit to assess; starts an import job and answers 202 with it. Leave `token` out to keep the saved one, or send `""` to clear it. Refused with conflict while an import is queued or running, or once a team member has started a viva |
| GET | `/jobs/{id}` | Job status and progress (polled every 2 s) |
| GET | `/repositories/{id}/authors` | Git emails found, mapped or not |
| PUT | `/repositories/{id}/authors` | Save email-to-student mapping |
| GET | `/repositories/{id}/authorship` | Authorship map per file and function (L8). With `file=<path>` it returns that file's code, each line's author and its functions |
| POST | `/courses/{id}/staff-invites` | Invite another lecturer or a tutor |
| POST | `/auth/password-reset` | Send a reset link (always answers OK, so emails can't be probed); an account with no password yet gets no email, because it joins through its invite |
| POST | `/auth/password-reset/confirm` | Set a new password from the link; uses up every open link of the account and ends all its sessions |
| GET | `/health` | Health check for Render and the uptime monitor |
| PATCH | `/courses/{id}` | Edit course settings, including data mode and retention date (only the owner can move the retention date earlier) |
| DELETE | `/courses/{id}/students/{studentId}/data` | Delete one student's data (L4), also after they were removed from the course |
| PATCH | `/assignments/{id}` | Edit assignment settings: timings, capacity, slots, exclude patterns, Safe Exam Browser |
| POST | `/invites/{id}/resend` | Resend an invite email |
| POST | `/invites/{id}/link` | A fresh single-use invite link to copy (L3); the link in the earlier email stops working |
| PUT | `/students/{id}/accommodation?assignment=` | Set extra time, a later viva deadline or text-answer mode (S5), or approve a shorter viva for low contribution (M5) |
| GET | `/assignments/{id}/seb-config` | Download the Safe Exam Browser configuration (S12) |
| GET | `/auth/github, /auth/github/callback` | GitHub login for staff (S10) |
| PATCH | `/me` | Edit display name, password and `notification_prefs` (L13, any signed-in role); a new password needs `current_password`, shares sign-in lockout, revokes older sessions and re-issues the cookie; returns `Me` |
| GET | `/courses` | The user's courses with counts (L1) |
| GET | `/courses/{id}` | Course details with assignments and progress (L2) |
| GET | `/courses/{id}/people` | Students, tutors and invite status (L3); for lecturers also `removed_students`, the students removed from the course whose data is still in it (L4) |
| POST | `/courses/{id}/members` | Add one student; tutors and lecturers join through staff invites |
| DELETE | `/courses/{id}/members/{userId}` | Remove a person from the course |
| DELETE | `/courses/{id}/data` | Delete all course data now (L4) |
| DELETE | `/courses/{id}` | Delete the course and everything in it (L4). Owner only. Refused with conflict once any student has started a viva in it |
| DELETE | `/assignments/{id}` | Delete the assignment with its teams, repositories, questions and unstarted vivas (L6). Refused with conflict once any student has started a viva |
| DELETE | `/teams/{id}` | Delete the team with its repository and its students' questions and unstarted vivas for the assignment (L7). Once any student in the assignment has started a viva, refused with conflict unless the team has no members and no repository |
| GET | `/courses/{id}/audit-log` | Audit log entries, newest first, filterable by `actor` and `type` (M18). Owner and co-owners only. Each has `at`, `actor` (null for the retention task or a deleted account), `automatic`, `type` (`question_edit`, `score_override`, `decision`, `author_mapping`, `viva_reset`, `viva_change`, `people_change`, `review_mark`, `course_data` or `other`) and a `summary` the server writes, never with transcripts, code, question text or notes. Also returns `people`, everyone with an entry, for the person filter |
| GET | `/assignments/{id}` | Assignment details, settings, the team pipeline (L5) and where each student's questions stand: waiting, generating, needing approval or approved, with how many are selected (L9) |
| GET | `/assignments/{id}/timing-estimate` | Viva length, slot length, grace period and suggested cap for given timings (L6 live estimate) |
| POST | `/assignments/{id}/teams` | Add one team |
| GET | `/teams/{id}` | One team for Team and repo setup (L7): members, students not yet in a team, the other teams, the repository (never its token), the latest import job, and whether questions are generated or a viva has started |
| POST | `/teams/{id}/members` | Add a student to a team |
| DELETE | `/teams/{id}/members/{userId}` | Remove a student from a team |
| POST | `/teams/{id}/members/{userId}/move` | Move a student to another team, with their Git emails, before questions are generated (M2) |
| POST | `/auth/signup, /auth/signup/confirm` | Lecturer sign-up with a university email address, confirmed by an email link (C8) |
| GET | `/repositories/{id}` | The repository (never its token) with its team, status (pending, importing, analysed, failed) and the last import's error |
| GET | `/repositories/{id}/hotspots` | Hot spots per student with their signals (L8) |
| GET | `/repositories/{id}/flags` | Analysis flags: commit mismatches, late pushes, instruction-like comments, low contribution |
| PATCH, DELETE | `/slots/{id}` | Move or cancel a slot; booked students are emailed and can rebook first (S13) |
| GET | `/invites/{token}` | The invite's course, inviter and email for P2, and whether the email already has an account; or that it has expired or been used, without the email |
| POST | `/jobs/{id}/retry` | Retry a failed job (up to 3 times); creates and returns a new queued job. Import retries are lecturer-only |
| POST | `/assignments/{id}/slots` | Create the slots from the slot settings (S13) |
| POST | `/courses/{id}/transfer-ownership` | Make a co-owner the course owner (L4) |

### Questions (lecturer, tutor)

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/assignments/{id}/questions/generate` | Generate questions for all students; starts a job |
| GET | `/students/{id}/questions?assignment=` | One student's question pool with code |
| PATCH | `/questions/{id}` | Edit text, select, unselect or drop; edits re-run the validator |
| POST | `/questions/{id}/regenerate` | Replace one question |
| POST | `/students/{id}/questions/selection?assignment=` | Auto-select 8 that fit the mix, or approve the current selection |
| POST | `/assignments/{id}/vivas/open` | Open vivas for all or selected students; sends the "vivas are open" email |
| POST | `/students/{id}/questions/top-up` | Generate extra questions after a reset (M20); starts a job |
| POST | `/claims/{id}/decision` | Approve or reject a shared-code claim (S4) |
| POST | `/students/{id}/questions?assignment=` | Add a question by hand (S8); validated like any other: one that fails is refused with `validation_error` and not saved. Refused with `conflict` while the student's viva is open, while their questions are being generated, or when their team has no analysed repository |
| GET | `/repositories/{id}/claims` | Shared-code claims waiting for a decision (L8) |
| POST | `/students/{id}/questions/regenerate?assignment=` | Regenerate a student's whole pool (L9); starts a job |

### Viva (student)

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/invites/{token}/accept` | Join a course: set a name and password, or, if the account already exists, enter its password to sign in and join |
| GET | `/vivas/current?assignment=` | The student's session and its state |
| GET | `/vivas/{id}` | The student's own viva by id, for the pages from Consent to Submitted (ST2 to ST5): its state, the assignment and course, who reviews it, whether Vertex AI is on, the retention date, the consent text version, the mic check (its sentence, tries left, last transcript and whether it was confirmed), and the timings for the start screen. Never scores or flags |
| POST | `/vivas/{id}/consent` | Record consent to the consent text version shown (`consent_at`, `consent_version`). Refused with conflict when that version is out of date, and with `viva_window_closed` outside the viva window; repeating it is safe |
| POST | `/vivas/{id}/mic-check` | Upload a test clip; returns its transcript and the tries left (3 in all). A try that fails (`ai_unavailable`, `file_too_large`, `validation_error`) is not counted; the clip is never stored |
| POST | `/vivas/{id}/mic-check/confirm` | The student confirms the latest transcript looks right (no body) (ST3); the viva can then start |
| GET | `/vivas/{id}/next` | The next question or follow-up, with its server deadline and seconds left; after a reload, the same question with only the remaining time. Refused with `viva_window_closed` after the grace period; `ai_unavailable` while the follow-up decision can't be reached (the viva waits between questions and uses no time) |
| POST | `/vivas/{id}/answers` | Upload an answer's audio (multipart) with speech start, pauses (`pauses_ms` JSON number list), the clicked line (S17), and optional `recorded_at`; accepted until the turn's server deadline, or later for `saved_before_reload` clips with `recorded_at` before the deadline. Refused with `viva_window_closed` after the grace period |
| POST | `/vivas/{id}/events` | Batch of browser integrity events (`tab_hidden`, `tab_visible`, `blur`, `focus`, `fullscreen_exit`); `reload` is accepted and ignored because `/attach` counts reloads |
| POST | `/vivas/{id}/finish` | Submit; starts scoring. Refused with conflict until every approved question has been served and answered (or closed as no answer), and with `viva_window_closed` after the grace period |
| GET | `/vivas/{id}/queue` | Place in the waiting queue and estimated wait (`{position, estimated_wait_seconds}`; `position` is `0` once promoted to `question_shown`) (M19) |
| GET | `/assignments/{id}/slots` | Available viva slots (S13) |
| POST | `/slots/{id}/book` | Book or change a slot (S13) |
| GET | `/me/data-export` | Download own recordings and transcripts as a zip (S15) |
| POST | `/claims` | Claim lines written while pair programming (S4) |
| POST | `/practice` | Start a practice viva on the sample repo (S1) |
| POST | `/vivas/{id}/survey` | Submit the pilot fairness survey |
| GET | `/me/vivas` | Student home: each assignment's viva, window, status, slot and timings (ST1) |
| POST | `/vivas/{id}/start` | The Start viva click: records `mode` (`voice`/`text`) and `started_at`, locks assignment timings on the first start, starts immediately (`question_shown`) or joins the FIFO waiting queue (`waiting`) when the concurrency cap is full, and returns `{id, state, mode, started_at}`; repeating it while `waiting` keeps the same position (M19) |
| POST | `/vivas/{id}/decline-consent` | Student does not consent; emails the course lecturers. Repeating it is safe, and the student can still consent later while the window is open |
| POST | `/vivas/{id}/attach` | Make this tab the active one; returns `{tab_token}` (stored hashed) and closes any older tab (M14). Re-attaching during an active turn, once question 1 has been served, counts an interruption (deduplicated within 5 seconds for network retries) and pauses the viva on the 4th; attaching while `paused` issues a token without counting an interruption so `/next` can return `state: "paused"` |
| POST | `/vivas/{id}/technical-problem` | Report a technical problem (`204 No Content`, S18): pauses a running viva and emails the owner and co-owners; safe to repeat while paused |
| GET | `/vivas/{id}/result` | The student's own result once a decision is recorded (S19): `{decision, decided_at, appeal}`, where `appeal` is null or `{text, sent_at, reply, replied_at}`. Never the staff note, scores, flags or a staff name. Without a decision to show, or once the attempt was reset: `conflict`, with the same message every time |
| POST | `/vivas/{id}/appeal` | Send the one appeal note of an attempt, `{text}` of 10 to 1,000 characters, once there is a decision (S19); emails the owner and co-owners, and returns the result. A second note, or one without a decision to show, gets `conflict` |
| POST | `/questions/{id}/unclear` | Mark a question as unclear during a viva (C4) |

### Review (lecturer, tutor)

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/assignments/{id}/vivas` | Every student's latest viva, one row each (including students whose viva isn't open yet), with status, flag counts and decision, plus the live counts. The whole class in one response, not paged: vivas with a review flag first, then the rest; in each group latest start first, not started last, ties by student name (S3). L10 filters and re-sorts in the browser |
| GET | `/vivas/{id}/review` | Transcript, audio links, code, scores, flags, timeline, technical problem reports |
| GET | `/turns/{id}/audio` | An answer's audio: redirects (307) to a signed link that works for 5 minutes; in local development, sends the file itself |
| POST | `/vivas/{id}/scores` | Human score override with a required note, once the viva is submitted; sends the `id` of the score it was based on (returned by the review), and an outdated one gets conflict |
| POST | `/vivas/{id}/decision` | Record or change the decision; sends the version it was based on (the number of decisions saved so far, returned by the review), and an outdated one gets conflict |
| GET | `/assignments/{id}/export.csv` | The whole class as a CSV file, one row per student per attempt (S7); never cached |
| GET | `/admin/llm-usage` | Lecturers only (S9): today's requests, tokens, audio and errors, in total and per model against its daily limits with the reset time; the models at 80% or more; requests per provider per day for 14 days; and the 10 latest errors, each as a kind and a task. Never a course, a student or an error text |
| POST | `/vivas/{id}/reset` | Lecturer or tutor resets a viva with `{type, note, closes_at?}` (`technical` or `second_chance`, required note up to 500 chars, optional future `closes_at`; defaults to the latest of the assignment's closing date (or the student's extension), the reset attempt's own closing date, and now + 48 hours; when the new attempt stays `not_open` for question approval, that 48-hour minimum starts when a lecturer opens it, and a chosen `closes_at` that has passed by then gives way to this default). Closes the old attempt as read-only `reset`, frees any concurrency slot, unselects seen questions, writes an audit row, and returns `{id, attempt, closes_at, needs_questions}`. Opens the new attempt immediately (`ready`, emailing "Viva reopened") only when already-approved unseen questions satisfy the gate; otherwise leaves it `not_open` with `needs_questions: true`. Refused with `conflict` when the student is no longer in the course or a team, or while a `score` job is queued or running (M20) |
| PATCH | `/turns/{id}` | Mark a transcript "not accurate" |
| PATCH | `/flags/{id}` | Mark a flag "not useful", or clear the mark. A marked flag stays listed on L11 but is left out of the flag counts on L10 and L11 (the mark is also used in the evaluation) |
| POST | `/vivas/{id}/continue` | Lecturer or tutor continues a paused viva (`204 No Content`): moves `paused` to `interrupted` (open turn; shifts its deadline by the paused time, and the student's first `/attach` afterwards adds the time until they were back, both up to the grace deadline) or `deciding` (all served prompts answered), resets `interruptions` to 0, keeps the active tab token, and writes an audit row ([section 10](06-viva-state-machine.md), M14, S18) |
| POST | `/appeals/{id}/reply` | Any lecturer or tutor of the course replies to an appeal once, `{reply}` of up to 1,000 characters (S19). A second reply, or one to an attempt that was reset, gets `conflict`. No email is sent |
| GET | `/assignments/{id}/contribution` | Each member's share of code across the project (C6) |

### Internal

| Method | Path | Purpose |
| --- | --- | --- |
| POST | `/internal/tick` | Runs the scheduled tasks; called by a GitHub Actions cron job with the `CRON_SECRET` header ([section 18](12-deployment.md)) |

The Safe Exam Browser header check (S12) is not a route: it runs on every viva route when the assignment requires SEB.

Every route checks the user's role and course membership. A student can only reach their own session; trying another session's ID returns 404, not 403, so IDs cannot be probed.

Live viva routes (`/vivas/{id}/start`, `/queue`, `/next`, `/answers`, `/events`, `/technical-problem`, `/finish`) require the tab token from `POST /vivas/{id}/attach` in an `X-Viva-Tab` header. A missing or stale token returns `409 conflict` (after the 404 ownership check); a stale token on a started viva also logs a server `second_tab` event (at most one per session per minute), except when the token was replaced while `/next` waited for the follow-up AI (usually a refresh), so only one tab can run the viva.
