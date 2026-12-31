// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/archive/page.tsx

import type { Metadata } from "next";
import { getShowcaseIndex } from "@/lib/showcase/loadIndex";
import { ShowcaseArchiveGrid } from "@/components/showcase/ShowcaseArchiveGrid";
import { SiteNav } from "@/components/SiteNav";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { SHARE_IMAGE } from "@/lib/seo";

export const dynamic = "force-static";

export const metadata: Metadata = {
  title: "Showcase archive",
  alternates: { canonical: "/showcase/archive" },
  description:
    "Architectural case studies using dependency graph analysis — including FastAPI's structural evolution across 7 years of commits. Each showcase includes a full report and downloadable evidence bundle.",
  keywords: [
    "dependency graph analysis",
    "architectural case study",
    "FastAPI architecture",
    "Python codebase analysis",
    "God Module pattern",
    "circular dependencies",
    "codebase evolution",
  ],
  twitter: { card: "summary_large_image", images: [SHARE_IMAGE.url] },
  openGraph: {
    images: [SHARE_IMAGE],
    title: "Showcase archive",
    description:
      "Architectural case studies using dependency graph analysis — including FastAPI's structural evolution across 7 years of commits.",
  },
};

export default async function ShowcaseArchivePage() {
  const index = await getShowcaseIndex();

  const items = [...(index.items ?? [])].sort((a, b) =>
    (b.month ?? b.slug).localeCompare(a.month ?? a.slug)
  );

  return (
    <div className="min-h-screen bg-slate-950 text-slate-50">
      <SiteNav />

      <main id="main" tabIndex={-1} className="outline-none mx-auto max-w-7xl px-6 py-10">
        <header className="mb-8">
          <h1 className="text-3xl font-semibold tracking-tight text-slate-50">
            Showcase Archive
          </h1>
          <p className="mt-2 text-sm text-slate-400">
            Story-driven case studies. Each showcase ships with a report and its
            evidence bundle.
          </p>
        </header>

        <ShowcaseArchiveGrid items={items} featuredSlug={index.featuredSlug} />
      </main>
      <SiteFooter className="mt-16" />
    </div>
  );
}