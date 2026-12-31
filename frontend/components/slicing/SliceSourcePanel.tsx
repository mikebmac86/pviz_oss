// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/SliceSourcePanel.tsx
//
// Choosing what to slice: a completed analysis from the account, or a bundle file dropped on the page.

"use client";

import { type Job, repoDisplayName } from "@/lib/api/jobs";
import type { BundleReference } from "@/types/slicing";

interface SliceSourcePanelProps {
  /** The account's completed analyses; null while loading. */
  sources: Job[] | null;
  bundleRef: BundleReference | null;
  onSelectJob: (jobId: string) => void;
  onFile: (file: File) => void;
}

export function SliceSourcePanel({ sources, bundleRef, onSelectJob, onFile }: SliceSourcePanelProps) {
  return (
    <>
      {/* Source analysis */}
      <div className="mt-5">
        <label htmlFor="slice-source" className="block text-sm font-medium text-slate-200">
          Completed analysis
        </label>
        <select
          id="slice-source"
          value={bundleRef?.jobId ?? ""}
          onChange={(e) => onSelectJob(e.target.value)}
          className="mt-1.5 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2.5 text-slate-100 focus:border-emerald-500 focus:outline-none focus:ring-2 focus:ring-emerald-500/40"
        >
          <option value="">{sources === null ? "Loading your analyses…" : sources.length ? "Choose an analysis" : "No completed analyses available"}</option>
          {bundleRef && !sources?.some((j) => j.id === bundleRef.jobId) && <option value={bundleRef.jobId}>{bundleRef.repo ?? bundleRef.jobId}</option>}
          {sources?.map((j) => (
            <option key={j.id} value={j.id}>
              {repoDisplayName(j.repo_url)} · {new Date(j.created_at).toLocaleDateString()}
            </option>
          ))}
        </select>
        <p className="mt-1.5 text-xs text-slate-400">Or drop a bundle you downloaded from PViz; its analysis is identified from the file.</p>
      </div>

      {/* Drop zone */}
      <div
        className="mt-5 flex min-h-44 cursor-pointer flex-col items-center justify-center rounded-2xl border border-dashed border-slate-500/80 bg-slate-900/45 p-6 text-center transition-all hover:border-emerald-500/80 hover:bg-slate-900/65"
        onDragOver={(event) => event.preventDefault()}
        onDrop={(event) => {
          event.preventDefault();
          const file = event.dataTransfer.files?.[0];
          if (file) onFile(file);
        }}
      >
        <div className="rounded-full border border-slate-600/80 bg-slate-800/80 px-3 py-1 text-xs text-slate-300">
          JSON bundle
        </div>

        <p className="mt-4 text-xl font-semibold text-slate-50">
          Drop PViz bundle here
        </p>
        <p className="mt-1 text-base text-slate-400">
          The readable bundle.json of an analysis, with its top-level job ID.
        </p>

        <label className="mt-5 inline-flex cursor-pointer rounded-lg border border-slate-600 bg-slate-700 px-5 py-2.5 text-base font-medium text-slate-100 transition-colors hover:border-slate-500 hover:bg-slate-600">
          Select file
          <input
            type="file"
            accept=".json,application/json"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) onFile(file);
            }}
          />
        </label>
      </div>
    </>
  );
}
