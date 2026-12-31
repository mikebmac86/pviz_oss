// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseHero.tsx
// Palette aligned to landing page: bg-slate-900 base, slate-700/60 borders,
// emerald-400/500 accents, slate-800/60 cards.

import Image from "next/image";
import type { ShowcaseItem, ShowcaseMetrics } from "@/lib/showcase/types";
import { formatMonthLabel } from "@/lib/showcase/format";

type Props = {
  item: ShowcaseItem;
  metrics: ShowcaseMetrics | null;
};

export function ShowcaseHero({ item, metrics }: Props) {
  const repoLabel =
    item.repo?.owner && item.repo?.name
      ? `${item.repo.owner}/${item.repo.name}`
      : item.repo?.name ?? item.repo?.owner ?? null;

  const tags = [
    item.month ? { key: "month", label: formatMonthLabel(item.month) } : null,
    repoLabel ? { key: "repo", label: repoLabel } : null,
    ...(item.languages ?? []).map((l) => ({ key: `lang:${l}`, label: l })),
    ...(item.themes ?? []).slice(0, 4).map((t) => ({ key: `theme:${t}`, label: t })),
  ].filter(Boolean) as { key: string; label: string }[];

  const kpis: Array<{ label: string; value: string }> =
    (item.hero?.kpis?.length ?? 0) > 0
      ? item.hero!.kpis!
      : metrics?.meta?.bundle
      ? [
          ...(metrics.meta.bundle.nodeCount != null
            ? [{ label: "Nodes", value: String(metrics.meta.bundle.nodeCount) }]
            : []),
          ...(metrics.meta.bundle.edgeCount != null
            ? [{ label: "Edges", value: String(metrics.meta.bundle.edgeCount) }]
            : []),
          ...(metrics.meta.pvizSchema != null
            ? [{ label: "PViz schema", value: metrics.meta.pvizSchema }]
            : []),
          ...(metrics.meta.generatedAt != null
            ? [{ label: "Generated", value: metrics.meta.generatedAt }]
            : []),
        ]
      : [];

  return (
    <section>
      {/* Hero image */}
      {item.assets?.heroImage ? (
        <div className="relative mb-8 h-48 w-full overflow-hidden rounded-2xl bg-slate-800 sm:h-64">
          <Image
            src={item.assets.heroImage}
            alt={`${item.title} hero`}
            fill
            className="object-cover opacity-90"
            priority
          />
        </div>
      ) : null}

      {/* Tag row */}
      {tags.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {tags.map(({ key, label }) => (
            <span
              key={key}
              className="rounded-full border border-slate-700/60 bg-slate-800/60 px-3 py-1 text-xs text-slate-400"
            >
              {label}
            </span>
          ))}
        </div>
      ) : null}

      {/* Title + subtitle */}
      <h1 className="mt-5 text-4xl font-bold tracking-tight text-slate-50">
        {item.title}
      </h1>
      {item.subtitle ? (
        <p className="mt-3 text-base text-slate-300">{item.subtitle}</p>
      ) : null}

      {/* Summary bullets — emerald dot matches landing page accent color */}
      {(item.summary?.length ?? 0) > 0 ? (
        <ul className="mt-5 space-y-2">
          {item.summary!.slice(0, 5).map((s, i) => (
            <li key={i} className="flex gap-3 text-sm text-slate-300">
              <span className="mt-1.5 inline-block h-1.5 w-1.5 flex-shrink-0 rounded-full bg-emerald-400/70" />
              <span>{s}</span>
            </li>
          ))}
        </ul>
      ) : null}

      {/* KPI cards — matches feature card style: rounded-xl bg-slate-800/60 */}
      {kpis.length > 0 ? (
        <div className="mt-8 grid grid-cols-2 gap-3 sm:grid-cols-4">
          {kpis.slice(0, 8).map((k) => (
            <div
              key={k.label}
              className="rounded-xl bg-slate-800/60 p-4 shadow-sm transition-colors hover:bg-slate-800/80"
            >
              <div className="text-xs uppercase tracking-wide text-slate-400">
                {k.label}
              </div>
              <div className="mt-2 text-2xl font-bold text-slate-50 tabular-nums">
                {k.value}
              </div>
            </div>
          ))}
        </div>
      ) : null}
    </section>
  );
}