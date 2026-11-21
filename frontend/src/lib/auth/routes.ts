import type { Role } from "@/lib/api/types";

/*
 * Who may open which page (design section 13, page list and routing rules).
 * Used by the route guard (src/proxy.ts) and by the sign-in forms, so it has
 * no React or browser code.
 */

/** Where each role lands after signing in (design section 13, routing rules). */
export function homeFor(role: Role): string {
  return role === "student" ? "/home" : "/courses";
}

/**
 * The `next` page to return to after signing in, or null when it is missing or
 * unsafe. Only paths on this site are allowed, so a crafted link cannot send
 * someone to another website after they sign in.
 */
export function safeNextPath(next: string | null | undefined): string | null {
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.startsWith("/\\")) return null;
  if (next === "/login" || next.startsWith("/login?") || next.startsWith("/api/")) return null;
  return next;
}

/** Sign in, then back to `path`: where a page sends someone whose session has ended. */
export function signInPathFor(path: string): string {
  const next = safeNextPath(path);
  return next ? `/login?next=${encodeURIComponent(next)}` : "/login";
}

/** The group a page belongs to; the no-access page names it ("This page is for students"). */
export type Audience = "staff" | "lecturers" | "students";

export type Access =
  | { kind: "public" }
  | { kind: "signedIn"; audience: Audience; roles: readonly Role[] }
  | { kind: "unknown" };

const PUBLIC: Access = { kind: "public" };
const STAFF: Access = { kind: "signedIn", audience: "staff", roles: ["lecturer", "tutor"] };
const LECTURERS: Access = { kind: "signedIn", audience: "lecturers", roles: ["lecturer"] };
const STUDENTS: Access = { kind: "signedIn", audience: "students", roles: ["student"] };

/**
 * First match wins, so the lecturer-only settings pages come before their
 * sections. Every new page needs a rule here; routes.test.ts fails otherwise.
 */
const RULES: ReadonlyArray<[RegExp, Access]> = [
  // P1 to P4
  [/^\/(login|reset-password|privacy)$/, PUBLIC],
  [/^\/invite\/[^/]+$/, PUBLIC],
  // L4, L6 and L12: tutors see the same layout without these (M1)
  [/^\/(courses|assignments)\/[^/]+\/settings$/, LECTURERS],
  [/^\/usage$/, LECTURERS],
  // L1 to L13
  [/^\/(courses|account)$/, STAFF],
  [/^\/(courses|assignments|teams|vivas)\/.+$/, STAFF],
  // ST1 to ST5
  [/^\/home$/, STUDENTS],
  [/^\/viva\/.+$/, STUDENTS],
];

/** True when `role` may open `path` (a path with an optional query, like a `next` page). */
export function canOpen(path: string, role: Role): boolean {
  const access = accessFor(path.split(/[?#]/, 1)[0] ?? path);
  return access.kind !== "signedIn" || access.roles.includes(role);
}

/**
 * Who may open `pathname`. "unknown" is a path that is not a page, which the
 * guard lets through so it reaches the "This page does not exist" page.
 */
export function accessFor(pathname: string): Access {
  const path = pathname.length > 1 ? pathname.replace(/\/+$/, "") : pathname;
  return RULES.find(([pattern]) => pattern.test(path))?.[1] ?? { kind: "unknown" };
}
