// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/rss.xml/route.ts: the RSS feed built from the real posts in content/blog.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { GET } from "@/app/blog/rss.xml/route";
import { getAllPosts } from "@/lib/blog";

const NOW = new Date("2026-12-02T10:30:00Z");
const posts = getAllPosts();

async function feed() {
  const res = await GET();
  const text = await res.text();
  const doc = new DOMParser().parseFromString(text, "application/xml");
  return { res, text, doc };
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(NOW);
});

afterEach(() => {
  vi.useRealTimers();
});

describe("the RSS feed", () => {
  it("is served as RSS with a cache lifetime", async () => {
    const { res } = await feed();
    expect(res.status).toBe(200);
    expect(res.headers.get("Content-Type")).toBe("application/rss+xml; charset=utf-8");
    expect(res.headers.get("Cache-Control")).toBe("public, max-age=600");
  });

  it("is well-formed RSS 2.0 with a self link and the build time", async () => {
    const { text, doc } = await feed();
    expect(text.startsWith('<?xml version="1.0" encoding="UTF-8"?>')).toBe(true);
    expect(doc.getElementsByTagName("parsererror")).toHaveLength(0);
    expect(doc.documentElement.tagName).toBe("rss");
    expect(doc.documentElement.getAttribute("version")).toBe("2.0");
    const channel = doc.querySelector("channel")!;
    expect(channel.querySelector(":scope > link")!.textContent).toBe("https://pvizgenerator.com/blog");
    expect(channel.querySelector(":scope > lastBuildDate")!.textContent).toBe(NOW.toUTCString());
    const self = channel.getElementsByTagName("atom:link")[0];
    expect(self.getAttribute("href")).toBe("https://pvizgenerator.com/blog/rss.xml");
    expect(self.getAttribute("rel")).toBe("self");
  });

  it("has one item per post, newest first, with its title, link, date and description", async () => {
    const { doc } = await feed();
    const items = Array.from(doc.querySelectorAll("item"));
    expect(items).toHaveLength(posts.length);
    items.forEach((item, i) => {
      const post = posts[i];
      const url = `https://pvizgenerator.com/blog/${post.slug}`;
      expect(item.querySelector("title")!.textContent).toBe(post.title);
      expect(item.querySelector("link")!.textContent).toBe(url);
      expect(item.querySelector("guid")!.textContent).toBe(url);
      expect(item.querySelector("pubDate")!.textContent).toBe(new Date(post.date).toUTCString());
      expect(item.querySelector("description")?.textContent ?? "").toBe(post.description ?? "");
    });
  });

  it("escapes the ampersand in a real title", async () => {
    const qa = posts.find((p) => p.title.includes("&"));
    expect(qa, "a post with & in its title").toBeDefined();
    const { text } = await feed();
    expect(text).toContain(`<title>${qa!.title.replace(/&/g, "&amp;")}</title>`);
  });
});
