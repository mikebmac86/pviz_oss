// SPDX-License-Identifier: AGPL-3.0-only
// lib/showcase/experiment/loadExperiment.ts
import "server-only";
import fs from "node:fs/promises";
import path from "node:path";
import type { ExperimentShowcase } from "./types";

const DATA_ROOT = path.join(process.cwd(), "public", "showcases");

export async function loadExperimentShowcase(
  slug: string
): Promise<ExperimentShowcase> {
  const filePath = path.join(DATA_ROOT, slug, "experiment.json");
  const source = await fs.readFile(filePath, "utf8");
  return JSON.parse(source) as ExperimentShowcase;
}
