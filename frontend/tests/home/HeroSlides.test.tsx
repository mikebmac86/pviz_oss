// SPDX-License-Identifier: AGPL-3.0-only
// The home page slideshow: advances by itself only for a visitor who has not asked for reduced motion, always has
// controls, pauses under the pointer and under focus, and answers the arrow keys.
import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { HeroSlides, SLIDE_INTERVAL_MS } from "@/components/home/HeroSlides";
import { HERO_SLIDES } from "@/lib/heroSlides.generated";

function motion(reduce: boolean) {
  vi.stubGlobal("matchMedia", (q: string) => ({
    matches: q.includes("prefers-reduced-motion") ? reduce : false,
    media: q,
    addEventListener: () => undefined,
    removeEventListener: () => undefined,
  }));
}

const N = HERO_SLIDES.length;
const slides = () => screen.getAllByRole("group", { hidden: true }).filter((g) => g.getAttribute("aria-roledescription") === "slide");
const shown = () => slides().filter((g) => !g.hasAttribute("hidden"));
const shownLabel = () => shown()[0].getAttribute("aria-label");
const tick = (ms: number) => act(() => void vi.advanceTimersByTime(ms));

beforeEach(() => vi.useFakeTimers());
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("HeroSlides", () => {
  it("shows the first slide complete and keeps the rest hidden", () => {
    motion(false);
    render(<HeroSlides slides={HERO_SLIDES} />);
    expect(slides()).toHaveLength(N);
    expect(shown()).toHaveLength(1);
    expect(shownLabel()).toBe(`1 of ${N}`);
    expect(screen.getByText(HERO_SLIDES[0].title)).toBeVisible();
    expect(screen.getByRole("link", { name: /See the full analysis/ })).toHaveAttribute("href", `/demos/${HERO_SLIDES[0].demoId}`);
  });

  it("advances every 8 seconds when motion is allowed, and wraps round", () => {
    motion(false);
    render(<HeroSlides slides={HERO_SLIDES} />);
    tick(SLIDE_INTERVAL_MS - 1);
    expect(shownLabel()).toBe(`1 of ${N}`);
    tick(1);
    expect(shownLabel()).toBe(`2 of ${N}`);
    for (let i = 0; i < N - 1; i++) tick(SLIDE_INTERVAL_MS); // one step at a time: each slide arms the next timer
    expect(shownLabel()).toBe(`1 of ${N}`);
  });

  it("never moves by itself for a visitor who asked for reduced motion, but can still be stepped through", () => {
    motion(true);
    render(<HeroSlides slides={HERO_SLIDES} />);
    tick(SLIDE_INTERVAL_MS * 5);
    expect(shownLabel()).toBe(`1 of ${N}`);
    expect(screen.getByRole("button", { name: /slideshow/ })).toBeDisabled();
    fireEvent.click(screen.getByRole("button", { name: "Next slide" }));
    expect(shownLabel()).toBe(`2 of ${N}`);
  });

  it("pauses and plays from the button, and tells assistive technology only about the visitor's own changes", () => {
    motion(false);
    const { container } = render(<HeroSlides slides={HERO_SLIDES} />);
    const live = container.querySelector("[aria-live]")!;
    expect(live).toHaveAttribute("aria-live", "off");
    fireEvent.click(screen.getByRole("button", { name: "Pause the slideshow" }));
    expect(live).toHaveAttribute("aria-live", "polite");
    tick(SLIDE_INTERVAL_MS * 3);
    expect(shownLabel()).toBe(`1 of ${N}`);
    fireEvent.click(screen.getByRole("button", { name: "Play the slideshow" }));
    tick(SLIDE_INTERVAL_MS);
    expect(shownLabel()).toBe(`2 of ${N}`);
  });

  it("holds still under the pointer and while focus is inside, and resumes after", () => {
    motion(false);
    render(<HeroSlides slides={HERO_SLIDES} />);
    const box = screen.getByRole("region", { name: "Examples from real analyses" });
    fireEvent.mouseEnter(box);
    tick(SLIDE_INTERVAL_MS * 2);
    expect(shownLabel()).toBe(`1 of ${N}`);
    fireEvent.mouseLeave(box);
    tick(SLIDE_INTERVAL_MS);
    expect(shownLabel()).toBe(`2 of ${N}`);
    const next = screen.getByRole("button", { name: "Next slide" });
    fireEvent.focus(next);
    tick(SLIDE_INTERVAL_MS * 2);
    expect(shownLabel()).toBe(`2 of ${N}`);
    fireEvent.blur(next, { relatedTarget: document.body });
    tick(SLIDE_INTERVAL_MS);
    expect(shownLabel()).toBe(`3 of ${N}`);
  });

  it("answers the arrow keys, wrapping at both ends", () => {
    motion(true);
    render(<HeroSlides slides={HERO_SLIDES} />);
    const box = screen.getByRole("region", { name: "Examples from real analyses" });
    fireEvent.keyDown(box, { key: "ArrowLeft" });
    expect(shownLabel()).toBe(`${N} of ${N}`);
    fireEvent.keyDown(box, { key: "ArrowRight" });
    expect(shownLabel()).toBe(`1 of ${N}`);
  });

  it("has a named dot for every slide, marking the current one", () => {
    motion(true);
    render(<HeroSlides slides={HERO_SLIDES} />);
    const dots = HERO_SLIDES.map((s, i) => screen.getByRole("button", { name: `Slide ${i + 1}: ${s.title}` }));
    expect(dots[0]).toHaveAttribute("aria-current", "true");
    fireEvent.click(dots[3]);
    expect(shownLabel()).toBe(`4 of ${N}`);
    expect(dots[3]).toHaveAttribute("aria-current", "true");
    expect(dots[0]).not.toHaveAttribute("aria-current");
  });
});
