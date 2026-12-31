// SPDX-License-Identifier: AGPL-3.0-only
// app/(dashboard)/jobs/[id]/page.tsx — one analysis: status, outcome, downloads, slices.
"use client";

import { Download, ExternalLink, FileText, Loader2, RotateCcw } from "lucide-react";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useState } from "react";
import { FailurePanel } from "@/components/jobs/FailurePanel";
import JobSlicesSection from "@/components/jobs/JobSlicesSection";
import { ResultSummary } from "@/components/jobs/ResultSummary";
import { JobStatusBadge } from "@/components/jobs/JobStatusBadge";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { type ApiError, isApiError } from "@/lib/api/client";
import { formatLocalTime } from "@/lib/api/errors";
import {
  type ArtifactKind,
  cancelJob,
  freshArtifactUrl,
  getJob,
  isTerminal,
  type Job,
  OUTCOME_TEXT,
  repoDisplayName,
  usageNote,
} from "@/lib/api/jobs";
import { providerLabel } from "@/lib/providers";
import { usePolling } from "@/lib/usePolling";

/** Outcomes whose server message adds what the user needs: the measured size, language mix and limit,
 * or what could not be analyzed (PVIZ-RELAUNCH-013). Other failures keep only the outcome text. */
const DETAILED_OUTCOMES = new Set(["REPO_TOO_MANY_SLOC", "ANALYSIS_INCOMPLETE"]);

export default function JobPage() {
  return (
    <Suspense fallback={null}>
      <JobDetail />
    </Suspense>
  );
}

const SUBMITTED: Record<string, string> = {
  queued: "Your analysis was accepted and queued. It starts automatically when an analysis slot is free.",
  deferred:
    "Your analysis was accepted. The queue did not confirm it in time, so the system will enqueue it automatically shortly. You do not need to submit it again.",
  replayed: "This analysis was already submitted; you are seeing the existing one. No duplicate was created.",
};

const STATE_TEXT: Record<string, string> = {
  queued: "Waiting for a free analysis slot. It starts automatically; you can leave this page.",
  running: "Cloning and analyzing the repository. This usually takes a few minutes for small repositories.",
  cancel_requested: "Cancellation requested. The analysis stops at its next checkpoint.",
};

function JobDetail() {
  const { id } = useParams<{ id: string }>();
  const submitted = useSearchParams().get("submitted");
  const [job, setJob] = useState<Job | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [cancelError, setCancelError] = useState<ApiError | null>(null);
  const [canceling, setCanceling] = useState(false);

  const load = useCallback(async () => {
    try {
      setJob(await getJob(id));
      setError(null);
    } catch (e) {
      if (isApiError(e)) setError(e);
      throw e;
    }
  }, [id]);

  usePolling(load, 4000, !!job && !isTerminal(job.status));

  async function cancel() {
    if (!job || canceling) return;
    setCanceling(true);
    setCancelError(null);
    try {
      await cancelJob(job.id);
      await load();
    } catch (e) {
      if (isApiError(e)) setCancelError(e);
    } finally {
      setCanceling(false);
    }
  }

  if (error && !job) {
    return (
      <div className="mx-auto max-w-3xl space-y-4">
        <ApiErrorPanel error={error} onRetry={() => void load().catch(() => undefined)} />
        <Link href="/jobs" className="text-sm text-emerald-300 underline underline-offset-4">
          Back to your analyses
        </Link>
      </div>
    );
  }
  if (!job) {
    return (
      <p className="flex items-center gap-2 text-slate-300" role="status">
        <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" /> Loading analysis…
      </p>
    );
  }

  const name = repoDisplayName(job.repo_url);
  const outcome = job.error_code ? OUTCOME_TEXT[job.error_code] : undefined;
  const expired = job.status === "completed" && !job.artifacts_available;
  const canCancel = job.status === "queued" || job.status === "running";
  const note = usageNote(job.usage_state);
  // A failed job the API described gets the panel (whose side, the numbers, what to do); without that description
  // (an older API) the page keeps its plain message.
  const described = job.status === "failed" && !!job.failure;

  return (
    <div className="mx-auto max-w-5xl space-y-6">
      {submitted && SUBMITTED[submitted] && (
        <div role="status" className="rounded-xl border border-emerald-600/40 bg-emerald-950/40 p-4 text-sm text-emerald-50">
          {SUBMITTED[submitted]}
        </div>
      )}

      <section className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <h2 className="break-words text-xl font-semibold text-slate-50 sm:text-2xl">{name}</h2>
            <p className="mt-1 text-sm text-slate-400">
              {job.branch ? `Ref ${job.branch}` : "Default branch"} ·{" "}
              <a href={job.repo_url} target="_blank" rel="noopener noreferrer" className="inline-flex items-center gap-1 text-emerald-300 hover:underline">
                View on {providerLabel(job.provider)} <ExternalLink aria-hidden className="h-3.5 w-3.5" />
              </a>
            </p>
          </div>
          <JobStatusBadge status={job.status} />
        </div>

        <div aria-live="polite" className="mt-4 space-y-2 text-sm text-slate-300">
          {STATE_TEXT[job.status] && <p>{STATE_TEXT[job.status]}</p>}
          {job.status === "failed" && !described && <p className="text-red-200">{outcome ?? job.error_message ?? "The analysis failed."}</p>}
          {job.status === "failed" && !described && outcome && job.error_message && DETAILED_OUTCOMES.has(job.error_code ?? "") && (
            <p className="text-slate-400">{job.error_message}</p>
          )}
          {job.status === "canceled" && <p>The analysis was canceled.</p>}
          {job.status === "completed" && job.error_code === "VALIDATION_WARNING" && <p className="text-amber-200">{OUTCOME_TEXT.VALIDATION_WARNING}</p>}
          {job.status === "completed" && job.error_code === "ANALYSIS_PARTIAL" && (
            <p className="text-amber-200">
              {OUTCOME_TEXT.ANALYSIS_PARTIAL}
              {job.error_message ? ` ${job.error_message.replace(/^Completed with reduced coverage: /, "Not covered: ")}` : ""}
            </p>
          )}
          {job.status === "completed" && job.error_code === "SYNTAX_RECOVERED" && (
            <p className="text-slate-300">
              {OUTCOME_TEXT.SYNTAX_RECOVERED}
              {job.error_message
                ? ` ${job.error_message.replace(/^Completed; some files were read with syntax recovery: /, "Affected: ")}`
                : ""}
            </p>
          )}
          {note && isTerminal(job.status) && !described && <p className="text-slate-400">{note}</p>}
        </div>
        {described && <FailurePanel job={job} note={note} />}

        <dl className="mt-5 grid grid-cols-2 gap-3 text-sm sm:grid-cols-4">
          <Fact label="Submitted" value={formatLocalTime(job.created_at) ?? "—"} />
          <Fact label="Started" value={formatLocalTime(job.started_at) ?? "—"} />
          <Fact label="Finished" value={formatLocalTime(job.completed_at) ?? "—"} />
          <Fact label="Retries" value={String(job.retry_count)} />
          <Fact label="Source files" value={job.file_count != null ? job.file_count.toLocaleString() : "—"} />
          <Fact label="Lines of code" value={job.sloc != null ? job.sloc.toLocaleString() : "—"} />
          {job.artifacts_expire_at && <Fact label="Results available until" value={formatLocalTime(job.artifacts_expire_at) ?? "—"} />}
        </dl>

        <div className="mt-5 flex flex-wrap gap-3">
          {canCancel && (
            <button
              type="button"
              onClick={cancel}
              disabled={canceling}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-red-500/50 px-4 text-sm font-medium text-red-200 hover:bg-red-950/40 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-red-400"
            >
              {canceling && <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" />}
              Cancel analysis
            </button>
          )}
          {((job.status === "failed" && !described) || job.status === "canceled" || expired) && (
            <Link
              href={`/jobs/new?repo=${encodeURIComponent(job.repo_url)}${job.branch ? `&branch=${encodeURIComponent(job.branch)}` : ""}`}
              className="inline-flex min-h-10 items-center gap-2 rounded-lg border border-slate-700 px-4 text-sm font-medium text-slate-100 hover:bg-slate-800 focus-visible:outline-2 focus-visible:outline-emerald-400"
            >
              <RotateCcw aria-hidden className="h-4 w-4" />
              Analyze again
            </Link>
          )}
        </div>
        {cancelError && <ApiErrorPanel className="mt-4" error={cancelError} />}
      </section>

      {job.status === "completed" && <ResultSummary job={job} />}

      {job.status === "completed" && (
        <Downloads job={job} expired={expired} onExpired={() => void load().catch(() => undefined)} />
      )}

      {job.status === "completed" && <JobSlicesSection jobId={job.id} canSlice={job.artifacts_available} />}
    </div>
  );
}

function Fact({ label, value }: { label: string; value: string }) {
  return (
    <div className="min-w-0 rounded-lg border border-slate-800 bg-slate-950/50 p-3">
      <dt className="text-xs text-slate-400">{label}</dt>
      <dd className="mt-1 truncate font-medium text-slate-100" title={value}>{value}</dd>
    </div>
  );
}

const DOWNLOADS: { kind: ArtifactKind; title: string; text: string }[] = [
  { kind: "standard", title: "Analysis bundle", text: "The complete structured analysis in readable JSON." },
  // The START_HERE guide is not offered here for now: it describes using the bundle inside an agent
  // workflow, not a one-off analysis. The API still returns its link (ArtifactKind "start_here").
];

function Downloads({ job, expired, onExpired }: { job: Job; expired: boolean; onExpired: () => void }) {
  const [busy, setBusy] = useState<ArtifactKind | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  async function download(kind: ArtifactKind) {
    setBusy(kind);
    setError(null);
    // Open the tab synchronously (popup blockers), then point it at a link fetched just now. Its opener is
    // cleared first: the storage page it goes to must not get a handle back to the app (window.opener).
    const tab = window.open("", "_blank");
    if (tab) tab.opener = null;
    try {
      const url = await freshArtifactUrl(job.id, kind);
      if (tab) tab.location.href = url;
      else window.location.assign(url);
    } catch (e) {
      tab?.close();
      if (isApiError(e)) {
        setError(e);
        if (e.code === "artifact_expired") onExpired();
      }
    } finally {
      setBusy(null);
    }
  }

  if (expired) {
    return (
      <section className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
        <h3 className="text-lg font-semibold text-slate-100">Results expired</h3>
        <p className="mt-2 text-sm text-slate-300">
          The results of this analysis were deleted after the retention period. Start a new analysis to get fresh results.
        </p>
      </section>
    );
  }
  return (
    <section aria-labelledby="downloads-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
      <h3 id="downloads-title" className="text-lg font-semibold text-slate-100">Results</h3>
      <p className="mt-1 text-sm text-slate-400">Each download link is created when you click and is valid for a short time.</p>
      <ul className="mt-4 grid grid-cols-1 gap-3 md:grid-cols-3">
        {DOWNLOADS.map((d) => (
          <li key={d.kind} className="flex min-w-0 flex-col justify-between gap-3 rounded-xl border border-slate-800 bg-slate-950/50 p-4">
            <div className="min-w-0">
              <p className="flex items-center gap-2 font-medium text-slate-100">
                <FileText aria-hidden className="h-4 w-4 shrink-0 text-emerald-400" />
                <span className="break-words">{d.title}</span>
              </p>
              <p className="mt-1 text-sm text-slate-400">{d.text}</p>
            </div>
            <button
              type="button"
              onClick={() => void download(d.kind)}
              disabled={busy !== null}
              className="inline-flex min-h-10 w-full items-center justify-center gap-2 rounded-lg bg-emerald-600 px-3 text-sm font-medium text-slate-950 hover:bg-emerald-500 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
            >
              {busy === d.kind ? <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" /> : <Download aria-hidden className="h-4 w-4" />}
              Download
            </button>
          </li>
        ))}
      </ul>
      {error && <ApiErrorPanel className="mt-4" error={error} />}
    </section>
  );
}
