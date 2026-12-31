// SPDX-License-Identifier: AGPL-3.0-only
// config/sliceModes.ts

import type { SliceModeOption } from "@/types/slicing";

export const SLICE_MODES: SliceModeOption[] = [
  {
    id: "nodes",
    label: "Nodes",
    description: "File/module inventory and composition summary.",
    slices: ["node-summary", "node-list"],
  },
  {
    id: "edges",
    label: "Edges",
    description: "Dependency wiring summary and full edge list.",
    slices: ["edge-summary", "edge-list"],
  },
  {
    id: "cycles",
    label: "Cycles",
    description: "Strongly connected components and cycle structure.",
    slices: ["scc-summary", "scc-list", "scc-graph"],
  },
  {
    id: "directories",
    label: "Directories",
    description: "Repository structure and directory-level composition.",
    slices: ["directory-tree", "directory-metrics"],
  },
  {
    id: "tests",
    label: "Tests",
    description: "Test-to-production dependency coverage and touchpoints.",
    slices: ["test-summary", "test-list"],
  },
  {
    id: "blast-radius",
    label: "Blast Radius",
    description:
      "Dependency expansion from a target node (incoming, outgoing, or both).",
    slices: ["blast-radius"],
  },
  {
    id: "hubs",
    label: "Hubs",
    description: "High fan-in / fan-out dependency hubs.",
    slices: ["hub-summary"],
  },
  {
    id: "entrypoints",
    label: "Entrypoints",
    description:
      "Likely structural entrypoints based on low incoming and high outgoing edges.",
    slices: ["entrypoint-candidates"],
  },
  {
    id: "semantics",
    label: "Semantics",
    description:
      "Language facts coverage and flattened symbol inventory from the completed bundle.",
    slices: ["language-facts", "language-facts-summary", "symbol-list"],
  },
  {
    id: "symbol",
    label: "Symbol Detail",
    description: "One symbol in detail: where it is defined, what it calls and what calls it.",
    slices: ["symbol-detail"],
  },
  // Offered when GET /api/slices/capabilities lists their slices (every public id since P3).
  {
    id: "frameworks",
    label: "Frameworks",
    description:
      "Detected frameworks, their registrations (routes, entries, lifecycle hooks, providers) and non-exact framework rows.",
    slices: ["framework-summary", "framework-inventory", "framework-diagnostics"],
  },
  {
    id: "framework-target",
    label: "Framework Target",
    description:
      "One registration, route or handler in detail, and its path from entry to handler, reach and tests.",
    slices: ["framework-detail", "framework-path"],
  },
  {
    id: "call-diagnostics",
    label: "Call Diagnostics",
    description:
      "Unresolved, ambiguous and external call sites with their reasons (complete when the analysis stored its diagnostics population).",
    slices: ["call-diagnostics"],
  },
  {
    id: "affected-tests",
    label: "Affected Tests",
    description: "Tests that reach a changed symbol or file.",
    slices: ["affected-tests"],
  },
  {
    id: "code-quality",
    label: "Code Quality",
    description:
      "Dead-code candidates (unused symbols, dead modules, unused exports) and duplicate-code groups, exact and near-miss.",
    slices: ["dead-code", "duplicates"],
  },
  {
    id: "dependency-path",
    label: "Dependency Path",
    description: "The shortest chain of file-level dependencies between two files.",
    slices: ["shortest-path"],
  },
  {
    id: "external-deps",
    label: "External Dependencies",
    description: "Third-party and standard-library packages the repository imports, with the files that use each.",
    slices: ["external-deps"],
  },
  // The "full" mode (every broad slice in one job) is no longer offered here. The API still accepts it,
  // and earlier slice jobs of that mode still display.
];