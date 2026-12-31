// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// lib/showcase/loadIndex.ts and loadMetrics.ts on the server (no window): they read public/ from disk, as the
// static showcase pages do at build time, and name the file in their error when it cannot be read.
import { describe, expect, it } from "vitest";

import { getShowcaseIndex } from "@/lib/showcase/loadIndex";
import { getShowcaseMetrics } from "@/lib/showcase/loadMetrics";

import { readIndex, readMetrics } from "./publicData";

describe("the server-side showcase loaders", () => {
  it("read the index from public/showcases/index.json", async () => {
    expect(await getShowcaseIndex()).toEqual(readIndex());
  });

  it("read a metrics payload from its public URL", async () => {
    const url = readIndex().items.find((i) => i.assets?.metricsJson)!.assets!.metricsJson!;
    expect(await getShowcaseMetrics(url)).toEqual(readMetrics(url));
    expect(await getShowcaseMetrics(url.replace(/^\//, ""))).toEqual(readMetrics(url));
  });

  it("name the missing metrics file in their error", async () => {
    await expect(getShowcaseMetrics("/showcases/no-such/metrics.json")).rejects.toThrow(
      '[getShowcaseMetrics] Failed to read metrics at "/showcases/no-such/metrics.json"',
    );
  });
});
