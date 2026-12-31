// SPDX-License-Identifier: AGPL-3.0-only
// The demo archive is reachable from the demos page and from every page's footer, and its slice cards fill their row.
import { render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import DemosPage from "@/app/demos/page";
import { DemoDetail } from "@/components/demos/DemosDetail";
import { SiteFooter } from "@/components/layout/SiteFooter";
import { ARCHIVE } from "@/lib/demos";

vi.mock("next/navigation", () => ({ usePathname: () => "/demos" }));

describe("the link to the demo archive", () => {
  it("is a button on the demos page, as well as the footer link", () => {
    render(<DemosPage />);
    const links = screen.getAllByRole("link", { name: /Past demo sets/ });
    expect(links.length).toBeGreaterThanOrEqual(2); // the button beside the notes, and the footer
    for (const l of links) expect(l).toHaveAttribute("href", "/demos/archive");
  });

  it("is in the site footer", () => {
    render(<SiteFooter />);
    expect(screen.getByRole("link", { name: "Past demo sets" })).toHaveAttribute("href", "/demos/archive");
  });
});

describe("an archived analysis", () => {
  it("lays its three kept slices out in one row, with no orphan card", () => {
    const set = ARCHIVE[0];
    const demo = set.demos.find((d) => d.archive?.slices.length === 3)!;
    expect(demo, "an archived demo with three slices").toBeDefined();
    const { container } = render(<DemoDetail demo={demo} archivedIn={{ id: set.id, label: set.label }} />);
    const grid = Array.from(container.querySelectorAll("a[download]")).map((a) => a.parentElement!).find((el) => el.className.includes("grid"));
    expect(grid?.className).toContain("md:grid-cols-3");
  });
});
