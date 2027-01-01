// SPDX-License-Identifier: AGPL-3.0-only
// app/sitemap.ts
import type { MetadataRoute } from "next";
import { getAllPosts } from "@/lib/blog";
import { ARCHIVE, DEMOS } from "@/lib/demos";
import { getShowcaseIndex } from "@/lib/showcase/loadIndex";

const SITE_URL = "https://pvizgenerator.com";
const DEMOS_LAST_UPDATED = "2026-12-12"; // the demos were regenerated with the current analyzer on this date

export default async function sitemap(): Promise<MetadataRoute.Sitemap> {
  const posts = getAllPosts();
  const showcaseIndex = await getShowcaseIndex();

  const staticPages: MetadataRoute.Sitemap = [
    {
      url: SITE_URL,
      changeFrequency: "monthly",
      priority: 1.0,
    },
    {
      url: `${SITE_URL}/blog`,
      changeFrequency: "weekly",
      priority: 0.9,
    },
    {
      url: `${SITE_URL}/showcase/archive`,
      changeFrequency: "monthly",
      priority: 0.8,
    },
    {
      url: `${SITE_URL}/demos`,
      lastModified: DEMOS_LAST_UPDATED,
      changeFrequency: "monthly",
      priority: 0.8,
    },
    {
      url: `${SITE_URL}/explorer`,
      changeFrequency: "monthly",
      priority: 0.6,
    },
    {
      url: `${SITE_URL}/slice-viewer`,
      changeFrequency: "monthly",
      priority: 0.5,
    },
    {
      url: `${SITE_URL}/faq`,
      changeFrequency: "yearly",
      priority: 0.7,
    },
    {
      url: `${SITE_URL}/privacy`,
      changeFrequency: "yearly",
      priority: 0.6,
    },
    {
      url: `${SITE_URL}/terms`,
      changeFrequency: "yearly",
      priority: 0.6,
    },
    {
      url: `${SITE_URL}/about`,
      changeFrequency: "yearly",
      priority: 0.6,
    },
    {
      url: `${SITE_URL}/contact`,
      changeFrequency: "yearly",
      priority: 0.6,
    },
  ];

  const blogEntries: MetadataRoute.Sitemap = posts.map((post) => ({
    url: `${SITE_URL}/blog/${post.slug}`,
    lastModified: post.date,
    changeFrequency: "monthly",
    priority: 0.7,
  }));

  const demoEntries: MetadataRoute.Sitemap = DEMOS.map((demo) => ({
    url: `${SITE_URL}/demos/${demo.id}`,
    lastModified: DEMOS_LAST_UPDATED,
    changeFrequency: "monthly",
    priority: 0.7,
  }));

  // the archive index and each archived set (the archived demo pages are reachable but not listed: robots noindex)
  const archiveEntries: MetadataRoute.Sitemap = [
    { url: `${SITE_URL}/demos/archive`, lastModified: DEMOS_LAST_UPDATED, changeFrequency: "monthly", priority: 0.4 },
    ...ARCHIVE.map((s) => ({
      url: `${SITE_URL}/demos/archive/${s.id}`,
      lastModified: s.analyzedOn,
      changeFrequency: "yearly" as const,
      priority: 0.3,
    })),
  ];

    // Featured showcase gets slightly elevated priority over archive entries.
  const showcaseEntries: MetadataRoute.Sitemap = (showcaseIndex.items ?? []).flatMap(
      (item) => {
        const main = {
          url: `${SITE_URL}/showcase/${item.slug}`,
          lastModified: item.publishedAt ?? undefined,
          changeFrequency: "yearly" as const,
          priority: item.slug === showcaseIndex.featuredSlug ? 0.8 : 0.7,
        };

        if (item.renderMode !== "experiment") return [main];

        return [
          main,
          {
            url: `${SITE_URL}/showcase/${item.slug}/evidence`,
            lastModified: item.publishedAt ?? undefined,
            changeFrequency: "yearly" as const,
            priority: 0.6,
          },
        ];
      }
    );

  return [...staticPages, ...blogEntries, ...demoEntries, ...archiveEntries, ...showcaseEntries];
}