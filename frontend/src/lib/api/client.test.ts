import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError, apiDownload, apiRequest } from "@/lib/api/client";
import { jsonResponse } from "@/test/render";

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
  document.cookie = "csrf_token=abc%20123";
});

afterEach(() => {
  vi.unstubAllGlobals();
  fetchMock.mockReset();
});

async function caught(promise: Promise<unknown>): Promise<ApiError> {
  try {
    await promise;
  } catch (error) {
    if (error instanceof ApiError) return error;
    throw error;
  }
  throw new Error("expected an ApiError");
}

describe("apiRequest", () => {
  it("sends the CSRF token only on requests that change data", async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));

    await apiRequest("/me");
    await apiRequest("/me", { method: "PATCH", body: { display_name: "Lan" } });

    const getHeaders = fetchMock.mock.calls[0]![1]!.headers as Record<string, string>;
    const patchHeaders = fetchMock.mock.calls[1]![1]!.headers as Record<string, string>;
    expect(fetchMock.mock.calls[0]![0]).toBe("/api/v1/me");
    expect(getHeaders["X-CSRF-Token"]).toBeUndefined();
    expect(patchHeaders["X-CSRF-Token"]).toBe("abc 123");
    expect(patchHeaders["Content-Type"]).toBe("application/json");
  });

  it("gets a CSRF cookie first when the browser has none, as on a fresh Sign in page", async () => {
    document.cookie = "csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
    fetchMock.mockImplementation(async (input) => {
      // The backend sets the cookie on any response.
      if (String(input) === "/api/v1/health") document.cookie = "csrf_token=fresh-token; path=/";
      return jsonResponse({ ok: true });
    });

    await apiRequest("/auth/login", { method: "POST", body: { email: "a@b.cd", password: "x" } });

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/api/v1/health", "/api/v1/auth/login"]);
    const headers = fetchMock.mock.calls[1]![1]!.headers as Record<string, string>;
    expect(headers["X-CSRF-Token"]).toBe("fresh-token");
  });

  it("does not fetch a CSRF cookie for reads, or when it already has one", async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));

    await apiRequest("/me");
    await apiRequest("/auth/logout", { method: "POST" });

    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(["/api/v1/me", "/api/v1/auth/logout"]);
  });

  it("still sends the request when the CSRF cookie cannot be fetched", async () => {
    document.cookie = "csrf_token=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
    fetchMock.mockImplementation(async (input) => {
      if (String(input) === "/api/v1/health") throw new TypeError("Failed to fetch");
      return jsonResponse(
        { error: { code: "csrf_failed", message: "Session security check failed." } },
        { status: 403 },
      );
    });

    const error = await caught(apiRequest("/auth/login", { method: "POST", body: {} }));
    expect(error.code).toBe("csrf_failed");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("sends a FormData as it is, leaving its Content-Type to the browser", async () => {
    fetchMock.mockImplementation(async () => jsonResponse({ ok: true }));
    const form = new FormData();
    form.append("file", new File(["name,student_id,email\n"], "students.csv", { type: "text/csv" }));

    await apiRequest("/courses/c1/students/import", { method: "POST", body: form });

    const init = fetchMock.mock.calls[0]![1]!;
    const headers = init.headers as Record<string, string>;
    expect(init.body).toBe(form);
    expect(headers["Content-Type"]).toBeUndefined();
    expect(headers["X-CSRF-Token"]).toBe("abc 123");
  });

  it("reads the shared error shape, request ID and Retry-After", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse(
        { error: { code: "validation_error", message: "Check the form.", fields: { email: "Not a valid email" } } },
        { status: 422, headers: { "X-Request-ID": "req-42", "Retry-After": "5" } },
      ),
    );

    const error = await caught(apiRequest("/auth/login", { method: "POST", body: {} }));
    expect(error.code).toBe("validation_error");
    expect(error.message).toBe("Check the form.");
    expect(error.fields).toEqual({ email: "Not a valid email" });
    expect(error.requestId).toBe("req-42");
    expect(error.retryAfterSeconds).toBe(5);
    expect(error.hasServerMessage).toBe(true);
  });

  it("reads a malformed id in a page's address as not found, but only for a GET", async () => {
    const badId = () =>
      jsonResponse(
        { error: { code: "validation_error", message: "Invalid request.", fields: { course_id: "Input should be a valid UUID" } } },
        { status: 422, headers: { "X-Request-ID": "req-7" } },
      );
    fetchMock.mockImplementation(async () => badId());

    const read = await caught(apiRequest("/courses/abc"));
    expect(read.code).toBe("not_found");
    expect(read.requestId).toBe("req-7");
    expect((await caught(apiRequest("/courses/abc", { method: "PATCH", body: {} }))).code).toBe("validation_error");
  });

  it("treats a 5xx without the shared shape as an unreachable backend", async () => {
    fetchMock.mockResolvedValue(new Response("Internal Server Error", { status: 500 }));
    expect((await caught(apiRequest("/me"))).code).toBe("network_error");
  });

  it("keeps the backend's own internal_error", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ error: { code: "internal_error", message: "Something broke." } }, { status: 500 }),
    );
    expect((await caught(apiRequest("/me"))).code).toBe("internal_error");
  });

  it("turns a failed fetch into network_error", async () => {
    fetchMock.mockRejectedValue(new TypeError("Failed to fetch"));
    const error = await caught(apiRequest("/me"));
    expect(error.code).toBe("network_error");
    expect(error.status).toBe(0);
  });
});

describe("apiDownload", () => {
  const csv = (init: { status?: number; headers?: Record<string, string> } = {}) =>
    new Response("student_id\r\n", {
      status: init.status ?? 200,
      headers: {
        "Content-Type": "text/csv; charset=utf-8",
        "Content-Disposition": 'attachment; filename="do-an-vivas-2026-12-27.csv"',
        ...init.headers,
      },
    });

  it("returns the file with the name the server gave it, and never asks for a cached copy", async () => {
    fetchMock.mockResolvedValue(csv());

    const file = await apiDownload("/assignments/a2/export.csv", "text/csv");

    expect(file.name).toBe("do-an-vivas-2026-12-27.csv");
    expect(await file.blob.text()).toBe("student_id\r\n");
    expect(fetchMock.mock.calls[0]![1]).toMatchObject({ method: "GET", cache: "no-store" });
  });

  it("throws the server's error instead of returning it as a file", async () => {
    fetchMock.mockResolvedValue(
      jsonResponse({ error: { code: "unauthenticated", message: "Sign in." } }, { status: 401 }),
    );

    expect((await caught(apiDownload("/x", "text/csv"))).code).toBe("unauthenticated");
  });

  it("refuses an OK that is not the file, such as a Wi-Fi sign-in page", async () => {
    fetchMock.mockResolvedValue(csv({ headers: { "Content-Type": "text/html" } }));

    expect((await caught(apiDownload("/x", "text/csv"))).code).toBe("network_error");
  });

  it("returns nothing when the connection drops part-way", async () => {
    const response = csv();
    vi.spyOn(response, "blob").mockRejectedValue(new TypeError("Failed to fetch"));
    fetchMock.mockResolvedValue(response);

    expect((await caught(apiDownload("/x", "text/csv"))).code).toBe("network_error");
  });
});
