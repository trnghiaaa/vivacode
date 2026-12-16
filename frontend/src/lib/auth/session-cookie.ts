import type { Role } from "@/lib/api/types";

/*
 * The sign-in cookie set by the backend (engineering guide 4.2): a JWT signed
 * with SESSION_SECRET, holding at least `role` and `exp`.
 *
 * The route guard only reads it, without checking the signature, to send each
 * role to its own pages. That is not a security check: the backend checks the
 * session and role on every API call, so a faked cookie only reaches an empty
 * page whose data fails to load.
 */
export const SESSION_COOKIE = "vivacode_session";

const ROLES: readonly Role[] = ["lecturer", "tutor", "student"];

function decodeBase64Url(part: string): string {
  const base64 = part.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(part.length / 4) * 4, "=");
  const bytes = Uint8Array.from(atob(base64), (char) => char.charCodeAt(0));
  return new TextDecoder().decode(bytes);
}

/** The role in the cookie, or null when it is missing, malformed or expired. */
export function readSessionRole(cookie: string | undefined, now: number = Date.now()): Role | null {
  const parts = cookie?.split(".");
  if (!parts || parts.length !== 3 || !parts[1]) return null;
  try {
    const claims: unknown = JSON.parse(decodeBase64Url(parts[1]));
    if (typeof claims !== "object" || claims === null) return null;
    const { role, exp } = claims as { role?: unknown; exp?: unknown };
    if (typeof exp === "number" && exp * 1000 <= now) return null;
    return ROLES.includes(role as Role) ? (role as Role) : null;
  } catch {
    return null;
  }
}
