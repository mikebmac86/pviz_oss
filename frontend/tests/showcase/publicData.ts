// SPDX-License-Identifier: AGPL-3.0-only
// Reads the real showcase files under public/showcases for the page tests. The pages' own loaders cannot run
// here: lib/showcase/loadIndex.ts and loadMetrics.ts take their browser branch under jsdom (window is defined),
// and the experiment loaders import "server-only", which only resolves inside Next. The tests mock those
// modules with these readers, which read the same files the loaders read.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import type { EvidenceManifest } from "@/lib/showcase/experiment/loadEvidenceManifest";
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import type { ShowcaseIndex, ShowcaseMetrics } from "@/lib/showcase/types";

export const PUBLIC = resolve(process.cwd(), "public");

export function readPublicJson<T>(path: string): T {
  return JSON.parse(readFileSync(resolve(PUBLIC, path.replace(/^\//, "")), "utf8")) as T;
}

export const readIndex = () => readPublicJson<ShowcaseIndex>("showcases/index.json");
export const readMetrics = (metricsUrl: string) => readPublicJson<ShowcaseMetrics>(metricsUrl);
export const readExperiment = (slug: string) => readPublicJson<ExperimentShowcase>(`showcases/${slug}/experiment.json`);
export const readManifest = (slug: string) => readPublicJson<EvidenceManifest>(`showcases/${slug}/evidence/evidence-manifest.json`);
