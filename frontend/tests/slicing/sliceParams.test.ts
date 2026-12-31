// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/sliceParams.ts: the request parameters the slice form sends, and how a dropped bundle
// names its job.
import { describe, expect, it } from "vitest";

import { DEFAULT_SLICE_OPTIONS, buildParamsBySlice, tryReadBundleReference } from "@/components/slicing/sliceParams";
import type { SliceId } from "@/types/slicing";

describe("buildParamsBySlice", () => {
  it("gives an entry only to the slices that were asked for", () => {
    expect(buildParamsBySlice([], DEFAULT_SLICE_OPTIONS)).toEqual({});
    expect(Object.keys(buildParamsBySlice(["node-summary", "hub-summary"], DEFAULT_SLICE_OPTIONS))).toEqual([
      "hub-summary",
    ]);
  });

  it("trims the free-text inputs", () => {
    const params = buildParamsBySlice(["blast-radius", "symbol-detail"], {
      ...DEFAULT_SLICE_OPTIONS,
      targetNodeId: "  src/app.ts  ",
      symbol: "\tUserService.save \n",
    });
    expect(params["blast-radius"]).toMatchObject({ targetNodeId: "src/app.ts", direction: "both", depth: 2 });
    expect(params["symbol-detail"]).toMatchObject({ symbol: "UserService.save", match: "suffix", includeNeighbors: true });
  });

  it("sends an empty depth limit as null, never as an empty string", () => {
    const unlimited = buildParamsBySlice(["directory-tree", "directory-metrics"], DEFAULT_SLICE_OPTIONS);
    expect(unlimited["directory-tree"]).toEqual({ minNodes: 1, maxDepth: null });
    expect(unlimited["directory-metrics"]).toEqual({ minNodes: 1, maxDepth: null });
    const limited = buildParamsBySlice(["directory-tree"], { ...DEFAULT_SLICE_OPTIONS, maxDepth: 3 });
    expect(limited["directory-tree"]).toEqual({ minNodes: 1, maxDepth: 3 });
  });

  it("shares the ranking sizes between the slices that use them", () => {
    const options = { ...DEFAULT_SLICE_OPTIONS, topN: 7, topReasonN: 3, topDirectoryN: 4 };
    const params = buildParamsBySlice(["hub-summary", "scc-graph", "entrypoint-candidates"], options);
    expect(params["hub-summary"]).toEqual({ topN: 7, topReasonN: 3 });
    expect(params["scc-graph"]).toEqual({ topN: 7, topReasonN: 3, topDirectoryN: 4 });
    expect(params["entrypoint-candidates"]).toEqual({ topN: 7, lowIncomingMax: 1, highOutgoingMin: 10 });
  });

  it("uses fixed settings for the test slices", () => {
    const params = buildParamsBySlice(["test-summary", "test-list"] as SliceId[], DEFAULT_SLICE_OPTIONS);
    expect(params["test-summary"]).toEqual({
      topN: 100,
      includeFixturesAsTests: true,
      includeTestToTestEdges: false,
      untouchedDirectoryTopN: 50,
    });
    expect(params["test-list"]).toEqual({ includeFixturesAsTests: true, includeTestToTestEdges: false, maxEdges: 0 });
  });
});

describe("tryReadBundleReference", () => {
  it("reads the job id from any of the three spellings a bundle uses", () => {
    expect(tryReadBundleReference({ job_id: "a" })?.jobId).toBe("a");
    expect(tryReadBundleReference({ jobId: "b" })?.jobId).toBe("b");
    expect(tryReadBundleReference({ job: { id: "c" } })?.jobId).toBe("c");
  });

  it("keeps the descriptive fields only when they have the right type", () => {
    expect(
      tryReadBundleReference({ job_id: "a", pviz_bundle: "v2", repo: "acme/shop", node_count: 12, edge_count: "x" }),
    ).toEqual({ jobId: "a", bundleFlag: "v2", repo: "acme/shop", nodeCount: 12, edgeCount: undefined });
    expect(tryReadBundleReference({ jobId: "a", schema: "pviz.bundle/1" })?.bundleFlag).toBe("pviz.bundle/1");
  });

  it("returns null for anything that does not name a job", () => {
    for (const value of [null, undefined, "job", 42, [], {}, { job_id: 7 }, { job: { id: 3 } }]) {
      expect(tryReadBundleReference(value)).toBeNull();
    }
  });
});
