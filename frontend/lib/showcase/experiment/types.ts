// SPDX-License-Identifier: AGPL-3.0-only
// lib/showcase/experiment/types.ts
// Normalized, build-time data contract for evaluation-style showcases.
// Keep raw transcripts and long-form markdown outside this payload; reference them by URL.

export type ExperimentConditionId = "raw" | "pviz" | "solo";
export type TaskFamily =
  | "behavioral_semantic"
  | "mixed"
  | "structural_native";

export type ExperimentCondition = {
  id: ExperimentConditionId;
  label: string;
  shortLabel: string;
  accessModel: string;
  intendedUse: string;
};

export type ScoreDimension = {
  id: "D1" | "D2" | "D3" | "D4" | "D5";
  label: string;
  description: string;
};

export type ConditionScore = {
  d1: number | null;
  d2: number | null;
  d3: number | null;
  d4: number | null;
  d5: number | null;
  total: number | null;
  toolCalls?: number | null;
  sourceReads?: number | null;
  costUsd?: number | null;
  durationSeconds?: number | null;
  note?: string | null;
};

export type AggregateConditionResult = {
  condition: ExperimentConditionId;
  d1d2: { earned: number; possible: number };
  total: { earned: number; possible: number };
  interpretation: string;
};

export type ExperimentTask = {
  id: string;
  language: string;
  repository: string;
  label: string;
  name?: string;
  family: TaskFamily;
  promptSummary: string;
  finding: string | null;
  scores: Record<ExperimentConditionId, ConditionScore>;
  flags?: {
    harnessArtifact?: boolean;
    representationAnomaly?: boolean;
  };
  artifacts: {
    prompt?: string;
    groundTruth?: string;
    assessment?: string;
    scores?: string;
    anomalies?: string;
    rawRun?: string;
    pvizRun?: string;
    soloRun?: string;
    rawMeta?: string;
    pvizMeta?: string;
    soloMeta?: string;
  };
};

export type DownloadCategory = "analysis" | "methodology" | "bundles";

export type ExperimentDownload = {
  label: string;
  href: string;
  description: string;
  format?: string;
  category?: DownloadCategory;
};

export type ExperimentShowcase = {
  schemaVersion: "experiment-showcase@v1";
  id: string;
  slug: string;
  publishedAt: string;
  title: string;
  subtitle: string;
  hero: {
    kpis: Array<{ label: string; value: string }>;
    tags: string[];
  };
  scope: {
    sessionCount: number;
    taskCount: number;
    repositoryCount: number;
    conditionCount: number;
    languages: string[];
  };
  conditions: ExperimentCondition[];
  scopeLimitations: string[];
  observedConstraints: string[];
  scoringDimensions: ScoreDimension[];
  centralFinding: {
    title: string;
    body: string;
  };
  aggregateResults: AggregateConditionResult[];
  taskFamilyGuidance: Array<{
    family: TaskFamily;
    label: string;
    asks: string;
    bestSupportedMode: string;
    why: string;
  }>;
  findings: Array<{
    title: string;
    body: string;
  }>;
  caveats: string[];
  featuredTaskIds: string[];
  tasks: ExperimentTask[];
  downloads?: ExperimentDownload[];
};