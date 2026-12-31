// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/client.ts
//
// The one HTTP client for the PViz API (contract v2, validation/P4b/API_CONTRACT.md).
//
// Every refusal the API defines has the body {detail, error, retry_after?, ...} and the code in
// the X-PViz-Error header. Callers branch on `ApiError.code` (stable), show `ApiError.message`
// (the server's human-readable `detail`), and honour `retryAfter` (seconds). Credentials stay
// in the HttpOnly session cookie; nothing is written to browser storage.
import { API_BASE_URL } from "@/lib/config";

export type HttpMethod = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

export interface ApiRequestOptions<TBody = unknown> {
  method?: HttpMethod;
  path: string;
  body?: TBody;
  /** Extra request headers (for example Idempotency-Key). */
  headers?: Record<string, string>;
  /** Abort the request after this many milliseconds (network timeout). */
  timeoutMs?: number;
  /** Do not redirect to /login on 401 (pages that handle anonymous users themselves). */
  noAuthRedirect?: boolean;
  nextOptions?: RequestInit;
}

export interface ApiError {
  /** HTTP status; 0 when the request never got an answer (network error or timeout). */
  status: number;
  /** Stable machine code from the API (`error`), or a client-side code: network_error, timeout. */
  code: string;
  /** Safe, human-readable text (the API's `detail`, or a client fallback). */
  message: string;
  /** Seconds to wait before retrying, from `retry_after` / Retry-After. */
  retryAfter?: number;
  /** Extra fields of the error body (window, limit, resets_at, …). */
  extra: Record<string, unknown>;
  /** Field errors of a 422 validation_failed answer. */
  fieldErrors?: { loc: string[]; msg: string }[];
}

export interface ApiResponse<T> {
  data: T;
  status: number;
  headers: Headers;
}

export function isApiError(err: unknown): err is ApiError {
  return typeof err === "object" && err !== null && "code" in err && "status" in err;
}

/** The `message` of a thrown value (an Error or an ApiError object), if it has one. */
export function errMessage(err: unknown): string | undefined {
  if (typeof err === "object" && err !== null && "message" in err) {
    const message = (err as { message?: unknown }).message;
    if (typeof message === "string") return message;
  }
  return undefined;
}

function buildUrl(path: string): string {
  const p = path.startsWith("/") ? path : `/${path}`;
  const base = (API_BASE_URL ?? "").trim().replace(/\/+$/, "");
  return base ? `${base}${p}` : p;
}

function isJson(resp: Response): boolean {
  const ct = resp.headers.get("content-type") || "";
  return ct.includes("application/json") || ct.includes("+json");
}

const GENERIC: Record<number, string> = {
  400: "The request could not be completed.",
  401: "Please sign in to continue.",
  403: "You do not have access to this.",
  404: "Not found.",
  409: "The request conflicts with the current state.",
  410: "This item is no longer available.",
  422: "Please check the information you entered.",
  429: "Too many requests. Please wait and try again.",
  500: "Something went wrong on our side. Please try again.",
  502: "A service we depend on is unavailable. Please try again.",
  503: "The service is temporarily unavailable. Please try again shortly.",
};

async function toApiError(resp: Response): Promise<ApiError> {
  let body: Record<string, unknown> | null = null;
  try {
    if (isJson(resp)) body = (await resp.json()) as Record<string, unknown>;
  } catch {
    body = null;
  }
  const headerCode = resp.headers.get("X-PViz-Error") || undefined;
  const code = (typeof body?.error === "string" && body.error) || headerCode || `http_${resp.status}`;

  let message = GENERIC[resp.status] ?? GENERIC[resp.status >= 500 ? 500 : 400];
  let fieldErrors: ApiError["fieldErrors"];
  const detail = body?.detail;
  if (typeof detail === "string" && detail.trim() && resp.status < 500) {
    message = detail; // the API's own safe text; 5xx bodies are never shown verbatim
  } else if (Array.isArray(detail)) {
    fieldErrors = detail.map((d) => {
      const item = (d ?? {}) as { loc?: unknown; msg?: unknown };
      return {
        loc: Array.isArray(item.loc) ? item.loc.map(String) : [],
        msg: typeof item.msg === "string" ? item.msg : "Invalid value",
      };
    });
  }

  const headerRetry = Number(resp.headers.get("Retry-After"));
  const bodyRetry = typeof body?.retry_after === "number" ? body.retry_after : NaN;
  const retryAfter = Number.isFinite(bodyRetry)
    ? bodyRetry
    : Number.isFinite(headerRetry) && headerRetry > 0
      ? headerRetry
      : undefined;

  const extra: Record<string, unknown> = {};
  for (const [k, v] of Object.entries(body ?? {})) {
    if (!["detail", "error", "retry_after"].includes(k)) extra[k] = v;
  }
  return { status: resp.status, code, message, retryAfter, extra, fieldErrors };
}

function redirectToLogin(): void {
  if (typeof window === "undefined") return;
  const { pathname, search, hash } = window.location;
  const isAuthPage =
    pathname === "/login" ||
    pathname === "/signup" ||
    pathname.startsWith("/signup/") ||
    pathname === "/verify" ||
    pathname === "/forgot-password" ||
    pathname === "/reset-password" ||
    pathname.startsWith("/auth/");
  if (!isAuthPage) {
    window.location.href = `/login?next=${encodeURIComponent(pathname + search + hash)}`;
  }
}

/** Fetch and return body, status and headers; throws ApiError on any non-2xx or network failure. */
export async function apiRequest<TResponse, TBody = unknown>(
  options: ApiRequestOptions<TBody>,
): Promise<ApiResponse<TResponse>> {
  const { path, method = "GET", body, headers, timeoutMs, noAuthRedirect, nextOptions } = options;

  const merged = new Headers(nextOptions?.headers || undefined);
  for (const [k, v] of Object.entries(headers ?? {})) merged.set(k, v);
  if (!merged.has("Accept")) merged.set("Accept", "application/json");
  const hasBody = body !== undefined && body !== null && method !== "GET" && method !== "DELETE";
  if (hasBody && !merged.has("Content-Type")) merged.set("Content-Type", "application/json");

  const controller = timeoutMs ? new AbortController() : undefined;
  const timer = controller ? setTimeout(() => controller.abort(), timeoutMs) : undefined;

  let response: Response;
  try {
    response = await fetch(buildUrl(path), {
      credentials: "include",
      ...nextOptions,
      method,
      headers: merged, // after nextOptions: the merged headers always win
      body: hasBody ? JSON.stringify(body) : undefined,
      signal: controller?.signal ?? nextOptions?.signal,
    });
  } catch (e) {
    const aborted = e instanceof DOMException && e.name === "AbortError";
    const error: ApiError = {
      status: 0,
      code: aborted ? "timeout" : "network_error",
      message: aborted
        ? "The server did not answer in time."
        : "Could not reach the server. Check your connection and try again.",
      extra: {},
    };
    throw error;
  } finally {
    if (timer) clearTimeout(timer);
  }

  if (!response.ok) {
    const error = await toApiError(response);
    if (response.status === 401 && !noAuthRedirect) redirectToLogin();
    throw error;
  }
  if (response.status === 204) {
    return { data: undefined as TResponse, status: response.status, headers: response.headers };
  }
  const data = isJson(response)
    ? ((await response.json()) as TResponse)
    : ((await response.text()) as unknown as TResponse);
  return { data, status: response.status, headers: response.headers };
}

/** apiRequest, returning only the body. */
export async function apiFetch<TResponse, TBody = unknown>(options: ApiRequestOptions<TBody>): Promise<TResponse> {
  return (await apiRequest<TResponse, TBody>(options)).data;
}
