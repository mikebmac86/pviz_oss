// SPDX-License-Identifier: AGPL-3.0-only
// lib/api/usage.ts — GET /usage (API contract v2): limits, current use and service switches.
import { apiFetch } from "@/lib/api/client";

export interface UsageWindow {
  used: number;
  limit: number | null;
  resets_at: string | null;
}

export interface KindUsage {
  active: number;
  concurrent_limit: number;
  last_24h: UsageWindow;
  last_30d?: UsageWindow | null;
}

/** Language-dependent repository size (PVIZ-RELAUNCH-013). When enabled, the SLOC limit of a repository
 * follows its measured language composition; otherwise limits.max_sloc applies to every language. */
export interface LanguageLimits {
  enabled: boolean;
  by_language: Record<string, number>;
  fallback_max_sloc: number;
  predominant_share_pct: number;
  material_share_pct: number;
}

export interface Usage {
  analyses: KindUsage;
  slices: KindUsage;
  rejected_analyses_24h: number;
  rejected_analyses_limit: number;
  limits: { max_sloc: number; max_files: number; max_repo_bytes: number };
  language_limits?: LanguageLimits | null;
  overridden: string[];
  service: { submissions_enabled: boolean; slicing_enabled: boolean };
}

export async function getUsage(): Promise<Usage> {
  return apiFetch<Usage>({ path: "/usage" });
}

/** Analyses the user can still start now (0 when a window or the concurrency limit is full). */
export function analysesAvailable(u: Usage): number {
  const day = (u.analyses.last_24h.limit ?? Infinity) - u.analyses.last_24h.used;
  const month = (u.analyses.last_30d?.limit ?? Infinity) - (u.analyses.last_30d?.used ?? 0);
  const concurrent = u.analyses.concurrent_limit - u.analyses.active;
  return Math.max(0, Math.min(day, month, concurrent));
}

/** Display names of the analyzer's language buckets, in the order the limits table lists them. */
export const LANGUAGE_LABELS: Record<string, string> = {
  python: "Python",
  "typescript/javascript": "JavaScript / TypeScript",
  java: "Java",
  kotlin: "Kotlin",
  go: "Go",
  rust: "Rust",
  ruby: "Ruby",
  csharp: "C#",
  php: "PHP",
  cpp: "C / C++",
  swift: "Swift",
  scala: "Scala",
};

/** The lines-of-code limit as one short value: a number, or "By language" when it depends on the language. */
export function slocLimitSummary(u: Usage): string {
  const ll = u.language_limits;
  if (!ll?.enabled) return u.limits.max_sloc.toLocaleString();
  const values = Object.values(ll.by_language);
  const lo = Math.min(ll.fallback_max_sloc, ...values);
  const hi = Math.max(ll.fallback_max_sloc, ...values);
  return lo === hi ? hi.toLocaleString() : `${lo.toLocaleString()}–${hi.toLocaleString()} by language`;
}
