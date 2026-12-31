// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/sliceParams.ts
//
// The slice option values the form edits, their defaults, and the request parameters built from them.

import type {
  BlastRadiusDirection,
  BundleReference,
  ParamsBySlice,
  SliceId,
  SymbolMatchMode,
} from "@/types/slicing";

export interface SliceOptions {
  targetNodeId: string;

  direction: BlastRadiusDirection;
  depth: number;
  maxNodes: number;
  maxEdges: number;

  topN: number;
  topReasonN: number;
  topDirectoryN: number;

  minNodes: number;
  maxDepth: number | "";

  lowIncomingMax: number;
  highOutgoingMin: number;

  semanticTopN: number;
  symbolListMaxRows: number;

  symbol: string;
  symbolMatch: SymbolMatchMode;
  symbolMaxEdges: number;
}

export const DEFAULT_SLICE_OPTIONS: SliceOptions = {
  targetNodeId: "",

  direction: "both",
  depth: 2,
  maxNodes: 500,
  maxEdges: 2000,

  topN: 25,
  topReasonN: 8,
  topDirectoryN: 8,

  minNodes: 1,
  maxDepth: "",

  lowIncomingMax: 1,
  highOutgoingMin: 10,

  semanticTopN: 25,
  symbolListMaxRows: 0,

  symbol: "",
  symbolMatch: "suffix",
  symbolMaxEdges: 500,
};

/** Request parameters for the slices a mode runs; only the slices present get an entry. */
export function buildParamsBySlice(slices: SliceId[], options: SliceOptions): ParamsBySlice {
  const paramsBySlice: ParamsBySlice = {};

  if (slices.includes("blast-radius")) {
    paramsBySlice["blast-radius"] = {
      targetNodeId: options.targetNodeId.trim(),
      direction: options.direction,
      depth: options.depth,
      maxNodes: options.maxNodes,
      maxEdges: options.maxEdges,
    };
  }

  if (slices.includes("hub-summary")) {
    paramsBySlice["hub-summary"] = {
      topN: options.topN,
      topReasonN: options.topReasonN,
    };
  }

  if (slices.includes("scc-graph")) {
    paramsBySlice["scc-graph"] = {
      topN: options.topN,
      topReasonN: options.topReasonN,
      topDirectoryN: options.topDirectoryN,
    };
  }

  const directoryParams = {
    minNodes: options.minNodes,
    maxDepth: options.maxDepth === "" ? null : options.maxDepth,
  };

  if (slices.includes("directory-tree")) {
    paramsBySlice["directory-tree"] = directoryParams;
  }

  if (slices.includes("directory-metrics")) {
    paramsBySlice["directory-metrics"] = directoryParams;
  }

  if (slices.includes("entrypoint-candidates")) {
    paramsBySlice["entrypoint-candidates"] = {
      topN: options.topN,
      lowIncomingMax: options.lowIncomingMax,
      highOutgoingMin: options.highOutgoingMin,
    };
  }

  if (slices.includes("test-summary")) {
    paramsBySlice["test-summary"] = {
      topN: 100,
      includeFixturesAsTests: true,
      includeTestToTestEdges: false,
      untouchedDirectoryTopN: 50,
    };
  }

  if (slices.includes("test-list")) {
    paramsBySlice["test-list"] = {
      includeFixturesAsTests: true,
      includeTestToTestEdges: false,
      maxEdges: 0,
    };
  }

  if (slices.includes("language-facts-summary")) {
    paramsBySlice["language-facts-summary"] = {
      topN: options.semanticTopN,
    };
  }

  if (slices.includes("symbol-list")) {
    paramsBySlice["symbol-list"] = {
      maxRows: options.symbolListMaxRows,
    };
  }

  if (slices.includes("symbol-detail")) {
    paramsBySlice["symbol-detail"] = {
      symbol: options.symbol.trim(),
      match: options.symbolMatch,
      includeNeighbors: true,
      maxEdges: options.symbolMaxEdges,
    };
  }

  return paramsBySlice;
}

/** The job a dropped bundle belongs to, or null when the file has no top-level job ID. */
export function tryReadBundleReference(json: unknown): BundleReference | null {
  if (!json || typeof json !== "object") return null;

  const root = json as Record<string, unknown>;
  const job = root.job as Record<string, unknown> | undefined;

  const jobId =
    typeof root.job_id === "string"
      ? root.job_id
      : typeof root.jobId === "string"
        ? root.jobId
        : typeof job?.id === "string"
          ? job.id
          : null;

  const bundleFlag =
    typeof root.pviz_bundle === "string"
      ? root.pviz_bundle
      : typeof root.bundle_flag === "string"
        ? root.bundle_flag
        : typeof root.schema === "string"
          ? root.schema
          : undefined;

  if (!jobId) return null;

  return {
    jobId,
    bundleFlag,
    repo: typeof root.repo === "string" ? root.repo : undefined,
    nodeCount: typeof root.node_count === "number" ? root.node_count : undefined,
    edgeCount: typeof root.edge_count === "number" ? root.edge_count : undefined,
  };
}
