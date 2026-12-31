// SPDX-License-Identifier: AGPL-3.0-only
// Consistency of the public pages: the showcase uses the same page width as the nav and the demos, and a showcase
// card keeps its "Open" link at the bottom whatever the text above it.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

const src = (p: string) => readFileSync(resolve(__dirname, "../..", p), "utf8");

describe("page width", () => {
  it.each(["app/showcase/archive/page.tsx", "components/showcase/ShowcaseShell.tsx", "app/demos/page.tsx", "components/SiteNav.tsx"])(
    "%s uses the nav's width (max-w-7xl)",
    (p) => {
      expect(src(p)).toContain("max-w-7xl");
      expect(src(p)).not.toContain("max-w-6xl");
    },
  );
});

describe("showcase cards", () => {
  it("are columns of equal height with the Open link pinned to the bottom", () => {
    const s = src("components/showcase/ShowcaseArchiveGrid.tsx");
    expect(s).toContain("group flex h-full flex-col");
    expect(s).toMatch(/mt-auto pt-4[^"]*"\s*>\s*Open →/);
  });
});
