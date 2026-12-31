// SPDX-License-Identifier: AGPL-3.0-only
// public/showcases: the index, metrics and experiment files the showcase pages load. These checks catch a
// published link to a file that is not in public/, a slug or month in the wrong shape, and the date formatting.
import { existsSync, readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { formatMonthLabel, formatPublishedAt } from "@/lib/showcase/format";
import type { ExperimentShowcase } from "@/lib/showcase/experiment/types";
import type { ShowcaseIndex, ShowcaseMetrics } from "@/lib/showcase/types";

const PUBLIC = resolve(process.cwd(), "public");
const readJson = <T,>(p: string): T => JSON.parse(readFileSync(resolve(PUBLIC, p.replace(/^\//, "")), "utf8")) as T;
const exists = (url: string) => existsSync(resolve(PUBLIC, url.replace(/^\//, "")));
const INDEX = readJson<ShowcaseIndex>("showcases/index.json");

describe("the showcase index", () => {
  it("has unique slugs in the YYYY-MM-topic shape and a featured slug that exists", () => {
    const slugs = INDEX.items.map((i) => i.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
    for (const i of INDEX.items) {
      expect(i.slug).toMatch(/^\d{4}-\d{2}-[a-z0-9-]+$/);
      if (i.month) expect(i.slug.startsWith(i.month), i.slug).toBe(true);
      expect(i.title.trim()).not.toBe("");
    }
    if (INDEX.featuredSlug) expect(slugs).toContain(INDEX.featuredSlug);
  });

  it("points every addendum at showcases that exist", () => {
    for (const a of INDEX.items.filter((i) => i.kind === "addendum")) {
      for (const s of [a.addendumOf, ...(a.alsoAddendumOf ?? [])]) expect(INDEX.items.map((i) => i.slug), `${a.slug} -> ${s}`).toContain(s);
    }
  });

  it.each(INDEX.items.map((i) => [i.slug, i] as const))("%s links only files that exist", (slug, i) => {
    const a = i.assets ?? {};
    const files = [a.reportPdf, a.metricsJson, a.heroImage, ...(a.snapshotFiles ?? []).map((s) => s.file), ...(a.evidenceFiles ?? []).map((e) => e.file)];
    for (const f of files.filter((x): x is string => Boolean(x))) expect(exists(f), f).toBe(true);
    if (i.renderMode === "experiment") {
      expect(exists(`showcases/${slug}/experiment.json`)).toBe(true);
      expect(exists(`showcases/${slug}/evidence/evidence-manifest.json`)).toBe(true);
      const exp = readJson<ExperimentShowcase>(`showcases/${slug}/experiment.json`);
      expect(exp.slug).toBe(slug);
      for (const d of exp.downloads ?? []) expect(exists(d.href), d.href).toBe(true);
      for (const id of exp.featuredTaskIds) expect(exp.tasks.map((t) => t.id)).toContain(id);
    } else {
      expect(a.metricsJson, "a standard showcase has a metrics payload").toBeTruthy();
      const m = readJson<ShowcaseMetrics>(a.metricsJson!);
      expect(m.blocks?.length).toBeGreaterThan(0);
    }
  });
});

describe("date labels", () => {
  it("turns a month into its name", () => {
    expect(formatMonthLabel("2026-02")).toBe("February 2026");
    expect(formatMonthLabel("2026-12")).toBe("December 2026");
  });

  it("keeps a month it cannot read as written", () => {
    for (const s of ["2026-13", "2026", "soon", ""]) expect(formatMonthLabel(s)).toBe(s);
  });

  it("turns a date into Month D, YYYY and keeps one it cannot read", () => {
    expect(formatPublishedAt("2026-02-03")).toBe("February 3, 2026");
    for (const s of ["2026-02", "2026-00-01", "n/a"]) expect(formatPublishedAt(s)).toBe(s);
  });
});
