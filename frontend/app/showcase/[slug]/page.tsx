// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/[slug]/page.tsx

import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { getShowcaseIndex } from "@/lib/showcase/loadIndex";
import { getShowcaseMetrics } from "@/lib/showcase/loadMetrics";
import { ShowcaseShell } from "@/components/showcase/ShowcaseShell";
import { ShowcaseHero } from "@/components/showcase/ShowcaseHero";
import { ShowcaseDownloads } from "@/components/showcase/ShowcaseDownloads";
import { ShowcaseBlockRenderer } from "@/components/showcase/ShowcaseBlockRenderer";
import { AddendumBanner } from "@/components/showcase/AddendumBanner";
import { ExperimentShowcase } from "@/components/showcase/experiment/ExperimentShowcase";
import { loadExperimentShowcase } from "@/lib/showcase/experiment/loadExperiment";
import { loadEvidenceManifest } from "@/lib/showcase/experiment/loadEvidenceManifest";
import { mapEvidenceTasks } from "@/lib/showcase/experiment/mapEvidenceTasks";
import { SHARE_IMAGE } from "@/lib/seo";

export const dynamic = "force-static";

type Props = {
  params: Promise<{ slug: string }>;
};

export async function generateStaticParams() {
  const index = await getShowcaseIndex();

  return (index.items ?? []).map((item) => ({
    slug: item.slug,
  }));
}

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const { slug } = await params;
  const index = await getShowcaseIndex();
  const item = (index.items ?? []).find((x) => x.slug === slug);

  if (!item) {
    return { title: "Showcase" };
  }

  const description =
    item.subtitle ??
    item.summary?.[0] ??
    "Architectural case study using dependency graph analysis — PViz.";

  // the showcase's own hero image, or the site's share picture: a link to it is never left without one
  const images = item.assets?.heroImage ? [{ url: item.assets.heroImage, alt: item.title }] : [SHARE_IMAGE];

  return {
    title: item.title,
    description,
    keywords: item.themes ?? [],
    alternates: { canonical: `/showcase/${item.slug}` },
    openGraph: {
      title: item.title,
      description,
      images,
      type: "article",
      publishedTime: item.publishedAt ?? undefined,
    },
    twitter: {
      card: "summary_large_image",
      title: item.title,
      description,
      images: images.map((image) => image.url),
    },
  };
}

export default async function ShowcaseSlugPage({ params }: Props) {
  const { slug } = await params;

  const index = await getShowcaseIndex();
  const item = (index.items ?? []).find((x) => x.slug === slug);

  if (!item) {
    notFound();
  }

if (item.renderMode === "experiment") {
  const [experiment, manifest] = await Promise.all([
    loadExperimentShowcase(slug),
    loadEvidenceManifest(slug),
  ]);

  const tasks = mapEvidenceTasks(experiment, manifest);

  return (
    <ShowcaseShell>
      <AddendumBanner item={item} index={index} />
      <ExperimentShowcase
        item={item}
        experiment={experiment}
        tasks={tasks}
      />
    </ShowcaseShell>
  );
}

  const metrics = item.assets?.metricsJson
    ? await getShowcaseMetrics(item.assets.metricsJson)
    : null;

  return (
    <ShowcaseShell>
      <AddendumBanner item={item} index={index} />
      <ShowcaseHero item={item} metrics={metrics} />

      <div className="mt-8">
        <ShowcaseDownloads item={item} metrics={metrics} />
      </div>

      {(metrics?.blocks?.length ?? 0) > 0 ? (
        <div className="mt-10">
          <ShowcaseBlockRenderer blocks={metrics!.blocks!} />
        </div>
      ) : (
        <div className="mt-10 rounded-2xl border border-slate-700/60 bg-slate-800/60 p-6">
          <h2 className="text-lg font-medium text-slate-100">
            Rendered insights
          </h2>
          <p className="mt-2 text-sm text-slate-400">
            This showcase doesn&apos;t include a UI metrics payload yet. Download
            the report and evidence bundle above.
          </p>
        </div>
      )}
    </ShowcaseShell>
  );
}