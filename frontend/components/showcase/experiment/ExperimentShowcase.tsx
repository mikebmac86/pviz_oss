// SPDX-License-Identifier: AGPL-3.0-only

import type { ShowcaseItem } from "@/lib/showcase/types";
import type { ExperimentShowcase as ExperimentShowcaseData } from "@/lib/showcase/experiment/types";
import { ConditionCards } from "@/components/showcase/experiment/ConditionCards";
import {
  AggregateComparison,
  TaskFamilyTable,
} from "@/components/showcase/experiment/ComparisonTables";
import { ExperimentDownloads } from "@/components/showcase/experiment/Downloads";
import { ExperimentHero } from "@/components/showcase/experiment/ExperimentHero";
import { ExperimentSection } from "@/components/showcase/experiment/ExperimentSection";
import { FeaturedEvidence } from "@/components/showcase/experiment/FeaturedEvidence";
import type { EvidenceExplorerTask } from "@/lib/showcase/experiment/mapEvidenceTasks";


type Props = {
  item: ShowcaseItem;
  experiment: ExperimentShowcaseData;
  tasks: EvidenceExplorerTask[];
};

export function ExperimentShowcase({ experiment, tasks }: Props) {

  return (
    <>
      <ExperimentHero experiment={experiment} />

      <ExperimentSection
        eyebrow="The question"
        title="What changes when an agent receives different kinds of repository context?"
      >
        <p className="max-w-3xl text-base leading-7 text-slate-300">
          This evaluation compares normal source exploration, PViz-guided source
          verification, and bundle-only analysis. The goal is not to crown a
          universal winner; it is to identify which context strategy is
          appropriate for which class of repository-analysis task.
        </p>

        <div className="mt-6">
          <ConditionCards experiment={experiment} />
        </div>
      </ExperimentSection>

      <ExperimentSection
        id="methodology"
        eyebrow="Methodology"
        title="A controlled cross-language evaluation"
      >
        <div className="grid gap-4 md:grid-cols-2">
          <div className="rounded-xl border border-slate-700/70 bg-slate-800/40 p-5 text-sm leading-6 text-slate-300">
            <p className="font-semibold text-slate-100">Assessment sequence</p>

            <ol className="mt-3 space-y-0">
              <li className="relative flex gap-4 pb-5">
<div className="flex w-8 flex-col items-center">
  <span className="relative block h-5 w-5 shrink-0 rounded-full border border-emerald-400/50 bg-emerald-400/10">
    <span className="absolute inset-0 flex items-center justify-center text-xs font-semibold leading-none tabular-nums text-emerald-200">
      1
    </span>
  </span>

  <span className="mt-2 w-px flex-1 bg-slate-700/80" />
</div>

                <div className="pb-1">
                  <p className="font-semibold text-slate-100">Define the task record</p>
                  <p className="mt-1 text-slate-400">
                    Write the prompt, task-family classification, and source-grounded
                    ground-truth card before reviewing any condition answer.
                  </p>
                </div>
              </li>

              <li className="relative flex gap-4 pb-5">
                <div className="flex w-8 flex-col items-center">
                  <span className="relative block h-5 w-5 shrink-0 rounded-full border border-emerald-400/50 bg-emerald-400/10">
                    <span className="absolute inset-0 flex items-center justify-center text-xs font-semibold leading-none tabular-nums text-emerald-200">
                      2
                    </span>
                  </span>

                  <span className="mt-2 w-px flex-1 bg-slate-700/80" />
                </div>
                <div className="pb-1">
                  <p className="font-semibold text-slate-100">Run three context conditions</p>
                  <p className="mt-1 text-slate-400">
                    Evaluate Raw source exploration, PViz-assisted investigation, and
                    PViz Solo against the same task.
                  </p>
                </div>
              </li>

              <li className="relative flex gap-4 pb-5">
                <div className="flex w-8 flex-col items-center">
                  <span className="relative block h-5 w-5 shrink-0 rounded-full border border-emerald-400/50 bg-emerald-400/10">
                    <span className="absolute inset-0 flex items-center justify-center text-xs font-semibold leading-none tabular-nums text-emerald-200">
                      3
                    </span>
                  </span>
                  <span className="mt-2 w-px flex-1 bg-slate-700/80" />
                </div>
                <div className="pb-1">
                  <p className="font-semibold text-slate-100">Assess independently</p>
                  <p className="mt-1 text-slate-400">
                    Review each condition against the shared ground-truth record rather
                    than against the other condition outputs.
                  </p>
                </div>
              </li>

              <li className="flex gap-4">
                <div className="flex w-8 flex-col items-center">
                  <span className="relative block h-5 w-5 shrink-0 rounded-full border border-emerald-400/50 bg-emerald-400/10">
                    <span className="absolute inset-0 flex items-center justify-center text-xs font-semibold leading-none tabular-nums text-emerald-200">
                      4
                    </span>
                  </span>
                </div>
                <div>
                  <p className="font-semibold text-slate-100">Score and preserve evidence</p>
                  <p className="mt-1 text-slate-400">
                    Score D1–D5, retain transcripts and metadata, then synthesize results
                    by task family rather than as a universal winner ranking.
                  </p>
                </div>
              </li>
            </ol>
          </div>

          <div className="rounded-xl border border-slate-700/70 bg-slate-800/40 p-5 text-sm leading-6 text-slate-300">
            <p className="font-semibold text-slate-100">
              Scoring dimensions
            </p>

            <ul className="mt-3 space-y-2">
              {experiment.scoringDimensions.map((dimension) => (
                <li key={dimension.id}>
                  <span className="font-medium text-emerald-200">
                    {dimension.id} — {dimension.label}:
                  </span>{" "}
                  {dimension.description}
                </li>
              ))}
            </ul>
          </div>
        </div>

        <div className="mt-4 rounded-xl border border-slate-700/70 bg-slate-800/40 p-5 text-sm leading-6 text-slate-300">
          <p className="font-semibold text-xl text-slate-100">Model Used</p>
          <p className="mt-2 text-slate-400">
            All 84 sessions were run using{" "}
            <span className="font-medium text-slate-200">Claude Sonnet 4.6</span>{" "}
            via Claude Code. Conditions differed only in the context supplied to the
            agent — Raw, PViz-assisted, or bundle-only — with the model and harness
            held constant across all sessions.
          </p>
        </div>
      </ExperimentSection>

      <ExperimentSection
        eyebrow="Central finding"
        title={experiment.centralFinding.title}
      >
        <p className="max-w-4xl text-lg leading-8 text-slate-200">
          {experiment.centralFinding.body}
        </p>

        <div className="mt-7">
          <TaskFamilyTable experiment={experiment} />
        </div>
      </ExperimentSection>

      <ExperimentSection
        eyebrow="Aggregate results"
        title="Answer quality and operating score are reported separately"
      >
        <AggregateComparison experiment={experiment} />

        <aside className="mt-5 rounded-xl border border-amber-400/30 bg-amber-400/10 p-4 text-sm leading-6 text-amber-100">
          <p>
            <strong>Interpretation guardrail:</strong> D1 and D2 describe
            substantive answer quality. Total-score differences also include D3–D5,
            including evidence-efficiency deductions and documented harness or
            query-execution effects. The results should not be collapsed into a
            single winner label.
          </p>

          <p className="mt-3 border-t border-amber-300/20 pt-3 text-amber-100/90">
            <strong>Next evaluation:</strong> A follow-up showcase will apply the
            targeted harness and workflow fixes identified here, then rerun a
            controlled subset to test whether PViz-assisted and PViz Solo improve
            confidence calibration, evidence efficiency, and answer discipline
            without sacrificing substantive answer quality.
          </p>
        </aside>
      </ExperimentSection>

      <ExperimentSection
        eyebrow="Practical guidance"
        title="What each mode is good for"
      >
        <div className="grid gap-4 lg:grid-cols-3">
          {experiment.conditions.map((condition) => (
            <article
              key={condition.id}
              className="rounded-xl border border-slate-700/70 bg-slate-800/40 p-5"
            >
              <h3 className="font-semibold text-slate-50">
                {condition.label}
              </h3>

              <p className="mt-3 text-sm leading-6 text-slate-300">
                {condition.intendedUse}
              </p>
            </article>
          ))}
        </div>
      </ExperimentSection>

      <ExperimentSection
        eyebrow="Representative evidence"
        title="Task-level records make the aggregate findings inspectable"
      >
        <div className="mt-6">
          <FeaturedEvidence experiment={experiment} tasks={tasks}/>
        </div>
      </ExperimentSection>

      <ExperimentSection
        eyebrow="Limits and interpretation"
        title="What this benchmark does and does not establish"
      >
        <div className="space-y-8">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-slate-400">
              Scope set before evaluation
            </p>

            <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-400">
              These boundaries were part of the evaluation design and define the claims the
              benchmark was intended to support.
            </p>

            <ul className="mt-4 space-y-3 text-sm leading-6 text-slate-300">
              {experiment.scopeLimitations.map((limitation) => (
                <li
                  key={limitation}
                  className="rounded-lg border border-slate-700/70 bg-slate-800/35 p-4"
                >
                  {limitation}
                </li>
              ))}
            </ul>
          </div>

          <div className="border-t border-slate-700/70 pt-7">
            <p className="text-xs font-semibold uppercase tracking-[0.18em] text-amber-300">
              Identified during evaluation
            </p>

            <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-400">
              These findings emerged while running or scoring the benchmark and affect how
              specific results should be interpreted.
            </p>

            <ul className="mt-4 space-y-3 text-sm leading-6 text-slate-300">
              {experiment.observedConstraints.map((constraint) => (
                <li
                  key={constraint}
                  className="rounded-lg border border-amber-400/20 bg-amber-400/5 p-4"
                >
                  {constraint}
                </li>
              ))}
            </ul>
          </div>
        </div>
      </ExperimentSection>

      <ExperimentSection eyebrow="Audit trail" title="Evidence and downloads">
        <ExperimentDownloads experiment={experiment} />
      </ExperimentSection>
    </>
  );
}