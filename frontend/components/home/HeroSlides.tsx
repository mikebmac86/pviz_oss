// SPDX-License-Identifier: AGPL-3.0-only
// components/home/HeroSlides.tsx — the home page slideshow: six pictures of real analyses, one at a time.
//
// Behaviour (approved 2026-12-15): it advances every 8 seconds, but only for a visitor who has not asked for reduced
// motion; it pauses while the pointer is over it or focus is inside it; there is always a Pause/Play button, previous and
// next buttons, dots and left/right arrow keys. Before any script runs (and with reduced motion) the first slide is
// shown complete and the rest are one click away. Screen readers are told about a change only when it was the visitor's
// own (the live region is off while it plays by itself).
"use client";

import { ArrowRight, ChevronLeft, ChevronRight, Pause, Play } from "lucide-react";
import Link from "next/link";
import { type KeyboardEvent, useEffect, useState, useSyncExternalStore } from "react";

import { SlideArt } from "@/components/home/SlideArt";
import type { HeroSlide } from "@/lib/heroSlideTypes";

export const SLIDE_INTERVAL_MS = 8000;

const REDUCED_MOTION = "(prefers-reduced-motion: reduce)";

function subscribeReducedMotion(onChange: () => void): () => void {
  if (typeof window.matchMedia !== "function") return () => undefined;
  const mq = window.matchMedia(REDUCED_MOTION);
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}

/** True when the visitor asked for reduced motion. Also true where it cannot be known (the server, old browsers):
 * a slideshow that moves by itself is something to opt into, never something to assume. */
function prefersReducedMotion(): boolean {
  return typeof window.matchMedia !== "function" || window.matchMedia(REDUCED_MOTION).matches;
}

const BTN =
  "inline-flex h-9 w-9 items-center justify-center rounded-md border border-slate-700 text-slate-200 hover:border-emerald-500/60 hover:text-emerald-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400";

export function HeroSlides({ slides }: { slides: HeroSlide[] }) {
  const [index, setIndex] = useState(0);
  const reduced = useSyncExternalStore(subscribeReducedMotion, prefersReducedMotion, () => true);
  const [userPaused, setUserPaused] = useState(false);
  const [hovering, setHovering] = useState(false);
  const [focusInside, setFocusInside] = useState(false);
  const count = slides.length;
  const playing = !reduced && !userPaused;
  const running = playing && !hovering && !focusInside;

  useEffect(() => {
    if (!running) return;
    const t = setTimeout(() => setIndex((i) => (i + 1) % count), SLIDE_INTERVAL_MS);
    return () => clearTimeout(t);
  }, [running, index, count]);

  const go = (i: number) => setIndex(((i % count) + count) % count);

  function onKeyDown(e: KeyboardEvent<HTMLElement>) {
    if (e.key === "ArrowRight") {
      e.preventDefault();
      go(index + 1);
    } else if (e.key === "ArrowLeft") {
      e.preventDefault();
      go(index - 1);
    }
  }

  return (
    <section
      aria-roledescription="carousel"
      aria-label="Examples from real analyses"
      onKeyDown={onKeyDown}
      onMouseEnter={() => setHovering(true)}
      onMouseLeave={() => setHovering(false)}
      onFocus={() => setFocusInside(true)}
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setFocusInside(false);
      }}
      className="rounded-2xl border border-slate-700/50 bg-slate-900/50 p-4 shadow-[0_10px_30px_-18px_rgba(0,0,0,0.8)] backdrop-blur-md sm:p-5"
    >
      <div aria-live={playing ? "off" : "polite"} className="min-h-0">
        {slides.map((s, i) => (
          <figure
            key={s.kind}
            role="group"
            aria-roledescription="slide"
            aria-label={`${i + 1} of ${count}`}
            hidden={i !== index}
            className="m-0 min-w-0"
          >
            <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2">
              <SlideArt slide={s} />
            </div>
            <figcaption className="mt-3 space-y-1 [overflow-wrap:anywhere]">
              <p className="text-sm font-semibold text-slate-50">{s.title}</p>
              <p className="text-xs leading-relaxed text-slate-400">{s.caption}</p>
              <Link
                href={`/demos/${s.demoId}`}
                className="inline-flex items-center gap-1 text-xs font-medium text-emerald-400 hover:text-emerald-300 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-emerald-400"
              >
                See the full analysis <ArrowRight aria-hidden className="h-3 w-3" />
              </Link>
            </figcaption>
          </figure>
        ))}
      </div>

      <div className="mt-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-1.5">
          <button type="button" className={BTN} onClick={() => go(index - 1)} aria-label="Previous slide">
            <ChevronLeft aria-hidden className="h-4 w-4" />
          </button>
          <button
            type="button"
            className={BTN}
            onClick={() => setUserPaused((p) => !p)}
            aria-label={playing ? "Pause the slideshow" : "Play the slideshow"}
            disabled={reduced}
            title={reduced ? "Your system asks for reduced motion, so slides change only when you do" : undefined}
          >
            {playing ? <Pause aria-hidden className="h-4 w-4" /> : <Play aria-hidden className="h-4 w-4" />}
          </button>
          <button type="button" className={BTN} onClick={() => go(index + 1)} aria-label="Next slide">
            <ChevronRight aria-hidden className="h-4 w-4" />
          </button>
        </div>
        <div className="flex items-center gap-1">
          {slides.map((s, i) => (
            <button
              key={s.kind}
              type="button"
              onClick={() => go(i)}
              aria-label={`Slide ${i + 1}: ${s.title}`}
              aria-current={i === index ? "true" : undefined}
              className="group flex h-6 w-5 items-center justify-center focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-emerald-400"
            >
              <span className={`h-2 rounded-full transition-all ${i === index ? "w-4 bg-emerald-400" : "w-2 bg-slate-600 group-hover:bg-slate-400"}`} />
            </button>
          ))}
        </div>
      </div>
    </section>
  );
}
