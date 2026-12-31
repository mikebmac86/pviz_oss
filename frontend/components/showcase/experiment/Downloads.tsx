// SPDX-License-Identifier: AGPL-3.0-only
"use client";

import { useState } from "react";
import type { ExperimentShowcase, DownloadCategory } from "@/lib/showcase/experiment/types";

type Props = {
  experiment: ExperimentShowcase;
};

const CATEGORY_LABELS: Record<DownloadCategory, string> = {
  analysis: "Analysis",
  methodology: "Methodology",
  bundles: "Bundles",
};

const CATEGORY_ORDER: DownloadCategory[] = ["analysis", "methodology", "bundles"];

export function ExperimentDownloads({ experiment }: Props) {
  const downloads = experiment.downloads ?? [];

  // Group by category, preserving order within each group.
  // Items without a category fall into "analysis".
  const grouped = new Map<DownloadCategory, typeof downloads>();
  for (const cat of CATEGORY_ORDER) grouped.set(cat, []);

  for (const download of downloads) {
    const cat = download.category ?? "analysis";
    grouped.get(cat)!.push(download);
  }

  const categories = CATEGORY_ORDER
    .map((id) => ({ id, label: CATEGORY_LABELS[id], items: grouped.get(id)! }))
    .filter((cat) => cat.items.length > 0);

  // Hooks run unconditionally, before the early return (rules of hooks).
  const [activeId, setActiveId] = useState(categories[0]?.id ?? "analysis");
  if (downloads.length === 0) return null;
  const active = categories.find((c) => c.id === activeId) ?? categories[0];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap gap-2">
        {categories.map((cat) => (
          <button
            key={cat.id}
            onClick={() => setActiveId(cat.id)}
            className={`rounded-lg border px-4 py-1.5 text-sm font-semibold transition-colors ${
              cat.id === activeId
                ? "border-emerald-400/60 bg-emerald-400/10 text-emerald-200"
                : "border-slate-700/70 bg-slate-800/40 text-slate-400 hover:border-slate-500 hover:text-slate-200"
            }`}
          >
            {cat.label}
            <span className="ml-2 text-xs font-normal opacity-60">{cat.items.length}</span>
          </button>
        ))}
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        {active.items.map((download) => (
          <a
            key={download.href}
            href={download.href}
            target="_blank"
            rel="noopener noreferrer"
            className="rounded-xl border border-slate-700/70 bg-slate-800/45 p-4 transition-colors hover:border-slate-500 hover:bg-slate-800/75"
          >
            <p className="font-semibold text-slate-100">{download.label}</p>

            <p className="mt-2 text-sm leading-6 text-slate-400">
              {download.description}
            </p>

            {download.format && (
              <p className="mt-3 text-xs uppercase tracking-wide text-emerald-300">
                {download.format}
              </p>
            )}
          </a>
        ))}
      </div>
    </div>
  );
}