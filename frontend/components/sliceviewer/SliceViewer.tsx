// SPDX-License-Identifier: AGPL-3.0-only
"use client";
// components/sliceviewer/SliceViewer.tsx
// The 3D slice viewer (lib/sliceviewer): it builds its own controls and canvas inside one <div> and goes away with it. The
// code is fetched only when this component mounts, so it is not part of any page's first script. `fileLoading` says
// whether the visitor may load a slice file of their own (the signed-in page) or only the samples (the public page).

import { useEffect, useRef } from "react";
import "./sliceviewer.css";

export const SAMPLES_BASE = "/samples/slice-viewer";

export function SliceViewer({ fileLoading }: { fileLoading: boolean }) {
  const root = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let cancelled = false;
    let mounted: { destroy(): void } | null = null;
    void import("@/lib/sliceviewer/ui/mount.js").then(({ mountSliceViewer }) => {
      if (cancelled || !root.current) return;
      mounted = mountSliceViewer(root.current, { fileLoading, samplesBase: SAMPLES_BASE });
    });
    return () => {
      cancelled = true;
      mounted?.destroy();
    };
  }, [fileLoading]);

  return <div ref={root} className="sv" role="region" aria-label="3D slice viewer" data-file-loading={fileLoading ? "on" : "off"} />;
}
