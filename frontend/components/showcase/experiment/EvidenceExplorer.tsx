// SPDX-License-Identifier: AGPL-3.0-only
"use client";

import { useMemo, Suspense } from "react";
import Link from "next/link";
import { useRouter, useSearchParams, usePathname } from "next/navigation";
import type {
  ExperimentShowcase,
  TaskFamily,
} from "@/lib/showcase/experiment/types";
import type { EvidenceExplorerTask } from "@/lib/showcase/experiment/mapEvidenceTasks";
import {
  CONDITION_ORDER,
  TASK_FAMILY_LABELS,
} from "@/lib/showcase/experiment/utils";

type Props = {
  experiment: ExperimentShowcase;
  tasks: EvidenceExplorerTask[];
};

// Inner component uses useSearchParams, so it must be wrapped in Suspense.
function EvidenceExplorerInner({ experiment, tasks }: Props) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();

  // All interactive state lives in the URL so back-navigation restores it.
  const language = searchParams.get("lang") ?? "all";
  const family = (searchParams.get("family") ?? "all") as "all" | TaskFamily;
  const query = searchParams.get("q") ?? "";
  const selectedId = searchParams.get("task") ?? tasks[0]?.id ?? "";

  function updateParams(updates: Record<string, string>) {
    const params = new URLSearchParams(searchParams.toString());
    for (const [key, value] of Object.entries(updates)) {
      if (value && value !== "all") {
        params.set(key, value);
      } else {
        params.delete(key);
      }
    }
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  }

  function handleLanguageChange(value: string) {
    updateParams({ lang: value, task: "" });
  }

  function handleFamilyChange(value: string) {
    updateParams({ family: value, task: "" });
  }

  function handleQueryChange(value: string) {
    const params = new URLSearchParams(searchParams.toString());
    if (value) {
      params.set("q", value);
    } else {
      params.delete("q");
    }
    params.delete("task");
    router.replace(`${pathname}?${params.toString()}`, { scroll: false });
  }

  function handleSelectTask(id: string) {
    updateParams({ task: id });
  }

  const visibleTasks = useMemo(() => {
    const normalized = query.trim().toLowerCase();

    return tasks.filter((task) => {
      const languageMatch = language === "all" || task.language === language;
      const familyMatch = family === "all" || task.family === family;
      const queryMatch =
        !normalized ||
        `${task.label} ${task.repository} ${task.language} ${task.promptSummary}`
          .toLowerCase()
          .includes(normalized);

      return languageMatch && familyMatch && queryMatch;
    });
  }, [tasks, family, language, query]);

  const selected =
    visibleTasks.find((task) => task.id === selectedId) ??
    visibleTasks[0] ??
    null;

  return (
    <div className="space-y-6">
      <div className="grid gap-3 rounded-xl border border-slate-700/70 bg-slate-800/40 p-4 md:grid-cols-3">
        <label className="text-sm text-slate-300">
          Language
          <select
            value={language}
            onChange={(event) => handleLanguageChange(event.target.value)}
            className="mt-2 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-slate-100"
          >
            <option value="all">All languages</option>
            {experiment.scope.languages.map((item) => (
              <option key={item} value={item}>
                {item}
              </option>
            ))}
          </select>
        </label>

        <label className="text-sm text-slate-300">
          Task family
          <select
            value={family}
            onChange={(event) => handleFamilyChange(event.target.value)}
            className="mt-2 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-slate-100"
          >
            <option value="all">All task families</option>
            {Object.entries(TASK_FAMILY_LABELS).map(([key, label]) => (
              <option key={key} value={key}>
                {label}
              </option>
            ))}
          </select>
        </label>

        <label className="text-sm text-slate-300">
          Search tasks
          <input
            value={query}
            onChange={(event) => handleQueryChange(event.target.value)}
            placeholder="Repository, task, or keyword"
            className="mt-2 w-full rounded-lg border border-slate-600 bg-slate-900 px-3 py-2 text-slate-100 placeholder:text-slate-400"
          />
        </label>
      </div>

      <div className="grid gap-6 lg:grid-cols-[minmax(0,0.9fr)_minmax(0,1.5fr)]">
        <aside className="max-h-[680px] overflow-y-auto rounded-xl border border-slate-700/70 bg-slate-800/30">
          <div className="border-b border-slate-700/70 px-4 py-3 text-sm text-slate-400">
            {visibleTasks.length} task
            {visibleTasks.length === 1 ? "" : "s"}
          </div>

          {visibleTasks.map((task) => (
            <button
              key={task.id}
              onClick={() => handleSelectTask(task.id)}
              className={`block w-full border-b border-slate-800 px-4 py-4 text-left transition-colors ${
                selected?.id === task.id
                  ? "bg-emerald-500/10"
                  : "hover:bg-slate-800/70"
              }`}
            >
              <p className="text-xs text-slate-400">
                {task.language} · {task.repository}
              </p>

              <p className="mt-1 text-sm font-semibold text-slate-100">
                {task.label}
              </p>

              <p className="mt-1 text-xs text-slate-400">
                {TASK_FAMILY_LABELS[task.family]}
              </p>
            </button>
          ))}
        </aside>

        {selected ? (
          <article className="rounded-xl border border-slate-700/70 bg-slate-800/30 p-5">
            <div className="flex flex-wrap gap-2 text-xs text-slate-400">
              <span>{selected.language}</span>
              <span>•</span>
              <span>{selected.repository}</span>
              <span>•</span>
              <span>{TASK_FAMILY_LABELS[selected.family]}</span>
            </div>

            <h2 className="mt-3 text-2xl font-bold text-slate-50">
              {selected.label}
            </h2>

            <p className="mt-3 text-sm leading-6 text-slate-300">
              {selected.promptSummary}
            </p>

            {selected.finding ? (
              <p className="mt-4 rounded-lg border border-emerald-500/25 bg-emerald-500/10 p-3 text-sm leading-6 text-emerald-100">
                {selected.finding}
              </p>
            ) : null}

            <div tabIndex={0} role="region" aria-label="Scrollable table" className="mt-6 overflow-x-auto rounded-lg border border-slate-700/70">
              <table className="min-w-full text-left text-sm">
                <thead className="bg-slate-900/80 text-xs uppercase tracking-wide text-slate-400">
                  <tr>
                    <th className="px-3 py-3 font-medium">Dimension</th>
                    {CONDITION_ORDER.map((id) => (
                      <th key={id} className="px-3 py-3 font-medium">
                        {experiment.conditions.find((c) => c.id === id)?.shortLabel}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800 text-slate-200">
                  {(
                    [
                      ["D1", "d1"],
                      ["D2", "d2"],
                      ["D3", "d3"],
                      ["D4", "d4"],
                      ["D5", "d5"],
                      ["Total", "total"],
                      ["Tool calls", "toolCalls"],
                      ["Source reads", "sourceReads"],
                      ["Cost (USD)", "costUsd"],
                    ] as const
                  ).map(([label, field]) => (
                    <tr key={field}>
                      <td className="px-3 py-3 text-slate-400">{label}</td>
                      {CONDITION_ORDER.map((id) => (
                        <td key={id} className="px-3 py-3 tabular-nums">
                          {String(
                            selected.scores[id]?.[
                              field as keyof (typeof selected.scores)[typeof id]
                            ] ?? "—"
                          )}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="mt-6">
              <h3 className="text-sm font-semibold text-slate-200">
                Task packet
              </h3>

              <div className="mt-3 flex flex-wrap gap-2">
                {Object.entries(selected.artifacts).map(([label, href]) => (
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

            <div className="mt-6">
              <h3 className="text-sm font-semibold text-slate-200">
                Condition records
              </h3>

              <div className="mt-3 grid gap-3 sm:grid-cols-3">
                {Object.entries(selected.conditions).map(
                  ([condition, files]) => (
                    <div
                      key={condition}
                      className="rounded-lg border border-slate-700/70 bg-slate-900/40 p-3"
                    >
                      <p className="text-sm font-semibold capitalize text-slate-100">
                        {condition}
                      </p>

                      <div className="mt-3 flex flex-wrap gap-3">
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
                  )
                )}
              </div>
            </div>
          </article>
        ) : (
          <div className="rounded-xl border border-dashed border-slate-600 p-8 text-sm text-slate-400">
            No tasks match the selected filters.
          </div>
        )}
      </div>

      <Link
        href={`/showcase/${experiment.slug}`}
        className="inline-flex text-sm font-semibold text-emerald-300 hover:text-emerald-200"
      >
        ← Back to results overview
      </Link>
    </div>
  );
}

// Public export wraps the inner component in Suspense, which is required
// by Next.js App Router whenever useSearchParams is used in a client component.
export function EvidenceExplorer(props: Props) {
  return (
    <Suspense fallback={null}>
      <EvidenceExplorerInner {...props} />
    </Suspense>
  );
}