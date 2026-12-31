// SPDX-License-Identifier: AGPL-3.0-only
import { notFound } from "next/navigation";
import { ShowcaseShell } from "@/components/showcase/ShowcaseShell";
import { EvidenceExplorer } from "@/components/showcase/experiment/EvidenceExplorer";
import { getShowcaseIndex } from "@/lib/showcase/loadIndex";
import { loadExperimentShowcase } from "@/lib/showcase/experiment/loadExperiment";
import { loadEvidenceManifest } from "@/lib/showcase/experiment/loadEvidenceManifest";
import { mapEvidenceTasks } from "@/lib/showcase/experiment/mapEvidenceTasks";

export const dynamic = "force-static";

type Props = {
  params: Promise<{ slug: string }>;
};

export async function generateStaticParams() {
  const index = await getShowcaseIndex();

  return (index.items ?? [])
    .filter((item) => item.renderMode === "experiment")
    .map((item) => ({ slug: item.slug }));
}

export default async function EvidencePage({ params }: Props) {
  const { slug } = await params;

  const index = await getShowcaseIndex();
  const item = (index.items ?? []).find((x) => x.slug === slug);

  if (!item || item.renderMode !== "experiment") {
    notFound();
  }

  const [experiment, manifest] = await Promise.all([
    loadExperimentShowcase(slug),
    loadEvidenceManifest(slug),
  ]);

  const tasks = mapEvidenceTasks(experiment, manifest);

  return (
    <ShowcaseShell>
      {/*
        EvidenceExplorer owns its own Suspense boundary internally.
        Task selection and filters are stored in URL search params so that
        opening a transcript/metadata file and hitting the browser back button
        restores exactly where the user was.
      */}
      <EvidenceExplorer experiment={experiment} tasks={tasks} />
    </ShowcaseShell>
  );
}