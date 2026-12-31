// SPDX-License-Identifier: AGPL-3.0-only
// lib/safeNext.ts — only same-site paths may be used as a post-sign-in destination
// (?next=https://evil.example or //evil.example would otherwise be an open redirect).
export function safeNext(raw: string | null | undefined, fallback = "/dashboard"): string {
  if (!raw) return fallback;
  if (!raw.startsWith("/") || raw.startsWith("//") || raw.startsWith("/\\")) return fallback;
  if (/[\u0000-\u001f]/.test(raw)) return fallback;
  return raw;
}
