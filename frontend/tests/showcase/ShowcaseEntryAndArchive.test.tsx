// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/page.tsx (redirects to the featured showcase) and app/showcase/archive/page.tsx (every showcase,
// newest month first), from public/showcases/index.json, with made-up indexes for the edge cases.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ShowcaseIndex, ShowcaseItem } from "@/lib/showcase/types";

const nav = vi.hoisted(() => ({
  redirect: vi.fn((url: string) => {
    throw new Error(`NEXT_REDIRECT ${url}`);
  }),
}));
const idx = vi.hoisted(() => ({ override: null as ShowcaseIndex | null }));

vi.mock("next/navigation", () => ({ redirect: nav.redirect, usePathname: () => "/showcase/archive" }));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));
vi.mock("@/lib/showcase/loadIndex", async () => {
  const { readIndex } = await import("./publicData");
  return { getShowcaseIndex: async () => idx.override ?? readIndex() };
});

import ShowcaseArchivePage, { metadata as archiveMetadata } from "@/app/showcase/archive/page";
import ShowcaseEntryPage from "@/app/showcase/page";
import { formatMonthLabel } from "@/lib/showcase/format";

const INDEX = JSON.parse(readFileSync(resolve(process.cwd(), "public/showcases/index.json"), "utf8")) as ShowcaseIndex;

function item(slug: string, over: Partial<ShowcaseItem> = {}): ShowcaseItem {
  return { slug, title: `Title ${slug}`, month: slug.slice(0, 7), ...over };
}

function cards(): HTMLAnchorElement[] {
  return screen.getAllByRole("link").filter((a) => /^\/showcase\/(?!archive)/.test(a.getAttribute("href") ?? "")) as HTMLAnchorElement[];
}

beforeEach(() => {
  idx.override = null;
  nav.redirect.mockClear();
});

describe("/showcase", () => {
  it("redirects to the featured showcase", async () => {
    await expect(ShowcaseEntryPage()).rejects.toThrow("NEXT_REDIRECT");
    expect(INDEX.featuredSlug).toBeTruthy();
    expect(nav.redirect).toHaveBeenLastCalledWith(`/showcase/${INDEX.featuredSlug}`);
  });

  it("falls back to the first showcase when none is featured", async () => {
    idx.override = { featuredSlug: null, items: [item("2026-01-a"), item("2025-12-b")] };
    await expect(ShowcaseEntryPage()).rejects.toThrow("NEXT_REDIRECT");
    expect(nav.redirect).toHaveBeenLastCalledWith("/showcase/2026-01-a");
  });

  it("goes to the archive when there is no showcase", async () => {
    idx.override = { featuredSlug: null, items: [] };
    await expect(ShowcaseEntryPage()).rejects.toThrow("NEXT_REDIRECT");
    expect(nav.redirect).toHaveBeenCalledTimes(1);
    expect(nav.redirect).toHaveBeenLastCalledWith("/showcase/archive");
  });
});

describe("/showcase/archive", () => {
  it("shows a card for every showcase in the index, newest month first", async () => {
    render(await ShowcaseArchivePage());
    expect(screen.getByRole("heading", { level: 1, name: "Showcase Archive" })).toBeInTheDocument();
    const shown = cards();
    expect(shown.map((a) => a.getAttribute("href")).sort()).toEqual(INDEX.items.map((i) => `/showcase/${i.slug}`).sort());
    const months = shown.map((a) => INDEX.items.find((i) => `/showcase/${i.slug}` === a.getAttribute("href"))!.month!);
    expect(months).toEqual([...months].sort().reverse());
  });

  it("shows each card's month, title and subtitle", async () => {
    render(await ShowcaseArchivePage());
    for (const it of INDEX.items) {
      const card = cards().find((a) => a.getAttribute("href") === `/showcase/${it.slug}`)!;
      expect(card).toHaveTextContent(it.title);
      if (it.month) expect(card).toHaveTextContent(formatMonthLabel(it.month));
      if (it.subtitle) expect(card).toHaveTextContent(it.subtitle);
    }
  });

  it("marks the featured showcase and the addenda", async () => {
    render(await ShowcaseArchivePage());
    for (const it of INDEX.items) {
      const card = cards().find((a) => a.getAttribute("href") === `/showcase/${it.slug}`)!;
      if (it.slug === INDEX.featuredSlug) expect(within(card).getByText("Featured")).toBeInTheDocument();
      else expect(within(card).queryByText("Featured")).not.toBeInTheDocument();
      if (it.kind === "addendum" && it.slug !== INDEX.featuredSlug) expect(within(card).getByText(/^Addendum/)).toBeInTheDocument();
    }
  });

  it("says so when nothing is published", async () => {
    idx.override = { items: [] };
    render(await ShowcaseArchivePage());
    expect(screen.getByText("No showcases published yet.")).toBeInTheDocument();
    expect(cards()).toHaveLength(0);
  });

  it("shows a lone showcase as one prominent card with its KPIs", async () => {
    idx.override = {
      featuredSlug: "2026-01-only",
      items: [item("2026-01-only", { hero: { kpis: [{ label: "Files", value: "42" }] }, repo: { owner: "o", name: "r" } })],
    };
    render(await ShowcaseArchivePage());
    const [card] = cards();
    expect(card).toHaveTextContent("Files: 42");
    expect(card).toHaveTextContent("o/r");
    expect(screen.getByText("More showcases will be added monthly.")).toBeInTheDocument();
  });

  it("shows a dash for a showcase without a month and a preview addendum as such", async () => {
    idx.override = { items: [item("x-undated", { month: null }), item("2026-02-add", { kind: "addendum", preview: true })] };
    render(await ShowcaseArchivePage());
    const undated = cards().find((a) => a.getAttribute("href") === "/showcase/x-undated")!;
    expect(undated).toHaveTextContent("—");
    expect(screen.getByText("Addendum · preview")).toBeInTheDocument();
  });

  it("is described for search", () => {
    expect(archiveMetadata.title).toBe("Showcase archive"); // the root template adds " | PViz"
    expect(archiveMetadata.description).toBeTruthy();
  });
});
