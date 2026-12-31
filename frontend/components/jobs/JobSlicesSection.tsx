// SPDX-License-Identifier: AGPL-3.0-only
// components/jobs/JobSlicesSection.tsx — slice jobs of one analysis; outputs load on demand.
"use client";

import { ChevronDown, Loader2, Scissors } from "lucide-react";
import Link from "next/link";
import { useCallback, useState } from "react";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { SliceManifestView } from "@/components/slicing/SliceManifestView";
import { type ApiError, isApiError } from "@/lib/api/client";
import { formatLocalTime } from "@/lib/api/errors";
import { getJobSlices, type SliceJobSummary } from "@/lib/api/jobs";
import { getSliceJob, isSliceTerminal } from "@/lib/api/slices";
import { usePolling } from "@/lib/usePolling";
import type { SliceResultManifest } from "@/types/slicing";

const SLICE_STATUS: Record<string, string> = {
  queued: "Queued",
  running: "Running",
  complete: "Complete",
  completed: "Complete",
  failed: "Failed",
  expired: "Expired",
};

export default function JobSlicesSection({ jobId, canSlice }: { jobId: string; canSlice: boolean }) {
  const [slices, setSlices] = useState<SliceJobSummary[] | null>(null);
  const [error, setError] = useState<ApiError | null>(null);

  const load = useCallback(async () => {
    try {
      const res = await getJobSlices(jobId);
      setSlices(res.slices);
      setError(null);
    } catch (e) {
      if (isApiError(e)) setError(e);
      throw e;
    }
  }, [jobId]);

  usePolling(load, 5000, !!slices && slices.some((s) => !isSliceTerminal(s.status)));

  return (
    <section aria-labelledby="slices-title" className="rounded-2xl border border-slate-800 bg-slate-900/50 p-5 sm:p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h3 id="slices-title" className="flex items-center gap-2 text-lg font-semibold text-slate-100">
          <Scissors aria-hidden className="h-5 w-5 text-emerald-400" />
          Slices
        </h3>
        {canSlice && (
          <Link
            href={`/slices?job=${encodeURIComponent(jobId)}`}
            className="inline-flex min-h-10 items-center rounded-lg border border-emerald-600/60 px-4 text-sm font-medium text-emerald-200 hover:bg-emerald-900/30 focus-visible:outline-2 focus-visible:outline-emerald-400"
          >
            Open in slicer
          </Link>
        )}
      </div>
      {error && <ApiErrorPanel className="mt-4" error={error} onRetry={() => void load().catch(() => undefined)} />}
      {slices === null && !error && <p className="mt-4 text-sm text-slate-400">Loading slice jobs…</p>}
      {slices && slices.length === 0 && (
        <p className="mt-4 text-sm text-slate-400">
          No slices yet. {canSlice ? "Use the slicer to generate focused views of this analysis." : ""}
        </p>
      )}
      {slices && slices.length > 0 && (
        <ul className="mt-4 space-y-2">
          {slices.map((s) => (
            <SliceJobRow key={s.id} slice={s} />
          ))}
        </ul>
      )}
    </section>
  );
}

function SliceJobRow({ slice }: { slice: SliceJobSummary }) {
  const [open, setOpen] = useState(false);
  const [manifest, setManifest] = useState<SliceResultManifest | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [loading, setLoading] = useState(false);

  async function toggle() {
    const next = !open;
    setOpen(next);
    if (next) {
      setLoading(true);
      setError(null);
      try {
        setManifest(await getSliceJob(slice.id)); // fresh, re-signed links
      } catch (e) {
        if (isApiError(e)) setError(e);
      } finally {
        setLoading(false);
      }
    }
  }

  return (
    <li className="rounded-xl border border-slate-800 bg-slate-950/50">
      <button
        type="button"
        onClick={toggle}
        aria-expanded={open}
        className="flex w-full min-h-12 items-center justify-between gap-3 px-4 py-3 text-left focus-visible:outline-2 focus-visible:outline-emerald-400"
      >
        <span className="min-w-0">
          <span className="block truncate text-sm font-medium capitalize text-slate-100">{slice.mode.replace(/-/g, " ")}</span>
          <span className="block text-xs text-slate-400">
            {formatLocalTime(slice.created_at) ?? ""} · {slice.output_format}
          </span>
        </span>
        <span className="flex shrink-0 items-center gap-2 text-xs text-slate-300">
          {SLICE_STATUS[slice.status] ?? slice.status}
          <ChevronDown aria-hidden className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`} />
        </span>
      </button>
      {open && (
        <div className="border-t border-slate-800 p-4">
          {loading && (
            <p className="flex items-center gap-2 text-sm text-slate-400">
              <Loader2 aria-hidden className="h-4 w-4 animate-spin motion-reduce:animate-none" /> Loading outputs…
            </p>
          )}
          {error && <ApiErrorPanel error={error} />}
          {manifest && <SliceManifestView manifest={manifest} />}
        </div>
      )}
    </li>
  );
}
