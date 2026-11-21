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
};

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
