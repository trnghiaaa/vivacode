import "server-only";

import { redirect } from "next/navigation";

import { ApiError } from "@/lib/api/client";
import { serverGet } from "@/lib/api/server";
import type { Me } from "@/lib/api/types";
import { signInPathFor } from "@/lib/auth/routes";

/*
 * The signed-in person for a staff or student page, loaded on the server
 * (GET /me) so the shell can show their name on the first paint.
 *
 * The route guard only reads the cookie; this is where an expired or revoked
 * session is found. The backend then answers 401, and the page sends the
 * person to Sign in with `next` set to the page, so they come straight back.
 */
export type LoadedUser =
  | { kind: "user"; me: Me }
  | { kind: "error"; unreachable: boolean; requestId: string | null };

/** `path` is the page being opened, with its query, for the `next` parameter. */
export async function loadSignedInUser(path: string): Promise<LoadedUser> {
  let loaded: LoadedUser | null;
  try {
    loaded = { kind: "user", me: await serverGet<Me>("/me") };
  } catch (error) {
    loaded =
      error instanceof ApiError && error.code === "unauthenticated"
        ? null
        : {
            kind: "error",
            unreachable: error instanceof ApiError && error.code === "network_error",
            requestId: error instanceof ApiError ? error.requestId : null,
          };
  }
  // The session has ended. redirect() throws, so it stays outside the try block.
  if (!loaded) redirect(signInPathFor(path));
  return loaded;
}
