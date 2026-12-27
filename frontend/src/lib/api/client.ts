/*
 * The typed client every browser call goes through (engineering guide 4.3).
 *
 * - Calls `/api/v1/...` on the same site; next.config.ts forwards it to the
 *   backend, so the browser sends the session cookie itself.
 * - Adds `X-CSRF-Token` (read from the `csrf_token` cookie) to every request
 *   that changes data.
 * - Turns the shared error body `{ error: { code, message, fields } }` into an
 *   `ApiError`, so pages handle errors by `code`, never by status text.
 *
 * Pages never call this directly: they use the query hooks in lib/api/.
 */

export const API_BASE = "/api/v1";

/** Error codes from engineering guide 6.1, plus `network_error` when no answer came back. */
export type ApiErrorCode =
  | "validation_error"
  | "unauthenticated"
  | "not_found"
  | "conflict"
  | "viva_window_closed"
  | "seb_required"
  | "csrf_failed"
  | "rate_limited"
  | "file_too_large"
  | "ai_unavailable"
  | "internal_error"
  | "network_error";

export class ApiError extends Error {
  readonly code: ApiErrorCode;
  readonly status: number;
  /** For `validation_error`: each invalid field mapped to a message. */
  readonly fields: Record<string, string>;
  /** From the `X-Request-ID` header, for bug reports. */
  readonly requestId: string | null;
  /** From the `Retry-After` header on `rate_limited`, in seconds. */
  readonly retryAfterSeconds: number | null;
  /** True when the server sent a message of its own (safe to show, guide 6.1). */
  readonly hasServerMessage: boolean;

  constructor(init: {
    code: ApiErrorCode;
    status: number;
    message?: string;
    fields?: Record<string, string>;
    requestId?: string | null;
    retryAfterSeconds?: number | null;
  }) {
    super(init.message ?? init.code);
    this.name = "ApiError";
    this.code = init.code;
    this.status = init.status;
    this.fields = init.fields ?? {};
    this.requestId = init.requestId ?? null;
    this.retryAfterSeconds = init.retryAfterSeconds ?? null;
    this.hasServerMessage = Boolean(init.message);
  }
}

const SAFE_METHODS = new Set(["GET", "HEAD", "OPTIONS"]);

function readCookie(name: string): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) return decodeURIComponent(trimmed.slice(prefix.length));
  }
  return null;
}

function parseRetryAfter(value: string | null): number | null {
  if (!value) return null;
  const seconds = Number(value);
  if (Number.isFinite(seconds) && seconds >= 0) return Math.ceil(seconds);
  const date = Date.parse(value);
  return Number.isNaN(date) ? null : Math.max(0, Math.ceil((date - Date.now()) / 1000));
}

const STATUS_CODES: Record<number, ApiErrorCode> = {
  401: "unauthenticated",
  404: "not_found",
  409: "conflict",
  413: "file_too_large",
  422: "validation_error",
  429: "rate_limited",
  503: "ai_unavailable",
};

type ErrorBody = { error?: { code?: string; message?: string; fields?: Record<string, string> } };

/** Reads an error response into an `ApiError`. Shared with lib/api/server.ts. */
export async function toApiError(response: Response): Promise<ApiError> {
  let body: ErrorBody = {};
  try {
    body = (await response.json()) as ErrorBody;
  } catch {
    // Not JSON (a proxy error page, for example): fall back to the status.
  }
  // The backend always answers in the shared shape. A 5xx without it came from
  // the /api forward, which means the backend could not be reached.
  const unreachable = !body.error && response.status >= 500;
  const code = unreachable
    ? "network_error"
    : ((body.error?.code as ApiErrorCode | undefined) ?? STATUS_CODES[response.status] ?? "internal_error");
  return new ApiError({
    code,
    status: response.status,
    message: body.error?.message,
    fields: body.error?.fields,
    requestId: response.headers.get("X-Request-ID"),
    retryAfterSeconds: parseRetryAfter(response.headers.get("Retry-After")),
  });
}

/**
 * A GET for an address with a malformed id in it (/courses/abc) fails the
 * backend's UUID check with a 422 on that path parameter. For the page it
 * means the same as an id that does not exist, so it becomes `not_found`
 * and shows the page's own "not found" state, not "something went wrong".
 * Shared with lib/api/server.ts.
 */
export function asNotFoundIfBadId(error: ApiError, method: string): ApiError {
  const fields = Object.keys(error.fields);
  if (method !== "GET" || error.code !== "validation_error" || fields.length === 0) return error;
  if (!fields.every((name) => name.endsWith("_id"))) return error;
  return new ApiError({ code: "not_found", status: 404, requestId: error.requestId });
}

export type RequestOptions = {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /** Sent as JSON, or as multipart form data when it is a FormData (a CSV upload). */
  body?: unknown;
  signal?: AbortSignal;
  /** Extra headers, such as the viva tab token (X-Viva-Tab). */
  headers?: Record<string, string>;
};

/** A multipart body: the file under `file`, plus plain fields ("dry_run": "true"). For CSV imports. */
export function fileForm(file: File, fields: Record<string, string> = {}): FormData {
  const form = new FormData();
  form.append("file", file);
  for (const [key, value] of Object.entries(fields)) form.append(key, value);
  return form;
}

/**
 * The CSRF token, fetched first when the browser has none yet. The backend sets
 * the cookie on any response, but a public page (Sign in, Accept invite, Reset
 * password) makes no API call before its first POST, which would then fail with
 * `csrf_failed`. GET /health is the cheapest call that sets it.
 */
async function csrfToken(signal?: AbortSignal): Promise<string | null> {
  const existing = readCookie("csrf_token");
  if (existing) return existing;
  try {
    await fetch(`${API_BASE}/health`, { credentials: "same-origin", cache: "no-store", signal });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    // Send the request anyway: it fails with an error the page already shows.
  }
  return readCookie("csrf_token");
}

/** Sends a request and returns the answer, or throws an `ApiError` when it is not an OK. */
async function send(
  path: string,
  { method = "GET", body, signal, headers: extra }: RequestOptions = {},
): Promise<Response> {
  const headers: Record<string, string> = { Accept: "application/json", ...extra };
  const isForm = body instanceof FormData;
  // The browser sets a FormData's Content-Type itself, with its boundary.
  if (body !== undefined && !isForm) headers["Content-Type"] = "application/json";
  if (!SAFE_METHODS.has(method)) {
    const csrf = await csrfToken(signal);
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : isForm ? body : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
      signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError({ code: "network_error", status: 0 });
  }

  if (!response.ok) throw asNotFoundIfBadId(await toApiError(response), method);
  return response;
}

/** Calls the API and returns the parsed JSON body, or throws an `ApiError`. */
export async function apiRequest<T>(path: string, options?: RequestOptions): Promise<T> {
  const response = await send(path, options);
  // 204, or an "OK" with no body (password reset): nothing to parse.
  const text = response.status === 204 ? "" : await response.text();
  return (text ? JSON.parse(text) : undefined) as T;
}

export type DownloadedFile = { name: string; blob: Blob };

/**
 * Fetches a file of the given type, with the name the server gave it, or throws an
 * `ApiError`. A plain link would save an error as the file, or open a page of JSON.
 */
export async function apiDownload(path: string, type: string, signal?: AbortSignal): Promise<DownloadedFile> {
  const response = await send(path, { signal, headers: { Accept: `${type}, application/json` } });
  // An OK of another type is not our file: a Wi-Fi sign-in page, for example.
  const received = response.headers.get("Content-Type") ?? "";
  if (received.split(";")[0]!.trim().toLowerCase() !== type) {
    throw new ApiError({ code: "network_error", status: response.status });
  }
  const name = /filename="([^"]+)"/.exec(response.headers.get("Content-Disposition") ?? "")?.[1];
  try {
    return { name: name ?? "download", blob: await response.blob() };
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    // The connection dropped part-way: half a file is never saved.
    throw new ApiError({ code: "network_error", status: 0 });
  }
}
