// SPDX-License-Identifier: AGPL-3.0-only
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import { formatFraction } from "@/lib/showcase/experiment/utils";

export function AggregateComparison({ experiment }: { experiment: ExperimentShowcase }) {
  return (
    <div tabIndex={0} role="region" aria-label="Scrollable table" className="overflow-x-auto rounded-xl border border-slate-700/70">
      <table className="min-w-full divide-y divide-slate-700/70 text-left text-sm">
        <thead className="bg-slate-800/80 text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th className="px-4 py-3 font-medium">Condition</th>
            <th className="px-4 py-3 font-medium">D1 + D2</th>
            <th className="px-4 py-3 font-medium">Total D1–D5</th>
            <th className="px-4 py-3 font-medium">Interpretation</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800 text-slate-200">
          {experiment.aggregateResults.map((result) => {
            const condition = experiment.conditions.find((c) => c.id === result.condition);
            return (
              <tr key={result.condition} className="bg-slate-900/30">
                <td className="px-4 py-4 font-medium text-slate-50">{condition?.label}</td>
                <td className="px-4 py-4 tabular-nums">
                  {formatFraction(result.d1d2.earned, result.d1d2.possible)}
                </td>
                <td className="px-4 py-4 tabular-nums">
                  {formatFraction(result.total.earned, result.total.possible)}
                </td>
                <td className="px-4 py-4 leading-6 text-slate-300">{result.interpretation}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export function TaskFamilyTable({ experiment }: { experiment: ExperimentShowcase }) {
  return (
    <div tabIndex={0} role="region" aria-label="Scrollable table" className="overflow-x-auto rounded-xl border border-slate-700/70">
      <table className="min-w-full divide-y divide-slate-700/70 text-left text-sm">
        <thead className="bg-slate-800/80 text-xs uppercase tracking-wide text-slate-400">
          <tr>
            <th className="px-4 py-3 font-medium">Task family</th>
            <th className="px-4 py-3 font-medium">What it asks</th>
            <th className="px-4 py-3 font-medium">Best-supported mode</th>
            <th className="px-4 py-3 font-medium">Why</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800 text-slate-200">
          {experiment.taskFamilyGuidance.map((row) => (
            <tr key={row.family} className="bg-slate-900/30 align-top">
              <td className="px-4 py-4 font-medium text-slate-50">{row.label}</td>
              <td className="px-4 py-4 leading-6 text-slate-300">{row.asks}</td>
              <td className="px-4 py-4 leading-6 text-emerald-200">{row.bestSupportedMode}</td>
              <td className="px-4 py-4 leading-6 text-slate-300">{row.why}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
