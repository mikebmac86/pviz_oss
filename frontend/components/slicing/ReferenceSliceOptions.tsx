// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/ReferenceSliceOptions.tsx

"use client";

import type { RefObject } from "react";
import type { ParamsBySlice, SliceMode, SymbolMatchMode } from "@/types/slicing";

// Inputs for the reference-slicer modes (frameworks, framework-target,
// call-diagnostics, affected-tests) and the params they produce.

export const REFERENCE_MODES: SliceMode[] = [
  "frameworks",
  "framework-target",
  "call-diagnostics",
  "affected-tests",
];

export interface ReferenceSliceState {
  query: string;
  file: string;
  match: SymbolMatchMode;
  frameworks: string;
  allStatuses: boolean;
  includeCandidates: boolean;
  maxRows: number;
}

export const DEFAULT_REFERENCE_STATE: ReferenceSliceState = {
  query: "",
  file: "",
  match: "suffix",
  frameworks: "",
  allStatuses: false,
  includeCandidates: false,
  maxRows: 200,
};

function splitList(value: string): string[] | undefined {
  const items = value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
  return items.length ? items : undefined;
}

/** A message when the mode's required input is missing, else null. */
export function referenceInputError(
  mode: SliceMode,
  state: ReferenceSliceState
): string | null {
  if (mode === "framework-target" && !state.query.trim()) {
    return "Required: a registration id, route (for example GET /users/{id}) or handler symbol.";
  }
  if (mode === "affected-tests" && !state.query.trim() && !state.file.trim()) {
    return "Required: a symbol or a repository-relative file.";
  }
  return null;
}

export function buildReferenceParams(
  mode: SliceMode,
  state: ReferenceSliceState
): ParamsBySlice {
  const query = state.query.trim();
  const file = state.file.trim();
  const maxRows = state.maxRows;

  switch (mode) {
    case "frameworks": {
      const framework = splitList(state.frameworks);
      return {
        "framework-summary": { framework, maxRows },
        "framework-inventory": { framework, maxRows },
        "framework-diagnostics": { framework, maxRows },
      };
    }
    case "framework-target":
      return {
        "framework-detail": { target: query, match: state.match, maxRows },
        "framework-path": { target: query, match: state.match, maxRows },
      };
    case "call-diagnostics":
      return {
        "call-diagnostics": {
          symbol: query || undefined,
          match: state.match,
          status: state.allStatuses ? ["all"] : undefined,
          maxRows,
        },
      };
    case "affected-tests":
      return {
        "affected-tests": {
          symbol: query || undefined,
          file: file || undefined,
          match: state.match,
          includeCandidates: state.includeCandidates || undefined,
          maxRows,
        },
      };
    default:
      return {};
  }
}

const INPUT_CLASS =
  "mt-2 w-full rounded-lg border bg-slate-900/80 px-3 py-2.5 text-base text-slate-100 outline-none transition placeholder:text-slate-400 disabled:cursor-not-allowed disabled:opacity-50";

interface ReferenceSliceOptionsProps {
  mode: SliceMode;
  state: ReferenceSliceState;
  onChange: (next: ReferenceSliceState) => void;
  disabled: boolean;
  error: string | null;
  queryRef: RefObject<HTMLInputElement | null>;
}

export function ReferenceSliceOptions({
  mode,
  state,
  onChange,
  disabled,
  error,
  queryRef,
}: ReferenceSliceOptionsProps) {
  if (!REFERENCE_MODES.includes(mode)) return null;

  const set = (patch: Partial<ReferenceSliceState>) => onChange({ ...state, ...patch });
  const errorBorder = error
    ? "border-amber-400 focus:border-amber-300"
    : "border-slate-700/70 focus:border-emerald-500";

  const queryLabel =
    mode === "framework-target"
      ? "Target"
      : mode === "affected-tests"
        ? "Changed symbol"
        : "Symbol (optional)";
  const queryPlaceholder =
    mode === "framework-target" ? "GET /users/{id}" : "UserService.create";

  return (
    <div className="rounded-xl border border-slate-700/60 bg-slate-900/30 p-4">
      <div className="text-base font-medium text-slate-100">
        Reference slicer options
      </div>
      <p className="mt-1 text-sm text-slate-400">
        Framework, call-graph and test-impact slices read the reference analyzer&apos;s
        call graph and framework facts. Bundles without them return an empty result
        with a warning.
      </p>

      <div className="mt-4 grid gap-5 sm:grid-cols-2">
        {mode === "frameworks" ? (
          <div>
            <label htmlFor="slice-frameworks-optional" className="text-base font-medium text-slate-100">
              Frameworks (optional)
            </label>
            <input id="slice-frameworks-optional"
              value={state.frameworks}
              disabled={disabled}
              onChange={(event) => set({ frameworks: event.target.value })}
              placeholder="fastapi, nextjs"
              className={`${INPUT_CLASS} border-slate-700/70 focus:border-emerald-500`}
            />
            <p className="mt-1 text-sm text-slate-300">Comma-separated; empty means all.</p>
          </div>
        ) : (
          <div>
            <label
              htmlFor="slice-reference-query"
              className={`text-base font-medium ${error ? "text-amber-300" : "text-slate-100"}`}
            >
              {queryLabel}
            </label>
            <input
              id="slice-reference-query"
              ref={queryRef}
              value={state.query}
              disabled={disabled}
              onChange={(event) => set({ query: event.target.value })}
              placeholder={queryPlaceholder}
              className={`${INPUT_CLASS} ${errorBorder}`}
            />
            {error ? <p className="mt-1 text-sm text-amber-300">{error}</p> : null}
          </div>
        )}

        {mode === "affected-tests" ? (
          <div>
            <label htmlFor="slice-changed-file-optional" className="text-base font-medium text-slate-100">
              Changed file (optional)
            </label>
            <input id="slice-changed-file-optional"
              value={state.file}
              disabled={disabled}
              onChange={(event) => set({ file: event.target.value })}
              placeholder="src/services/user.py"
              className={`${INPUT_CLASS} ${errorBorder}`}
            />
          </div>
        ) : null}

        {mode !== "frameworks" ? (
          <div>
            <label htmlFor="slice-match" className="text-base font-medium text-slate-100">Match</label>
            <select id="slice-match"
              value={state.match}
              disabled={disabled}
              onChange={(event) => set({ match: event.target.value as SymbolMatchMode })}
              className={`${INPUT_CLASS} border-slate-700/70 focus:border-emerald-500`}
            >
              <option value="suffix">Suffix</option>
              <option value="exact">Exact</option>
              <option value="contains">Contains</option>
            </select>
          </div>
        ) : null}

        {mode === "call-diagnostics" ? (
          <label className="flex items-center gap-2 text-base text-slate-100">
            <input
              type="checkbox"
              checked={state.allStatuses}
              disabled={disabled}
              onChange={(event) => set({ allStatuses: event.target.checked })}
            />
            Include resolved call sites
          </label>
        ) : null}

        {mode === "affected-tests" ? (
          <label className="flex items-center gap-2 text-base text-slate-100">
            <input
              type="checkbox"
              checked={state.includeCandidates}
              disabled={disabled}
              onChange={(event) => set({ includeCandidates: event.target.checked })}
            />
            Also follow candidate calls (less certain)
          </label>
        ) : null}

        <div>
          <label htmlFor="slice-max-rows" className="text-base font-medium text-slate-100">Max rows</label>
          <input id="slice-max-rows"
            type="number"
            min={0}
            value={state.maxRows}
            disabled={disabled}
            onChange={(event) => set({ maxRows: Math.max(0, Number(event.target.value) || 0) })}
            className={`${INPUT_CLASS} border-slate-700/70 focus:border-emerald-500`}
          />
          <p className="mt-1 text-sm text-slate-300">0 means no cap.</p>
        </div>
      </div>
    </div>
  );
}
