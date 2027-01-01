/*
 * API shapes. The first group comes from the backend's openapi.json through
 * schema.d.ts (engineering guide 6.4); the rest are still written by hand until
 * their routes are on dev, then each is replaced the same way, for example
 *   export type Me = components["schemas"]["Me"];
 * Field names stay in snake_case, exactly as the API sends them (guide 3.3).
 */

import type { components } from "@/lib/api/schema";

type Schemas = components["schemas"];

// Generated: sign-in and account (P1, L13).

/** GET /me, and the body POST /auth/login and PATCH /me answer with (design section 12). */
export type Me = Schemas["Me"];

export type Role = Me["role"];

/** User.notification_prefs (design section 11). The server fills in a missing key as true. */
export type NotificationPrefs = Schemas["NotificationPrefs"];

/**
 * PATCH /me (L13). Each section of Account sends only its own fields; a new
 * password needs the current one. The server refuses null for any field.
 */
export type UpdateMeRequest = Schemas["UpdateMeRequest"];

/** POST /auth/login */
export type LoginRequest = Schemas["LoginRequest"];

// Generated: courses, people, assignments and teams (L1-L5, L7 members).

/** GET /courses: the signed-in person's courses, in the list shape of engineering guide 6.2. */
export type CourseList = Schemas["Page_CourseSummary_"];

/** One item of GET /courses: a course with the counts Courses (L1) shows. POST /courses answers with one. */
export type CourseSummary = Schemas["CourseSummary"];

/** A course's data mode, which decides which AI services see its data (design section 9). */
export type DataMode = CourseSummary["data_mode"];

/**
 * The signed-in person's place in a course. A lecturer member is the owner or
 * a co-owner (M1); a tutor reviews within the course.
 */
export type CourseRole = CourseSummary["my_role"];

/** POST /courses. The creator becomes the owner; the retention date defaults on the server. */
export type CreateCourseRequest = Schemas["CreateCourseRequest"];

/** A lecturer or tutor of a course, for the line under the course title (L2). */
export type CourseStaffMember = Schemas["CourseStaffMember"];

/** One step of an assignment's progress: how many of how many are done. */
export type ProgressCount = Schemas["ProgressCount"];

/**
 * An assignment as Course overview (L2) lists it. Times are UTC ISO strings.
 * Each progress step counts against what can be done so far: repos against
 * teams, approved question sets against students, finished vivas against
 * opened ones, reviewed vivas against finished ones.
 */
export type AssignmentSummary = Schemas["AssignmentSummary"];

/**
 * GET /courses/{id}: the course with its staff (owner first) and assignments
 * (latest deadline first) (L2). PATCH /courses/{id} answers with it too.
 * `retention_until` is a date ("2027-05-31").
 */
export type CourseDetail = Schemas["CourseDetail"];

/** PATCH /courses/{id}: Course settings (L4). Lecturers only (M1); only the fields sent change. */
export type UpdateCourseRequest = Schemas["UpdateCourseRequest"];

/**
 * POST /courses/{id}/assignments. Times are UTC ISO strings. Timings, limits
 * and the rest of the settings take their defaults (design section 6) and are
 * changed in Assignment settings (L6).
 */
export type CreateAssignmentRequest = Schemas["CreateAssignmentRequest"];

/** A student on People and invites (L3). `invite_id` is set once an invite has been sent. */
export type CourseStudent = Schemas["CourseStudent"];

/** Where an invite stands (L3): not sent yet, sent and waiting, or accepted. */
export type InviteStatus = CourseStudent["invite_status"];

/**
 * A lecturer or tutor on People and invites (L3). Someone invited who has not
 * accepted yet has no name, and their invite is still "sent".
 */
export type CourseStaffEntry = Schemas["CourseStaffEntry"];

/** GET /courses/{id}/people: students by name, and staff with the owner first. */
export type CoursePeople = Schemas["CoursePeople"];

/** POST /courses/{id}/members, for one student. The invite is sent separately. */
export type AddStudentRequest = Schemas["AddMemberRequest"];

/**
 * GET /jobs/{id} (engineering guide 6.3), polled every 2 seconds. `steps` is
 * the job type's fixed list; `current_step` is one of them. On `failed`,
 * `error` is a message that is safe to show.
 */
export type Job = Schemas["Job"];

/** The steps of a team's pipeline on Assignment overview (L5, design section 13). */
export type PipelineStepKey = keyof Schemas["PipelineSteps"];
export type PipelineState = Schemas["PipelineSteps"][PipelineStepKey];

/**
 * One team's row on Assignment overview (L5). `unmapped_authors` block
 * question generation (M4); `failed_job` is the team's last import or
 * generation job when it failed, with its safe message and its id for Retry.
 */
export type TeamPipeline = Schemas["TeamPipeline"];

/**
 * A student of the assignment, for Open vivas (L5) and Questions (L9).
 * `question_status` says where their questions stand: waiting for the repo
 * import or generation, generating, waiting for approval, or approved.
 */
export type AssignmentStudent = Schemas["AssignmentStudent"];

/** The question types and how many of each a viva asks; they add up to 8 (M6). */
export type QuestionMix = Schemas["QuestionMix"];

/**
 * Assignment.settings as the API returns it (design section 11, JSON shapes).
 * Ranges: thinking 0-30 s, answer 45-120 s, follow-ups 0-2 per question and
 * 0-6 per viva, concurrency cap 1-20.
 */
export type AssignmentSettings = Schemas["AssignmentSettingsPublic"];

/**
 * GET /assignments/{id}: details, the team pipeline and the students (L5).
 * Times are UTC ISO strings. `generate_job` is the latest question generation
 * job while it is queued, running or failed. `settings_locked_at` is set when
 * the first student starts a viva; timing changes are refused after it.
 */
export type AssignmentDetail = Schemas["AssignmentDetail"];

/**
 * PATCH /assignments/{id} (L6). The settings sent are merged into the stored
 * ones. Once a viva has started, timings and the mix are refused and the
 * window may only be extended (design section 13).
 */
export type UpdateAssignmentRequest = Schemas["UpdateAssignmentRequest"];

/** POST /assignments/{id}/teams: add one team; members and the repo are set on Team and repo setup (L7). */
export type AddTeamRequest = Schemas["AddTeamRequest"];
export type TeamCreated = Schemas["TeamCreated"];

/** A student as Team and repo setup (L7) lists them. */
export type TeamMember = Schemas["TeamMemberOut"];

/**
 * GET /teams/{id}: Team and repo setup (L7). `available` are course students
 * in no team of this assignment yet; `other_teams` are where a member can
 * move. Moving is allowed until questions are generated (M2); re-importing,
 * until a member starts a viva (design section 13). `repository` never
 * includes the token.
 */
export type TeamDetail = Schemas["TeamDetail"];

/** POST /teams/{id}/members: a course student who is in no team of this assignment. */
export type AddTeamMemberRequest = Schemas["AddTeamMemberRequest"];

/** POST /teams/{id}/members/{userId}/move: the team to move to, in the same assignment (M2). */
export type MoveTeamMemberRequest = Schemas["MoveTeamMemberRequest"];

// Generated: repository import (L7, PBI-08).

/**
 * Which commit to assess (M3): the last one before the deadline (`value`
 * null), or a named branch, tag or hash (7 to 40 hex characters).
 */
export type CommitChoice = Schemas["CommitChoice"];
export type CommitKind = CommitChoice["kind"];

/**
 * A team's repository (L7), in `TeamDetail.repository`. The token itself never
 * comes back, only `has_token`. `assessed` is the commit the last successful
 * import checked out; `vivaignore` is what the repo's own .vivaignore adds,
 * read at import; `exclude_patterns` is this team's own extra paths.
 */
export type RepositoryInfo = Schemas["RepositoryInfo"];

/** GET /repositories/{id}: the repository with its team, import status and the last import's safe error. */
export type RepositoryDetail = Schemas["RepositoryDetail"];
export type RepositoryStatus = RepositoryDetail["status"];

/**
 * POST /teams/{id}/repository: save the repository and start an import job
 * (answers 202 with the Job). Leave `token` out to keep the saved one, send ""
 * to clear it, or a new one to replace it. At most 200 exclude patterns, each
 * one line of at most 255 characters. Extra fields are refused.
 */
export type SaveRepositoryRequest = Schemas["SaveRepositoryRequest"];

// Generated: invites and password reset (P2, P3, L3).

/**
 * GET /invites/{token}: what Accept invite (P2) shows. `status` says whether
 * the link still works; `has_account` whether the invited email already has an
 * account, which switches the page to "sign in and join". For an expired or
 * used link, `email` is empty. `inviter_name` is null when the inviting
 * lecturer's account was deleted.
 */
export type InvitePreview = Schemas["InvitePreview"];

/**
 * POST /invites/{token}/accept. A new account sends a name and password; an
 * existing account sends only its password, which signs it in. Either way the
 * backend sets the session cookie and answers with the user (`Me`).
 */
export type AcceptInviteRequest = Schemas["AcceptInviteRequest"];

/** POST /auth/password-reset. Always answers OK, so emails can't be probed. */
export type PasswordResetRequest = Schemas["PasswordResetRequest"];

/** POST /auth/password-reset/confirm, with the token from the emailed link. */
export type PasswordResetConfirm = Schemas["PasswordResetConfirm"];

/**
 * POST /courses/{id}/invites: email invites to these students (at most 200 per
 * request). Students who have already joined are skipped; `sent` counts the
 * emails that went out.
 */
export type SendInvitesRequest = Schemas["SendInvitesRequest"];
export type SendInvitesResponse = Schemas["SendInvitesResponse"];

/** POST /invites/{id}/link: a fresh single-use link to copy; the emailed one stops working. */
export type InviteLink = Schemas["InviteLink"];

/** POST /courses/{id}/staff-invites. A lecturer joins as a co-owner. */
export type StaffInviteRequest = Schemas["StaffInviteRequest"];

// Written by hand until their routes are on dev.

/**
 * One row of a students CSV as the server read it (design section 5, CSV
 * files). `update`: the email is already in the course, so the student's ID
 * changes, and their name until they have joined; `kept_name` is the name a
 * student who has joined keeps when the file has another. `errors` maps each invalid column to a message.
 */
export type StudentImportRow = Schemas["StudentImportRow"];

/** POST /courses/{id}/students/import with dry_run: what importing the file would do. */
export type StudentImportPreview = Schemas["StudentImportPreview"];

/** POST /courses/{id}/students/import: what was saved. */
export type StudentImportResult = Schemas["StudentImportResult"];

/** POST /courses/{id}/transfer-ownership: the new owner must be a co-owner. The old owner stays a co-owner. */
export type TransferOwnershipRequest = Schemas["TransferOwnershipRequest"];

/**
 * One row of GET /courses/{id}/audit-log (M18). `summary` is written by the
 * server and holds only names and short labels, never transcripts or code
 * (design section 11). `actor` is null for a scheduled task (`automatic`) and
 * for someone whose account is gone.
 */
export type AuditEntry = Schemas["AuditEntry"];

/** The kinds of change the audit log shows; `other` is one the server has no type for yet. */
export type AuditType = AuditEntry["type"];

export type AuditPerson = Schemas["AuditPerson"];

/** GET /courses/{id}/audit-log, newest first. `people` is everyone with an entry, whatever the filters. */
export type AuditLogPage = Schemas["AuditLogPage"];

/**
 * GET /assignments/{id}/timing-estimate for given timings: what they lead to
 * (L6, design section 6). `turn_seconds` is one question or follow-up in the
 * longest viva (read aloud, think, answer, save); `follow_ups` is how many
 * follow-ups that viva counts, which the per-question limit can make fewer
 * than the per-viva limit.
 */
export type TimingEstimate = Schemas["TimingEstimate"];

/**
 * One row of a teams CSV as the server read it (design section 5, CSV files:
 * `team`, `email`). `add`: joins the team; `move`: leaves `from_team` for it
 * (M2, before questions are generated); `none`: is in the team already.
 */
export type TeamImportRow = Schemas["TeamImportRow"];

/** POST /assignments/{id}/teams/import with dry_run: what importing the file would do. */
export type TeamImportPreview = Schemas["TeamImportPreview"];

/** POST /assignments/{id}/teams/import: what was saved. */
export type TeamImportResult = Schemas["TeamImportResult"];

/** POST /assignments/{id}/vivas/open: open the vivas of these students and email them (M8: approved only). */
export type OpenVivasRequest = Schemas["OpenVivasRequest"];
export type OpenVivasResponse = Schemas["OpenVivasResponse"];

/** One Git author found in the repository (GET /repositories/{id}/authors): mapped to `user_id`, ignored, or neither. */
export type GitAuthor = Schemas["GitAuthor"];

/** PUT /repositories/{id}/authors: every author's mapping. An author with neither is left unmapped. */
export type SaveAuthorsRequest = Schemas["SaveAuthorsRequest"];

/** One member's part of a file or function, 0 to 100, largest first. */
export type OwnershipPart = Schemas["OwnershipPart"];

/**
 * GET /repositories/{id}/authorship: the authorship map's overview (L8, M4).
 * `members` is the roster order, which also sets each member's colour;
 * `files` includes skipped files (LFS, submodule, binary, too large), with
 * `skip_reason` set, no lines and no shares.
 */
export type AuthorshipOverview = Schemas["AuthorshipOverview"];
export type AuthorshipFileSummary = Schemas["AuthorshipFileSummary"];
export type SkipReason = NonNullable<AuthorshipFileSummary["skip_reason"]>;

/**
 * GET /repositories/{id}/authorship?file=: one file's code at the assessed
 * commit, who wrote each line (null for template code, and for unmapped or
 * ignored Git emails), and its functions, notebook cells or 30-line blocks.
 */
export type FileAuthorship = Schemas["FileAuthorship"];
export type FileFunction = Schemas["FileFunctionAuthorship"];

/**
 * One hot spot (GET /repositories/{id}/hotspots, M5): a function worth asking
 * about, and why. `rank` is 1 for the best one for that student; `score` is 0
 * to 1. In `signals`, `complexity` is null where lizard cannot measure the
 * language, and `shared` means no one wrote 60% of it (`ownership` is this
 * student's part, 0 to 1).
 */
export type HotSpot = Schemas["HotSpot"];

/**
 * An analysis flag (GET /repositories/{id}/flags): a reason to look, linked to
 * the code it is about. `detail` is a short safe description written by the
 * server. A commit flag (`commit_mismatch`, `late_push`) names a file at most,
 * never a line; `user_id` is null when the commit's Git email is not mapped.
 */
export type AnalysisFlag = Schemas["AnalysisFlag"];

/**
 * One assignment's viva on Student home (GET /me/vivas). Never scores or
 * flags. `id` is null until the viva is open for this student; `closes_at`
 * is the reopened deadline for a reset viva (M20); `timings` come from the
 * assignment's timings (the L6 estimate); `submitted_at` is set once the
 * answers are sent; `reopened` once the lecturer reset the viva.
 */
export type MyViva = Schemas["MyVivaOut"];

/**
 * Where one student's viva stands, as Student home (ST1) shows it. The
 * server works it out from VivaSession.state and the window:
 * - not_open: the lecturer has not opened it yet;
 * - ready: open, not started (consent and mic check may be done);
 * - waiting: started, but the concurrency cap is full: in the queue for a place (M19);
 * - started: questions under way (open in this or another tab);
 * - interrupted: left mid-viva; it can be resumed with the time left;
 * - paused: stopped after 3 interruptions until the lecturer continues it;
 * - submitted: answers sent (scoring included); reviewed: the lecturer has decided;
 * - expired: the window closed before it started; declined: no consent given.
 */
export type MyVivaStatus = MyViva["status"];

/**
 * VivaSession.state (design section 10). Hand-written: the API types `state`
 * as a plain string, so there is no generated list to use.
 */
export type VivaState =
  | "not_open"
  | "ready"
  | "consent"
  | "mic_check"
  | "waiting"
  | "question_shown"
  | "thinking"
  | "recording"
  | "transcribing"
  | "deciding"
  | "interrupted"
  | "paused"
  | "scoring"
  | "submitted"
  | "reviewed"
  | "reset"
  | "expired"
  | "declined"
  | "cancelled";

/**
 * GET /vivas/{id} (and /vivas/current): the student's own viva, for the pages
 * from Consent to Submitted (ST2 to ST5). What the consent page names: who
 * reviews it, which AI services process it and when it is deleted. The mic
 * check keeps only the latest transcript (`last_transcript`), never the clip.
 * `consent.version` is always the current consent text version. Never scores
 * or flags. `state` is a VivaState, typed as a plain string by the API.
 */
export type StudentViva = Schemas["StudentVivaOut"];

// Generated: consent and mic check (ST2, ST3).

/** POST /vivas/{id}/consent: the consent text version the student read. */
export type ConsentRequest = Schemas["ConsentRequest"];

/**
 * POST /vivas/{id}/consent and /decline-consent: where the viva stands now.
 * The pages reload the full viva afterwards.
 */
export type VivaConsentOut = Schemas["VivaConsentOut"];

/**
 * POST /vivas/{id}/mic-check: the test clip as the server heard it (empty
 * transcript when no speech was heard) and the tries left. No clip id: the
 * clip is never stored.
 */
export type MicCheckOut = Schemas["MicCheckOut"];

/** POST /vivas/{id}/mic-check/confirm (no body): the latest transcript is confirmed. */
export type MicCheckConfirmOut = Schemas["MicCheckConfirmOut"];

// Generated: the viva session (ST4) and Submitted (ST5).

/** POST /vivas/{id}/attach: this tab is now the one running the viva (M14). */
export type VivaTab = Schemas["VivaTabOut"];

/**
 * POST /vivas/{id}/start: the viva has begun. `state` is `question_shown`, or
 * `waiting` while the concurrency cap is full (M19).
 */
export type VivaStart = Schemas["VivaStartOut"];

/**
 * GET /vivas/{id}/queue, and `queue` in GET /next: the student's place while
 * the concurrency cap is full (M19). `position` is 0 once a place has opened
 * and the first question can be fetched.
 */
export type VivaQueueOut = Schemas["VivaQueueOut"];

/**
 * GET /vivas/{id}/next (engineering guide 6.3): the question or follow-up to
 * answer, with its server timing. `turn` and `timing` are null when there is
 * nothing to answer; `state` then says why: `deciding` (every question
 * answered: finish the viva), `waiting` (with `queue`), `paused` (with
 * `paused_reason`), or a submitted state. After a reload it is the same turn
 * with a smaller `seconds_left`.
 */
export type VivaNext = Schemas["VivaNextOut"];

/** The question or follow-up of GET /next; `code` is the cited lines only. */
export type VivaTurn = Schemas["NextTurnOut"];

/**
 * A turn's timing, already with any extra time: `answer_deadline` is
 * `shown_at` plus read-aloud, thinking and answer time, and never moves.
 */
export type VivaTurnTiming = Schemas["TurnTimingOut"];

/** POST /vivas/{id}/answers: the answer as transcribed. The same turn twice answers with the first result. */
export type VivaAnswerResult = Schemas["VivaAnswerOut"];

/** One integrity event (M14), sent in batches to POST /vivas/{id}/events. */
export type VivaEvent = Schemas["IntegrityEventIn"];

/**
 * POST /vivas/{id}/survey: the optional fairness survey (objective O7).
 * `answers.q1` to `q5`, each 1 to 5 or left out; an optional comment.
 */
export type VivaSurvey = Schemas["SurveyRequest"];

/**
 * GET /vivas/{id}/result: the decision on the student's own viva, and their
 * appeal with its reply (S19). All a student ever sees of the review.
 */
export type VivaResult = Schemas["VivaResult"];

export type QuestionType = keyof QuestionMix;

/**
 * One question in a student's pool (L9, M6 to M8). `code` holds the cited
 * lines (or their function) with a few lines around them; a question that
 * failed the validator (M7) cannot be selected; `locked` once a student has
 * seen it in a viva: it can no longer be edited, dropped or replaced (M8).
 */
export type PoolQuestion = Schemas["PoolQuestion"];

/**
 * POST /students/{id}/questions: a question written by hand (S8). It names the
 * lines; the server takes the code from the stored file.
 */
export type NewQuestion = Schemas["NewQuestion"];

/**
 * GET /students/{id}/questions?assignment=: one student's pool, its status,
 * the mix to fit, when the selection was approved, the low-contribution flag
 * (M5), an approved shorter viva (3 to 7 questions) and the student's own
 * pool regeneration job while it runs or if it failed.
 */
export type QuestionPool = Schemas["QuestionPool"];

/** A viva's status on the Vivas list (L10), from VivaSession.state. */
export type VivaRowStatus = Schemas["VivaRow"]["status"];

/** The lecturer's decision on a viva (M16). */
export type VivaDecision = Schemas["DecisionRequest"]["decision"];

/**
 * One student's viva on the Vivas list (GET /assignments/{id}/vivas): their
 * latest attempt; `id` is null while their viva has not been opened.
 * `averages` is null until the viva is scored (M15), and leaves out questions
 * the AI gave no score until a person scores them.
 */
export type VivaRow = Schemas["VivaRow"];

/** GET /assignments/{id}/vivas: every student's viva and the live counts. */
export type VivaList = Schemas["VivaList"];

/** The student's appeal on the review page (L11, S19); `reply` is null until someone has replied. */
export type ReviewAppeal = Schemas["ReviewAppeal"];

/** POST /vivas/{id}/reset: a new attempt with questions the student has not seen (M20). */
export type ResetRequest = Schemas["ResetVivaRequest"];

/** The new attempt; `needs_questions` when questions must be approved on Questions (L9) before it opens. */
export type ResetResult = Schemas["ResetVivaOut"];

/**
 * GET /admin/llm-usage: today's AI use per model against its daily limits, the
 * models at 80% or more, 14 days of requests per provider and the latest
 * errors (S9). It names no course and no student.
 */
export type AiUsage = Schemas["LLMUsageOut"];

export type AiModelUsage = Schemas["ModelUsage"];

export type AiUsageWarning = Schemas["UsageWarning"];

export type AiUsageError = Schemas["UsageError"];

export type AiProviderUsage = Schemas["ProviderUsage"];

/** The rubric's three criteria (M15). */
export type Criterion = Schemas["ReviewScore"]["criterion"];

/** One criterion's score for one question (M15), with the AI's evidence and any human override. */
export type ReviewScore = Schemas["ReviewScore"];

/** One spoken answer: to the question, or to a follow-up (M12). `audio_url` is null without a recording. */
export type ReviewTurn = Schemas["ReviewTurn"];

export type ReviewQuestion = Schemas["ReviewQuestion"];

/** A flag (M14) or an analysis flag (commit mismatch, M4), linked to its moment. */
export type ReviewFlag = Schemas["ReviewFlag"];

/**
 * GET /vivas/{id}/review: everything the review page (L11) shows. Send
 * `version` back with a decision; an outdated one gets `conflict`.
 */
export type VivaReview = Schemas["VivaReview"];
