// SPDX-License-Identifier: AGPL-3.0-only
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";

export function ExperimentHero({ experiment }: { experiment: ExperimentShowcase }) {
  return (
    <header>
      <div className="flex flex-wrap gap-2">
        {experiment.hero.tags.map((tag) => (
          <span
            key={tag}
            className="rounded-full border border-slate-700/70 bg-slate-800/70 px-3 py-1 text-xs text-slate-300"
          >
            {tag}
          </span>
        ))}
      </div>

      <h1 className="mt-5 max-w-4xl text-4xl font-bold tracking-tight text-slate-50 sm:text-5xl">
        {experiment.title}
      </h1>
      <p className="mt-4 max-w-3xl text-base leading-7 text-slate-300 sm:text-lg">
        {experiment.subtitle}
      </p>

      <div className="mt-8 grid grid-cols-2 gap-3 sm:grid-cols-4">
        {experiment.hero.kpis.map((kpi) => (
          <div key={kpi.label} className="rounded-xl bg-slate-800/70 p-4">
            <p className="text-xs uppercase tracking-wide text-slate-400">{kpi.label}</p>
            <p className="mt-2 text-2xl font-bold tabular-nums text-slate-50">{kpi.value}</p>
          </div>
        ))}
      </div>

    </header>
  );
}
