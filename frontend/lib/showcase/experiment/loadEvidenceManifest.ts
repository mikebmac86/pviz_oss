// SPDX-License-Identifier: AGPL-3.0-only
import "server-only";

import fs from "node:fs/promises";
import path from "node:path";

const DATA_ROOT = path.join(process.cwd(), "public", "showcases");

export type EvidenceConditionArtifacts = {
  transcript: string;
  metadata: string;
};

export type EvidenceManifestTask = {
  id: string;
  repository: string;
  language: string;
  task: string;
  artifacts: {
    prompt?: string;
    groundTruth: string;
    assessment: string;
    scores: string;
    anomalies?: string;
  };
  conditions: {
    // the June showcase ran the Raw condition itself; the July one reuses June's (reusedRaw)
    raw?: EvidenceConditionArtifacts;
    pviz: EvidenceConditionArtifacts;
    solo: EvidenceConditionArtifacts;
  };
  reusedRaw?: EvidenceConditionArtifacts;
  taskMethodology?: string;
};

export type EvidenceManifestRepository = {
  id: string;
  language: string;
  repository: {
    owner: string;
    name: string;
  };
  bundle: string;
  languageSummary: string;
  languageMethodology: string;
};

export type EvidenceManifestArchiveArtifacts = {
  crossLanguageSummary: string;
  showcaseMethodology: string;
  skills: {
    assessment: string;
    scoring: string;
    languageSynthesis: string;
  };
  languageSummaries: Record<string, string>;
  languageMethodology: Record<string, string>;
};

export type EvidenceManifest = {
  schema: string;
  repositories: EvidenceManifestRepository[];
  tasks: EvidenceManifestTask[];
  archiveArtifacts: EvidenceManifestArchiveArtifacts;
};

export async function loadEvidenceManifest(
  slug: string
): Promise<EvidenceManifest> {
  const filePath = path.join(
    DATA_ROOT,
    slug,
    "evidence",
    "evidence-manifest.json"
  );

  const source = await fs.readFile(filePath, "utf8");

  return JSON.parse(source) as EvidenceManifest;
}