// SPDX-License-Identifier: AGPL-3.0-only
// The "At a glance" pictures on a demo page are drawn from the same bundle as the numbers beside them.
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { DemoDetail } from "@/components/demos/DemosDetail";
import { ARCHIVE, DEMOS } from "@/lib/demos";
import { DEMO_VISUALS } from "@/lib/demoVisuals.generated";
import type { ResolutionSlide, TreemapSlide, HubsSlide } from "@/lib/heroSlideTypes";
import { HERO_SLIDES } from "@/lib/heroSlides.generated";

describe("the generated visuals", () => {
  it("cover most demos, each with the pictures every analysis can have", () => {
    expect(Object.keys(DEMO_VISUALS).length).toBeGreaterThanOrEqual(12);
    for (const [id, vs] of Object.entries(DEMO_VISUALS)) {
      expect(DEMOS.some((d) => d.id === id), id).toBe(true);
      const kinds = vs.map((v) => v.kind);
      expect(kinds.slice(0, 3), id).toEqual(["resolution", "treemap", "hubs"]);
      expect(new Set(kinds).size).toBe(kinds.length);
      for (const v of vs) expect(v.demoId).toBe(id);
    }
  });

  it("agree with the demo page's own numbers", () => {
    for (const [id, vs] of Object.entries(DEMO_VISUALS)) {
      const demo = DEMOS.find((d) => d.id === id)!;
      const res = vs.find((v) => v.kind === "resolution") as ResolutionSlide;
      expect(res.data.inRepoPct, id).toBe(demo.headline.inRepoPct);
      expect(res.data.total, id).toBe(demo.headline.callSites);
      const tm = vs.find((v) => v.kind === "treemap") as TreemapSlide;
      expect(tm.data.sloc, id).toBe(demo.headline.sloc);
      expect(tm.data.files, id).toBe(demo.headline.files);
      const hubs = vs.find((v) => v.kind === "hubs") as HubsSlide;
      expect(hubs.data.total, id).toBe(demo.headline.files);
    }
  });

  it("match the home page slideshow for a demo that appears in both", () => {
    for (const s of HERO_SLIDES) {
      const same = DEMO_VISUALS[s.demoId]?.find((v) => v.kind === s.kind);
      if (same) expect(same, `${s.demoId} ${s.kind}`).toEqual(s);
    }
  });
});

describe("a demo page", () => {
  it("shows At a glance with one named picture per visual", () => {
    const demo = DEMOS.find((d) => d.id === "flask")!;
    render(<DemoDetail demo={demo} />);
    expect(screen.getByRole("heading", { name: "At a glance" })).toBeInTheDocument();
    for (const v of DEMO_VISUALS.flask) expect(screen.getByRole("img", { name: v.title })).toBeInTheDocument();
  });

  it("has no such section for a demo without a bundle on disk, and none for an archived analysis", () => {
    const without = DEMOS.find((d) => !(d.id in DEMO_VISUALS));
    if (without) {
      render(<DemoDetail demo={without} />);
      expect(screen.queryByRole("heading", { name: "At a glance" })).toBeNull();
    }
    const set = ARCHIVE[0];
    render(<DemoDetail demo={set.demos[0]} archivedIn={{ id: set.id, label: set.label }} />);
    expect(screen.queryByRole("heading", { name: "At a glance" })).toBeNull();
  });
});

describe("a long file path in a picture's title", () => {
  it("wraps anywhere and cannot widen its card (it made five demo pages scroll sideways on a 320 px phone)", () => {
    const demo = DEMOS.find((d) => d.id === "eshop")!;
    const { container } = render(<DemoDetail demo={demo} />);
    const figures = container.querySelectorAll("figure");
    expect(figures.length).toBeGreaterThan(0);
    for (const f of figures) {
      expect(f.className).toContain("min-w-0");
      expect(f.querySelector("figcaption")!.className).toContain("[overflow-wrap:anywhere]");
    }
  });
});
