// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/page.tsx: the post list a reader starts from, built from the real files in content/blog.
import { readdirSync } from "node:fs";
import { resolve } from "node:path";

import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ usePathname: () => "/blog", notFound: vi.fn() }));

import BlogPage, { metadata } from "@/app/blog/page";
import { getAllPosts } from "@/lib/blog";
import { BLOG_TOPICS, postHasTopic, tagKey, topicBySlug } from "@/lib/blogTopics";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];

/** "2026-11-02" -> "November 2, 2026": the calendar date the author wrote, whatever the server's time zone. */
function longDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

const posts = getAllPosts();

function articles(container: HTMLElement): HTMLElement[] {
  return Array.from(container.querySelectorAll("article"));
}

beforeEach(() => {
  vi.stubEnv("TZ", "UTC");
});

describe("the post list", () => {
  it("lists one entry for every post file in content/blog", async () => {
    const files = readdirSync(resolve(process.cwd(), "content", "blog")).filter((f) => /\.mdx?$/.test(f));
    expect(posts.length).toBe(files.length);
    const { container } = render(await BlogPage());
    expect(articles(container)).toHaveLength(posts.length);
  });

  it("shows the posts newest first, each linking to its own page", async () => {
    const { container } = render(await BlogPage());
    const shown = articles(container).map((a) => ({
      href: within(a).getByRole("link").getAttribute("href"),
      date: a.querySelector("time")!.getAttribute("dateTime")!,
      title: within(a).getByRole("heading", { level: 2 }).textContent,
    }));
    const dates = shown.map((s) => s.date);
    expect(dates).toEqual([...dates].sort().reverse());
    expect(new Set(shown.map((s) => s.href)).size).toBe(posts.length);
    for (const post of posts) {
      expect(shown).toContainEqual({ href: `/blog/${post.slug}`, date: post.date, title: post.title });
    }
  });

  it("shows each post's date as written in its front matter, its description and its tags", async () => {
    const { container } = render(await BlogPage());
    for (const [i, a] of articles(container).entries()) {
      const post = posts.find((p) => a.querySelector("time")!.getAttribute("dateTime") === p.date && a.textContent!.includes(p.title))!;
      expect(post, `article ${i}`).toBeDefined();
      expect(a.querySelector("time")).toHaveTextContent(longDate(post.date));
      if (post.description) expect(a).toHaveTextContent(post.description);
      for (const tag of post.tags ?? []) expect(within(a).getByText(tag)).toBeInTheDocument();
    }
  });

  it("has no draft and no post with an unparseable date", () => {
    for (const p of posts) {
      expect(p.draft, p.slug).not.toBe(true);
      expect(p.date, p.slug).toMatch(/^\d{4}-\d{2}-\d{2}$/);
      expect(Number.isNaN(Date.parse(p.date)), p.slug).toBe(false);
    }
  });

  it("offers the sign-up and the showcase calls to action", async () => {
    render(await BlogPage());
    expect(screen.getByRole("link", { name: /start for free/i })).toHaveAttribute("href", "/signup");
    expect(screen.getByRole("link", { name: /see a real analysis/i })).toHaveAttribute("href", "/showcase/2026-02-fastapi-progression");
  });

  it("is titled Blog", () => {
    expect(metadata.title).toBe("Blog");
    expect(metadata.description).toMatch(/dependency graphs/);
  });

  // Fixed defect: the date was formatted with toLocaleDateString in the server's time zone, so a build west of UTC
  // showed every post one day early.
  it("shows the written date when the server runs west of UTC", async () => {
    vi.stubEnv("TZ", "America/Los_Angeles");
    const { container } = render(await BlogPage());
    for (const [i, a] of articles(container).entries()) {
      const date = a.querySelector("time")!.getAttribute("dateTime")!;
      expect(a.querySelector("time"), `article ${i}`).toHaveTextContent(longDate(date));
    }
  });
});

describe("the topics", () => {
  const withTopic = (topic: string) => BlogPage({ searchParams: Promise.resolve({ topic }) });

  it("links every topic to the list narrowed to it", async () => {
    render(await BlogPage());
    const links = within(screen.getByRole("heading", { name: "Topics" }).parentElement!).getAllByRole("link");
    expect(links.map((l) => l.getAttribute("href"))).toEqual(BLOG_TOPICS.map((t) => `/blog?topic=${t.slug}`));
    expect(screen.getByRole("link", { name: "Legacy Code" })).toHaveAttribute("href", "/blog?topic=legacy-code");
  });

  // Fixed defect: the page took no searchParams and always listed every post.
  it.each(BLOG_TOPICS.map((t) => [t.slug, t]))("narrows the list to the posts on %s", async (_slug, topic) => {
    const { container } = render(await withTopic(topic.slug));
    const shown = articles(container).map((a) => a.querySelector("a")!.getAttribute("href"));
    const expected = posts.filter((p) => postHasTopic(p, topic)).map((p) => `/blog/${p.slug}`);
    expect(expected.length).toBeGreaterThan(0);
    expect(expected.length).toBeLessThan(posts.length);
    expect([...shown].sort()).toEqual([...expected].sort());
    expect(screen.getByText(/Posts on/)).toHaveTextContent(`Posts on ${topic.label}`);
    expect(screen.getByRole("link", { name: "All posts" })).toHaveAttribute("href", "/blog");
    expect(screen.getByRole("link", { name: topic.label })).toHaveAttribute("aria-current", "page");
  });

  it("lists every post for an unknown topic", async () => {
    const { container } = render(await withTopic("no-such-topic"));
    expect(articles(container)).toHaveLength(posts.length);
    expect(screen.queryByText(/Posts on/)).not.toBeInTheDocument();
  });

  it("reads a topic from the tags as their authors wrote them", () => {
    expect(tagKey("circular dependencies")).toBe("circular-dependency");
    expect(tagKey("Circular_Dependency")).toBe("circular-dependency");
    expect(tagKey("dependency-graphs")).toBe("dependency-graph");
    expect(tagKey("coupling")).toBe("coupling");
    expect(postHasTopic({ tags: ["import cycle"] }, topicBySlug("circular-dependencies")!)).toBe(true);
    expect(postHasTopic({ tags: ["refactoring"] }, topicBySlug("coupling")!)).toBe(false);
    expect(postHasTopic({}, topicBySlug("coupling")!)).toBe(false);
  });
});
