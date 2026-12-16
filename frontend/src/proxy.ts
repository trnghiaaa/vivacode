import { NextResponse, type NextRequest } from "next/server";

import { accessFor, homeFor } from "@/lib/auth/routes";
import { readSessionRole, SESSION_COOKIE } from "@/lib/auth/session-cookie";

/*
 * Route guard (design section 13, engineering guide 4.3). Before a page loads:
 * - "/" goes to the role's home page, or to Sign in without a session;
 * - a page that needs a session, opened without one, goes to
 *   /login?next=<the page>, so Sign in can return there;
 * - the wrong role stays on the same address and sees the no-access page,
 *   with status 403.
 * Public pages and unknown paths pass through. The role comes from the session
 * cookie (see session-cookie.ts); the backend still checks every API call.
 */
export const NO_ACCESS_PATH = "/no-access";

export function proxy(request: NextRequest) {
  const { pathname, search } = request.nextUrl;
  const role = readSessionRole(request.cookies.get(SESSION_COOKIE)?.value);

  if (pathname === "/") {
    return NextResponse.redirect(new URL(role ? homeFor(role) : "/login", request.url));
  }

  // The no-access page is only shown in place of another page, never on its own.
  if (pathname === NO_ACCESS_PATH) {
    return NextResponse.redirect(new URL("/", request.url));
  }

  const access = accessFor(pathname);
  if (access.kind !== "signedIn") return NextResponse.next();

  if (!role) {
    const login = new URL("/login", request.url);
    login.searchParams.set("next", pathname + search);
    return NextResponse.redirect(login);
  }

  if (!access.roles.includes(role)) {
    const noAccess = new URL(NO_ACCESS_PATH, request.url);
    noAccess.search = new URLSearchParams({ for: access.audience, as: role }).toString();
    return NextResponse.rewrite(noAccess, { status: 403 });
  }

  return NextResponse.next();
}

export const config = {
  // Never run for API calls, Next.js internals or static files.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|.*\\..*).*)"],
};
