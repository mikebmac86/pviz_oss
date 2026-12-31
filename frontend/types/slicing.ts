// SPDX-License-Identifier: AGPL-3.0-only
// types/slicing.ts

export type SliceMode =
  | "nodes"
  | "edges"
  | "cycles"
  | "directories"
  | "tests"
  | "blast-radius"
  | "hubs"
  | "entrypoints"
  | "semantics"
  | "symbol"
  | "full"
  // Reference-slicer modes (available when /api/slices/capabilities lists their slices)
  | "frameworks"
  | "framework-target"
  | "call-diagnostics"
  | "affected-tests"
  // Code quality, dependency path and external dependencies
  | "code-quality"
  | "dependency-path"
  | "external-deps";

export type SliceId =
  | "node-summary"
  | "node-list"
  | "edge-summary"
  | "edge-list"
  | "scc-summary"
  | "scc-list"
  | "scc-graph"
  | "directory-tree"
  | "directory-metrics"
  | "test-summary"
  | "test-list"
  | "blast-radius"
  | "hub-summary"
  | "entrypoint-candidates"
  | "language-facts"
  | "language-facts-summary"
  | "symbol-list"
  | "symbol-detail"
  | ReferenceSliceId
  | AnalysisSliceId;

// Code-quality, dependency-path and external-dependency slices.
export type AnalysisSliceId = "dead-code" | "duplicates" | "shortest-path" | "external-deps";

// Slice ids only the reference slicer provides.
export type ReferenceSliceId =
  | "affected-tests"
  | "call-diagnostics"
  | "framework-detail"
  | "framework-diagnostics"
  | "framework-inventory"
  | "framework-path"
  | "framework-summary";

export type OutputFormat = "standard";

export type BlastRadiusDirection = "outgoing" | "incoming" | "both";

export type SymbolMatchMode = "exact" | "suffix" | "contains";

export type SliceJobStatus =
  | "idle"
  | "validating"
  | "ready"
  | "submitting"
  | "queued"
  | "running"
  | "complete"
  | "failed"
  | "expired";

export interface BundleReference {
  jobId: string;
  repo?: string;
  bundleFlag?: string;
  nodeCount?: number;
  edgeCount?: number;
}

export interface SliceModeOption {
  id: SliceMode;
  label: string;
  description: string;
  slices: SliceId[];
}

export interface SliceCapabilities {
  availableSliceIds: SliceId[];
  unavailableSliceIds: SliceId[];
}

export interface BlastRadiusParams {
  targetNodeId: string;
  direction: BlastRadiusDirection;
  depth: number;
  maxNodes: number;
  maxEdges: number;
}

export interface HubSummaryParams {
  topN: number;
  topReasonN: number;
}

export interface SccGraphParams {
  topN: number;
  topReasonN: number;
  topDirectoryN: number;
}

export interface DirectorySliceParams {
  minNodes: number;
  maxDepth: number | null;
}

export interface EntrypointCandidateParams {
  topN: number;
  lowIncomingMax: number;
  highOutgoingMin: number;
}

export interface TestSummaryParams {
  topN: number;
  includeFixturesAsTests: boolean;
  includeTestToTestEdges: boolean;
  untouchedDirectoryTopN: number;
}

export interface TestListParams {
  includeFixturesAsTests: boolean;
  includeTestToTestEdges: boolean;
  maxEdges: number;
}

export interface LanguageFactsParams {
  includeEmpty: boolean;
}

export interface LanguageFactsSummaryParams {
  topN: number;
}

export interface SymbolListParams {
  language?: string;
  kind?: string;
  frameworkRole?: string;
  maxRows: number;
}

export interface SymbolDetailParams {
  symbol: string;
  match: SymbolMatchMode;
  includeNeighbors: boolean;
  maxEdges: number;
}

export type FrameworkLanguage =
  | "csharp"
  | "go"
  | "java"
  | "kotlin"
  | "php"
  | "python"
  | "ruby"
  | "rust"
  | "typescript_javascript";

export interface FrameworkSummaryParams {
  framework?: string[];
  language?: FrameworkLanguage[];
  maxRows?: number;
}

export interface FrameworkInventoryParams extends FrameworkSummaryParams {
  kind?: string;
  status?: Array<"EXACT" | "AMBIGUOUS" | "UNRESOLVED" | "EXTERNAL">;
  symbol?: string;
  match?: SymbolMatchMode;
}

export interface FrameworkDiagnosticsParams extends FrameworkSummaryParams {
  status?: Array<"AMBIGUOUS" | "UNRESOLVED" | "EXTERNAL">;
  reason?: string[];
}

export interface FrameworkTargetParams {
  target: string;
  match?: SymbolMatchMode;
  maxRows?: number;
}

export interface FrameworkPathParams extends FrameworkTargetParams {
  depth?: number;
  testDepth?: number;
  maxNodes?: number;
  maxPaths?: number;
}

export interface CallDiagnosticsParams {
  language?: FrameworkLanguage[];
  status?: Array<"RESOLVED_INTERNAL" | "UNRESOLVED" | "AMBIGUOUS" | "EXTERNAL" | "DYNAMIC" | "MACRO" | "all">;
  reason?: string[];
  symbol?: string;
  match?: SymbolMatchMode;
  identityOnly?: boolean;
  maxRows?: number;
}

export interface AffectedTestsParams {
  symbol?: string;
  file?: string;
  match?: SymbolMatchMode;
  depth?: number;
  maxNodes?: number;
  maxRows?: number;
  /** Also follow candidate calls (unsettled calls paired by a unique name); off by default. */
  includeCandidates?: boolean;
}

export type DeadCodeFindingType =
  | "unused_function"
  | "unused_class"
  | "unused_method"
  | "unused_variable"
  | "unused_import"
  | "unused_export"
  | "dead_module";

export type DuplicateMatch = "exact_normalized" | "near_miss";

export type PathDirection = "forward" | "reverse" | "undirected";

export type ExternalDepKind = "third_party" | "stdlib" | "all";

export interface DeadCodeParams {
  findingType?: DeadCodeFindingType[];
  minConfidence?: number;
  pathPrefix?: string;
  includeTests?: boolean;
  maxRows?: number;
}

export interface DuplicatesParams {
  match?: DuplicateMatch[];
  minLines?: number;
  minSimilarity?: number;
  pathPrefix?: string;
  crossZoneOnly?: boolean;
  maxRows?: number;
}

export interface ShortestPathParams {
  fromNode: string;
  toNode: string;
  direction?: PathDirection;
  maxPaths?: number;
}

export interface ExternalDepsParams {
  kind?: ExternalDepKind;
  language?: string[];
  pathPrefix?: string;
  package?: string;
  topN?: number;
  sampleFiles?: number;
}

export type ParamsBySlice = Partial<{
  "blast-radius": BlastRadiusParams;
  "hub-summary": HubSummaryParams;
  "scc-graph": SccGraphParams;
  "directory-tree": DirectorySliceParams;
  "directory-metrics": DirectorySliceParams;
  "entrypoint-candidates": EntrypointCandidateParams;
  "test-summary": TestSummaryParams;
  "test-list": TestListParams;
  "language-facts": LanguageFactsParams;
  "language-facts-summary": LanguageFactsSummaryParams;
  "symbol-list": SymbolListParams;
  "symbol-detail": SymbolDetailParams;
  "framework-summary": FrameworkSummaryParams;
  "framework-inventory": FrameworkInventoryParams;
  "framework-diagnostics": FrameworkDiagnosticsParams;
  "framework-detail": FrameworkTargetParams;
  "framework-path": FrameworkPathParams;
  "call-diagnostics": CallDiagnosticsParams;
  "affected-tests": AffectedTestsParams;
  "dead-code": DeadCodeParams;
  duplicates: DuplicatesParams;
  "shortest-path": ShortestPathParams;
  "external-deps": ExternalDepsParams;
}>;

export interface SliceRequestPayload {
  bundleJobId: string;
  mode: SliceMode;
  slices: SliceId[];
  outputFormat: OutputFormat;
  paramsBySlice: ParamsBySlice;
}

export interface SliceArtifact {
  sliceId: SliceId;
  format: "standard";
  filename: string;
  sizeBytes?: number;
  downloadUrl: string;
}

export interface SliceResultManifest {
  sliceJobId: string;
  status: SliceJobStatus;
  expiresAt?: string;
  artifacts: SliceArtifact[];
  error?: string;
  /** Failed jobs: SLICE_FAILED, or SLICE_BUDGET_EXCEEDED (the query ran past its time budget). */
  errorCode?: string;
}