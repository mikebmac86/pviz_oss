// SPDX-License-Identifier: AGPL-3.0-only
// A sideways-scrolling box shows which edge has more behind it, and goes plain when nothing overflows.
import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { ScrollX, fadeMask } from "@/components/ui/ScrollX";

// jsdom has no layout, so each test states the sizes of its own element.
function measure(el: HTMLElement, sizes: { scrollWidth: number; clientWidth: number; scrollLeft: number }) {
  for (const [k, v] of Object.entries(sizes)) Object.defineProperty(el, k, { configurable: true, value: v, writable: true });
}

describe("fadeMask", () => {
  it("fades only the edge that can still be scrolled", () => {
    expect(fadeMask(false, false)).toBeUndefined();
    expect(fadeMask(false, true)).toMatch(/black calc\(100% - 28px\), transparent/);
    expect(fadeMask(true, false)).toMatch(/transparent, black 28px/);
    expect(fadeMask(true, true)).toMatch(/transparent, black 28px.*transparent/);
  });
});

describe("ScrollX", () => {
  it("is a focusable, named region so the keyboard can scroll it", () => {
    render(<ScrollX label="Scrollable table"><table /></ScrollX>);
    const box = screen.getByRole("region", { name: "Scrollable table" });
    expect(box).toHaveAttribute("tabindex", "0");
    expect(box.className).toContain("overflow-x-auto");
  });

  it("has no fade while everything fits", () => {
    render(<ScrollX label="Tabs"><span>short</span></ScrollX>);
    expect((screen.getByRole("region") as HTMLElement).style.maskImage).toBe("");
  });

  it("fades the right edge when there is more to the right, and the left once scrolled", () => {
    render(<ScrollX label="Tabs"><span>long</span></ScrollX>);
    const box = screen.getByRole("region") as HTMLElement;
    measure(box, { scrollWidth: 900, clientWidth: 300, scrollLeft: 0 });
    fireEvent.scroll(box);
    expect(box.style.maskImage).toContain("calc(100% - 28px)");
    expect(box.style.maskImage).not.toContain("transparent, black 28px");
    measure(box, { scrollWidth: 900, clientWidth: 300, scrollLeft: 250 });
    fireEvent.scroll(box);
    expect(box.style.maskImage).toContain("transparent, black 28px");
    expect(box.style.maskImage).toContain("calc(100% - 28px)");
    measure(box, { scrollWidth: 900, clientWidth: 300, scrollLeft: 600 });
    fireEvent.scroll(box);
    expect(box.style.maskImage).toContain("transparent, black 28px");
    expect(box.style.maskImage).not.toContain("calc(100% - 28px)");
  });
});
