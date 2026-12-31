// SPDX-License-Identifier: AGPL-3.0-only
// What every slice form sends is what the API accepts.
//
// tests/contract/slice_params.schema.json holds the API's own parameter models (generated from
// backend/schemas/slices.py by dev/ci/slice_params_contract.py; a backend test keeps it current). The request
// is built here exactly as SliceDropzone builds it, for every mode, with the form's defaults and with every
// input filled in, and each slice's parameters are checked against the model the API validates them with.
import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import { describe, expect, it } from "vitest";

import { DEFAULT_ANALYSIS_STATE, buildAnalysisParams, type AnalysisSliceState } from "@/components/slicing/AnalysisSliceOptions";
import { DEFAULT_REFERENCE_STATE, buildReferenceParams, type ReferenceSliceState } from "@/components/slicing/ReferenceSliceOptions";
import { DEFAULT_SLICE_OPTIONS, buildParamsBySlice, type SliceOptions } from "@/components/slicing/sliceParams";
import { SLICE_MODES } from "@/config/sliceModes";
import type { SliceMode } from "@/types/slicing";

import { checkAgainst } from "./schemaCheck";

interface Contract {
  slices: Record<string, { kind: "core" | "flag"; schema: Record<string, unknown> }>;
  slice_ids: string[];
  modes: string[];
}

const contract: Contract = JSON.parse(
  // Vitest runs in frontend/; the contract lives with the repository's tests (the backend test checks it too)
  readFileSync(resolve(process.cwd(), "../tests/contract/slice_params.schema.json"), "utf-8"),
);

// every input of every form filled in, with values a user can enter
const FILLED_OPTIONS: SliceOptions = {
  ...DEFAULT_SLICE_OPTIONS,
  targetNodeId: "src/app/server.ts",
  direction: "incoming",
  depth: 4,
  maxDepth: 3,
  symbolListMaxRows: 50,
  symbol: "UserService.save",
  symbolMatch: "exact",
};
const FILLED_REFERENCE: ReferenceSliceState = {
  ...DEFAULT_REFERENCE_STATE,
  query: "GET /users/{id}",
  file: "src/users.ts",
  frameworks: "nextjs, fastapi",
  allStatuses: true,
  includeCandidates: true,
};
const FILLED_ANALYSIS: AnalysisSliceState = {
  ...DEFAULT_ANALYSIS_STATE,
  pathPrefix: "src/",
  minConfidence: "0.7",
  includeTests: true,
  duplicateMatch: "near_miss",
  minLines: 8,
  fromNode: "src/a.ts",
  toNode: "src/b.ts",
  dependencyPackage: "react",
};

/** The request body's paramsBySlice, as SliceDropzone builds it and as it travels (JSON drops undefined). */
function request(mode: SliceMode, options: SliceOptions, reference: ReferenceSliceState, analysis: AnalysisSliceState) {
  const slices = SLICE_MODES.find((m) => m.id === mode)!.slices;
  const params = buildParamsBySlice(slices, options);
  Object.assign(params, buildReferenceParams(mode, reference));
  Object.assign(params, buildAnalysisParams(mode, analysis));
  return { slices, params: JSON.parse(JSON.stringify(params)) as Record<string, unknown> };
}

// the required inputs a user must type before the form submits (the form refuses to send without them)
const REQUIRED_FILLED_FOR_DEFAULTS: Partial<Record<SliceMode, () => ReturnType<typeof request>>> = {
  "blast-radius": () =>
    request("blast-radius", { ...DEFAULT_SLICE_OPTIONS, targetNodeId: "src/a.ts" }, DEFAULT_REFERENCE_STATE, DEFAULT_ANALYSIS_STATE),
  symbol: () => request("symbol", { ...DEFAULT_SLICE_OPTIONS, symbol: "f" }, DEFAULT_REFERENCE_STATE, DEFAULT_ANALYSIS_STATE),
  "framework-target": () =>
    request("framework-target", DEFAULT_SLICE_OPTIONS, { ...DEFAULT_REFERENCE_STATE, query: "f" }, DEFAULT_ANALYSIS_STATE),
  "affected-tests": () =>
    request("affected-tests", DEFAULT_SLICE_OPTIONS, { ...DEFAULT_REFERENCE_STATE, query: "f" }, DEFAULT_ANALYSIS_STATE),
  "dependency-path": () =>
    request("dependency-path", DEFAULT_SLICE_OPTIONS, DEFAULT_REFERENCE_STATE, { ...DEFAULT_ANALYSIS_STATE, fromNode: "a", toNode: "b" }),
};

const MODES = SLICE_MODES.map((m) => m.id);

describe("the slice modes of the form", () => {
  it("are modes the API accepts, running slices the API knows", () => {
    for (const m of SLICE_MODES) {
      expect(contract.modes, `mode ${m.id}`).toContain(m.id);
      for (const s of m.slices) expect(contract.slice_ids, `slice ${s} of mode ${m.id}`).toContain(s);
    }
  });

  it("send parameters for every slice whose model the API requires", () => {
    for (const m of SLICE_MODES) {
      const { params } = REQUIRED_FILLED_FOR_DEFAULTS[m.id]?.() ?? request(m.id, DEFAULT_SLICE_OPTIONS, DEFAULT_REFERENCE_STATE, DEFAULT_ANALYSIS_STATE);
      for (const s of m.slices) {
        if (contract.slices[s]?.kind === "flag") expect(params, `${m.id}: ${s}`).toHaveProperty([s]);
      }
    }
  });
});

describe.each(MODES)("mode %s", (mode) => {
  it("sends parameters the API accepts with the form's defaults", () => {
    const { slices, params } =
      REQUIRED_FILLED_FOR_DEFAULTS[mode]?.() ?? request(mode, DEFAULT_SLICE_OPTIONS, DEFAULT_REFERENCE_STATE, DEFAULT_ANALYSIS_STATE);
    for (const [sid, value] of Object.entries(params)) {
      expect(slices, `parameters for ${sid}, which mode ${mode} does not run`).toContain(sid);
      const model = contract.slices[sid];
      expect(model, `the API has no parameters for ${sid}`).toBeDefined();
      expect(checkAgainst(model.schema, value), `${mode} / ${sid}`).toEqual([]);
    }
  });

  it("sends parameters the API accepts with every input filled in", () => {
    const { params } = request(mode, FILLED_OPTIONS, FILLED_REFERENCE, FILLED_ANALYSIS);
    for (const [sid, value] of Object.entries(params)) {
      expect(checkAgainst(contract.slices[sid].schema, value), `${mode} / ${sid}`).toEqual([]);
    }
  });
});

describe("the checker itself", () => {
  // a checker that accepts everything would make every test above pass
  const blast = () => contract.slices["blast-radius"].schema;
  it("reports a value out of range, a wrong type, an unknown key and a missing required field", () => {
    expect(checkAgainst(blast(), { targetNodeId: "a", depth: 99 })).not.toEqual([]);
    expect(checkAgainst(blast(), { targetNodeId: "a", depth: "2" })).not.toEqual([]);
    expect(checkAgainst(blast(), { targetNodeId: "a", deep: 2 })).not.toEqual([]);
    expect(checkAgainst(blast(), { depth: 2 })).not.toEqual([]);
    expect(checkAgainst(blast(), { targetNodeId: "a", direction: "sideways" })).not.toEqual([]);
    expect(checkAgainst(blast(), { targetNodeId: "a", direction: "incoming", depth: 2 })).toEqual([]);
  });
});
