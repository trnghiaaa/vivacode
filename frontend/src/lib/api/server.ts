import "server-only";

import { cookies } from "next/headers";

import { ApiError, asNotFoundIfBadId, toApiError } from "@/lib/api/client";

/*
 * API calls from server components (engineering guide 4.3).
 *
 * Calls BACKEND_URL directly and forwards the visitor's cookies, so the
 * backend sees the same session as the browser would. Responses are never
 * cached: each one belongs to the person who asked.
 *
 * Read-only: server components only load data. Anything that changes data
 * goes through the browser client (lib/api/client.ts), which adds the CSRF header.
 */

const backendUrl = process.env.BACKEND_URL ?? "http://localhost:8000";

export async function serverGet<T>(path: string): Promise<T> {
  const cookieHeader = (await cookies()).toString();

  let response: Response;
  try {
    response = await fetch(`${backendUrl}/api/v1${path}`, {
      headers: { Accept: "application/json", ...(cookieHeader ? { Cookie: cookieHeader } : {}) },
      cache: "no-store",
    });
  } catch {
    throw new ApiError({ code: "network_error", status: 0 });
  }

  if (!response.ok) throw asNotFoundIfBadId(await toApiError(response), "GET");
  return (await response.json()) as T;
}
