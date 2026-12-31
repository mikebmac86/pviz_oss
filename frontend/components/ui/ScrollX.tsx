// SPDX-License-Identifier: AGPL-3.0-only
// components/ui/ScrollX.tsx — a box that scrolls sideways and fades the edge that has more behind it.
//
// On a phone a wide table or a long tab strip is cut off at the screen edge with nothing to say there is more
// ("JavaScrip", a table missing its last columns). The fade appears on the side that can still be scrolled and
// goes away when that edge is reached. The box is focusable, so the keyboard can scroll it.
"use client";

import { type ReactNode, useCallback, useEffect, useRef, useState } from "react";

const FADE = 28; // px

export function fadeMask(start: boolean, end: boolean): string | undefined {
  if (!start && !end) return undefined;
  const from = start ? `transparent, black ${FADE}px` : "black, black";
  const to = end ? `black calc(100% - ${FADE}px), transparent` : "black, black";
  return `linear-gradient(to right, ${from}, ${to})`;
}

export function ScrollX({
  label,
  className = "",
  children,
}: {
  /** Names the region for screen readers ("Scrollable table"). */
  label: string;
  className?: string;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [edge, setEdge] = useState({ start: false, end: false });

  const update = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const max = el.scrollWidth - el.clientWidth;
    const next = { start: el.scrollLeft > 1, end: max > 1 && el.scrollLeft < max - 1 };
    setEdge((prev) => (prev.start === next.start && prev.end === next.end ? prev : next));
  }, []);

  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    update();
    el.addEventListener("scroll", update, { passive: true });
    window.addEventListener("resize", update);
    const ro = typeof ResizeObserver !== "undefined" ? new ResizeObserver(update) : null;
    ro?.observe(el);
    if (el.firstElementChild) ro?.observe(el.firstElementChild);
    return () => {
      el.removeEventListener("scroll", update);
      window.removeEventListener("resize", update);
      ro?.disconnect();
    };
  }, [update]);

  const mask = fadeMask(edge.start, edge.end);
  return (
    <div
      ref={ref}
      tabIndex={0}
      role="region"
      aria-label={label}
      className={`overflow-x-auto ${className}`}
      style={mask ? { maskImage: mask, WebkitMaskImage: mask } : undefined}
    >
      {children}
    </div>
  );
}
