// SPDX-License-Identifier: AGPL-3.0-only
// Small builders shared by the page tests: API errors as lib/api/client.ts throws them, JSON responses for a
// stubbed fetch, and a readable view of the requests a page sent through that stub.
import type { Mock } from "vitest";

import type { ApiError } from "@/lib/api/client";

export function apiError(status: number, code: string, message = "", more: Partial<ApiError> = {}): ApiError {
  return { status, code, message, extra: {}, ...more };
}

export function json(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

export interface SentRequest {
  url: string;
  method: string;
  headers: Headers;
  body: unknown;
  rawBody: string | undefined;
}

/** Every request made through a stubbed fetch, with the JSON body parsed. */
export function sentRequests(fetchMock: Mock): SentRequest[] {
  return fetchMock.mock.calls.map(([url, init]) => {
    const i = (init ?? {}) as RequestInit;
    const rawBody = typeof i.body === "string" ? i.body : undefined;
    return {
      url: String(url),
      method: i.method ?? "GET",
      headers: new Headers(i.headers),
      body: rawBody === undefined ? undefined : JSON.parse(rawBody),
      rawBody,
    };
  });
}
