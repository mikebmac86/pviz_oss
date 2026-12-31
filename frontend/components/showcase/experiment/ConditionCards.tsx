// SPDX-License-Identifier: AGPL-3.0-only
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import { CONDITION_STYLES } from "@/lib/showcase/experiment/utils";

export function ConditionCards({ experiment }: { experiment: ExperimentShowcase }) {
  return (
    <div className="grid gap-4 lg:grid-cols-3">
      {experiment.conditions.map((condition) => (
        <article
          key={condition.id}
          className={`rounded-xl border p-5 ${CONDITION_STYLES[condition.id]}`}
        >
          <p className="text-sm font-semibold">{condition.label}</p>
          <p className="mt-3 text-sm leading-6 text-slate-300">{condition.accessModel}</p>
          <p className="mt-4 text-xs uppercase tracking-wide text-slate-400">Intended use</p>
          <p className="mt-1 text-sm leading-6 text-slate-200">{condition.intendedUse}</p>
        </article>
      ))}
    </div>
  );
}
