// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseArchiveGrid.tsx
//
// Fixes applied vs. original draft:
//   - Single-item state handled: renders a featured card layout instead of a
//     sparse 3-col grid when only one showcase exists.
//   - Empty state preserved.
//   - Palette aligned to slate/emerald design system.

import Link from "next/link";
import type { ShowcaseItem } from "@/lib/showcase/types";
import { formatMonthLabel } from "@/lib/showcase/format";

type Props = {
  items: ShowcaseItem[];
  featuredSlug?: string | null;
};

export function ShowcaseArchiveGrid({ items, featuredSlug }: Props) {
  if (!items.length) {
    return (
      <div className="rounded-2xl border border-slate-700/60 bg-slate-800/40 p-8 text-center">
        <p className="text-sm text-slate-400">No showcases published yet.</p>
        <p className="mt-1 text-xs text-slate-400">
          The first showcase will appear here when published.
        </p>
      </div>
    );
  }

  // Single-item: render as a prominent featured card rather than a sparse grid.
  if (items.length === 1) {
    return (
      <div>
        <ShowcaseCard item={items[0]} isFeatured={true} prominent />
        <p className="mt-4 text-center text-xs text-slate-400">
          More showcases will be added monthly.
        </p>
      </div>
    );
  }

  return (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
      {items.map((it) => (
        <ShowcaseCard
          key={it.slug}
          item={it}
          isFeatured={Boolean(featuredSlug && it.slug === featuredSlug)}
        />
      ))}
    </div>
  );
}

// ─── Internal card ────────────────────────────────────────────────────────────

function ShowcaseCard({
  item,
  isFeatured,
  prominent = false,
}: {
  item: ShowcaseItem;
  isFeatured: boolean;
  prominent?: boolean;
}) {
  const repoLabel =
    item.repo?.owner && item.repo?.name
      ? `${item.repo.owner}/${item.repo.name}`
      : item.repo?.name ?? item.repo?.owner ?? null;

  return (
    <Link
      href={`/showcase/${item.slug}`}
      className={`group flex h-full flex-col rounded-2xl border border-slate-700/60 bg-slate-800/60 shadow-sm transition hover:-translate-y-0.5 hover:border-slate-600 hover:bg-slate-800/80 ${
        prominent ? "p-8" : "p-5"
      }`}
    >
      <div className="flex items-center justify-between gap-3">
        <div className="text-xs text-slate-400">
          {item.month ? formatMonthLabel(item.month) : "—"}
        </div>
        {isFeatured ? (
          <span className="rounded-full bg-emerald-600 px-2 py-1 text-xs font-medium text-slate-950">
            Featured
          </span>
        ) : item.kind === "addendum" ? (
          <span className="rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-1 text-xs font-medium text-amber-200">
            Addendum{item.preview ? " · preview" : ""}
          </span>
        ) : null}
      </div>

      <div
        className={`mt-2 font-semibold tracking-tight text-slate-50 ${
          prominent ? "text-2xl" : "text-lg"
        }`}
      >
        {item.title}
      </div>

      {item.subtitle ? (
        <div className="mt-1 text-sm text-slate-400">{item.subtitle}</div>
      ) : null}

      {/* KPI chips — only show on prominent card */}
      {prominent && (item.hero?.kpis?.length ?? 0) > 0 ? (
        <div className="mt-4 flex flex-wrap gap-2">
          {item.hero!.kpis!.slice(0, 4).map((k) => (
            <span
              key={k.label}
              className="rounded-lg border border-slate-700/60 bg-slate-900/50 px-3 py-1 text-xs text-slate-300"
            >
              <span className="text-slate-400">{k.label}:</span> {k.value}
            </span>
          ))}
        </div>
      ) : null}

      {/* Tags */}
      <div className="mt-4 flex flex-wrap gap-2">
        {repoLabel ? (
          <span className="rounded-full border border-slate-700/60 bg-slate-900/40 px-2.5 py-1 text-xs text-slate-400">
            {repoLabel}
          </span>
        ) : null}
        {(item.languages ?? []).slice(0, 2).map((lang) => (
          <span
            key={lang}
            className="rounded-full border border-slate-700/60 bg-slate-900/40 px-2.5 py-1 text-xs text-slate-400"
          >
            {lang}
          </span>
        ))}
        {(item.themes ?? []).slice(0, 3).map((t) => (
          <span
            key={t}
            className="rounded-full border border-slate-700/60 bg-slate-900/40 px-2.5 py-1 text-xs text-slate-400"
          >
            {t}
          </span>
        ))}
      </div>

      {(item.summary?.length ?? 0) > 0 ? (
        <div className="mt-4 text-sm text-slate-400 line-clamp-2">
          {item.summary![0]}
        </div>
      ) : null}

      <div className="mt-auto pt-4 text-sm font-medium text-emerald-400 transition-colors group-hover:text-emerald-300">
        Open →
      </div>
    </Link>
  );
}