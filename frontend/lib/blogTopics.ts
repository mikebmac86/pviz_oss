// SPDX-License-Identifier: AGPL-3.0-only
// lib/blogTopics.ts
// The blog's Topics: each one is a set of the front-matter tags that mean it (the posts' tags are free text:
// "circular dependency", "dependency cycle" and "import cycle" are one topic).

import type { BlogPostMeta } from "@/lib/blog";

export type BlogTopic = { slug: string; label: string; tags: string[] };

export const BLOG_TOPICS: BlogTopic[] = [
  { slug: "dependency-graphs", label: "Dependency Graphs", tags: ["dependency-graph", "dependency-graph-analysis"] },
  {
    slug: "circular-dependencies",
    label: "Circular Dependencies",
    tags: ["circular-dependency", "cyclic-dependency", "dependency-cycle", "import-cycle"],
  },
  {
    slug: "code-architecture",
    label: "Code Architecture",
    tags: ["architecture", "code-architecture", "software-architecture", "layered-architecture"],
  },
  { slug: "legacy-code", label: "Legacy Code", tags: ["legacy-code", "technical-debt"] },
  { slug: "coupling", label: "Coupling", tags: ["coupling", "code-coupling", "highly-coupled-codebase"] },
];

/** "Circular Dependencies" / "circular_dependency" -> "circular-dependency": lower case, words joined by "-",
 * a plural last word made singular. */
export function tagKey(tag: string): string {
  const words = tag.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean);
  if (words.length) {
    const last = words[words.length - 1];
    if (last.endsWith("ies") && last.length > 4) words[words.length - 1] = last.slice(0, -3) + "y";
    else if (last.endsWith("s") && !last.endsWith("ss") && last.length > 3) words[words.length - 1] = last.slice(0, -1);
  }
  return words.join("-");
}

export function topicBySlug(slug: string | undefined): BlogTopic | undefined {
  return slug ? BLOG_TOPICS.find((t) => t.slug === slug) : undefined;
}

export function postHasTopic(post: Pick<BlogPostMeta, "tags">, topic: BlogTopic): boolean {
  const keys = new Set(topic.tags.map(tagKey));
  return (post.tags ?? []).some((t) => keys.has(tagKey(t)));
}
