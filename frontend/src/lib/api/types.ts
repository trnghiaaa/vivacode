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

/** POST /auth/password-reset. Always answers OK, so emails can't be probed. */
export type PasswordResetRequest = {
  email: string;
};

/** POST /auth/password-reset/confirm, with the token from the emailed link. */
export type PasswordResetConfirm = {
  token: string;
  new_password: string;
};
