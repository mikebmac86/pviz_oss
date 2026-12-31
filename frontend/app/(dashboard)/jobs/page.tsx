// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/page.tsx — the user's analyses (API v2: GET /jobs → {total, items}).
"use client";

import { Loader2, Plus } from "lucide-react";
import Link from "next/link";
import { useCallback, useState } from "react";
import { JobStatusBadge } from "@/components/jobs/JobStatusBadge";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { type ApiError, isApiError } from "@/lib/api/client";
import { formatLocalTime } from "@/lib/api/errors";
import { isTerminal, type Job, listJobs, OUTCOME_TEXT, repoDisplayName } from "@/lib/api/jobs";
import { usePolling } from "@/lib/usePolling";

const PAGE = 20;

export default function JobsPage() {
  const [jobs, setJobs] = useState<Job[] | null>(null);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(0);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await listJobs(page * PAGE, PAGE);
      setJobs(res.items);
      setTotal(res.total);
      setError(null);
    } catch (e) {
      if (isApiError(e)) setError(e);
      throw e;
    }
  }, [page]);

  usePolling(load, 8000, !!jobs && jobs.some((j) => !isTerminal(j.status)));

  const pages = Math.max(1, Math.ceil(total / PAGE));

  return (
    <div className="space-y-5">
      {total > 0 && (
        <p className="text-sm text-slate-400">{`${total} ${total === 1 ? "analysis" : "analyses"}, newest first.`}</p>
      )}

      {error && <ApiErrorPanel error={error} onRetry={() => void load().catch(() => undefined)} />}

      {jobs === null && !error && (
        <p role="status" className="flex items-center gap-2 text-slate-300">
          <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" /> Loading analyses…
        </p>
      )}

      {jobs && jobs.length === 0 && (
        <div className="rounded-2xl border border-dashed border-slate-700 p-8 text-center">
          <p className="text-lg font-medium text-slate-100">No analyses yet</p>
          <p className="mt-2 text-sm text-slate-400">Submit a repository to get started.</p>
          <Link
            href="/jobs/new"
            className="mt-5 inline-flex min-h-11 items-center gap-2 rounded-lg bg-emerald-600 px-5 font-medium text-slate-950 hover:bg-emerald-500 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
          >
            <Plus aria-hidden className="h-4 w-4" /> New analysis
          </Link>
        </div>
      )}

      {jobs && jobs.length > 0 && (
        <ul className="space-y-3" aria-label="Analyses">
          {jobs.map((job) => (
            <JobRow key={job.id} job={job} />
          ))}
        </ul>
      )}

      {pages > 1 && (
        <nav aria-label="Pagination" className="flex items-center justify-between gap-3 text-sm">
          <button
            type="button"
            onClick={() => setPage((p) => Math.max(0, p - 1))}
            disabled={page === 0}
            className="min-h-10 rounded-lg border border-slate-700 px-4 text-slate-200 hover:bg-slate-800 disabled:opacity-40"
          >
            Previous
          </button>
          <span className="text-slate-400">
            Page {page + 1} of {pages}
          </span>
          <button
            type="button"
            onClick={() => setPage((p) => Math.min(pages - 1, p + 1))}
            disabled={page + 1 >= pages}
            className="min-h-10 rounded-lg border border-slate-700 px-4 text-slate-200 hover:bg-slate-800 disabled:opacity-40"
          >
            Next
          </button>
        </nav>
      )}
    </div>
  );
}

function JobRow({ job }: { job: Job }) {
  const detail =
    job.status === "failed"
      ? (job.error_code && OUTCOME_TEXT[job.error_code]) || "The analysis failed."
      : job.status === "completed" && !job.artifacts_available
        ? "Results expired."
        : job.status === "completed" && (job.error_code === "ANALYSIS_PARTIAL" || job.error_code === "SYNTAX_RECOVERED")
          ? OUTCOME_TEXT[job.error_code]
          : null;
  return (
    <li>
      <Link
        href={`/jobs/${job.id}`}
        className="grid grid-cols-1 gap-2 rounded-xl border border-slate-800 bg-slate-900/50 p-4 transition-colors hover:border-slate-600 hover:bg-slate-900 focus-visible:outline-2 focus-visible:outline-emerald-400 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center sm:gap-4"
      >
        <div className="min-w-0">
          <p className="break-words font-medium text-slate-100">{repoDisplayName(job.repo_url)}</p>
          <p className="mt-0.5 text-xs text-slate-400">
            {formatLocalTime(job.created_at)}
            {job.branch ? ` · ${job.branch}` : ""}
            {job.sloc != null ? ` · ${job.sloc.toLocaleString()} lines` : ""}
          </p>
          {detail && <p className="mt-1 text-sm text-slate-300">{detail}</p>}
        </div>
        <div className="justify-self-start sm:justify-self-end">
          <JobStatusBadge status={job.status} />
        </div>
      </Link>
    </li>
  );
}
