// SPDX-License-Identifier: AGPL-3.0-only
// The top navigation lists the Explorer and the 3D viewer (they were only in the footer), on the wide bar and in the
// menu that replaces it on a narrow screen, and marks the page you are on.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SiteNav } from "@/components/SiteNav";

const path = vi.hoisted(() => ({ current: "/" }));
vi.mock("next/navigation", () => ({ usePathname: () => path.current }));
vi.mock("next/image", () => ({
  // eslint-disable-next-line @next/next/no-img-element
  default: ({ src, alt }: { src: string; alt: string }) => <img src={src} alt={alt} />,
}));

const hrefs = (root: HTMLElement) => within(root).getAllByRole("link").map((a) => [a.textContent, a.getAttribute("href")]);

describe("SiteNav breakpoint", () => {
  // Eight links plus the theme toggle and both buttons do not fit below 1024px (measured in a browser at 768, 820 and
  // 900: the page scrolled sideways and Sign up left the screen), so the bar and the menu switch at lg, together.
  it("the wide bar, the menu button and the menu panel all switch at the same breakpoint, lg", () => {
    const src = readFileSync(resolve(__dirname, "../../components/SiteNav.tsx"), "utf8");
    expect(src).toContain('hidden items-center gap-4 text-sm lg:flex');
    expect(src).toContain("focus-visible:outline-emerald-400 lg:hidden");
    expect(src).toContain("pb-4 lg:hidden");
    expect(src).not.toMatch(/\bmd:(flex|hidden)\b/);
  });
});

describe("SiteNav", () => {
  it("has Explorer and 3D viewer on the bar, beside the other pages, in a sensible order", () => {
    path.current = "/";
    render(<SiteNav />);
    const bar = screen.getAllByRole("list")[0];
    const links = hrefs(bar);
    expect(links).toContainEqual(["Explorer", "/explorer"]);
    expect(links).toContainEqual(["3D viewer", "/slice-viewer"]);
    expect(links.map(([label]) => label)).toEqual(["Demos", "Showcase", "Explorer", "3D viewer", "Blog", "FAQ", "About", "Feedback"]);
  });

  it("has them in the menu a narrow screen opens", () => {
    path.current = "/";
    render(<SiteNav />);
    fireEvent.click(screen.getByRole("button", { name: /open menu/i }));
    const menu = screen.getAllByRole("list")[1];
    expect(hrefs(menu)).toContainEqual(["Explorer", "/explorer"]);
    expect(hrefs(menu)).toContainEqual(["3D viewer", "/slice-viewer"]);
  });

  it.each([
    ["/explorer", "Explorer"],
    ["/slice-viewer", "3D viewer"],
  ])("marks %s as the current page", (p, label) => {
    path.current = p;
    render(<SiteNav />);
    const bar = screen.getAllByRole("list")[0];
    const current = within(bar).getAllByRole("link").filter((a) => a.getAttribute("aria-current") === "page");
    expect(current.map((a) => a.textContent)).toEqual([label]);
  });
});
