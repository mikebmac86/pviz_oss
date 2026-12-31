// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/rss.xml/route.ts with made-up posts: every XML special character in a title or description is
// escaped, a post without a description has no <description>, and an empty blog is still a valid feed.
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { BlogPostMeta } from "@/lib/blog";

const blog = vi.hoisted(() => ({ posts: [] as BlogPostMeta[] }));
vi.mock("@/lib/blog", () => ({ getAllPosts: () => blog.posts }));

import { GET } from "@/app/blog/rss.xml/route";

async function feed() {
  const text = await (await GET()).text();
  return { text, doc: new DOMParser().parseFromString(text, "application/xml") };
}

beforeEach(() => {
  blog.posts = [];
});

describe("escaping", () => {
  it("escapes & < > \" and ' so the feed stays valid and the text survives", async () => {
    const title = `Tom & Jerry's <script>alert("x")</script>`;
    const description = `a < b && c > d, "quoted" 'too'`;
    blog.posts = [{ slug: "tricky", title, date: "2026-03-01", description }];
    const { text, doc } = await feed();
    expect(text).toContain("<title>Tom &amp; Jerry&apos;s &lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;</title>");
    expect(text).not.toContain("<script>");
    expect(doc.getElementsByTagName("parsererror")).toHaveLength(0);
    expect(doc.querySelector("item > title")!.textContent).toBe(title);
    expect(doc.querySelector("item > description")!.textContent).toBe(description);
  });

  it("leaves out <description> for a post without one", async () => {
    blog.posts = [{ slug: "bare", title: "Bare", date: "2026-03-01" }];
    const { doc } = await feed();
    expect(doc.querySelectorAll("item")).toHaveLength(1);
    expect(doc.querySelector("item > description")).toBeNull();
  });

  it("is a valid feed with no items when there are no posts", async () => {
    const { doc } = await feed();
    expect(doc.getElementsByTagName("parsererror")).toHaveLength(0);
    expect(doc.querySelector("channel")).not.toBeNull();
    expect(doc.querySelectorAll("item")).toHaveLength(0);
  });
});
