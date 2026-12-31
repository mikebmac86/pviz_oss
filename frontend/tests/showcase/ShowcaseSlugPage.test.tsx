// SPDX-License-Identifier: AGPL-3.0-only
// app/showcase/[slug]/page.tsx: every showcase in public/showcases/index.json, standard ones (hero, downloads,
// metrics blocks) and experiment ones (ExperimentShowcase), plus metadata, static params and the 404.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import type { ShowcaseIndex, ShowcaseMetrics } from "@/lib/showcase/types";
import { SHARE_IMAGE } from "@/lib/seo";

const nav = vi.hoisted(() => ({
  notFound: vi.fn(() => {
    throw new Error("NEXT_NOT_FOUND");
  }),
}));

const idx = vi.hoisted(() => ({ override: null as ShowcaseIndex | null }));

vi.mock("@/lib/showcase/loadIndex", async () => {
  const { readIndex } = await import("./publicData");
  return { getShowcaseIndex: async () => idx.override ?? readIndex() };
});
vi.mock("@/lib/showcase/experiment/loadExperiment", async () => ({
  loadExperimentShowcase: async (slug: string) => (await import("./publicData")).readExperiment(slug),
}));
vi.mock("@/lib/showcase/experiment/loadEvidenceManifest", async () => ({
  loadEvidenceManifest: async (slug: string) => (await import("./publicData")).readManifest(slug),
}));
vi.mock("@/lib/showcase/loadMetrics", async () => ({
  getShowcaseMetrics: async (url: string) => (await import("./publicData")).readMetrics(url),
}));
vi.mock("next/navigation", () => ({
  notFound: nav.notFound,
  usePathname: () => "/showcase/x",
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));

import ShowcaseSlugPage, { generateMetadata, generateStaticParams } from "@/app/showcase/[slug]/page";
import { formatFraction } from "@/lib/showcase/experiment/utils";

const PUBLIC = resolve(process.cwd(), "public");
const readJson = <T,>(p: string): T => JSON.parse(readFileSync(resolve(PUBLIC, p.replace(/^\//, "")), "utf8")) as T;

const INDEX = readJson<ShowcaseIndex>("showcases/index.json");
const standard = INDEX.items.filter((i) => i.renderMode !== "experiment");
const experiments = INDEX.items.filter((i) => i.renderMode === "experiment");
const params = (slug: string) => ({ params: Promise.resolve({ slug }) });

async function show(slug: string) {
  return render(await ShowcaseSlugPage(params(slug)));
}

beforeEach(() => {
  idx.override = null;
  nav.notFound.mockClear();
});

describe("static params and metadata", () => {
  it("pre-renders every showcase in the index", async () => {
    expect(await generateStaticParams()).toEqual(INDEX.items.map((i) => ({ slug: i.slug })));
  });

  it.each(INDEX.items.map((i) => [i.slug, i] as const))("describes %s for search and sharing", async (slug, item) => {
    const meta = await generateMetadata(params(slug));
    const description = item.subtitle ?? item.summary?.[0] ?? "Architectural case study using dependency graph analysis — PViz.";
    expect(meta.title).toBe(item.title); // the root template adds " | PViz"
    expect(meta.description).toBe(description);
    expect(meta.keywords).toEqual(item.themes ?? []);
    expect(meta.openGraph).toMatchObject({ title: item.title, description, type: "article" });
    // 2026-12: never without a picture: its own hero image, else the site's share picture
    const picture = item.assets?.heroImage ?? SHARE_IMAGE.url;
    expect(meta.twitter).toMatchObject({ card: "summary_large_image", title: item.title });
    expect((meta.twitter as { images: string[] }).images).toEqual([picture]);
    expect((meta.openGraph as { images: { url: string }[] }).images.map((i) => i.url)).toEqual([picture]);
    expect(meta.alternates).toEqual({ canonical: `/showcase/${slug}` });
  });

  it("gives an unknown slug a generic title", async () => {
    expect(await generateMetadata(params("no-such-showcase"))).toEqual({ title: "Showcase" });
  });
});

describe("an unknown slug", () => {
  it("calls notFound()", async () => {
    await expect(ShowcaseSlugPage(params("no-such-showcase"))).rejects.toThrow("NEXT_NOT_FOUND");
    expect(nav.notFound).toHaveBeenCalledTimes(1);
  });
});

describe.each(standard.map((i) => [i.slug, i] as const))("standard showcase %s", (slug, item) => {
  it("shows its title, subtitle, summary and KPIs", async () => {
    await show(slug);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toBe(item.title);
    if (item.subtitle) expect(screen.getByText(item.subtitle)).toBeInTheDocument();
    for (const s of (item.summary ?? []).slice(0, 5)) expect(screen.getAllByText(s).length).toBeGreaterThan(0);
    for (const k of item.hero?.kpis ?? []) expect(screen.getAllByText(k.label).length).toBeGreaterThan(0);
  });

  it("links its report, snapshots, evidence files and metrics for download", async () => {
    const { container } = await show(slug);
    const hrefs = Array.from(container.querySelectorAll("a")).map((a) => a.getAttribute("href"));
    const a = item.assets ?? {};
    const expected = [a.reportPdf, a.metricsJson, ...(a.snapshotFiles ?? []).map((s) => s.file), ...(a.evidenceFiles ?? []).map((e) => e.file)].filter(Boolean);
    expect(expected.length).toBeGreaterThan(0);
    for (const h of expected) expect(hrefs, h!).toContain(h);
    if (a.reportPdf) expect(screen.getByRole("link", { name: /open report \(pdf\)/i })).toHaveAttribute("href", a.reportPdf);
  });

  it("renders every block of its metrics payload", async () => {
    await show(slug);
    const metrics = readJson<ShowcaseMetrics>(item.assets!.metricsJson!);
    expect(metrics.blocks?.length).toBeGreaterThan(0);
    expect(screen.queryByText(/Unsupported block type/)).not.toBeInTheDocument();
    for (const b of metrics.blocks ?? []) {
      if (b.type === "divider") {
        if (b.label) expect(screen.getAllByText(b.label).length).toBeGreaterThan(0);
        continue;
      }
      if (b.title) {
        const titles = screen.getAllByRole("heading", { level: 2 }).map((h) => h.textContent);
        expect(titles, b.title).toContain(b.title);
      }
    }
    expect(screen.queryAllByRole("separator")).toHaveLength((metrics.blocks ?? []).filter((b) => b.type === "divider").length);
  });

  it("shows when it was published or generated", async () => {
    await show(slug);
    const metrics = readJson<ShowcaseMetrics>(item.assets!.metricsJson!);
    if (item.publishedAt) expect(screen.getAllByText(item.publishedAt).length).toBeGreaterThan(0);
    if (metrics.meta?.generatedAt) expect(screen.getAllByText(metrics.meta.generatedAt).length).toBeGreaterThan(0);
  });
});

describe.each(experiments.map((i) => [i.slug, i] as const))("experiment showcase %s", (slug) => {
  const exp = readJson<ExperimentShowcase>(`showcases/${slug}/experiment.json`);

  it("shows the experiment's title, KPIs, conditions and central finding", async () => {
    await show(slug);
    expect(screen.getByRole("heading", { level: 1, name: exp.title })).toBeInTheDocument();
    for (const k of exp.hero.kpis) expect(screen.getByText(k.label).nextSibling).toHaveTextContent(k.value);
    for (const c of exp.conditions) expect(screen.getAllByText(c.label).length).toBeGreaterThan(0);
    expect(screen.getByRole("heading", { level: 2, name: exp.centralFinding.title })).toBeInTheDocument();
    expect(screen.getByText(exp.centralFinding.body)).toBeInTheDocument();
    for (const d of exp.scoringDimensions) expect(screen.getByText(`${d.id} — ${d.label}:`)).toBeInTheDocument();
  });

  it("reports each condition's aggregate scores as fractions", async () => {
    await show(slug);
    const aggregate = screen.getByRole("columnheader", { name: "D1 + D2" }).closest("table")!;
    for (const r of exp.aggregateResults) {
      const label = exp.conditions.find((c) => c.id === r.condition)!.label;
      const row = within(aggregate).getByText(label).closest("tr")!;
      expect(row).toHaveTextContent(formatFraction(r.d1d2.earned, r.d1d2.possible));
      expect(row).toHaveTextContent(formatFraction(r.total.earned, r.total.possible));
      expect(row).toHaveTextContent(r.interpretation);
    }
    for (const g of exp.taskFamilyGuidance) expect(screen.getByText(g.asks)).toBeInTheDocument();
  });

  it("features a task and links the evidence explorer", async () => {
    await show(slug);
    const featured = exp.tasks.find((t) => t.id === exp.featuredTaskIds[0])!;
    expect(screen.getByRole("heading", { level: 3, name: featured.label })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /browse the full evidence explorer/i })).toHaveAttribute("href", `/showcase/${slug}/evidence`);
  });

  it("lists its limits and its first download category", async () => {
    await show(slug);
    for (const l of exp.scopeLimitations) expect(screen.getByText(l)).toBeInTheDocument();
    for (const c of exp.observedConstraints) expect(screen.getByText(c)).toBeInTheDocument();
    const first = exp.downloads!.filter((d) => (d.category ?? "analysis") === "analysis");
    for (const d of first) expect(screen.getByRole("link", { name: new RegExp(d.label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")) })).toHaveAttribute("href", d.href);
  });
});

describe("addendum banners on the real pages", () => {
  const addenda = INDEX.items.filter((i) => i.kind === "addendum");

  it.each(addenda.map((a) => [a.slug, a] as const))("%s says it is an addendum and links what it re-examines", async (slug, a) => {
    await show(slug);
    expect(screen.getByText(/^Addendum · /)).toBeInTheDocument();
    for (const orig of [a.addendumOf, ...(a.alsoAddendumOf ?? [])]) {
      const o = INDEX.items.find((i) => i.slug === orig)!;
      expect(screen.getByRole("link", { name: o.title })).toHaveAttribute("href", `/showcase/${o.slug}`);
    }
  });

  it.each(addenda.map((a) => [a.addendumOf!, a] as const))("%s links its later addendum", async (slug, a) => {
    await show(slug);
    expect(screen.getByText("Historical showcase")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: a.title })).toHaveAttribute("href", `/showcase/${a.slug}`);
  });

  it("is absent from a showcase nobody re-examined", async () => {
    const plain = INDEX.items.find((i) => i.kind !== "addendum" && !addenda.some((a) => a.addendumOf === i.slug || (a.alsoAddendumOf ?? []).includes(i.slug)));
    expect(plain).toBeDefined();
    await show(plain!.slug);
    expect(screen.queryByText("Historical showcase")).not.toBeInTheDocument();
    expect(screen.queryByText(/^Addendum · /)).not.toBeInTheDocument();
  });
});

describe("a standard showcase without a metrics payload", () => {
  it("says the insights are not available and still offers its downloads", async () => {
    // a made-up showcase that the real index does not contain
    idx.override = { items: [...INDEX.items, { slug: "2026-01-no-metrics", title: "No metrics here", assets: { reportPdf: "/r.pdf" } }] };
    await show("2026-01-no-metrics");
    expect(screen.getByRole("heading", { name: "Rendered insights" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /open report/i })).toHaveAttribute("href", "/r.pdf");
    expect(screen.queryByText("Historical showcase")).not.toBeInTheDocument();
  });
});
