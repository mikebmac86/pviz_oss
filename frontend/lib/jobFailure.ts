// SPDX-License-Identifier: AGPL-3.0-only
// lib/jobFailure.ts — what the job page shows for a failed analysis, from the job's `failure` (the API says whose side
// the problem is on, whether trying again could help, what to do next and, for a size failure, the numbers) and its
// error code. The wording and the buttons are ours; the meaning is the API's (services/job_outcomes.py).
import { type FailureCategory, type Job, type JobMeasured, type NextStep, OUTCOME_TEXT } from "@/lib/api/jobs";
import { LANGUAGE_LABELS } from "@/lib/api/usage";

export interface FailureAction {
  href: string;
  label: string;
}

export interface FailureView {
  category: FailureCategory;
  /** Small label above the headline: whose side it is. */
  kicker: string;
  headline: string;
  /** The measured numbers as a sentence, for a size failure. */
  numbers: string | null;
  /** The measurement against its limit, for the bar. `pct` is capped at 100. */
  meter: { value: number; limit: number; pct: number } | null;
  guidance: string;
  primary: FailureAction | null;
  secondary: FailureAction | null;
}

export const KICKER: Record<FailureCategory, string> = {
  repository: "Problem with this repository",
  access: "Access",
  limits: "Over a limit",
  service: "On our side",
  canceled: "Canceled",
};

const FEEDBACK: FailureAction = { href: "/dashboard/contact", label: "Send feedback" };
const LIMITS: FailureAction = { href: "/usage", label: "See your limits" };
const n = (v: number) => v.toLocaleString("en-US");

function megabytes(bytes: number): string {
  const mb = bytes / (1024 * 1024);
  return mb >= 100 ? `${Math.round(mb)} MB` : `${mb.toFixed(1)} MB`;
}

/** "JavaScript / TypeScript 61 %, Python 24 %": the largest three shares of the lines in scope. */
function mixText(mix: Record<string, number>): string {
  return Object.entries(mix)
    .sort((a, b) => b[1] - a[1])
    .slice(0, 3)
    .map(([lang, pct]) => `${LANGUAGE_LABELS[lang] ?? lang} ${pct} %`)
    .join(", ");
}

export function measuredText(m: JobMeasured): string {
  if (m.kind === "files") return `${n(m.value)} analyzable files; the limit is ${n(m.limit)}.`;
  if (m.kind === "bytes") return `The checkout is ${megabytes(m.value)}; the limit is ${megabytes(m.limit)}.`;
  const mix = m.language_mix && Object.keys(m.language_mix).length ? ` (${mixText(m.language_mix)})` : "";
  const which = m.rule === "universal" || m.rule === "override" ? "The limit is" : "The limit for this language mix is";
  return `${n(m.value)} lines of code in scope${mix}. ${which} ${n(m.limit)}.`;
}

function guidance(step: NextStep, jobId: string): string {
  switch (step) {
    case "check_address":
      return "Check the repository address, then submit it again.";
    case "add_token":
      return "Tick “This is a private repository” and add an access token with read access.";
    case "see_limits":
      return "Your limits show what size fits. A smaller repository, or one with fewer languages in it, will go through.";
    case "reduce_scope":
      return "This repository is too large or too complex for one analysis. A smaller repository will go through.";
    case "try_again":
      return "This is not a problem with your repository. Trying again usually works.";
    case "try_later":
      return "Try again in a few minutes.";
    case "send_feedback":
      return `If this keeps happening, send feedback and quote this analysis: ${jobId}.`;
  }
}

/** What to show for a failed job, or null when the API did not describe the failure (an older API): the page then
 * keeps its plain message. */
export function failureView(job: Job): FailureView | null {
  const f = job.failure;
  if (job.status !== "failed" || !f) return null;
  const retry: FailureAction = {
    href: `/jobs/new?repo=${encodeURIComponent(job.repo_url)}${job.branch ? `&branch=${encodeURIComponent(job.branch)}` : ""}`,
    label: "Analyze again",
  };
  let primary: FailureAction | null = null;
  let secondary: FailureAction | null = null;
  switch (f.next_step) {
    case "check_address":
    case "add_token":
      primary = { ...retry, label: "Edit and resubmit" };
      break;
    case "see_limits":
      primary = LIMITS;
      break;
    case "reduce_scope":
      primary = { href: "/jobs/new", label: "Analyze a different repository" };
      secondary = LIMITS;
      break;
    case "try_again":
      primary = retry;
      secondary = FEEDBACK;
      break;
    case "try_later":
      primary = retry;
      break;
    case "send_feedback":
      primary = FEEDBACK;
      secondary = f.retryable ? retry : null;
      break;
  }
  const m = f.measured ?? null;
  return {
    category: f.category,
    kicker: KICKER[f.category],
    headline: (job.error_code && OUTCOME_TEXT[job.error_code]) || job.error_message || "The analysis failed.",
    numbers: m ? measuredText(m) : null,
    meter: m && m.limit > 0 ? { value: m.value, limit: m.limit, pct: Math.min(100, Math.round((100 * m.value) / m.limit)) } : null,
    guidance: guidance(f.next_step, job.id),
    primary,
    secondary,
  };
}
