// SPDX-License-Identifier: AGPL-3.0-only
// lib/jobSummary.ts — the job page's "what was found", from the job's `summary` (services/result_summary.py).
import type { Job } from "@/lib/api/jobs";
import type { ResolutionSlide } from "@/lib/heroSlideTypes";

const n = (v: number) => v.toLocaleString("en-US");

/** The cycles line: "None", or how many groups and how large the largest is. */
export function cyclesText(c: { groups: number; largest: number } | null | undefined): string | null {
  if (!c) return null;
  if (c.groups === 0) return "None";
  return `${n(c.groups)} ${c.groups === 1 ? "group" : "groups"}, largest ${n(c.largest)} files`;
}

/** The call-resolution picture of a job, as the same slide the demo pages and the home page draw. Null when there is
 * nothing to draw: no summary, or no call that could reach the repository's own code. */
export function resolutionSlide(job: Job): ResolutionSlide | null {
  const c = job.summary?.calls;
  if (!c || c.in_repo_pct == null) return null;
  const inRepo = c.resolved + c.ambiguous + c.unresolved;
  const where = c.scope === "production" ? "production code" : "all code";
  return {
    kind: "resolution",
    demoId: "",
    repo: "",
    title: `${c.in_repo_pct}% of calls into the repository's own code were resolved`,
    caption: `Of ${n(c.sites)} call sites in ${where}, ${n(inRepo)} could reach the repository's own code. Library and run-time calls are left out of the percentage, not guessed.`,
    data: {
      total: c.sites,
      inRepoPct: c.in_repo_pct,
      scope: c.scope,
      parts: [
        { id: "resolved", label: "In this repository", count: c.resolved },
        { id: "external", label: "Libraries", count: c.external },
        { id: "ambiguous", label: "Ambiguous", count: c.ambiguous },
        { id: "unresolved", label: "Unresolved", count: c.unresolved },
        { id: "dynamic", label: "Chosen at run time", count: c.dynamic },
      ],
    },
  };
}
