// SPDX-License-Identifier: AGPL-3.0-only
// The logo is one SVG tile with two drawings, chosen by size, and nothing in the source still points at the old image.
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";

import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { FULL_MASTER_MIN_PX, PVizMark, markSrc } from "@/components/PVizMark";

const FE = resolve(__dirname, "../..");

function files(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) return files(p);
    return /\.(tsx?|mdx?|json|css)$/.test(name) ? [p] : [];
  });
}

describe("PVizMark", () => {
  it("uses the reduced tree below 56 px and the full tree from 56 px up", () => {
    expect(FULL_MASTER_MIN_PX).toBe(56);
    expect(markSrc(16)).toBe("/brand/pviz-tile-small.svg");
    expect(markSrc(36)).toBe("/brand/pviz-tile-small.svg");
    expect(markSrc(55)).toBe("/brand/pviz-tile-small.svg");
    expect(markSrc(56)).toBe("/brand/pviz-tile.svg");
    expect(markSrc(144)).toBe("/brand/pviz-tile.svg");
  });

  it("renders at the size asked, decorative unless it is given a name", () => {
    const { container, rerender } = render(<PVizMark size={36} />);
    const img = container.querySelector("img")!;
    expect(img).toHaveAttribute("width", "36");
    expect(img).toHaveAttribute("height", "36");
    expect(img).toHaveAttribute("alt", "");
    rerender(<PVizMark size={88} alt="PViz logo" />);
    expect(screen.getByRole("img", { name: "PViz logo" })).toBeInTheDocument();
  });
});

describe("the brand files", () => {
  it("exist, and are plain SVG shapes (no embedded picture, no script)", () => {
    for (const f of ["pviz-tile.svg", "pviz-tile-small.svg", "pviz-glyph-on-dark.svg", "pviz-glyph-on-light.svg"]) {
      const p = resolve(FE, "public/brand", f);
      expect(existsSync(p), f).toBe(true);
      const svg = readFileSync(p, "utf8");
      expect(svg).toMatch(/^<svg xmlns="http:\/\/www\.w3\.org\/2000\/svg"/);
      expect(svg).not.toMatch(/<image|<script|data:image/);
      expect(svg.length).toBeLessThan(4000);
    }
    for (const f of ["app/icon.svg", "app/apple-icon.png", "app/opengraph-image.png", "app/twitter-image.png", "public/favicon.ico"]) {
      expect(existsSync(resolve(FE, f)), f).toBe(true);
    }
  });

  it("nothing in the source still uses the old raster logo", () => {
    const hits = ["app", "components", "lib", "content"]
      .flatMap((d) => files(join(FE, d)))
      .filter((f) => readFileSync(f, "utf8").includes("pviz_export_logo"));
    expect(hits).toEqual([]);
    expect(existsSync(resolve(FE, "public/pviz_export_logo.png"))).toBe(false);
  });
});
