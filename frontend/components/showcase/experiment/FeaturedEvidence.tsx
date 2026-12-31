// SPDX-License-Identifier: AGPL-3.0-only
import Link from "next/link";
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import type { EvidenceExplorerTask } from "@/lib/showcase/experiment/mapEvidenceTasks";
import { TASK_FAMILY_LABELS } from "@/lib/showcase/experiment/utils";

type Props = {
  experiment: ExperimentShowcase;
  tasks: EvidenceExplorerTask[];
};

const ARTIFACT_ORDER = [
  "Prompt",
  "Ground truth",
  "Assessment",
  "Scores",
  "Anomalies",
  "Task methodology",
] as const;

export function FeaturedEvidence({ experiment, tasks }: Props) {
  const featuredTasks = experiment.featuredTaskIds
    .map((id) => tasks.find((t) => t.id === id))
    .filter((t): t is EvidenceExplorerTask => t !== undefined);

  if (featuredTasks.length === 0) return null;

  const task = featuredTasks[0];
  const explorerHref = `/showcase/${experiment.slug}/evidence`;
  const orderedArtifacts = ARTIFACT_ORDER.flatMap((label) => {
    const href = task.artifacts[label];
    return href ? [{ label, href }] : [];
  });

  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">

      {/* Left: explainer */}
      <div className="flex flex-col justify-center gap-5">
        <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-400">
          Example task packet
        </p>

        <p className="text-sm leading-6 text-slate-300">
          Each task packet contains what is needed to review how a result was
          reached — the original prompt, a source-grounded ground-truth
          card, per-condition transcripts and metadata, and the final assessment
          with dimension scores.
        </p>

        <ul className="space-y-3 text-sm">
          {[
            ["Task packet", "prompt, ground truth, assessment, scores, and anomaly notes where applicable."],
            ["Condition records", "full transcripts and run metadata for Raw, PViz-assisted, and PViz Solo."],
            ["28 task packets", "one for each of the 7 repositories × 4 tasks in the benchmark."],
          ].map(([term, detail]) => (
            <li key={term} className="flex gap-3 text-slate-400">
              <span className="mt-0.5 shrink-0 text-emerald-400">→</span>
              <span>
                <span className="font-medium text-slate-200">{term}</span>
                {" — "}
                {detail}
              </span>
            </li>
          ))}
        </ul>

        <Link
          href={explorerHref}
          className="group rounded-xl border border-emerald-400/35 bg-emerald-500/10 p-4 transition-colors hover:border-emerald-300/60 hover:bg-emerald-500/15"
        >
          <span className="flex items-center justify-between gap-4">
            <span>
              <span className="block text-xl font-semibold text-emerald-200">
                Browse the full evidence explorer
              </span>
              <span className="mt-1 block text-xs leading-5 text-slate-300">
                Filter and inspect all 28 task packets, including scores,
                transcripts, metadata, ground truth, and assessment records.
              </span>
            </span>
          </span>
        </Link>
      </div>

      {/* Right: task card */}
      <div className="space-y-2">
        <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-400">
          Example
        </p>
        <article className="rounded-xl border border-slate-700/70 bg-slate-800/35 p-5">
        <p className="text-xs text-slate-400">
          {task.language} · {task.repository}
        </p>

        <p className="mt-1 text-xs text-slate-400">
          {TASK_FAMILY_LABELS[task.family]}
        </p>

        <h3 className="mt-2 font-semibold text-slate-100">{task.label}</h3>

        {task.finding && (
          <p className="mt-3 rounded-lg border border-emerald-500/25 bg-emerald-500/10 p-3 text-xs leading-5 text-emerald-100">
            {task.finding}
          </p>
        )}

        <div className="mt-5 border-t border-slate-700/60 pt-4">
          <p className="text-xs font-semibold text-slate-400">Task packet</p>
          <div className="mt-2 flex flex-wrap gap-2">
            {orderedArtifacts.map(({ label, href }) => (
              <a
                key={label}
                href={href}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 rounded-md border border-slate-700/70 bg-slate-900/40 px-3 py-1.5 text-xs font-semibold text-emerald-300 transition-colors hover:border-slate-500 hover:text-emerald-200"
              >
                {label} ↗
              </a>
            ))}
          </div>
        </div>

        <div className="mt-4 border-t border-slate-700/60 pt-4">
          <p className="text-xs font-semibold text-slate-400">Condition records</p>
          <div className="mt-2 grid gap-2 sm:grid-cols-3">
            {Object.entries(task.conditions).map(([condition, files]) => (
              <div
                key={condition}
                className="rounded-md border border-slate-700/70 bg-slate-900/25 p-2"
              >
                <p className="text-xs font-semibold capitalize text-slate-300">
                  {condition}
                </p>
                <div className="mt-1.5 flex flex-wrap gap-2">
                  <a
                    href={files.transcript}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs font-semibold text-emerald-300 hover:text-emerald-200"
                  >
                    Transcript ↗
                  </a>
                  <a
                    href={files.metadata}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="text-xs font-semibold text-emerald-300 hover:text-emerald-200"
                  >
                    Metadata ↗
                  </a>
                </div>
              </div>
            ))}
          </div>
        </div>
      </article>
      </div>
    </div>
  );
}