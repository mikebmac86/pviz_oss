// SPDX-License-Identifier: AGPL-3.0-only
import type {
  EvidenceManifest,
  EvidenceManifestTask,
} from "./loadEvidenceManifest";
import type {
  ExperimentShowcase,
  ExperimentTask,
  TaskFamily,
} from "./types";

export type EvidenceExplorerTask = {
  id: string;
  task: string;
  name?: string;
  language: string;
  repository: string;
  label: string;
  family: TaskFamily;
  promptSummary: string;
  finding?: string;
  scores: ExperimentTask["scores"];
  artifacts: Record<string, string>;
  conditions: {
    raw?: {
      transcript: string;
      metadata: string;
    };
    pviz: {
      transcript: string;
      metadata: string;
    };
    solo: {
      transcript: string;
      metadata: string;
    };
  };
};

const STATIC_ROOT = "/showcases/2026-06-repository-context-strategies";

function toPublicPath(path: string): string {
  if (
    path.startsWith("/") ||
    path.startsWith("http://") ||
    path.startsWith("https://")
  ) {
    return path;
  }

  return `${STATIC_ROOT}/evidence/${path.replace(/^\.\//, "")}`;
}

function toArchivePath(path: string): string {
  if (
    path.startsWith("/") ||
    path.startsWith("http://") ||
    path.startsWith("https://")
  ) {
    return path;
  }

  return `${STATIC_ROOT}/${path.replace(/^\.\.\//, "")}`;
}

function taskPacketUrls(task: EvidenceManifestTask): Record<string, string> {
  return {
    ...(task.artifacts.prompt
      ? { Prompt: toPublicPath(task.artifacts.prompt) }
      : {}),
    "Ground truth": toPublicPath(task.artifacts.groundTruth),
    Assessment: toPublicPath(task.artifacts.assessment),
    Scores: toPublicPath(task.artifacts.scores),

    ...(task.artifacts.anomalies
      ? { Anomalies: toPublicPath(task.artifacts.anomalies) }
      : {}),

    ...(task.taskMethodology
      ? { "Task methodology": toArchivePath(task.taskMethodology) }
      : {}),
  };
}

function conditionUrls(task: EvidenceManifestTask) {
  // A Raw run of this experiment (conditions.raw), else the Raw baseline it reuses from an earlier one.
  const raw = task.conditions.raw ?? task.reusedRaw;
  return {
    ...(raw
      ? {
          raw: {
            transcript: toPublicPath(raw.transcript),
            metadata: toPublicPath(raw.metadata),
          },
        }
      : {}),
    pviz: {
      transcript: toPublicPath(task.conditions.pviz.transcript),
      metadata: toPublicPath(task.conditions.pviz.metadata),
    },
    solo: {
      transcript: toPublicPath(task.conditions.solo.transcript),
      metadata: toPublicPath(task.conditions.solo.metadata),
    },
  };
}

export function mapEvidenceTasks(
  experiment: ExperimentShowcase,
  manifest: EvidenceManifest,
): EvidenceExplorerTask[] {
  const experimentTaskById = new Map(
    experiment.tasks.map((task) => [task.id, task]),
  );

  return manifest.tasks.flatMap((manifestTask) => {
    const experimentTask = experimentTaskById.get(manifestTask.id);

    if (!experimentTask) {
      return [];
    }

    return [
      {
        id: experimentTask.id,
        task: manifestTask.task,
        name: experimentTask.name ?? undefined,
        language: experimentTask.language,
        repository: experimentTask.repository,
        label: experimentTask.label,
        family: experimentTask.family,
        promptSummary: experimentTask.promptSummary,
        finding: experimentTask.finding ?? undefined,
        scores: experimentTask.scores,
        artifacts: taskPacketUrls(manifestTask),
        conditions: conditionUrls(manifestTask),
      },
    ];
  });
}