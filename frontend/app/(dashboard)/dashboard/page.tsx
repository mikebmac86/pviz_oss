// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/dashboard/page.tsx — overview: allowance, recent analyses, next steps.
"use client";

import { ArrowRight, Gauge, Plus, Scissors } from "lucide-react";
import Link from "next/link";
import { useCallback, useState } from "react";
import { JobStatusBadge } from "@/components/jobs/JobStatusBadge";
import { AnalysisMeters, AnalysisMetersSkeleton } from "@/components/usage/UsageMeters";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { type ApiError, isApiError } from "@/lib/api/client";
import { formatLocalTime } from "@/lib/api/errors";
import { isTerminal, type Job, listJobs, repoDisplayName } from "@/lib/api/jobs";
import { analysesAvailable, getUsage, type Usage } from "@/lib/api/usage";
import { usePolling } from "@/lib/usePolling";

export default function DashboardPage() {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    try {
      const [u, j] = await Promise.all([getUsage(), listJobs(0, 5)]);
      setUsage(u);
      setJobs(j.items);
      setError(null);
    } catch (e) {
      if (isApiError(e)) setError(e);
      throw e;
    }
  }, []);
  usePolling(load, 10000, !!jobs && jobs.some((j) => !isTerminal(j.status)));

  const available = usage ? analysesAvailable(usage) : null;
  const paused = usage ? !usage.service.submissions_enabled : false;

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          {/* basis-64: on phones the link always sits on its own line, whatever the sentence length (no shift on load). */}
          <div className="min-w-0 flex-1 basis-64">
            <h2 className="text-xl font-semibold text-slate-50">Your allowance</h2>
            <p className="mt-1 text-sm text-slate-400">
              {available === null
                ? error
                  ? "Your allowance could not be loaded."
                  : "Loading…"
                : paused
                  ? "New analyses are temporarily paused. Existing results stay available."
                  : available > 0
                  ? `You can start ${available} ${available === 1 ? "analysis" : "analyses"} now.`
                  : "You cannot start another analysis right now. See your usage for when it frees up."}
            </p>
          </div>
          <Link href="/usage" className="inline-flex min-h-10 items-center gap-1.5 text-sm font-medium text-emerald-300 hover:underline">
            <Gauge aria-hidden className="h-4 w-4" /> Usage and limits
          </Link>
        </div>
        {usage ? (
          <>
            {error && (
              <div className="mt-4">
                <ApiErrorPanel error={error} onRetry={() => void load().catch(() => undefined)} />
              </div>
            )}
            <div className="mt-4">
              <AnalysisMeters usage={usage} />
            </div>
          </>
        ) : (
          /* A failed first load: the error panel takes the skeleton's cell, and the cell keeps the
             skeleton's height, so nothing below moves (P6-V01). */
          <div className="mt-4 grid">
            <div aria-hidden className={`[grid-area:1/1] ${error ? "invisible" : ""}`}>
              <AnalysisMetersSkeleton />
            </div>
            {error && (
              <div className="[grid-area:1/1]">
                <ApiErrorPanel error={error} onRetry={() => void load().catch(() => undefined)} />
              </div>
            )}
          </div>
        )}
      </section>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <section aria-labelledby="recent-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6 lg:col-span-2">
          <div className="flex items-center justify-between gap-3">
            <h2 id="recent-title" className="text-lg font-semibold text-slate-100">Recent analyses</h2>
            <Link href="/jobs" className="inline-flex min-h-10 items-center gap-1 text-sm text-emerald-300 hover:underline">
              All analyses <ArrowRight aria-hidden className="h-4 w-4" />
            </Link>
          </div>
          {jobs === null && (
            <div className="mt-4 grid">
              <ul aria-hidden className={`[grid-area:1/1] divide-y divide-slate-800 ${error ? "invisible" : ""}`}>
                {[0, 1, 2].map((i) => (
                  <li key={i} className="flex min-h-14 items-center justify-between gap-3 py-3">
                    <span className="min-w-0">
                      <span className="flex h-6 items-center"><span className="h-3.5 w-40 rounded bg-slate-800" /></span>
                      <span className="flex h-4 items-center"><span className="h-2.5 w-24 rounded bg-slate-800" /></span>
                    </span>
                    <span className="h-6 w-20 rounded-full bg-slate-800" />
                  </li>
                ))}
              </ul>
              {error && <p className="[grid-area:1/1] text-sm text-slate-400">Recent analyses could not be loaded.</p>}
            </div>
          )}
          {jobs && jobs.length === 0 && (
            <p className="mt-4 text-sm text-slate-400">No analyses yet. Start with a repository.</p>
          )}
          {jobs && jobs.length > 0 && (
            <ul className="mt-4 divide-y divide-slate-800">
              {jobs.map((job) => (
                <li key={job.id}>
                  <Link
                    href={`/jobs/${job.id}`}
                    className="flex min-h-14 items-center justify-between gap-3 py-3 hover:text-emerald-200 focus-visible:outline-2 focus-visible:outline-emerald-400"
                  >
                    <span className="min-w-0">
                      <span className="block truncate font-medium text-slate-100">{repoDisplayName(job.repo_url)}</span>
                      <span className="block text-xs text-slate-400">{formatLocalTime(job.created_at)}</span>
                    </span>
                    <JobStatusBadge status={job.status} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section aria-labelledby="next-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
          <h2 id="next-title" className="text-lg font-semibold text-slate-100">Get started</h2>
          <ul className="mt-4 space-y-3 text-sm">
            <li>
              <Link href="/jobs/new" className="flex min-h-11 items-center gap-3 rounded-lg border border-slate-800 p-3 hover:border-emerald-700 hover:bg-slate-900">
                <Plus aria-hidden className="h-5 w-5 shrink-0 text-emerald-400" />
                <span>
                  <span className="block font-medium text-slate-100">Analyze a repository</span>
                  <span className="block text-slate-400">Any GitHub, GitLab.com or Bitbucket Cloud repository you can read, within your limits.</span>
                </span>
              </Link>
            </li>
            <li>
              <Link href="/slices" className="flex min-h-11 items-center gap-3 rounded-lg border border-slate-800 p-3 hover:border-emerald-700 hover:bg-slate-900">
                <Scissors aria-hidden className="h-5 w-5 shrink-0 text-emerald-400" />
                <span>
                  <span className="block font-medium text-slate-100">Slice a completed analysis</span>
                  <span className="block text-slate-400">Focused views such as hubs, cycles and blast radius.</span>
                </span>
              </Link>
            </li>
          </ul>
        </section>
      </div>
    </div>
  );
}
