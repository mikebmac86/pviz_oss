// SPDX-License-Identifier: AGPL-3.0-only
import type { ExperimentConditionId, TaskFamily } from "./types";

export const CONDITION_ORDER: ExperimentConditionId[] = ["raw", "pviz", "solo"];

export const CONDITION_STYLES: Record<ExperimentConditionId, string> = {
  raw: "border-slate-600 bg-slate-800/70 text-slate-100",
  pviz: "border-emerald-500/40 bg-emerald-500/10 text-emerald-200",
  solo: "border-violet-500/40 bg-violet-500/10 text-violet-200",
};

export const TASK_FAMILY_LABELS: Record<TaskFamily, string> = {
  behavioral_semantic: "Behavioral / semantic",
  mixed: "Mixed",
  structural_native: "Structural-native",
};

export function formatFraction(earned: number, possible: number): string {
  return `${earned}/${possible} (${((earned / possible) * 100).toFixed(1)}%)`;
}
