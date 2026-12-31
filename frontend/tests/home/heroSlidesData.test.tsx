// SPDX-License-Identifier: AGPL-3.0-only
// The slideshow's data comes from real analyses (dev/le01/website/make_hero_slides.py); these checks keep it
// consistent with the demo pages and drawable.
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { SlideArt, tail } from "@/components/home/SlideArt";
import { DEMOS } from "@/lib/demos";
import { HERO_SLIDES } from "@/lib/heroSlides.generated";
import type { BlastSlide, CycleSlide, HubsSlide, ResolutionSlide, RoutesSlide, TreemapSlide } from "@/lib/heroSlideTypes";

const slide = <T,>(kind: string) => HERO_SLIDES.find((s) => s.kind === kind) as T;

describe("the generated slides", () => {
  it("are six, one of each kind, each tied to a demo whose repository they name", () => {
    expect(HERO_SLIDES.map((s) => s.kind).sort()).toEqual(["blast", "cycle", "hubs", "resolution", "routes", "treemap"]);
    for (const s of HERO_SLIDES) {
      const demo = DEMOS.find((d) => d.id === s.demoId);
      expect(demo, s.demoId).toBeDefined();
      expect(s.repo).toBe(demo!.provenance.repository);
      expect(s.title.length).toBeGreaterThan(10);
      expect(s.caption.length).toBeGreaterThan(10);
    }
  });

  it("call resolution matches the demo page it links to", () => {
    const s = slide<ResolutionSlide>("resolution");
    const demo = DEMOS.find((d) => d.id === s.demoId)!;
    expect(s.data.inRepoPct).toBe(demo.headline.inRepoPct);
    expect(s.data.total).toBe(demo.headline.callSites);
    const cb = demo.headline.callBreakdown;
    expect(s.data.parts.map((p) => p.count)).toEqual([cb.resolved, cb.external, cb.ambiguous, cb.unresolved, cb.dynamic]);
    expect(s.data.parts.reduce((a, p) => a + p.count, 0) + (cb.macro ?? 0)).toBe(s.data.total);
  });

  it("the percentage is of the calls that could reach the repository, which is what the drawn bar shows", () => {
    const s = slide<ResolutionSlide>("resolution");
    const c = (id: string) => s.data.parts.find((p) => p.id === id)!.count;
    const inRepo = c("resolved") + c("ambiguous") + c("unresolved");
    expect(Math.round((100 * c("resolved")) / inRepo)).toBe(s.data.inRepoPct);
    const { container } = render(<SlideArt slide={s} />);
    expect(container.textContent).toContain(`of the ${inRepo.toLocaleString("en-US")} calls that could reach repository code`);
    expect(container.textContent).toContain("Not part of the percentage"); // libraries and run-time calls are listed apart
  });

  it("the cycle has a node per file, valid links and valid labels", () => {
    const s = slide<CycleSlide>("cycle");
    expect(s.data.nodes).toHaveLength(s.data.files);
    expect(s.data.edges).toHaveLength(s.data.links);
    for (const [a, b] of s.data.edges) {
      expect(a).toBeLessThan(s.data.nodes.length);
      expect(b).toBeLessThan(s.data.nodes.length);
      expect(a).not.toBe(b);
    }
    for (const i of s.data.labelled) expect(s.data.nodes[i]).toBeDefined();
    // the numbered files are the most linked ones, most first, each once
    const degrees = s.data.labelled.map((i) => s.data.nodes[i].degree);
    expect(degrees).toEqual([...degrees].sort((a, b) => b - a));
    expect(new Set(s.data.labelled).size).toBe(s.data.labelled.length);
    expect(Math.max(...s.data.nodes.map((p) => p.degree))).toBe(degrees[0]);
    // the faint dots are the repository's other files
    expect(s.data.others).toBe(s.data.total - s.data.files);
    for (const p of s.data.nodes) expect(p.x >= 0 && p.x <= 1 && p.y >= 0 && p.y <= 1).toBe(true);
  });

  it("the cycle names its most-linked files in a list and numbers them on the ring", () => {
    const s = slide<CycleSlide>("cycle");
    const { container } = render(<SlideArt slide={s} />);
    const text = container.textContent ?? "";
    expect(text).toContain("Most linked files");
    expect(text).toContain(`the other ${s.data.others} files`);
    for (const i of s.data.labelled) expect(text).toContain(`${s.data.nodes[i].degree} links`);
    expect(container.querySelectorAll("circle").length).toBeGreaterThan(s.data.files); // ring, badges and faint dots
  });

  it("the treemap's cells tile its area and its shares add up", () => {
    const s = slide<TreemapSlide>("treemap");
    const area = s.data.cells.reduce((a, c) => a + c.w * c.h, 0);
    expect(area / (s.data.width * s.data.height)).toBeGreaterThan(0.995);
    expect(area / (s.data.width * s.data.height)).toBeLessThan(1.005);
    expect(s.data.cells.reduce((a, c) => a + c.pct, 0)).toBeGreaterThan(99.5);
    // the stated total is the demo page's headline; the cells sum every file node, a little higher at most
    const cellSloc = s.data.cells.reduce((a, c) => a + c.sloc, 0);
    expect(Math.abs(cellSloc - s.data.sloc) / s.data.sloc).toBeLessThan(0.01);
    for (const c of s.data.cells) {
      expect(c.x).toBeGreaterThanOrEqual(0);
      expect(c.x + c.w).toBeLessThanOrEqual(s.data.width + 1e-6);
      expect(c.y + c.h).toBeLessThanOrEqual(s.data.height + 1e-6);
    }
  });

  it("every treemap box is named in the list, and the test share is stated in the title", () => {
    const s = slide<TreemapSlide>("treemap");
    const { container } = render(<SlideArt slide={s} />);
    for (const c of s.data.cells) expect(container.textContent).toContain(tail(c.label, 16));
    expect(s.data.cells.every((c) => c.kind === "src" || c.kind === "tests")).toBe(true);
    expect(s.data.testsPct).toBeGreaterThan(0);
    expect(s.data.testsPct).toBeLessThanOrEqual(100);
    expect(s.title).toContain(`${s.data.testsPct}%`);
    expect(s.caption).toContain("approximate"); // test files are found by folder and file names
  });

  it("hubs are ranked", () => {
    const hubs = slide<HubsSlide>("hubs");
    const counts = hubs.data.items.map((i) => i.importers);
    expect(counts).toEqual([...counts].sort((a, b) => b - a));
    expect(hubs.title).toContain(`${counts[0]} files`);
  });

  it("the blast radius: one bar per file, tallest first, the named file in its place, three groups that add up to every file", () => {
    const s = slide<BlastSlide>("blast");
    const b = s.data;
    expect(b.reach).toHaveLength(b.total);
    expect(b.reach).toEqual([...b.reach].sort((x, y) => y - x));
    expect(b.reach[b.rank]).toBe(b.transitive);
    expect(b.direct).toBeLessThanOrEqual(b.transitive);
    expect(b.transitive).toBeLessThan(b.total);
    expect(b.mostCount).toBe(b.reach.filter((r) => r * 2 >= b.total).length);
    expect(b.noneCount).toBe(b.reach.filter((r) => r === 0).length);
    expect(b.mostCount + (b.total - b.mostCount - b.noneCount) + b.noneCount).toBe(b.total);
    expect(s.title).toContain(`${b.transitive} of ${b.total} files`);
    const { container } = render(<SlideArt slide={s} />);
    expect(container.textContent).toContain(`a change here can reach ${b.transitive} of ${b.total} files`);
    expect(container.textContent).toContain(`${b.noneCount}`);
  });

  it("routes: a row per controller with a dot per route, and the counts agree", () => {
    const s = slide<RoutesSlide>("routes");
    const d = s.data;
    expect(d.mapped).toBeLessThanOrEqual(d.total);
    expect(d.verbs.GET + d.verbs.POST + d.verbs.other).toBe(d.mapped);
    expect(d.controllers.length).toBeGreaterThan(3);
    expect(d.controllers.map((c) => c.verbs.length)).toEqual([...d.controllers.map((c) => c.verbs.length)].sort((a, b) => b - a));
    for (const c of d.controllers) for (const v of c.verbs) expect(v).toMatch(/^[A-Z]+$/);
    expect(d.example.path.startsWith("/")).toBe(true);
    expect(d.example.path).not.toContain("{?}"); // a path the analyzer could not fully resolve is not shown
    expect(d.example.handler).toContain("#");
    expect(s.title).toContain(`${d.mapped} of ${d.total} routes`); // never "every route": the rest are not drawn, and the title says so
  });
});

describe("drawing the slides", () => {
  it.each(HERO_SLIDES.map((s) => [s.kind, s] as const))("%s renders as a named image with its numbers on it", (_kind, s) => {
    const { container } = render(<SlideArt slide={s} />);
    expect(screen.getByRole("img", { name: s.title })).toBeInTheDocument();
    expect(container.querySelectorAll("text").length).toBeGreaterThan(2);
    expect(container.innerHTML).not.toMatch(/NaN|undefined|Infinity/);
  });

  it("tail keeps the end of a path, where the file name is", () => {
    expect(tail("short.ts", 20)).toBe("short.ts");
    expect(tail("a/very/long/path/to/handler.rb", 14)).toBe("…to/handler.rb"); // 14 characters, ellipsis included
  });
});
