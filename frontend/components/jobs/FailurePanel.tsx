// SPDX-License-Identifier: AGPL-3.0-only
// components/jobs/FailurePanel.tsx — a failed analysis: whose side it is, what happened, the numbers against the limit,
// what to do next and the button that can actually help. The text comes from lib/jobFailure.ts.
import Link from "next/link";

import type { FailureCategory, Job } from "@/lib/api/jobs";
import { failureView } from "@/lib/jobFailure";

const TONE: Record<FailureCategory, { border: string; kicker: string; bar: string }> = {
  repository: { border: "border-rose-500/40", kicker: "text-rose-300", bar: "bg-rose-400" },
  access: { border: "border-rose-500/40", kicker: "text-rose-300", bar: "bg-rose-400" },
  limits: { border: "border-amber-500/40", kicker: "text-amber-300", bar: "bg-amber-400" },
  service: { border: "border-slate-500/50", kicker: "text-slate-300", bar: "bg-slate-400" },
  canceled: { border: "border-slate-500/50", kicker: "text-slate-300", bar: "bg-slate-400" },
};

const PRIMARY =
  "inline-flex min-h-10 items-center rounded-lg bg-emerald-600 px-4 text-sm font-semibold text-slate-950 hover:bg-emerald-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400";
const SECONDARY =
  "inline-flex min-h-10 items-center rounded-lg border border-slate-600 px-4 text-sm font-medium text-slate-100 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400";

export function FailurePanel({ job, note }: { job: Job; note?: string | null }) {
  const v = failureView(job);
  if (!v) return null;
  const tone = TONE[v.category];
  return (
    <section aria-labelledby="failure-headline" className={`mt-4 space-y-3 rounded-xl border bg-slate-950/60 p-4 sm:p-5 ${tone.border}`}>
      <p className={`text-xs font-semibold uppercase tracking-wider ${tone.kicker}`}>{v.kicker}</p>
      <h3 id="failure-headline" className="text-base font-semibold text-slate-50">
        {v.headline}
      </h3>
      {v.numbers ? <p className="text-sm text-slate-300">{v.numbers}</p> : null}
      {v.meter ? (
        <div aria-hidden className="h-2 overflow-hidden rounded-full bg-slate-800">
          <div className={`h-full ${tone.bar}`} style={{ width: `${v.meter.pct}%` }} />
        </div>
      ) : null}
      <p className="text-sm text-slate-300">{v.guidance}</p>
      {note ? <p className="text-sm text-slate-400">{note}</p> : null}
      {v.primary || v.secondary ? (
        <div className="flex flex-wrap gap-3 pt-1">
          {v.primary ? (
            <Link href={v.primary.href} className={PRIMARY}>
              {v.primary.label}
            </Link>
          ) : null}
          {v.secondary ? (
            <Link href={v.secondary.href} className={SECONDARY}>
              {v.secondary.label}
            </Link>
          ) : null}
        </div>
      ) : null}
    </section>
  );
}
