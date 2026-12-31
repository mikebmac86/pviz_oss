// SPDX-License-Identifier: AGPL-3.0-only
// lib/usePolling.ts — loading and gentle polling for client pages.
//
// useLoad(load): runs `load` once on mount and whenever its identity changes.
// usePolling(load, intervalMs, active): useLoad, then repeats `load` every `intervalMs` while
// `active`; pauses while the tab is hidden, backs off after errors (up to 60 s) and never
// overlaps requests.
"use client";

import { useEffect, useRef } from "react";

export function useLoad(load: () => Promise<void>) {
  useEffect(() => {
    void load().catch(() => undefined);
  }, [load]);
}

export function usePolling(load: () => Promise<void>, intervalMs: number, active: boolean) {
  useLoad(load);
  const loadRef = useRef(load);
  useEffect(() => {
    loadRef.current = load;
  }, [load]);

  useEffect(() => {
    if (!active) return;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let stopped = false;
    let delay = intervalMs;

    async function run() {
      if (stopped) return;
      if (document.visibilityState === "hidden") {
        timer = setTimeout(run, intervalMs);
        return;
      }
      try {
        await loadRef.current();
        delay = intervalMs;
      } catch {
        delay = Math.min(delay * 2, 60_000);
      }
      if (!stopped) timer = setTimeout(run, delay);
    }
    timer = setTimeout(run, intervalMs);
    function onVisible() {
      if (document.visibilityState === "visible" && !stopped) {
        if (timer) clearTimeout(timer);
        timer = setTimeout(run, 0);
      }
    }
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [intervalMs, active]);
}
