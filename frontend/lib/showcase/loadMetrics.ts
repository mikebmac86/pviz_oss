// SPDX-License-Identifier: AGPL-3.0-only
// lib/showcase/loadMetrics.ts
//
// Loads a metrics.json for a given showcase.
//
// metricsUrl is the path as stored in index.json assets.metricsJson,
// e.g. "/showcases/2026-02-fastapi-progression/metrics.json"
//
// Same server/client strategy as loadIndex.ts:
//   - Server: strip leading slash, prepend "public/", read from filesystem.
//   - Client: absolute fetch via NEXT_PUBLIC_SITE_URL.

import { cache } from "react";
import type { ShowcaseMetrics } from "@/lib/showcase/types";

function publicPathFromUrl(metricsUrl: string): string {
  // "/showcases/foo/metrics.json" -> "public/showcases/foo/metrics.json"
  const stripped = metricsUrl.startsWith("/") ? metricsUrl.slice(1) : metricsUrl;
  return `public/${stripped}`;
}

export const getShowcaseMetrics = cache(
  async (metricsUrl: string): Promise<ShowcaseMetrics> => {
    if (typeof window === "undefined") {
      try {
        const { readFileSync } = await import("fs");
        const { join } = await import("path");
        const filePath = join(process.cwd(), publicPathFromUrl(metricsUrl));
        const raw = readFileSync(filePath, "utf-8");
        return JSON.parse(raw) as ShowcaseMetrics;
      } catch (err) {
        throw new Error(
          `[getShowcaseMetrics] Failed to read metrics at "${metricsUrl}": ${
            err instanceof Error ? err.message : String(err)
          }`
        );
      }
    }

    // Client-side fallback.
    const base = process.env.NEXT_PUBLIC_SITE_URL ?? "";
    if (!base) {
      throw new Error(
        "[getShowcaseMetrics] NEXT_PUBLIC_SITE_URL must be set for client-side metrics loading."
      );
    }
    const res = await fetch(`${base}${metricsUrl}`, { cache: "force-cache" });
    if (!res.ok) {
      throw new Error(
        `[getShowcaseMetrics] HTTP ${res.status} fetching "${metricsUrl}"`
      );
    }
    return res.json() as Promise<ShowcaseMetrics>;
  }
);
