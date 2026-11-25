/*
 * API shapes, written by hand until the backend publishes openapi.json.
 *
 * When it does, run `npm run gen:api` (engineering guide 6.4) and replace each
 * type here with its generated one from schema.d.ts, for example
 *   export type Me = components["schemas"]["Me"];
 * Field names stay in snake_case, exactly as the API sends them (guide 3.3).
 */

export type Role = "lecturer" | "tutor" | "student";

/** GET /me, and the body POST /auth/login answers with (design section 12). */
export type Me = {
  id: string;
  email: string;
  display_name: string;
  role: Role;
  /** Which emails this person gets (L13). A missing key, or a missing object, counts as true. */
  notification_prefs?: NotificationPrefs;
};

/** User.notification_prefs (design section 11, JSON shapes). */
export type NotificationPrefs = {
  invite_accepted?: boolean;
  viva_submitted?: boolean;
};

/**
 * PATCH /me (L13). Each section of Account sends only its own fields; a new
 * password needs the current one.
 */
export type UpdateMeRequest =
  | { display_name: string }
  | { current_password: string; new_password: string }
  | { notification_prefs: Required<NotificationPrefs> };

/** POST /auth/login */
export type LoginRequest = {
  email: string;
  password: string;
};

/**
 * GET /invites/{token}: what Accept invite (P2) shows. `status` says whether
 * the link still works; `has_account` whether the invited email already has an
 * account, which switches the page to "sign in and join".
 */
export type InvitePreview = {
  email: string;
  role: Role;
  status: "open" | "expired" | "used";
  has_account: boolean;
  course: { id: string; code: string; name: string };
  /** Null when the inviting lecturer's account was deleted. */
  inviter_name: string | null;
};

/**
 * POST /invites/{token}/accept. A new account sends a name and password; an
 * existing account sends only its password, which signs it in. Either way the
 * backend sets the session cookie and answers with the user (`Me`).
 */
export type AcceptInviteRequest = { display_name: string; password: string } | { password: string };

/** POST /auth/password-reset. Always answers OK, so emails can't be probed. */
export type PasswordResetRequest = {
  email: string;
};

/** POST /auth/password-reset/confirm, with the token from the emailed link. */
export type PasswordResetConfirm = {
  token: string;
  new_password: string;
};

/** Every list endpoint answers in this shape (engineering guide 6.2). */
export type Page<T> = {
  items: T[];
  total: number;
  page: number;
  page_size: number;
};

/** A course's data mode, which decides which AI services see its data (design section 9). */
export type DataMode = "demo" | "real";

/**
 * The signed-in person's place in a course. A lecturer member is the owner or
 * a co-owner (M1); a tutor reviews within the course.
 */
export type CourseRole = "owner" | "co_owner" | "tutor";

/** One item of GET /courses: a course with the counts Courses (L1) shows. */
export type CourseSummary = {
  id: string;
  code: string;
  name: string;
  term: string;
  data_mode: DataMode;
  my_role: CourseRole;
  student_count: number;
  assignment_count: number;
  /** Submitted vivas that no one has recorded a decision on yet. */
  vivas_to_review: number;
};

/** POST /courses. The creator becomes the owner; the retention date defaults on the server. */
export type CreateCourseRequest = {
  name: string;
  code: string;
  term: string;
  data_mode: DataMode;
};

/** A lecturer or tutor of a course, for the line under the course title (L2). */
export type CourseStaffMember = {
  id: string;
  display_name: string;
  role: CourseRole;
};

/** One step of an assignment's progress: how many of how many are done. */
export type ProgressCount = { done: number; total: number };

/**
 * An assignment as Course overview (L2) lists it. Times are UTC ISO strings.
 * Each progress step counts against what can be done so far: repos against
 * teams, approved question sets against students, finished vivas against
 * opened ones, reviewed vivas against finished ones.
 */
export type AssignmentSummary = {
  id: string;
  title: string;
  deadline: string;
  viva_opens_at: string;
  viva_closes_at: string;
  progress: {
    repos_imported: ProgressCount;
    questions_approved: ProgressCount;
    vivas_done: ProgressCount;
    vivas_reviewed: ProgressCount;
  };
};

/** GET /courses/{id}: the course with its staff and assignments, newest deadline first (L2). */
export type CourseDetail = {
  id: string;
  code: string;
  name: string;
  term: string;
  data_mode: DataMode;
  my_role: CourseRole;
  /** When audio, transcripts and repository copies are deleted: a date ("2027-05-31"), Vietnam time. */
  retention_until: string;
  staff: CourseStaffMember[];
  assignments: AssignmentSummary[];
};

/**
 * POST /courses/{id}/assignments. Times are UTC ISO strings. Timings, limits
 * and the rest of the settings take their defaults (design section 6) and are
 * changed in Assignment settings (L6).
 */
export type CreateAssignmentRequest = {
  title: string;
  deadline: string;
  viva_opens_at: string;
  viva_closes_at: string;
};

/** Where an invite stands (L3): not sent yet, sent and waiting, or accepted. */
export type InviteStatus = "not_sent" | "sent" | "joined";

/** A student on People and invites (L3). `invite_id` is set once an invite has been sent. */
export type CourseStudent = {
  id: string;
  name: string;
  student_id: string;
  email: string;
  /** The student's team in the course's newest assignment, if it has teams. */
  team: string | null;
  invite_status: InviteStatus;
  invite_id: string | null;
  /** When the latest invite was sent, UTC. */
  invite_sent_at: string | null;
};

/**
 * A lecturer or tutor on People and invites (L3). Someone invited who has not
 * accepted yet has no name, and their invite is still "sent".
 */
export type CourseStaffEntry = {
  id: string;
  display_name: string | null;
  email: string;
  role: CourseRole;
  invite_status: "sent" | "joined";
  invite_id: string | null;
  invite_sent_at: string | null;
};

/** GET /courses/{id}/people: students by name, and staff with the owner first. */
export type CoursePeople = {
  students: CourseStudent[];
  staff: CourseStaffEntry[];
};

/** POST /courses/{id}/members, for one student. The invite is sent separately. */
export type AddStudentRequest = {
  role: "student";
  name: string;
  student_id: string;
  email: string;
};

/** POST /courses/{id}/invites: email invites to these students. */
export type SendInvitesRequest = { student_ids: string[] };
export type SendInvitesResponse = { sent: number };

/** POST /invites/{id}/link: a fresh single-use link to copy; the emailed one stops working. */
export type InviteLink = { url: string; expires_at: string };

/** POST /courses/{id}/staff-invites. A lecturer joins as a co-owner. */
export type StaffInviteRequest = { email: string; role: "lecturer" | "tutor" };

/** One row of a students CSV as the server read it (design section 5, CSV files). */
export type StudentImportRow = {
  /** The line in the file, counting the header as line 1. */
  line: number;
  name: string;
  student_id: string;
  email: string;
  /** add: a new student; update: the email is already in the course, so its name and ID change. */
  action: "add" | "update";
  /** Each invalid column mapped to a message; empty when the row is fine. */
  errors: Partial<Record<"name" | "student_id" | "email", string>>;
};

/** POST /courses/{id}/students/import with dry_run: what importing the file would do. */
export type StudentImportPreview = { rows: StudentImportRow[] };

/** POST /courses/{id}/students/import: what was saved. */
export type StudentImportResult = { added: number; updated: number; skipped: number };

/** PATCH /courses/{id}: Course settings (L4). Lecturers only (M1). */
export type UpdateCourseRequest = {
  name: string;
  code: string;
  term: string;
  data_mode: DataMode;
  /** "2027-05-31" */
  retention_until: string;
};

/** POST /courses/{id}/transfer-ownership: the new owner must be a co-owner. The old owner stays a co-owner. */
export type TransferOwnershipRequest = { user_id: string };

/** The kinds of change the audit log records (M18). */
export type AuditType = "question_edit" | "score_override" | "decision" | "author_mapping" | "viva_reset";

/**
 * One row of GET /courses/{id}/audit-log, newest first (M18). `summary` is
 * written by the server from the old and new values, and holds only short
 * labels, never transcripts or code (design section 11).
 */
export type AuditEntry = {
  id: string;
  at: string;
  actor: { id: string; display_name: string };
  type: AuditType;
  summary: string;
};

/**
 * GET /jobs/{id} (engineering guide 6.3), polled every 2 seconds. `steps` is
 * the job type's fixed list; `current_step` is one of them. On `failed`,
 * `error` is a message that is safe to show.
 */
export type Job = {
  id: string;
  type: "import" | "generate" | "top_up" | "score" | "export";
  target_id: string;
  status: "queued" | "running" | "done" | "failed";
  progress: number;
  current_step: string | null;
  steps: string[];
  error: string | null;
};

/** The steps of a team's pipeline on Assignment overview (L5, design section 13). */
export type PipelineStepKey =
  | "repo_added"
  | "analysed"
  | "authors_mapped"
  | "questions_generated"
  | "questions_approved"
  | "vivas_done"
  | "reviewed";
export type PipelineState = "done" | "running" | "failed" | "not_started";

/** One team's row on Assignment overview (L5). */
export type TeamPipeline = {
  id: string;
  name: string;
  members: { id: string; name: string }[];
  steps: Record<PipelineStepKey, PipelineState>;
  /** The team's vivas: finished of opened. */
  vivas: ProgressCount;
  /** Git authors not yet mapped to a member or ignored; they block question generation (M4). */
  unmapped_authors: number;
  /** The team's last import or generation job, when it failed: its safe message, and its id for Retry. */
  failed_job: { id: string; message: string } | null;
};

/** A student of the assignment, for Open vivas (L5). */
export type AssignmentStudent = {
  id: string;
  name: string;
  team: string | null;
  /** 8 questions that fit the mix are selected and approved, or a shorter viva is approved (M5, M8). */
  questions_approved: boolean;
  /** The student's viva is open: they have been sent the "Vivas are open" email. */
  viva_open: boolean;
  /**
   * Where their questions stand, for Questions (L9): waiting for the repo
   * import or generation, generating, waiting for approval, or approved.
   */
  question_status: "waiting" | "generating" | "needs_approval" | "approved";
  /** How many questions are selected (8 for a full viva). */
  questions_selected: number;
};

/**
 * GET /assignments/{id}: details, the team pipeline and the students (L5).
 * Times are UTC ISO strings. `generate_job` is the latest question
 * generation job while it is queued, running or failed.
 */
export type AssignmentDetail = {
  id: string;
  title: string;
  deadline: string;
  viva_opens_at: string;
  viva_closes_at: string;
  vivas_opened_at: string | null;
  course: { id: string; code: string; name: string };
  my_role: CourseRole;
  progress: AssignmentSummary["progress"];
  teams: TeamPipeline[];
  students: AssignmentStudent[];
  generate_job: Job | null;
  settings: AssignmentSettings;
  /** Set when the first student starts a viva; timing changes are refused after it (design section 11). */
  settings_locked_at: string | null;
  /** How many students have started a viva, for "Timing is locked" (L6). */
  vivas_started: number;
};

/** The question types and how many of each a viva asks; they add up to 8 (M6). */
export type QuestionMix = { explain: number; why: number; what_if: number; trace: number };

/**
 * The parts of Assignment.settings the 20 core features use (design section
 * 11, JSON shapes). Ranges: thinking 0–30 s, answer 45–120 s, follow-ups
 * 0–2 per question and 0–6 per viva, concurrency cap 1–20.
 */
export type AssignmentSettings = {
  thinking_seconds: number;
  answer_seconds: number;
  follow_ups_per_question: number;
  follow_ups_per_viva: number;
  question_mix: QuestionMix;
  concurrency_cap: number;
  exclude_patterns: string[];
};

/**
 * PATCH /assignments/{id} (L6). The settings sent are merged into the
 * stored ones. Once a viva has started, timings and the mix are left out and
 * the window may only be extended (design section 13).
 */
export type UpdateAssignmentRequest = {
  title: string;
  deadline: string;
  viva_opens_at: string;
  viva_closes_at: string;
  settings: Partial<AssignmentSettings>;
};

/** GET /assignments/{id}/timing-estimate for given timings: what they lead to (L6, design section 6). */
export type TimingEstimate = {
  standard_minutes: number;
  longest_minutes: number;
  grace_minutes: number;
  suggested_cap: number;
  /** One question or follow-up in the longest viva: read aloud, think, answer, save. */
  turn_seconds: number;
};

/** POST /assignments/{id}/teams: add one team; members and the repo are set on Team and repo setup (L7). */
export type AddTeamRequest = { name: string };
export type TeamCreated = { id: string; name: string };

/** One row of a teams CSV as the server read it (design section 5, CSV files: `team`, `email`). */
export type TeamImportRow = {
  line: number;
  team: string;
  email: string;
  /** The course student with this email, when there is one. */
  student_name: string | null;
  /** add: joins the team; move: leaves `from_team` for it (M2, before questions are generated). */
  action: "add" | "move";
  /** The team does not exist yet and will be created. */
  new_team: boolean;
  from_team: string | null;
  errors: Partial<Record<"team" | "email", string>>;
};

/** POST /assignments/{id}/teams/import with dry_run: what importing the file would do. */
export type TeamImportPreview = { rows: TeamImportRow[] };

/** POST /assignments/{id}/teams/import: what was saved. */
export type TeamImportResult = { teams_created: number; students_placed: number; skipped: number };

/** POST /assignments/{id}/vivas/open: open the vivas of these students and email them (M8: approved only). */
export type OpenVivasRequest = { student_ids: string[] };
export type OpenVivasResponse = { opened: number };

/** A student as Team and repo setup (L7) lists them. */
export type TeamMember = { id: string; name: string; student_id: string };

/** Which commit to assess (M3): the last one before the deadline, or a named branch, tag or hash. */
export type CommitChoice =
  | { kind: "before_deadline"; value: null }
  | { kind: "branch" | "tag" | "hash"; value: string };

/** A team's repository (L7). The token itself never comes back, only whether one is saved. */
export type RepositoryInfo = {
  id: string;
  url: string;
  has_token: boolean;
  commit: CommitChoice;
  /** The commit the last import assessed, once one has run. */
  assessed: { sha: string; committed_at: string } | null;
  /** Starter code: its lines are left out of authorship and never asked about (M3). */
  template_commit: string | null;
  /** Extra paths to skip for this team, on top of the assignment's (Repository.exclude_patterns). */
  exclude_patterns: string[];
  /** Paths the repo's own .vivaignore adds, read at import. */
  vivaignore: string[];
  imported_at: string | null;
};

/**
 * GET /teams/{id}: Team and repo setup (L7). `available` are course students
 * in no team of this assignment yet; `other_teams` are where a member can
 * move. Moving is allowed until questions are generated (M2); re-importing,
 * until a member starts a viva (design section 13).
 */
export type TeamDetail = {
  id: string;
  name: string;
  my_role: CourseRole;
  course: { id: string; code: string };
  assignment: { id: string; title: string; exclude_patterns: string[] };
  members: TeamMember[];
  available: TeamMember[];
  other_teams: { id: string; name: string }[];
  repository: RepositoryInfo | null;
  /** The latest import job, while queued, running or failed, or the last done one. */
  import_job: Job | null;
  questions_generated: boolean;
  viva_started: boolean;
};

/** POST /teams/{id}/repository: save the repository and start an import job. Leave `token` out to keep the saved one. */
export type SaveRepositoryRequest = {
  url: string;
  token?: string;
  commit: CommitChoice;
  template_commit: string | null;
  exclude_patterns: string[];
};

/** One Git author found in the repository (GET /repositories/{id}/authors). */
export type GitAuthor = {
  id: string;
  name: string;
  email: string;
  commits: number;
  lines: number;
  /** The team member it is mapped to, or null. */
  user_id: string | null;
  /** Marked "ignore", for example a bot. */
  ignored: boolean;
};

/** PUT /repositories/{id}/authors: every author's mapping. An author with neither is left unmapped. */
export type SaveAuthorsRequest = { authors: { id: string; user_id: string | null; ignored: boolean }[] };

/** One member's part of a file or function, 0 to 100, largest first. */
export type OwnershipPart = { user_id: string; percent: number };

/**
 * GET /repositories/{id}/authorship: the authorship map's overview (L8, M4).
 * `members` is the roster order, which also sets each member's colour.
 */
export type AuthorshipOverview = {
  commit: { sha: string; committed_at: string };
  totals: { files: number; lines: number };
  members: { id: string; name: string }[];
  files: { path: string; lines: number; shares: OwnershipPart[] }[];
  /** Per member: lines written, functions owned (60% or more) and shared (no one reaches 60%). */
  students: { user_id: string; lines: number; owned: number; shared: number }[];
};

/**
 * GET /repositories/{id}/authorship?file=: one file's code at the assessed
 * commit, who wrote each line (null for template code or a blank line), and
 * its functions with their owner and shares.
 */
export type FileAuthorship = {
  path: string;
  code: string;
  line_authors: (string | null)[];
  functions: { name: string; start_line: number; end_line: number; owner: string | null; shares: OwnershipPart[] }[];
};

/** One hot spot (GET /repositories/{id}/hotspots, M5): a function worth asking about, and why. */
export type HotSpot = {
  id: string;
  user_id: string;
  /** "Cart.total()" */
  name: string;
  file_path: string;
  start_line: number;
  end_line: number;
  /** 0 to 1, higher is more worth asking about. */
  score: number;
  signals: {
    /** Cyclomatic complexity, or null where it cannot be measured. */
    complexity: number | null;
    /** How many commits changed it. */
    churn: number;
    /** Changed in the last 48 hours before the deadline. */
    late_commit: boolean;
    /** No one wrote 60% of it; `ownership` is this student's part, 0 to 1. */
    shared: boolean;
    ownership: number;
  };
};

/** An analysis flag (GET /repositories/{id}/flags): a reason to look, linked to the code it is about. */
export type AnalysisFlag = {
  id: string;
  type: "commit_mismatch" | "instruction_comment" | "low_contribution";
  user_id: string | null;
  file_path: string | null;
  line: number | null;
  /** A short safe description written by the server. */
  detail: string;
};

/**
 * Where one student's viva stands, as Student home (ST1) shows it. The
 * server works it out from VivaSession.state and the window:
 * - not_open: the lecturer has not opened it yet;
 * - ready: open, not started (consent and mic check may be done);
 * - started: questions under way (open in this or another tab);
 * - interrupted: left mid-viva; it can be resumed with the time left;
 * - paused: stopped after 3 interruptions until the lecturer continues it;
 * - submitted: answers sent (scoring included); reviewed: the lecturer has decided;
 * - expired: the window closed before it started; declined: no consent given.
 */
export type MyVivaStatus =
  | "not_open"
  | "ready"
  | "started"
  | "interrupted"
  | "paused"
  | "submitted"
  | "reviewed"
  | "expired"
  | "declined";

/** One assignment's viva on Student home (GET /me/vivas). Never scores or flags. */
export type MyViva = {
  /** The VivaSession, once the viva is open for this student; null before. */
  id: string | null;
  assignment: { id: string; title: string };
  course: { id: string; code: string; name: string };
  status: MyVivaStatus;
  /** The viva window (UTC); for a reopened viva, its new deadline closes it. */
  opens_at: string;
  closes_at: string;
  /** From the assignment's timings (the L6 estimate). */
  timings: {
    thinking_seconds: number;
    answer_seconds: number;
    standard_minutes: number;
    longest_minutes: number;
  };
  /** When the answers were sent, once submitted. */
  submitted_at: string | null;
  /** Set when the lecturer reset the viva for a new attempt (M20). */
  reopened: { attempt: number; at: string } | null;
};

/** VivaSession.state (design section 10). */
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
 * The student's own viva (GET /vivas/{id}), for the pages from Consent to
 * Submitted (ST2 to ST5). What the consent page names: who reviews it, which
 * AI services process it and when it is deleted. Never scores or flags.
 */
export type StudentViva = {
  id: string;
  state: VivaState;
  attempt: number;
  assignment: { id: string; title: string };
  course: { id: string; code: string; name: string; retention_until: string };
  /** The window's end; for a reopened viva, its new deadline. */
  closes_at: string;
  /** The lecturers by name; whether the course has tutors (who review too). */
  reviewers: { lecturers: string[]; tutors: boolean };
  /** Google Vertex AI is on for this course (otherwise Groq only). */
  vertex_ai: boolean;
  /** The consent text version shown; when this attempt was consented to. */
  consent: { version: string; given_at: string | null };
  /**
   * The mic check (ST3): tries left of 3, the last clip as heard (kept over
   * a reload), and whether the student confirmed its transcript.
   */
  mic_check: { tries_left: number; confirmed: boolean; last: { clip_id: string; transcript: string } | null };
  /** The text read aloud in the mic check ("I am ready to start my viva for Assignment 2."). */
  mic_check_sentence: string;
  /** Once submitted (ST5): when, and how many answers. */
  submitted: { at: string; questions: number; follow_ups: number } | null;
  /** Whether the student has sent the fairness survey (ST5). */
  survey_sent: boolean;
  /** The assignment's timings, for the start screen (ST4) and the timers. */
  timings: {
    questions: number;
    follow_ups_per_viva: number;
    thinking_seconds: number;
    answer_seconds: number;
    standard_minutes: number;
    longest_minutes: number;
  };
};

/** POST /vivas/{id}/mic-check: the test clip as the server heard it. */
export type MicCheckResult = {
  clip_id: string;
  /** Empty when no speech was heard. */
  transcript: string;
  tries_left: number;
};

/** POST /vivas/{id}/attach: this tab is now the one running the viva (M14). */
export type VivaTab = { tab_token: string };

/** POST /vivas/{id}/start: the viva has begun, or waits for a place (M19). */
export type VivaStart = { state: "waiting" | "question_shown" };

/** GET /vivas/{id}/queue: the student's place while the concurrency cap is full (M19). */
export type VivaQueue = {
  /** True once a place has opened and the first question can be fetched. */
  started: boolean;
  position: number;
  estimated_minutes: number;
  /** How many vivas run at once. */
  cap: number;
};

/**
 * GET /vivas/{id}/next: the question or follow-up to answer, with its server
 * deadline. After a reload it is the same turn (`resumed`), and only the time
 * left counts. `done` when every question has been answered.
 */
export type VivaNext = { done: true } | { done: false; turn: VivaTurn };

export type VivaTurn = {
  id: string;
  kind: "question" | "follow_up";
  /** Which question this is, or which one a follow-up belongs to (1 to total). */
  index: number;
  total: number;
  text: string;
  /** The cited code: a snippet with some lines around the asked ones. */
  code: {
    path: string;
    /** The snippet's first line number. */
    first_line: number;
    text: string;
    asked: { start: number; end: number };
  };
  thinking_seconds: number;
  answer_seconds: number;
  /** When the answer must end (server clock): shown, plus read-aloud, thinking and answer time. */
  answer_deadline: string;
  /** This turn was shown before (a reload): no reading aloud, only the time left. */
  resumed: boolean;
  replays_left: number;
};

/** POST /vivas/{id}/answers: the answer as transcribed. */
export type VivaAnswerResult = { transcript: string };

/** One integrity event (M14), sent in batches to POST /vivas/{id}/events. */
export type VivaEvent = {
  type: "tab_hidden" | "tab_shown" | "window_blur" | "window_focus" | "fullscreen_exit" | "fullscreen_enter" | "question_replayed";
  at: string;
  turn_id?: string;
};

/** POST /vivas/{id}/survey: the optional fairness survey (objective O7). Each rating 1 to 5, or null if skipped. */
export type VivaSurvey = {
  ratings: Record<"own_code" | "enough_time" | "clear_aloud" | "transcript" | "fair", number | null>;
  comment: string;
};

export type QuestionType = keyof QuestionMix;

/** One question in a student's pool (L9, M6 to M8). */
export type PoolQuestion = {
  id: string;
  type: QuestionType;
  difficulty: "easy" | "medium" | "hard";
  text: string;
  /** The cited lines, and a snippet with some lines around them. */
  file_path: string;
  start_line: number;
  end_line: number;
  code: { path: string; first_line: number; text: string };
  /** 2 to 4 points a good answer covers (M6). */
  expected_points: string[];
  /** The line-reference validator (M7): a failed question cannot be selected. */
  validator: { passed: boolean; message: string | null };
  selected: boolean;
  /** A student has seen it in a viva: it can no longer be edited, dropped or replaced (M8). */
  locked: boolean;
};

/**
 * GET /students/{id}/questions?assignment=: one student's pool, its status,
 * the mix to fit and, when fewer than 8 valid questions could be built, the
 * low-contribution flag (M5).
 */
export type QuestionPool = {
  student: { id: string; name: string; team: string | null };
  status: AssignmentStudent["question_status"];
  mix: QuestionMix;
  questions: PoolQuestion[];
  /** When the selection was approved; a change to it after that needs approving again. */
  approved_at: string | null;
  /** Fewer than 8 valid questions could be built from the student's own code (M5). */
  low_contribution: { flagged: boolean; detail: string | null };
  /** A shorter viva the lecturer approved (3 to 7 questions), or null. */
  short_viva_questions: number | null;
  /** The whole pool being generated again, while it runs or if it failed. */
  regenerate_job: Job | null;
};

/** A viva's status on the Vivas list (L10), from VivaSession.state. */
export type VivaRowStatus =
  | "not_started"
  | "waiting"
  | "in_progress"
  | "interrupted"
  | "paused"
  | "submitted"
  | "reviewed"
  | "expired"
  | "declined"
  | "cancelled";

/** The lecturer's decision on a viva (M16). */
export type VivaDecision = "accept" | "follow_up" | "concern";

/** One student's viva on the Vivas list (GET /assignments/{id}/vivas). */
export type VivaRow = {
  /** The viva session; null for a student whose viva has not been opened. */
  id: string | null;
  student: { id: string; name: string };
  team: string | null;
  status: VivaRowStatus;
  /** 1 for a first viva; 2 and up after a reset (M20). */
  attempt: number;
  started_at: string | null;
  duration_seconds: number | null;
  /** Average of the question scores per criterion, 0 to 3, once scored (M15). */
  averages: { understanding: number; reasoning: number; ownership: number } | null;
  flags: { review: number; info: number };
  decision: VivaDecision | null;
  /** Why a paused viva stopped, and at which question. */
  paused: { reason: "interruptions" | "technical_problem"; question: number } | null;
  /** Whether this viva can be reset (M20) or, when paused, continued. */
  can_reset: boolean;
  can_continue: boolean;
};

/** GET /assignments/{id}/vivas: every student's viva and the live counts. */
export type VivaList = {
  items: VivaRow[];
  live: { in_progress: number; waiting: number; paused: number };
};

/** POST /vivas/{id}/reset: a new attempt with questions the student has not seen (M20). */
export type ResetRequest = { type: "technical" | "second_chance"; note: string };

/** The new attempt; `needs_questions` when new ones must be generated and approved on Questions (L9). */
export type ResetResult = { attempt: number; closes_at: string; needs_questions: boolean };

/** The rubric's three criteria (M15). */
export type Criterion = "understanding" | "reasoning" | "ownership";

/** One criterion's score for one question (M15), with the AI's evidence and any human override. */
export type ReviewScore = {
  criterion: Criterion;
  /** The score that counts, 0 to 3: the override if there is one, else the AI's. */
  score: number;
  ai_score: number;
  /** The rubric wording for this level: "Gives a reason." */
  level_text: string;
  confidence: "low" | "medium" | "high";
  /** The quoted transcript words; null when the AI gave none (then it needs a human check). */
  quote: string | null;
  overridden: { by: string; note: string; at: string } | null;
};

/** One spoken answer: to the question, or to a follow-up (M12). */
export type ReviewTurn = {
  id: string;
  kind: "answer" | "follow_up";
  /** The follow-up's question; null for the main answer. */
  question: string | null;
  /** Where the answer starts in the viva, and how long it is. */
  offset_seconds: number;
  audio_seconds: number;
  /** Null when there is no recording (no answer, or text mode). */
  audio_url: string | null;
  transcript: string;
  not_accurate: boolean;
};

export type ReviewQuestion = {
  /** 1 to 8. */
  index: number;
  type: QuestionType;
  text: string;
  file_path: string;
  start_line: number;
  end_line: number;
  code: { path: string; first_line: number; text: string };
  turns: ReviewTurn[];
  scores: ReviewScore[];
};

/** A flag (M14) or an analysis flag (commit mismatch, M4), linked to its moment. */
export type ReviewFlag = {
  id: string;
  kind: "review" | "info";
  title: string;
  description: string;
  /** The question it happened on, and when in the viva; null for whole-viva flags. */
  question: number | null;
  at_seconds: number | null;
};

/** GET /vivas/{id}/review: everything the review page (L11) shows. */
export type VivaReview = {
  id: string;
  student: { id: string; name: string };
  team: string | null;
  assignment: { id: string; title: string };
  course: { id: string; code: string };
  status: VivaRowStatus;
  mode: "voice" | "text";
  started_at: string | null;
  duration_seconds: number | null;
  averages: { understanding: number; reasoning: number; ownership: number } | null;
  questions: ReviewQuestion[];
  flags: ReviewFlag[];
  /** Every attempt of this student's viva, newest first; a reset one names why (M20). */
  attempts: {
    id: string;
    number: number;
    started_at: string | null;
    reset: { type: "technical" | "second_chance"; note: string; by: string } | null;
  }[];
  decision: { value: VivaDecision; note: string; by: string; at: string } | null;
  /** Sent back with a decision; an outdated one gets `conflict` (someone saved first). */
  version: number;
  paused: { reason: "interruptions" | "technical_problem"; question: number } | null;
  can_reset: boolean;
  can_continue: boolean;
  /** This viva's place in the assignment's list, for Previous and Next viva. */
  position: { index: number; total: number; previous_id: string | null; next_id: string | null };
};
