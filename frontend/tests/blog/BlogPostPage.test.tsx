// SPDX-License-Identifier: AGPL-3.0-only
// app/blog/[slug]/page.tsx: one post from content/blog, its metadata, its neighbours, and the 404 for a slug
// that is not a post. The page is an async server component; MDXRemote (itself async) is compiled here with the
// page's own components and options, then rendered in place.
import { cleanup, render, screen, within } from "@testing-library/react";
import { isValidElement } from "react";
import type { ReactElement, ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({
  notFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND");
  }),
}));
const mdx = vi.hoisted(() => ({ rendered: new Map<string, unknown>() }));

vi.mock("next/navigation", () => ({ notFound: nav.notFound, usePathname: () => "/blog" }));
vi.mock("next-mdx-remote/rsc", async (importOriginal) => {
  const real = await importOriginal<typeof import("next-mdx-remote/rsc")>();
  return {
    ...real,
    // Stand-in for the async server component: shows what the test compiled for this source.
    MDXRemote: (props: { source: string }) => (mdx.rendered.get(props.source) ?? null) as ReactNode,
  };
});

import BlogPostPage, { generateMetadata, generateStaticParams } from "@/app/blog/[slug]/page";
import { calculateReadingTime } from "@/lib/api/reading-time";
import { getAllPosts, getPostBySlug } from "@/lib/blog";
import { MDXRemote, compileMDX } from "next-mdx-remote/rsc";

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
function longDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return `${MONTHS[m - 1]} ${d}, ${y}`;
}

const posts = getAllPosts();
const params = (slug: string) => ({ params: Promise.resolve({ slug }) });

function findElement(node: unknown, type: unknown): ReactElement<Record<string, unknown>> | null {
  if (Array.isArray(node)) {
    for (const n of node) {
      const hit = findElement(n, type);
      if (hit) return hit;
    }
    return null;
  }
  if (!isValidElement(node)) return null;
  if (node.type === type) return node as ReactElement<Record<string, unknown>>;
  return findElement((node.props as { children?: unknown }).children, type);
}

async function renderPost(slug: string) {
  const tree = await BlogPostPage(params(slug));
  const el = findElement(tree, MDXRemote);
  expect(el, "the page renders its MDX body").not.toBeNull();
  const { content } = await compileMDX(el!.props as Parameters<typeof compileMDX>[0]);
  mdx.rendered.set(el!.props.source as string, content);
  return render(tree);
}

/** The text of every `## ` heading in the source, with inline Markdown removed. */
function sourceHeadings(md: string): string[] {
  const out: string[] = [];
  let fenced = false;
  for (const line of md.split(/\r?\n/)) {
    if (/^\s*(```|~~~)/.test(line)) fenced = !fenced;
    if (fenced) continue;
    const m = /^##\s+(.+?)\s*#*\s*$/.exec(line);
    if (m) {
      out.push(
        m[1]
          .replace(/\[([^\]]*)\]\([^)]*\)/g, "$1")
          .replace(/[*_`]/g, "")
          .replace(/\s+/g, " ")
          .trim(),
      );
    }
  }
  return out;
}

const norm = (s: string | null) => (s ?? "").replace(/[*_`]/g, "").replace(/\s+/g, " ").trim();

beforeEach(() => {
  vi.stubEnv("TZ", "UTC");
  nav.notFound.mockClear();
});

describe("static params and metadata", () => {
  it("pre-renders a page for every post", async () => {
    expect(await generateStaticParams()).toEqual(posts.map((p) => ({ slug: p.slug })));
  });

  it.each(posts.map((p) => [p.slug, p] as const))("describes %s for search and sharing", async (slug, post) => {
    const meta = await generateMetadata(params(slug));
    expect(meta).toMatchObject({
      title: post.title,
      description: post.description,
      openGraph: { title: post.title, type: "article", publishedTime: post.date },
      twitter: { card: "summary_large_image", title: post.title },
    });
  });

  it("titles an unknown slug as not found", async () => {
    expect(await generateMetadata(params("no-such-post"))).toEqual({ title: "Post not found" });
  });
});

describe.each(posts.map((p) => [p.slug, p] as const))("post %s", (slug, meta) => {
  it("shows its title, description, date, reading time, tags and body", async () => {
    const post = getPostBySlug(slug);
    const { container } = await renderPost(slug);

    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(post.title);
    if (post.description) expect(screen.getAllByText(post.description).length).toBeGreaterThan(0);
    const time = container.querySelector("header time")!;
    expect(time).toHaveAttribute("dateTime", post.date);
    expect(time).toHaveTextContent(longDate(post.date));
    expect(screen.getByText(`${calculateReadingTime(post.content)} min read`)).toBeInTheDocument();
    for (const tag of post.tags ?? []) expect(within(container.querySelector("header")!).getByText(tag)).toBeInTheDocument();

    const crumbs = screen.getByRole("navigation", { name: "Breadcrumb" });
    expect(within(crumbs).getByRole("link", { name: "Blog" })).toHaveAttribute("href", "/blog");

    const body = container.querySelector("article.blog-content") as HTMLElement;
    expect(body.textContent!.length).toBeGreaterThan(200);
    const rendered = Array.from(body.querySelectorAll("h2")).map((h) => norm(h.textContent));
    for (const h of sourceHeadings(post.content)) expect(rendered, h).toContain(h);
    expect(meta.title).toBe(post.title);
  });

  // Fixed defect: the date was formatted in the server's time zone, a day early west of UTC.
  it("shows the written date when the server runs west of UTC", async () => {
    vi.stubEnv("TZ", "America/Los_Angeles");
    const { container } = await renderPost(posts[0].slug);
    expect(container.querySelector("header time")).toHaveTextContent(longDate(posts[0].date));
  });

  it("keeps wide tables and code blocks reachable by keyboard", async () => {
    const { container } = await renderPost(slug);
    const body = container.querySelector("article.blog-content")!;
    for (const table of Array.from(body.querySelectorAll("table"))) {
      const region = table.closest('[role="region"]');
      expect(region).toHaveAttribute("aria-label", "Scrollable table");
      expect(region).toHaveAttribute("tabIndex", "0");
    }
    for (const pre of Array.from(body.querySelectorAll("pre"))) expect(pre).toHaveAttribute("tabIndex", "0");
  });
});

describe("neighbouring posts", () => {
  it("links the older post as Previous and the newer one as Next", async () => {
    const mid = Math.floor(posts.length / 2);
    await renderPost(posts[mid].slug);
    expect(screen.getByRole("link", { name: new RegExp(`Previous Article.*${escape(posts[mid + 1].title)}`) })).toHaveAttribute("href", `/blog/${posts[mid + 1].slug}`);
    expect(screen.getByRole("link", { name: new RegExp(`Next Article.*${escape(posts[mid - 1].title)}`) })).toHaveAttribute("href", `/blog/${posts[mid - 1].slug}`);
  });

  it("has no Next on the newest post and no Previous on the oldest", async () => {
    await renderPost(posts[0].slug);
    expect(screen.queryByText(/Next Article/)).not.toBeInTheDocument();
    expect(screen.getByText(/Previous Article/)).toBeInTheDocument();
    cleanup();
    await renderPost(posts[posts.length - 1].slug);
    expect(screen.queryByText(/Previous Article/)).not.toBeInTheDocument();
    expect(screen.getByText(/Next Article/)).toBeInTheDocument();
  });

  it("links back to all articles", async () => {
    await renderPost(posts[0].slug);
    expect(screen.getByRole("link", { name: /back to all articles/i })).toHaveAttribute("href", "/blog");
  });
});

function escape(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

describe("finding the post", () => {
  it("calls notFound() for a slug that is not a post", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    await expect(BlogPostPage(params("no-such-post"))).rejects.toThrow("NEXT_NOT_FOUND");
    expect(nav.notFound).toHaveBeenCalledTimes(1);
  });

  it("finds a post from an encoded slug or one with stray slashes", async () => {
    const slug = posts[0].slug;
    await renderPost(`/${encodeURIComponent(slug)}/`);
    expect(screen.getByRole("heading", { level: 1, name: posts[0].title })).toBeInTheDocument();
    expect(nav.notFound).not.toHaveBeenCalled();
  });

  // Fixed defect: the page's normalizeSlug called decodeURIComponent without the try/catch that lib/blog.ts has,
  // so a malformed escape in the URL threw a URIError (a 500) instead of reaching notFound() (a 404).
  it("answers a malformed slug with notFound()", async () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    await expect(BlogPostPage(params("%E0%A4%A"))).rejects.toThrow("NEXT_NOT_FOUND");
    expect(nav.notFound).toHaveBeenCalledTimes(1);
  });

  it("titles a malformed slug as not found", async () => {
    await expect(generateMetadata(params("%E0%A4%A"))).resolves.toEqual({ title: "Post not found" });
  });
});
