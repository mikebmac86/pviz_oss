// SPDX-License-Identifier: AGPL-3.0-only
// Page titles and canonical links. The root layout's template appends " | PViz", so a page title must not repeat the
// brand ("PViz Demos | PViz"); a public page names its own canonical URL; the signed-in app is kept out of search.
import { describe, expect, it, vi } from "vitest";

// next/font only exists inside the Next build; the root layout calls it at import time.
vi.mock("next/font/google", () => ({ Geist: () => ({ variable: "geist" }), Geist_Mono: () => ({ variable: "geist-mono" }) }));

import { metadata as rootMetadata } from "@/app/layout";

type Meta = { title?: unknown; alternates?: { canonical?: unknown } | null; robots?: { index?: boolean } | unknown };

const PUBLIC: [string, () => Promise<{ metadata: Meta }>, string][] = [
  ["/about", () => import("@/app/about/page"), "About"],
  ["/contact", () => import("@/app/contact/page"), "Feedback and contact"],
  ["/terms", () => import("@/app/terms/page"), "Terms of Service"],
  ["/privacy", () => import("@/app/privacy/page"), "Privacy Policy"],
  ["/blog", () => import("@/app/blog/page"), "Blog"],
  ["/demos", () => import("@/app/demos/page"), "Demos"],
  ["/demos/archive", () => import("@/app/demos/archive/page"), "Demo archive"],
  ["/explorer", () => import("@/app/explorer/page"), "Explorer"],
  ["/slice-viewer", () => import("@/app/slice-viewer/page"), "3D slice viewer"],
  ["/showcase/archive", () => import("@/app/showcase/archive/page"), "Showcase archive"],
  ["/login", () => import("@/app/(auth)/login/page"), "Log in"],
  ["/signup", () => import("@/app/(auth)/signup/page"), "Sign up"],
  ["/faq", () => import("@/app/faq/layout"), "Frequently asked questions"],
  ["/forgot-password", () => import("@/app/(auth)/forgot-password/layout"), "Reset your password"],
];

describe("public page metadata", () => {
  it.each(PUBLIC)("%s has its own title and canonical link", async (path, load, title) => {
    const { metadata } = await load();
    expect(metadata.title).toBe(title);
    expect(metadata.alternates?.canonical).toBe(path);
  });

  it("no title repeats the brand that the root template already adds", async () => {
    for (const [, load] of PUBLIC) expect(String((await load()).metadata.title)).not.toMatch(/pviz/i);
  });

  it("the site root resolves relative canonical links against the production origin", () => {
    expect(String(rootMetadata.metadataBase)).toBe("https://pvizgenerator.com/");
  });
});

describe("the home page", () => {
  it("has its own title and description, restated for sharing, and the canonical root", async () => {
    const { metadata } = (await import("@/app/page")) as unknown as {
      metadata: { title: { absolute: string }; description: string; alternates: { canonical: string };
        openGraph: { title: string; description: string; url: string }; twitter: { card: string; title: string } };
    };
    expect(metadata.title.absolute).toBe("PViz: structural analysis of code repositories");
    expect(metadata.description.length).toBeGreaterThan(80);
    expect(metadata.description.length).toBeLessThanOrEqual(160); // what a search result shows
    expect(metadata.alternates.canonical).toBe("/");
    // a page's openGraph and twitter objects replace the layout's whole, so they must carry their own text
    expect(metadata.openGraph.title).toBe(metadata.title.absolute);
    expect(metadata.openGraph.description).toBe(metadata.description);
    expect(metadata.openGraph.url).toBe("/");
    expect(metadata.twitter).toMatchObject({ card: "summary_large_image", title: metadata.title.absolute });
  });
});

describe("dynamic page metadata", () => {
  it("a demo names its canonical URL and has no brand in the title", async () => {
    const { generateMetadata } = await import("@/app/demos/[id]/page");
    const meta = (await generateMetadata({ params: Promise.resolve({ id: "flask" }) })) as Meta;
    expect(meta.title).toBe("Flask analysis");
    expect(meta.alternates?.canonical).toBe("/demos/flask");
  });

  it("an archived demo and set name theirs", async () => {
    const { ARCHIVE } = await import("@/lib/demos");
    const set = ARCHIVE[0];
    const demo = set.demos[0];
    const one = await import("@/app/demos/archive/[set]/[id]/page");
    const meta = (await one.generateMetadata({ params: Promise.resolve({ set: set.id, id: demo.id }) })) as Meta;
    expect(String(meta.title)).toMatch(/^Demo archive: /);
    expect(meta.alternates?.canonical).toBe(`/demos/archive/${set.id}/${demo.id}`);
  });
});

describe("pages that set their own sharing text", () => {
  it("a blog post names its canonical URL and the share picture (its own openGraph replaces the layout's)", async () => {
    const { getAllPosts } = await import("@/lib/blog");
    const post = getAllPosts()[0];
    const { generateMetadata } = await import("@/app/blog/[slug]/page");
    const meta = (await generateMetadata({ params: Promise.resolve({ slug: post.slug }) })) as unknown as {
      alternates: { canonical: string }; openGraph: { images: { url: string }[] }; twitter: { images: string[] } };
    expect(meta.alternates.canonical).toBe(`/blog/${post.slug}`);
    expect(meta.openGraph.images.map((i) => i.url)).toEqual(["/brand/share.png"]);
    expect(meta.twitter.images).toEqual(["/brand/share.png"]);
  });

  it("the showcase archive has the share picture too, and the file it names exists", async () => {
    const { metadata } = (await import("@/app/showcase/archive/page")) as unknown as { metadata: { openGraph: { images: { url: string }[] } } };
    expect(metadata.openGraph.images[0].url).toBe("/brand/share.png");
    const { existsSync } = await import("node:fs");
    const { resolve } = await import("node:path");
    expect(existsSync(resolve(__dirname, "../../public/brand/share.png"))).toBe(true);
  });
});

describe("the signed-in app", () => {
  it("is not indexed, and its pages have titles", async () => {
    const shell = await import("@/app/(dashboard)/layout");
    expect(((shell.metadata as Meta).robots as { index?: boolean }).index).toBe(false);
    for (const [load, title] of [
      [() => import("@/app/(dashboard)/usage/layout"), "Usage and limits"],
      [() => import("@/app/(dashboard)/account/layout"), "Account"],
      [() => import("@/app/(dashboard)/jobs/layout"), "Analyses"],
      [() => import("@/app/(dashboard)/jobs/new/layout"), "New analysis"],
      [() => import("@/app/(dashboard)/jobs/[id]/layout"), "Analysis"],
      [() => import("@/app/(dashboard)/slices/layout"), "Slicer"],
      [() => import("@/app/(dashboard)/slices/viewer/layout"), "3D slice viewer"],
    ] as [() => Promise<{ metadata: Meta }>, string][]) {
      expect((await load()).metadata.title).toBe(title);
    }
  });
});
