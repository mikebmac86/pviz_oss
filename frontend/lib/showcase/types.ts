// SPDX-License-Identifier: AGPL-3.0-only
// lib/showcase/types.ts

export type ShowcaseIndex = {
  featuredSlug?: string | null;
  items: ShowcaseItem[];
};

export type ShowcaseItem = {
  slug: string;           // "YYYY-MM-<short-topic>" — immutable once published
  month?: string | null;  // "YYYY-MM" — used for display and archive sort
  title: string;
  subtitle?: string | null;

  renderMode?: "standard" | "experiment";

  // Addenda re-examine an earlier showcase without changing it. "addendumOf" names the
  // showcase it re-examines (alsoAddendumOf: further ones); "preview" marks content from an
  // analyzer that is not yet enabled in the hosted product; "refreshedAt" is the date the
  // addendum was regenerated with the current analyzer.
  kind?: "showcase" | "addendum" | null;
  addendumOf?: string | null;
  alsoAddendumOf?: string[] | null;
  preview?: boolean | null;
  refreshedAt?: string | null;

  repo?: {
    owner?: string | null;
    name?: string | null;
  } | null;

  languages?: string[] | null;
  themes?: string[] | null;
  summary?: string[] | null;

  hero?: {
    kpis?: Array<{ label: string; value: string }> | null;
  } | null;

  assets?: {
    reportPdf?: string | null;
    snapshotFiles?: Array<{
      version: string;
      file: string;
    }> | null;
    metricsJson?: string | null;
    heroImage?: string | null;
    evidenceFiles?: Array<{
      label: string;
      description?: string | null;
      file: string;
    }> | null;
  } | null;

  publishedAt?: string | null; // ISO date string e.g. "2026-02-23"
};
// ─── Metrics payload (metrics.json) ─────────────────────────────────────────

export type ShowcaseMetrics = {
  meta?: ShowcaseMetricsMeta | null;
  blocks?: ShowcaseBlock[];
};

export type ShowcaseMetricsMeta = {
  schemaVersion?: string | null;  // e.g. "showcase-metrics@v1"
  generatedAt?: string | null;    // ISO date or display string
  pvizSchema?: string | null;     // e.g. "pviz-llm-bundle@v1.1"
  bundle?: {
    nodeCount?: number | null;
    edgeCount?: number | null;
  } | null;
};

// ─── Block union ─────────────────────────────────────────────────────────────

export type ShowcaseBlock =
  | NarrativeBlock
  | TableBlock
  | TimelineBlock
  | HotspotsBlock
  | CalloutBlock
  | DividerBlock
  | ChartBlock;

/** Shared across all block types except DividerBlock */
export type BaseBlock = {
  id?: string | null;
  type: string;
  title?: string | null;
  caption?: string | null;
};

export type NarrativeBlock = BaseBlock & {
  type: "narrative";
  markdown: string;
};

export type TableBlock = BaseBlock & {
  type: "table";
  columns: string[];
  rows: Array<Array<string | number | boolean | null>>;
};

export type TimelineBlock = BaseBlock & {
  type: "timeline";
  events: Array<{
    version?: string | null;
    label: string;
    severity?: "minor" | "moderate" | "major" | string | null;
    detail?: string | null;
  }>;
};

export type HotspotsBlock = BaseBlock & {
  type: "hotspots";
  items: Array<{
    path: string;
    loc?: number | null;
    fanIn?: number | null;
    fanOut?: number | null;
    note?: string | null;
  }>;
};

export type CalloutBlock = BaseBlock & {
  type: "callout";
  tone?: "info" | "warning" | "success";
  text: string;
};

export type ChartBlock = BaseBlock & {
  type: "chart";
  series: Array<{ key: string; label: string }>;
  data: Array<Record<string, number>>;
};

// DividerBlock does NOT extend BaseBlock — it has its own minimal shape.
export type DividerBlock = {
  id?: string | null;
  type: "divider";
  label?: string | null;
};