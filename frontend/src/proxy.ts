import { NextResponse } from "next/server";

/*
 * Route guard (design section 13, engineering guide 4.3).
 *
 * Not built yet: for now every request passes through. When it is built, it
 * checks the session cookie and role before a page loads, sends a visitor
 * without a session to /login?next=…, and shows the no-access page to the
 * wrong role.
 */
export function proxy() {
  return NextResponse.next();
}

export const config = {
  // Never run for API calls, Next.js internals or static files.
  matcher: ["/((?!api|_next/static|_next/image|favicon.ico|.*\\..*).*)"],
};
