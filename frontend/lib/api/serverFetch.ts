// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/serverFetch.ts
import { cookies } from "next/headers";
import { apiFetch } from "@/lib/api/client";

export async function apiFetchServer<TResponse, TBody = unknown>(options: {
  path: string;
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  body?: TBody;
  nextOptions?: RequestInit;
}): Promise<TResponse> {
  const cookieStore = cookies();
  const cookieHeader = cookieStore.toString(); // includes pviz_auth if present

  return apiFetch<TResponse, TBody>({
    ...options,
    nextOptions: {
      ...(options.nextOptions ?? {}),
      headers: {
        ...((options.nextOptions?.headers as Record<string, string>) ?? {}),
        cookie: cookieHeader, // ✅ key fix for server-side calls
      },
      // avoid caching auth’d data
      cache: "no-store",
    },
  });
}
