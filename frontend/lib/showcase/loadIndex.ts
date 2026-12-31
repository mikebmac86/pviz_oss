// SPDX-License-Identifier: AGPL-3.0-only
// lib/showcase/loadIndex.ts
//
// Reads /public/showcases/index.json.
//
// Strategy:
//   - Server/build: read directly from the filesystem via fs.readFileSync.
//     This is safe for force-static pages and avoids server-side relative-URL
//     fetch errors (Node fetch has no base URL to resolve against).
//   - Client (should not occur for these static pages, but handled safely):
//     fetch via absolute URL using NEXT_PUBLIC_SITE_URL.

import { cache } from "react";
import type { ShowcaseIndex } from "@/lib/showcase/types";

const INDEX_PUBLIC_PATH = "public/showcases/index.json";

export const getShowcaseIndex = cache(async (): Promise<ShowcaseIndex> => {
  // Server-side: read directly from the filesystem at build time.
  if (typeof window === "undefined") {
    try {
      const { readFileSync } = await import("fs");
      const { join } = await import("path");
      const raw = readFileSync(join(process.cwd(), INDEX_PUBLIC_PATH), "utf-8");
      return JSON.parse(raw) as ShowcaseIndex;
    } catch (err) {
      throw new Error(
        `[getShowcaseIndex] Failed to read ${INDEX_PUBLIC_PATH}: ${
          err instanceof Error ? err.message : String(err)
        }`
      );
    }
  }

  // Client-side fallback (only reached if somehow called on the client).
  const base = process.env.NEXT_PUBLIC_SITE_URL ?? "";
  if (!base) {
    throw new Error(
      "[getShowcaseIndex] NEXT_PUBLIC_SITE_URL must be set for client-side index loading."
    );
  }
  const res = await fetch(`${base}/showcases/index.json`, { cache: "force-cache" });
  if (!res.ok) {
    throw new Error(
      `[getShowcaseIndex] HTTP ${res.status} fetching /showcases/index.json`
    );
  }
  return res.json() as Promise<ShowcaseIndex>;
});
