# Data model

> Part of the VivaCode project design docs. Start at the [index](README.md). Section numbers match the original design document.

## 11. Data model

All data lives in PostgreSQL, except audio files, which live in object storage and are referenced by key. Every table has `id` (UUID), `created_at` and `updated_at`. The table below gives each table's key fields; the column reference after it lists every column with its type, nullability, default and delete rule.

| Table | Key fields | Notes |
| --- | --- | --- |
| `User` | email, password_hash, role (lecturer, tutor, student), display_name, notification_prefs (JSON), github_login (S10) | One row per person |
| `Course` | name, code, term, owner_id, data_mode (demo, real), retention_until | `data_mode` drives AI routing ([section 9](05-ai-design.md)) |
| `CourseMember` | course_id, user_id, role | Tutors and students per course |
| `Assignment` | course_id, title, deadline, viva_opens_at, viva_closes_at, vivas_opened_at, settings (JSON: thinking time (10 s by default), answer limit (90 s by default), follow-up limits, per-type timings (S16), concurrency cap, slot settings, exclude patterns, language, Safe Exam Browser, rubric) | Timing defaults per assignment |
| `Team` | assignment_id, name |  |
| `TeamMember` | team_id, user_id |  |
| `GitAlias` | user_id (empty when ignored), team_id, git_email, git_name, ignored (bool) | Several per student |
| `Invite` | email, course_id, role (student, tutor, lecturer), token_hash, expires_at, used_at | Single-use invites for students and staff |
| `Repository` | team_id, url, access_token_encrypted, commit_sha, template_commit_sha, analysed_at, status, error | One per team |
| `RepositoryFile` | repository_id, file_path, language, best_effort, skip_reason, line_count, content, line_emails (JSON) | Analysed file snapshots and skipped-file metadata |
| `Job` | type (import, generate, top_up, score, export), target_id, status (queued, running, done, failed), progress, current_step, log, error, attempts | Background work, polled by the frontend |
| `FunctionUnit` | repository_id, file_path, language, kind (function, block, notebook_cell), best_effort (bool), name, start_line, end_line, complexity (empty where lizard has no support), churn | One per parsed function |
| `Authorship` | function_id, user_id, lines, share, claimed (bool) | Owner shares per function |
| `HotSpot` | function_id, user_id, score, signals (JSON), late_commit (bool) | Chosen functions per student |
| `Question` | user_id, assignment_id, hotspot_id, text, type (explain, why, what_if, trace), difficulty (easy, medium, hard), file_path, start_line, end_line, snippet, expected_points (JSON), source (ai, manual), status (pool, selected, dropped), approved_at, first_shown_at (locks edits, M8), show_line (bool, S17), prompt_version, validation_log |  |
| `Accommodation` | user_id, assignment_id, extra_time_pct, extended_until (later viva deadline), text_mode (bool), short_viva_questions (number, for M5), note | S5 |
| `VivaSession` | user_id, assignment_id, state, current_question, consent_at, mic check result (tries, transcript, confirmed_at), started_at, finished_at, mode (voice, text), seb_used (bool), is_practice, consent_version, attempt, reset_type (technical, second_chance), reset_reason, deadline_override, queue_position, interruptions, interrupted_at, active_tab_token, paused_reason (interruptions, technical_problem) | State machine in [section 10](06-viva-state-machine.md) |
| `Turn` | session_id, question_id, kind (question, follow_up, answer), text, audio_key, audio_seconds, shown_at, answer_deadline (server clock), speech_start_ms, longest_pause_ms, clicked_line and click_ms (S17), speakers (C9), transcript_marked_inaccurate (bool), started_at | One row per spoken line |
| `IntegrityEvent` | session_id, turn_id, type (tab_hidden, tab_visible, blur, focus, fullscreen_exit, second_tab, reload, slow_start, long_pause, no_answer, line_miss, short_answer, silent_audio, second_voice, injection, sharing_stopped, technical_problem), at, detail | Raw events from the browser and backend |
| `Score` | session_id, question_id, criterion, value, evidence_quote, confidence, source (ai, human), note (required for human overrides) | Human overrides are new rows, never edits |
| `Flag` | session_id, type, reason, severity, turn_id, marked_not_useful (bool) | Shown on the review page |
| `Decision` | session_id, reviewer_id, outcome (accept, needs_follow_up, concern), note, decided_at | The latest row is the current decision; a change adds a row, never an edit |
| `Appeal` | session_id, text, sent_at, reply, replied_by, replied_at | S19; one per session, sent after the decision |
| `LLMCall` | task, provider, model, prompt_version, tokens_in, tokens_out, latency_ms, ok, error, session_id | Usage monitor and debugging |
| `AuditLog` | actor_id, entity, entity_id, action, before (JSON), after (JSON), at | Insert-only |
| `VivaSlot` | assignment_id, starts_at, ends_at, capacity | S13; times stored in UTC |
| `SlotBooking` | slot_id, user_id, booked_at | One booking per student per assignment |
| `CommitCheck` | repository_id, commit_sha, author_email, committer_email, committed_at, github_author_login, pr_author_login, pusher_login, pushed_at, squash_merge, verified_github_web, github_merge, mismatch | Authorship integrity flags (M4) |
| `ClaimRequest` | user_id, repository_id, file_path, start_line, end_line, reason, status (pending, approved, rejected), reviewed_by | Shared-code claims (S4) |
| `SurveyResponse` | session_id, answers (JSON), comment, submitted_at | Pilot fairness survey (O7) |
| `PasswordResetToken` | user_id, token_hash, expires_at, used_at | Reset password (P3); expires after 1 hour |
| `EmailLog` | to_email, template, related_id, sent_at, status | Every email sent ([section 5](02-features.md)) |
| `AnalysisFlag` | repository_id, user_id, type (commit_mismatch, late_push, instruction_comment, low_contribution), file_path, line, detail, source (analysis, question_generation) | Flags raised before the viva, shown on L8 and L9 |

Relationships in short: a course has assignments; an assignment has teams; a team has members and one repository; a repository has functions with authorship. A student has hot spots, questions and, for each assignment, one viva session per attempt (a new attempt only after a reset). A session has turns, events, scores, flags, one decision and at most one appeal.

The diagrams split the 32 tables into three areas. Tables that appear in more than one area (`User`, `Assignment`, `Team`, `Question`) are the same table each time.

**Courses, people and teams**

```mermaid
erDiagram
    User ||--o{ Course : "owns"
    User ||--o{ PasswordResetToken : "resets with"
    User ||--o{ AuditLog : "acts in"
    Course ||--o{ Invite : "sends"
    Course ||--o{ CourseMember : "has"
    User ||--o{ CourseMember : "joins as"
    Course ||--o{ Assignment : "has"
    Assignment ||--o{ Team : "has"
    Team ||--o{ TeamMember : "has"
    User ||--o{ TeamMember : "is"
    Assignment ||--o{ Accommodation : "grants"
    User ||--o{ Accommodation : "receives"
    Assignment ||--o{ VivaSlot : "offers"
    VivaSlot ||--o{ SlotBooking : "holds"
    User ||--o{ SlotBooking : "books"
```

**Repository analysis and questions**

```mermaid
erDiagram
    Team ||--o| Repository : "submits"
    Team ||--o{ GitAlias : "maps"
    User |o--o{ GitAlias : "commits as"
    Repository ||--o{ CommitCheck : "checked by"
    Repository ||--o{ AnalysisFlag : "raises"
    Repository ||--o{ ClaimRequest : "receives"
    Repository ||--o{ RepositoryFile : "stores"
    Repository ||--o{ FunctionUnit : "contains"
    FunctionUnit ||--o{ Authorship : "split into"
    FunctionUnit ||--o{ HotSpot : "picked as"
    User ||--o{ Authorship : "owns lines"
    User ||--o{ HotSpot : "asked about"
    User ||--o{ AnalysisFlag : "flagged in"
    User ||--o{ ClaimRequest : "makes"
    HotSpot |o--o{ Question : "inspires"
    User ||--o{ Question : "answers"
    Assignment ||--o{ Question : "has"
```

**Vivas and operations**

```mermaid
erDiagram
    User ||--o{ VivaSession : "takes"
    Assignment ||--o{ VivaSession : "has"
    VivaSession ||--o{ Turn : "has"
    Question |o--o{ Turn : "asked in"
    VivaSession ||--o{ IntegrityEvent : "logs"
    Turn |o--o{ IntegrityEvent : "during"
    VivaSession ||--o{ Score : "gets"
    Question ||--o{ Score : "scored on"
    VivaSession ||--o{ Flag : "raises"
    Turn |o--o{ Flag : "at"
    VivaSession ||--o| Decision : "ends in"
    User ||--o{ Decision : "reviews"
    VivaSession ||--o| SurveyResponse : "gets"
    VivaSession ||--o| Appeal : "may get"
    VivaSession |o--o{ LLMCall : "makes"
    Job {
        uuid target_id "any record"
    }
    EmailLog {
        uuid related_id "any record"
    }
```

*Every table hangs off a course, and each viva session gathers its own records. `Job` and `EmailLog` point at any record through `target_id` and `related_id`, so they have no fixed links.*

**Column conventions and rules**

- IDs are UUIDs; times are `timestamptz` stored in UTC; JSON fields are `jsonb`; booleans default to false.
- Fixed value lists (role, status, type, state) are text columns with a check constraint, so a new value is one migration.
- Unique: `User.email`; `Invite.token_hash`; one `Repository` per team; one `RepositoryFile` per (repository, file_path); one `GitAlias` per (team, git_email); one `SlotBooking` per (student, assignment); one `VivaSession` per (student, assignment, attempt).
- Indexes on every foreign key, plus `VivaSession(assignment_id, state)` for the vivas list and queue, and `LLMCall(provider, created_at)` for the usage monitor.
- Deletes cascade from Course down. Retention-date deletion removes vivas, audio, questions and repository analysis; the course, its people and the audit log stay. `AuditLog` keeps only IDs and short labels, never transcripts or code. Deleting a course also deletes its audit log, which is allowed only if no viva has ever started in it (M2).

### Column reference

Every column of every table. The rules above still apply, and three columns that every table has are not repeated below:

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `id` | uuid | no | `gen_random_uuid()` | Primary key |
| `created_at` | timestamptz | no | `now()` | Set once on insert |
| `updated_at` | timestamptz | no | `now()` | Set on every update by SQLAlchemy |

How to read the tables:

- **Type** is the PostgreSQL type. `text` has no length limit in the database; length limits live in the Pydantic models, so changing one needs no migration.
- **Null** "yes" means the column may be empty, and the Notes say when.
- **FK** names the table a column points to, and **on delete** says what happens when that row is deleted: `cascade` deletes this row too, `set null` empties the column, `restrict` blocks the delete.
- **Check** lists the allowed values or range, enforced by a check constraint.
- Emails are stored in lower case, so uniqueness and matching ignore case.

#### People and sign-in

**`User`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `email` | text | no |  | Unique. Lower case |
| `password_hash` | text | yes |  | Argon2 hash. Empty only for a staff account that signs in with GitHub alone (S10) |
| `role` | text | no |  | Check: `lecturer`, `tutor`, `student`. The account's main role; per-course roles live in `CourseMember` |
| `display_name` | text | no |  | 1–100 characters |
| `notification_prefs` | jsonb | no | `{}` | Shape in "JSON shapes" below |
| `github_login` | text | yes |  | Unique when set. Staff only (S10) |
| `email_verified_at` | timestamptz | yes |  | Set when a lecturer confirms the sign-up link (C8); invited users are verified by accepting the invite |
| `failed_logins` | smallint | no | 0 | Reset to 0 on a successful sign-in |
| `locked_until` | timestamptz | yes |  | Set for 60 seconds after 5 failed sign-ins (P1) |
| `last_login_at` | timestamptz | yes |  |  |
| `session_version` | integer | no | 0 | Incremented on sign-out, password change and password reset, to revoke existing session JWTs |

**`Invite`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `course_id` | uuid | no |  | FK `Course`, on delete cascade |
| `email` | text | no |  | Lower case |
| `role` | text | no |  | Check: `student`, `tutor`, `lecturer` |
| `token_hash` | text | no |  | Unique. SHA-256 of the token in the link; the token itself is never stored |
| `invited_by` | uuid | yes |  | FK `User`, on delete set null |
| `expires_at` | timestamptz | no |  | 14 days after sending; a resend sets a new token and date |
| `used_at` | timestamptz | yes |  | Set when accepted; a used invite cannot be used again |
| `accepted_user_id` | uuid | yes |  | FK `User`, on delete set null. The account that accepted it (new or existing) |

**`PasswordResetToken`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `token_hash` | text | no |  | Unique. SHA-256 of the token in the link |
| `expires_at` | timestamptz | no |  | 1 hour after creation |
| `used_at` | timestamptz | yes |  | Set when the new password is saved |

#### Courses, assignments and teams

**`Course`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `name` | text | no |  | 1–200 characters |
| `code` | text | no |  | 1–50 characters, for example `ISYS2101`. Typed to confirm deletes (L4) |
| `term` | text | no |  | 1–50 characters, for example `2026B` |
| `owner_id` | uuid | no |  | FK `User`, on delete restrict. Ownership moves to a co-owner before the owner's account can go |
| `data_mode` | text | no | `demo` | Check: `demo`, `real`. Drives AI routing ([section 9](05-ai-design.md)) |
| `retention_until` | date | no |  | Audio, transcripts and stored analysis are deleted on this date. Defaults to 5 years after the course is created (existing courses keep their date, because students were shown it when they consented). A new retention date must be after today (Vietnam time); only the owner can move it earlier |

**`CourseMember`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `course_id` | uuid | no |  | FK `Course`, on delete cascade |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `role` | text | no |  | Check: `lecturer`, `tutor`, `student`. A `lecturer` member is a co-owner |
| `student_number` | text | yes |  | University student ID, 1–50 characters, shown on L3 and in the CSV export. Students only |

Unique: (`course_id`, `user_id`).

**`Assignment`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `course_id` | uuid | no |  | FK `Course`, on delete cascade |
| `title` | text | no |  | 1–200 characters |
| `deadline` | timestamptz | no |  | Code deadline; the commit picker defaults to the last commit before it |
| `viva_opens_at` | timestamptz | no |  | Check: before `viva_closes_at` |
| `viva_closes_at` | timestamptz | no |  | Started vivas may run on for the grace period |
| `vivas_opened_at` | timestamptz | yes |  | Set when the lecturer presses Open vivas; sends the "Vivas are open" email |
| `settings` | jsonb | no | defaults below | Timings, limits, slots, rubric and more. Shape in "JSON shapes" below |
| `settings_locked_at` | timestamptz | yes |  | Set when the first student starts a viva; timing changes are refused after it. Never cleared, because the delete rules in M2 rely on it |

**`Team`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `assignment_id` | uuid | no |  | FK `Assignment`, on delete cascade |
| `name` | text | no |  | 1–100 characters |

Unique: (`assignment_id`, `name`).

**`TeamMember`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `team_id` | uuid | no |  | FK `Team`, on delete cascade |
| `assignment_id` | uuid | no |  | FK `Assignment`, on delete cascade. Copied from the team, so the unique rule below can work |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |

Unique: (`assignment_id`, `user_id`), so a student is in one team per assignment. Moving a student (M2) updates `team_id`.

**`Accommodation`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `assignment_id` | uuid | no |  | FK `Assignment`, on delete cascade |
| `extra_time_pct` | smallint | no | 0 | Check: 0–100. Applied to answer and thinking times and to the flag thresholds |
| `extended_until` | timestamptz | yes |  | A later viva close time for this student only |
| `text_mode` | boolean | no | false | Text answers instead of voice (S5) |
| `short_viva_questions` | smallint | yes |  | Check: 3–7. Set when the lecturer approves a shorter viva for low contribution (M5) |
| `note` | text | yes |  | Reason, visible to staff only |

Unique: (`user_id`, `assignment_id`).

**`VivaSlot`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `assignment_id` | uuid | no |  | FK `Assignment`, on delete cascade |
| `starts_at` | timestamptz | no |  |  |
| `ends_at` | timestamptz | no |  | Check: after `starts_at` |
| `capacity` | smallint | no |  | Check: 1–50. Defaults to the concurrency cap when slots are generated |
| `cancelled_at` | timestamptz | yes |  | Set when the lecturer cancels it; booked students are emailed |

**`SlotBooking`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `slot_id` | uuid | no |  | FK `VivaSlot`, on delete cascade |
| `assignment_id` | uuid | no |  | FK `Assignment`, on delete cascade. Copied from the slot, so the unique rule below can work |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `booked_at` | timestamptz | no | `now()` |  |
| `priority_until` | timestamptz | yes |  | When a slot is moved or cancelled, its students can rebook before others until this time |

Unique: (`assignment_id`, `user_id`). Changing a booking updates `slot_id`.

#### Repository analysis

**`Repository`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `team_id` | uuid | no |  | Unique. FK `Team`, on delete cascade |
| `url` | text | no |  | Check: starts with `https://github.com/` |
| `access_token_encrypted` | text | yes |  | Fernet-encrypted read-only token; empty for public repos. Never returned by the API |
| `commit_ref_kind` | text | no | `before_deadline` | Check: `before_deadline`, `branch`, `tag`, `hash` |
| `commit_ref` | text | yes |  | Branch, tag, or hash when `commit_ref_kind` is not `before_deadline`; empty for `before_deadline` |
| `commit_sha` | text | yes |  | The resolved 40-character commit hash, set by the import |
| `commit_committed_at` | timestamptz | yes |  | Commit timestamp of `commit_sha`, set by the import |
| `template_commit_sha` | text | yes |  | Starter-code commit; lines from it belong to nobody |
| `status` | text | no | `pending` | Check: `pending`, `importing`, `analysed`, `failed` |
| `error` | text | yes |  | Plain message when `failed` |
| `analysed_at` | timestamptz | yes |  |  |
| `exclude_patterns` | jsonb | no | `[]` | Extra patterns for this team on top of the assignment's |
| `vivaignore_patterns` | jsonb | no | `[]` | Patterns read from the repository's `.vivaignore` at import |

**`GitAlias`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `team_id` | uuid | no |  | FK `Team`, on delete cascade |
| `user_id` | uuid | yes |  | FK `User`, on delete set null. Empty while unmapped or when ignored |
| `git_email` | text | no |  | Lower case |
| `git_name` | text | no |  |  |
| `ignored` | boolean | no | false | For bots and other non-students. Check: `ignored` and `user_id` are not both set |
| `commits` | integer | no | 0 | Shown on L7 to help mapping |
| `lines` | integer | no | 0 | Lines still owned at the assessed commit |

Unique: (`team_id`, `git_email`).

**`CommitCheck`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `repository_id` | uuid | no |  | FK `Repository`, on delete cascade |
| `commit_sha` | text | no |  |  |
| `author_email` | text | no |  | Lowercased Git author email |
| `committer_email` | text | no |  | Lowercased Git committer email |
| `committed_at` | timestamptz | no |  | Earliest of the commit's author and committer timestamps (UTC), used for `late_push` checks |
| `github_author_login` | text | yes |  | GitHub login resolved for the commit author from the GitHub API; empty if unknown |
| `pr_author_login` | text | yes |  | GitHub login of the user who opened the merged pull request; empty if unknown |
| `pusher_login` | text | yes |  | From the GitHub API; empty if unknown |
| `pushed_at` | timestamptz | yes |  | When GitHub received the push that contained this commit, from the GitHub API; empty if unknown. A commit dated before the deadline with `pushed_at` after it raises a `late_push` flag |
| `squash_merge` | boolean | no | false | True for a GitHub squash merge (never flagged as a mismatch) |
| `verified_github_web` | boolean | no | false | True when GitHub reported the `web-flow` committer (commit created on GitHub's website) |
| `github_merge` | boolean | no | false | True for a multi-parent merge commit created on GitHub (never flagged as a mismatch) |
| `mismatch` | boolean | no | false | True when author, committer and pusher do not match one person |

Unique: (`repository_id`, `commit_sha`).

**`RepositoryFile`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `repository_id` | uuid | no |  | FK `Repository`, on delete cascade |
| `file_path` | text | no |  | Relative to the repo root, `/` separators |
| `language` | text | yes |  | Detected language name; empty for skipped files |
| `best_effort` | boolean | no | false | True for languages our fixtures do not test |
| `skip_reason` | text | yes |  | Check: `lfs`, `submodule`, `binary`, `too_large`. Empty for analysed source files |
| `line_count` | integer | no | 0 | Check: ≥ 0 |
| `content` | text | yes |  | Normalized UTF-8 file text for analysed files; empty for skipped files |
| `line_emails` | jsonb | yes |  | Compact table + per-line index of lowercased blame emails (`null` for template-commit lines). Shape in "JSON shapes" below |

Unique: (`repository_id`, `file_path`).

**`FunctionUnit`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `repository_id` | uuid | no |  | FK `Repository`, on delete cascade |
| `file_path` | text | no |  | Relative to the repo root, `/` separators |
| `language` | text | no |  | tree-sitter language name, for example `java` |
| `kind` | text | no |  | Check: `function`, `block`, `notebook_cell` |
| `best_effort` | boolean | no | false | True for languages our fixtures do not test |
| `name` | text | no |  | Function or method name; `block 3` or `cell 5` for the others |
| `start_line` | integer | no |  | 1-based. Check: ≥ 1 |
| `end_line` | integer | no |  | Check: ≥ `start_line` |
| `complexity` | smallint | yes |  | Cyclomatic complexity from lizard; empty where lizard has no support |
| `churn` | integer | no | 0 | Number of commits that changed these lines |
| `late_commit` | boolean | no | false | Changed in the last 48 hours before the deadline by a 100+ line commit |

Index: (`repository_id`, `file_path`).

**`Authorship`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `function_id` | uuid | no |  | FK `FunctionUnit`, on delete cascade |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `lines` | integer | no |  | Lines this student owns in the function |
| `share` | numeric(5,4) | no |  | Check: 0–1. `lines` divided by the function's countable lines |
| `claimed` | boolean | no | false | True when the share comes from an approved claim (S4) |

Unique: (`function_id`, `user_id`).

**`HotSpot`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `function_id` | uuid | no |  | FK `FunctionUnit`, on delete cascade |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `score` | numeric(6,3) | no |  | Higher is more worth asking about |
| `rank` | smallint | no |  | 1 = best for this student |
| `signals` | jsonb | no |  | Shape in "JSON shapes" below |
| `late_commit` | boolean | no | false | Changed in the last 48 hours before the deadline |

Unique: (`function_id`, `user_id`).

**`AnalysisFlag`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `repository_id` | uuid | no |  | FK `Repository`, on delete cascade |
| `user_id` | uuid | yes |  | FK `User`, on delete cascade. Empty when the flag is about the repo, not one student |
| `type` | text | no |  | Check: `commit_mismatch`, `late_push`, `instruction_comment`, `low_contribution` |
| `file_path` | text | yes |  |  |
| `line` | integer | yes |  |  |
| `detail` | text | no |  | Plain explanation shown on L8 and L9 |
| `source` | text | no | `analysis` | Check: `analysis`, `question_generation`. Who raised the flag: the repository analysis (including the hot-spot picker) or the question-generation job (fewer than 8 valid questions, M5). Only the picker's `low_contribution` flag lowers the ownership threshold to 30% |

**`ClaimRequest`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `repository_id` | uuid | no |  | FK `Repository`, on delete cascade |
| `user_id` | uuid | no |  | FK `User`, on delete cascade. The student making the claim |
| `file_path` | text | no |  |  |
| `start_line` | integer | no |  |  |
| `end_line` | integer | no |  | Check: ≥ `start_line` |
| `reason` | text | no |  | 10–1,000 characters |
| `status` | text | no | `pending` | Check: `pending`, `approved`, `rejected` |
| `reviewed_by` | uuid | yes |  | FK `User`, on delete set null |
| `reviewed_at` | timestamptz | yes |  |  |

#### Questions and vivas

**`Question`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `user_id` | uuid | no |  | FK `User`, on delete cascade. The student it is for |
| `assignment_id` | uuid | no |  | FK `Assignment`, on delete cascade |
| `hotspot_id` | uuid | yes |  | FK `HotSpot`, on delete set null. Empty for lecturer-written questions (S8) |
| `text` | text | no |  | 10–500 characters |
| `type` | text | no |  | Check: `explain`, `why`, `what_if`, `trace` |
| `difficulty` | text | no |  | Check: `easy`, `medium`, `hard` |
| `file_path` | text | no |  |  |
| `start_line` | integer | no |  |  |
| `end_line` | integer | no |  | Check: ≥ `start_line` |
| `snippet` | text | no |  | The exact cited lines, as checked by the validator |
| `expected_points` | jsonb | no |  | 2–4 strings; never shown to students |
| `source` | text | no | `ai` | Check: `ai`, `manual` |
| `status` | text | no | `pool` | Check: `pool`, `selected`, `dropped` |
| `approved_at` | timestamptz | yes |  | Set when the student's selection is approved |
| `first_shown_at` | timestamptz | yes |  | Set the first time any student sees it; edits are refused after it (M8) |
| `show_line` | boolean | no | false | A "show me the line" question (S17) |
| `target_line` | integer | yes |  | The line the student should click. Check: set when `show_line` is true, between `start_line` and `end_line` |
| `prompt_version` | text | yes |  | For example `question_generation.v3`. Empty for manual questions |
| `validation_log` | jsonb | no | `[]` | Shape in "JSON shapes" below |
| `attempts_used` | smallint | no | 0 | Regenerations so far; check: 0–2 (M7) |

Index: (`user_id`, `assignment_id`, `status`).

**`VivaSession`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `user_id` | uuid | no |  | FK `User`, on delete cascade |
| `assignment_id` | uuid | yes |  | FK `Assignment`, on delete cascade. Empty for practice vivas |
| `state` | text | no | `not_open` | Check: the stored state values in [section 10](06-viva-state-machine.md), plus `cancelled` when the student is removed |
| `attempt` | smallint | no | 1 | Check: ≥ 1. A reset creates the next attempt |
| `is_practice` | boolean | no | false | Practice vivas (S1); their audio is deleted after the session |
| `mode` | text | no | `voice` | Check: `voice`, `text` |
| `current_question` | smallint | no | 0 | Index of the question being asked, from 1; 0 before the first |
| `follow_ups_used` | smallint | no | 0 | Check: ≤ the viva limit in settings |
| `consent_at` | timestamptz | yes |  |  |
| `consent_version` | text | yes |  | Which consent text was agreed, for example `2026-11-v1` |
| `mic_check_tries` | smallint | no | 0 | Check: 0–3. Test clips sent on the mic check (ST3); the clip itself is transcribed and not kept |
| `mic_check_transcript` | text | yes |  | Transcript of the latest test clip, shown on ST3 |
| `mic_check_confirmed_at` | timestamptz | yes |  | Set when the student confirms the transcript looks right; the viva can then start |
| `started_at` | timestamptz | yes |  | The Start viva click; updated when promoted from `waiting` so waiting time does not count toward viva duration (M19) |
| `finished_at` | timestamptz | yes |  | Submit, or closed at the end of the grace period |
| `seb_used` | boolean | no | false | True when the Safe Exam Browser header was present (S12) |
| `queue_position` | smallint | yes |  | Set only while `waiting` (M19) |
| `interruptions` | smallint | no | 0 | Counted on each reload or lost connection; the 4th pauses the viva; reset to 0 on Continue (total reloads stay in `IntegrityEvent`) |
| `interrupted_at` | timestamptz | yes |  | Set when entering `interrupted` (`/attach` or `/continue`); cleared on return, pause, finish, or after 10 minutes by the tick when its concurrency place is released (M19) |
| `active_tab_token` | text | yes |  | Hash of the current tab's token; a new `/attach` replaces it |
| `paused_reason` | text | yes |  | Check: `interruptions`, `technical_problem`. Set only while `paused` |
| `paused_at` | timestamptz | yes |  | Set only while `paused`; cleared by `/continue` after shifting any open turn's `answer_deadline` forward by `(continue_time - paused_at)` (capped at the viva grace deadline) |
| `deadline_override` | timestamptz | yes |  | This attempt's own close time, set by a reset or when a reset attempt opens |
| `reset_type` | text | yes |  | Check: `technical`, `second_chance`. Set on the attempt that was reset |
| `reset_reason` | text | yes |  | Required note when reset |
| `reset_by` | uuid | yes |  | FK `User`, on delete set null |

Unique: (`user_id`, `assignment_id`, `attempt`). Index: (`assignment_id`, `state`).

**`Turn`**

One row per spoken line. A question or follow-up row holds what was asked and its deadline; the answer row that follows holds what the student said.

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | FK `VivaSession`, on delete cascade |
| `question_id` | uuid | yes |  | FK `Question`, on delete set null. The question this turn belongs to (follow-ups and answers included) |
| `reply_to_turn_id` | uuid | yes |  | FK `Turn`, on delete cascade. On an answer row: the question or follow-up it answers |
| `seq` | smallint | no |  | Order within the session, from 1. Unique with `session_id` |
| `kind` | text | no |  | Check: `question`, `follow_up`, `answer` |
| `text` | text | yes |  | The question or follow-up text, or the transcript (typed text in text mode). Empty while transcribing |
| `audio_key` | text | yes |  | Object storage key; answer rows in voice mode only |
| `audio_seconds` | numeric(6,2) | yes |  | Measured from the file |
| `shown_at` | timestamptz | yes |  | Question rows: when the server first served it. Never changes |
| `answer_deadline` | timestamptz | yes |  | Question rows: `shown_at` plus the read-aloud allowance, thinking time and answer limit, with extra time applied. Never changes during normal turns or reloads; shifted forward by `(continue_time - paused_at)` (capped at the viva grace deadline) when a paused viva is continued |
| `started_at` | timestamptz | yes |  | Answer rows: when recording started |
| `speech_start_ms` | integer | yes |  | Answer rows: first speech after recording started (end of the thinking time, or Start answering now), checked against Whisper. Empty for no speech |
| `longest_pause_ms` | integer | yes |  | Answer rows |
| `pauses_ms` | jsonb | yes |  | Answer rows: every silence over 2 seconds, as a list of numbers |
| `silent` | boolean | no | false | Answer rows: no real speech (mic level and Whisper's no-speech score); any invented text is hidden |
| `no_answer` | boolean | no | false | Answer rows: the deadline passed with nothing uploaded |
| `needs_audio_review` | boolean | no | false | Answer rows: transcription failed twice |
| `clicked_line` | integer | yes |  | Answer rows of S17 questions |
| `click_ms` | integer | yes |  | Answer rows of S17 questions: time from the question to the click |
| `speakers` | smallint | yes |  | Number of voices heard (C9) |
| `transcript_marked_inaccurate` | boolean | no | false | Set by staff on L11 |

Unique: (`session_id`, `seq`).

**`IntegrityEvent`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | FK `VivaSession`, on delete cascade |
| `turn_id` | uuid | yes |  | FK `Turn`, on delete set null. The turn it happened during, if any |
| `type` | text | no |  | Check: `tab_hidden`, `tab_visible`, `blur`, `focus`, `fullscreen_exit`, `second_tab`, `reload`, `slow_start`, `long_pause`, `no_answer`, `line_miss`, `short_answer`, `silent_audio`, `second_voice`, `injection`, `sharing_stopped`, `technical_problem` |
| `source` | text | no |  | Check: `browser`, `server` |
| `at` | timestamptz | no |  | When it happened. Browser times are kept as sent; the server also records `created_at` |
| `detail` | jsonb | no | `{}` | Shape in "JSON shapes" below |

Index: (`session_id`, `at`).

**`Score`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | FK `VivaSession`, on delete cascade |
| `question_id` | uuid | yes |  | FK `Question`, on delete set null |
| `criterion` | text | no |  | `understanding`, `reasoning`, `ownership`, or a custom criterion key (S14) |
| `value` | smallint | no |  | Check: 0–3 ([section 5](02-features.md), M15) |
| `evidence_quote` | text | yes |  | Must appear in the transcript; empty means "needs human check" |
| `confidence` | text | yes |  | Check: `low`, `medium`, `high`. AI rows only |
| `source` | text | no |  | Check: `ai`, `human` |
| `note` | text | yes |  | Check: required when `source` is `human` |
| `scored_by` | uuid | yes |  | FK `User`, on delete set null. Human rows only |
| `prompt_version` | text | yes |  | AI rows only |

The current score for a criterion is the newest row for (`session_id`, `question_id`, `criterion`).

**`Flag`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | FK `VivaSession`, on delete cascade |
| `turn_id` | uuid | yes |  | FK `Turn`, on delete set null. The moment it links to |
| `type` | text | no |  | Check: `left_page`, `slow_start`, `long_pause`, `no_answer`, `delay_pattern`, `left_fullscreen`, `second_tab`, `repeated_reloads`, `line_miss`, `short_answer`, `silent_audio`, `injection`, `no_evidence`, `low_confidence`, `big_gap`, `needs_audio_review`, `second_voice`, incomplete |
| `reason` | text | no |  | Plain sentence shown on L11, for example "Started speaking after 14 s (your median: 3 s)" |
| `severity` | text | no | `info` | Check: `info`, `review`. `review` sorts first in S3 |
| `marked_not_useful` | boolean | no | false | Set by staff; used in the evaluation |

**`Decision`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | FK `VivaSession`, on delete cascade |
| `reviewer_id` | uuid | yes |  | FK `User`, on delete set null |
| `outcome` | text | no |  | Check: `accept`, `needs_follow_up`, `concern` |
| `note` | text | yes |  | Shown to staff only |
| `based_on_id` | uuid | yes |  | FK `Decision`, on delete set null. The decision the reviewer saw; a save is refused with `conflict` unless it is still the latest |
| `decided_at` | timestamptz | no | `now()` |  |

The latest row by `decided_at` is the current decision. Index: (`session_id`, `decided_at`).

**`Appeal`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | Unique. FK `VivaSession`, on delete cascade |
| `text` | text | no |  | 10–1,000 characters |
| `sent_at` | timestamptz | no | `now()` | Only after a decision exists |
| `reply` | text | yes |  |  |
| `replied_by` | uuid | yes |  | FK `User`, on delete set null |
| `replied_at` | timestamptz | yes |  |  |

**`SurveyResponse`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `session_id` | uuid | no |  | Unique. FK `VivaSession`, on delete cascade |
| `answers` | jsonb | no |  | Shape in "JSON shapes" below |
| `comment` | text | yes |  | Up to 1,000 characters |
| `submitted_at` | timestamptz | no | `now()` |  |

#### Operations

**`Job`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `type` | text | no |  | Check: `import`, `generate`, `top_up`, `score`, `export` |
| `target_id` | uuid | no |  | The record the job works on (repository, assignment, a student's `TeamMember` row for pool regeneration, or session); not a foreign key |
| `course_id` | uuid | yes |  | FK `Course`, on delete cascade. So course deletion removes its jobs |
| `status` | text | no | `queued` | Check: `queued`, `running`, `done`, `failed` |
| `progress` | smallint | no | 0 | Check: 0–100 |
| `current_step` | text | yes |  | Shown by JobProgress, for example "Mapping authors" |
| `log` | text | no | `''` | Short lines appended as the job runs |
| `error` | text | yes |  | Plain message when `failed` |
| `attempts` | smallint | no | 0 | Retries used so far (0 on the initial run); a failed job can be retried up to 3 times, each creating a new job row with `attempts + 1` |
| `started_at` | timestamptz | yes |  |  |
| `finished_at` | timestamptz | yes |  |  |

Index: (`status`, `created_at`) for the worker.

**`LLMCall`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `task` | text | no |  | Check: `question_generation`, `follow_up_decision`, `scoring`, `transcription` |
| `provider` | text | no |  | Check: `groq`, `gemini`, `vertex`, `fake` |
| `model` | text | no |  | The exact model name used |
| `prompt_version` | text | yes |  | The prompt file version used, for example `v1`; empty for transcription |
| `tokens_in` | integer | yes |  | Empty when the provider reported no usage (failed or timed-out calls) |
| `tokens_out` | integer | yes |  | Empty when the provider reported no usage (failed or timed-out calls) |
| `audio_seconds` | numeric(6,2) | yes |  | Transcription calls only |
| `latency_ms` | integer | no |  |  |
| `ok` | boolean | no |  |  |
| `error` | text | yes |  | Error code or short message, never a prompt |
| `session_id` | uuid | yes |  | FK `VivaSession`, on delete set null |
| `course_id` | uuid | yes |  | FK `Course`, on delete set null. Usage numbers outlive the course; nothing personal is stored |

Index: (`provider`, `created_at`).

**`AuditLog`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `course_id` | uuid | no |  | FK `Course`, on delete cascade |
| `actor_id` | uuid | yes |  | FK `User`, on delete set null |
| `entity` | text | no |  | Table name, for example `Question` |
| `entity_id` | uuid | no |  |  |
| `action` | text | no |  | For example `edit`, `select`, `override`, `decide`, `reset`, `continue`, `map_author` |
| `before` | jsonb | yes |  | Changed fields only, IDs and short labels, never transcripts or code |
| `after` | jsonb | yes |  | Same rule |
| `at` | timestamptz | no | `now()` |  |

Insert-only: the code never updates or deletes a row; only the course-deletion cascade removes them. Index: (`course_id`, `at`).

**`EmailLog`**

| Column | Type | Null | Default | Notes |
| --- | --- | --- | --- | --- |
| `to_email` | text | no |  |  |
| `template` | text | no |  | Check: one of the emails in [section 5](02-features.md), for example `student_invite`, `vivas_open`, `decision_ready` |
| `related_id` | uuid | yes |  | The record the email is about; not a foreign key |
| `course_id` | uuid | yes |  | FK `Course`, on delete cascade |
| `status` | text | no |  | Check: `sent`, `failed` |
| `error` | text | yes |  |  |
| `sent_at` | timestamptz | no | `now()` |  |

### JSON shapes

Each `jsonb` column has a Pydantic model in `schemas/` that validates it on every write, so its shape is part of the code, not just this page. Length limits for `text` columns live in the same models.

**`Assignment.settings`**, with defaults and allowed ranges ([section 6](03-voice-and-integrity.md)):

```json
{
  "thinking_seconds": 10,
  "answer_seconds": 90,
  "follow_ups_per_question": 2,
  "follow_ups_per_viva": 6,
  "question_mix": {"explain": 2, "why": 3, "what_if": 2, "trace": 1},
  "per_type_timings": {},
  "concurrency_cap": 4,
  "slots": {"enabled": false, "slot_minutes": 30, "slots_per_day": 8},
  "reminders": {"enabled": true, "hours_before_close": [48, 24]},
  "exclude_patterns": ["node_modules/", "dist/", "build/", "*.lock", "package-lock.json", "*.min.js"],
  "language": "en",
  "seb": {"required": false, "quit_password_hash": null},
  "rubric": null
}
```

- Ranges: `thinking_seconds` 0–30, `answer_seconds` 45–120, `follow_ups_per_question` 0–2, `follow_ups_per_viva` 0–6, `concurrency_cap` 1–20, `slot_minutes` 5–120. While slot booking is on, `slot_minutes` must also be at least the slot length from [section 6](03-voice-and-integrity.md) (the longest viva rounded up to the next 5 minutes); while it is off, changing the timings never fails because of it. Each `question_mix` count is 0–8 and the counts must add up to 8. An invalid value returns `validation_error` naming the field, for example `settings.answer_seconds`.
- `per_type_timings` (S16) is optional per type and empty by default; a missing type uses the main timings. An entry uses the same ranges, for example `{"trace": {"thinking_seconds": 20, "answer_seconds": 120}}`.
- `language` is `en` or `vi` (S2).
- `rubric` is `null` for the standard rubric in M15, or a custom one (S14): `{"criteria": [{"key": "understanding", "name": "Understanding", "levels": ["…", "…", "…", "…"]}]}` with exactly 4 levels (0–3) per criterion.

**`User.notification_prefs`**: `{"invite_accepted": true, "viva_submitted": true}`. Missing keys count as true.

**`HotSpot.signals`**: `{"complexity": 9, "lines": 42, "churn": 6, "late_commit": true, "shared": false, "ownership": 0.92}`.

**`Question.expected_points`**: `["Uses the order ID as the idempotency key", "So a retry cannot charge twice"]`.

**`Question.validation_log`**: one entry per check per try, `[{"try": 1, "check": "lines_owned_by_student", "ok": false, "detail": "Lines 40–44 are 30% this student's"}]`. Check names follow M7.

**`Repository.exclude_patterns`**: a list of patterns like the settings one.

**`RepositoryFile.line_emails`**: `{"emails": ["an@example.edu", "binh@example.edu"], "lines": [0, 0, null, 1]}`, where `null` marks lines from `template_commit_sha` (excluded from countable lines).

**`Turn.pauses_ms`**: `[2400, 9100]`.

**`IntegrityEvent.detail`**: depends on `type`, for example `{"seconds_away": 14}` for `tab_hidden` to `tab_visible`, `{"delay_ms": 14200, "median_ms": 3100}` for `slow_start`, `{"clicked": 31, "target": 42}` for `line_miss`, or `{"question": 3, "seconds_left": 41, "back_at": "2026-11-20T02:31:10+00:00"}` for `technical_problem` (`seconds_left` is null when no question was open; `back_at` is added when the student is back).

**`SurveyResponse.answers`**: `{"q1": 4, "q2": 5, "q3": 3, "q4": 4, "q5": 2}`, each 1–5.

**`AuditLog.before` and `after`**: only the fields that changed, for example `{"status": "pool"}` and `{"status": "selected"}`.
