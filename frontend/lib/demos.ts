// SPDX-License-Identifier: AGPL-3.0-only
// lib/demos.ts
// Demo records are generated from the analyzer outputs (lib/demoData.generated.ts);
// nothing here is written by hand except the language grouping.
import { DEMOS } from "./demoData.generated";
import type { Demo } from "./demoTypes";

import { ARCHIVE } from "./demoArchive.generated";
import type { DemoSet } from "./demoTypes";

export type { CallScope, Demo, DemoFinding, DemoSet, DemoSlice, FindingKind } from "./demoTypes";
export { DEMOS, ARCHIVE };

// Earlier demo sets (newest first), condensed: overview and a few slices, no full bundles.
export function getArchivedSet(id: string): DemoSet | undefined {
  return ARCHIVE.find((s) => s.id === id);
}

export function getArchivedDemo(setId: string, demoId: string): Demo | undefined {
  return getArchivedSet(setId)?.demos.find((d) => d.id === demoId);
}

export const LANGUAGE_GROUPS: Record<string, string[]> = DEMOS.reduce<Record<string, string[]>>(
  (groups, d) => {
    (groups[d.language] ??= []).push(d.id);
    return groups;
  },
  {},
);

export const ANALYSIS_DATE = DEMOS[0]?.provenance.analyzedOn ?? "";

// Distinct languages among the demos ("Polyglot" is the self-analysis, not a language).
export const DEMO_LANGUAGE_COUNT = new Set(DEMOS.map((d) => d.language).filter((l) => l !== "Polyglot")).size;

export function getDemo(id: string): Demo | undefined {
  return DEMOS.find((d) => d.id === id);
}

export function formatBytes(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  if (bytes >= 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${bytes} B`;
}
