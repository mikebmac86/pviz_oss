// SPDX-License-Identifier: AGPL-3.0-only
// lib/demoTypes.ts
// Shape of the generated demo records (lib/demoData.generated.ts).

// finding: what the analysis shows; verified: checked against the source by an independent
// method; changed: differs from the October 2026 demo, with the reason; limitation: what the
// analysis does not show or gets wrong here.
export type FindingKind = "finding" | "verified" | "changed" | "limitation";

export interface DemoFinding {
  kind: FindingKind;
  title: string;
  text: string;
}

export interface DemoDownload {
  path: string;
  bytes: number;
  tokens?: number;
  readableBytes?: number;
}

export interface DemoSlice {
  id: string;
  title: string;
  description: string;
  path: string;
  bytes: number;
  tokens: number;
  params: Record<string, unknown>;
}

// One scope of the call-resolution numbers, as the engine reports them (call_graph.metrics): counts per status and the
// three rates, in percent (one decimal). resolution = resolved / (resolved + ambiguous + unresolved); coverage adds the calls
// decided at run time and the repository-macro invocations; decided = (resolved + external + dynamic) / all call sites.
export interface CallScope {
  sites: number;
  resolved: number;
  external: number;
  ambiguous: number;
  unresolved: number;
  dynamic: number;
  macro: number;
  resolutionPct: number | null;
  coveragePct: number | null;
  decidedPct: number | null;
}

export type CallScopeName = "production" | "test" | "vendored" | "combined";

export interface CallMacroSummary {
  invocations: number;
  plain: number;
  hides_calls: number;
  hides_calls_share: number | null;
  top_hiding_macros: Array<{ macro: string; invocations: number }>;
}

// An archived set: the overview of every demo of an earlier set and a few of its slices (dev/le01/website/archive_set.py).
export interface DemoSet {
  id: string; // the analysis date, e.g. 2026-12-04
  label: string;
  analyzedOn: string;
  analyzerRevisions: string[];
  sliceIds: string[];
  demos: Demo[];
}

export interface Demo {
  id: string;
  name: string;
  language: string;
  description: string;
  color: string;
  githubUrl: string | null;
  logoUrl: string | null;
  // published: bundle and slices downloadable. metrics-only: no downloadable bundle.
  status: "published" | "metrics-only";
  insight: string;
  findings: DemoFinding[];
  limitations: string[];
  provenance: {
    repository: string;
    commit: string;
    commitDate: string;
    selection: string;
    analyzedOn: string;
    engine: string;
    analyzerRevision: string;
    schema: string;
    analysisHealth: string | null;
    // `mode: "syntax"`: read from the syntax only, without a compiler (Swift, Scala);
    // `mode: "clang"`: calls bound by clang's front end without building the project (C / C++)
    languages: Array<{ language: string; fidelity: string | null; mode?: string }>;
    parseStatus: Record<string, number>;
    seconds: number;
    peakMb: number;
    memoryLimitMb: number | null;
  };
  headline: {
    files: number;
    sloc: number;
    cycleGroups: number;
    largestCycle: number;
    callSites: number;
    resolvedCalls: number;
    // resolved as a share of all call sites (the October definition; includes calls to libraries)
    resolvedPct: number;
    // resolved / (resolved + ambiguous + unresolved): the calls that could reach repository code
    inRepoPct: number; // resolution rate: resolved / (resolved + ambiguous + unresolved)
    coveragePct?: number; // resolved / (resolved + ambiguous + unresolved + dynamic); absent before the accuracy overhaul
    // dynamic: calls decided at run time (a function value or a computed name); absent before the accuracy overhaul
    callBreakdown: { resolved: number; external: number; ambiguous: number; unresolved: number; dynamic?: number; macro?: number };
    // 2026-12-12: the headline numbers above are of production code when `callScope` says so; `scopes` has every scope
    // (production, test, vendored / generated, combined), `byLanguage` the same per language (multi-language analyses only)
    // and `macroInvocations` the repository macros of a C / C++ analysis. All absent in sets generated before that date.
    callScope?: "production";
    scopes?: Partial<Record<CallScopeName, CallScope>>;
    byLanguage?: Array<{ language: string } & Partial<Record<CallScopeName, CallScope>>> | null;
    macroInvocations?: Record<string, CallMacroSummary> | null;
    frameworks: string[];
    registrations: number;
    zones: number;
  };
  // The same measures in the October 2026 demo of the same commit; null for demos added later.
  comparison: {
    columns: string[];
    // [metric, definition, ...one value per column]
    rows: Array<Array<string | number | null>>;
  } | null;
  examples: Array<{ title: string; items: string[]; total: number }>;
  downloads: {
    fullZip: DemoDownload;
    slicesZip: DemoDownload;
    slices: DemoSlice[];
  } | null;
  // Archived demos only: the slices kept after the set was archived (downloads is null then).
  archive?: { slices: DemoSlice[] };
}
