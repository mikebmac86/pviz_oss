// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/SliceManifestView.tsx — a slice job's outputs; download links come from the
// manifest, which the API re-signs on every GET, so they are fetched right before use.
"use client";

import { Download } from "lucide-react";
import { formatBytes } from "@/lib/api/jobs";
import type { SliceResultManifest } from "@/types/slicing";

export function SliceManifestView({ manifest }: { manifest: SliceResultManifest }) {
  if (manifest.status === "failed") {
    return (
      <p role="alert" className="rounded-lg border border-red-500/40 bg-red-950/40 p-3 text-sm text-red-50">
        The slice job failed{manifest.error ? `: ${manifest.error}` : "."} It was not counted against your slice allowance.
      </p>
    );
  }
  // A finished slice job whose files were deleted with the analysis's stored results: the API reports
  // status "complete" with no artifacts and errorCode ARTIFACT_EXPIRED (never a status "expired").
  if (manifest.status === "expired" || manifest.errorCode === "ARTIFACT_EXPIRED") {
    return (
      <p className="text-sm text-slate-300">
        These slice outputs have expired and were deleted with the stored results of the analysis. Run the
        analysis again to slice it.
      </p>
    );
  }
  if (manifest.artifacts.length === 0) {
    return <p className="text-sm text-slate-400">No outputs yet.</p>;
  }
  return (
    <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2" aria-label="Slice outputs">
      {manifest.artifacts.map((a) => (
        <li key={`${a.sliceId}-${a.format}`} className="flex min-w-0 items-center justify-between gap-3 rounded-lg border border-slate-800 bg-slate-950 px-3 py-2">
          <div className="min-w-0">
            <p className="truncate text-sm font-medium text-slate-200">{a.sliceId}</p>
            <p className="text-xs text-slate-400">
              {a.format} · {formatBytes(a.sizeBytes ?? null)}
            </p>
          </div>
          <a
            href={a.downloadUrl}
            download={a.filename}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex min-h-9 shrink-0 items-center gap-1.5 rounded-md border border-slate-700 bg-slate-800 px-3 text-xs font-medium text-slate-100 hover:bg-slate-700 focus-visible:outline-2 focus-visible:outline-emerald-400"
            aria-label={`Download ${a.sliceId} (${a.format})`}
          >
            <Download aria-hidden className="h-3.5 w-3.5" />
            Download
          </a>
        </li>
      ))}
    </ul>
  );
}
