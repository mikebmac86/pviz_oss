// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/AnalysisSliceOptions.tsx
//
// Inputs for the code-quality (dead-code, duplicates), dependency-path (shortest-path) and
// external-deps modes, and the request params they produce.

"use client";

import type { RefObject } from "react";
import { NumberField, OptionsCard, RequiredTextField, SelectField } from "@/components/slicing/SliceFields";
import type {
  DuplicateMatch,
  ExternalDepKind,
  ParamsBySlice,
  PathDirection,
  SliceMode,
} from "@/types/slicing";

export const ANALYSIS_MODES: SliceMode[] = ["code-quality", "dependency-path", "external-deps"];

export type MinConfidence = "0" | "0.5" | "0.7";
export type DuplicateMatchChoice = "all" | DuplicateMatch;

export interface AnalysisSliceState {
  pathPrefix: string;

  minConfidence: MinConfidence;
  includeTests: boolean;
  duplicateMatch: DuplicateMatchChoice;
  minLines: number;
  maxRows: number;

  fromNode: string;
  toNode: string;
  direction: PathDirection;
  maxPaths: number;

  dependencyKind: ExternalDepKind;
  dependencyPackage: string;
  topN: number;
}

export const DEFAULT_ANALYSIS_STATE: AnalysisSliceState = {
  pathPrefix: "",

  minConfidence: "0",
  includeTests: false,
  duplicateMatch: "all",
  minLines: 0,
  maxRows: 200,

  fromNode: "",
  toNode: "",
  direction: "forward",
  maxPaths: 5,

  dependencyKind: "third_party",
  dependencyPackage: "",
  topN: 100,
};

/** Which required input of the mode is missing, else null. */
export function analysisInputMissing(
  mode: SliceMode,
  state: AnalysisSliceState
): "fromNode" | "toNode" | null {
  if (mode !== "dependency-path") return null;
  if (!state.fromNode.trim()) return "fromNode";
  if (!state.toNode.trim()) return "toNode";
  return null;
}

export function buildAnalysisParams(mode: SliceMode, state: AnalysisSliceState): ParamsBySlice {
  const pathPrefix = state.pathPrefix.trim() || undefined;

  switch (mode) {
    case "code-quality":
      return {
        "dead-code": {
          minConfidence: Number(state.minConfidence),
          pathPrefix,
          includeTests: state.includeTests,
          maxRows: state.maxRows,
        },
        duplicates: {
          match: state.duplicateMatch === "all" ? undefined : [state.duplicateMatch],
          minLines: state.minLines,
          pathPrefix,
          maxRows: state.maxRows,
        },
      };
    case "dependency-path":
      return {
        "shortest-path": {
          fromNode: state.fromNode.trim(),
          toNode: state.toNode.trim(),
          direction: state.direction,
          maxPaths: state.maxPaths,
        },
      };
    case "external-deps":
      return {
        "external-deps": {
          kind: state.dependencyKind,
          pathPrefix,
          package: state.dependencyPackage.trim() || undefined,
          topN: state.topN,
        },
      };
    default:
      return {};
  }
}

const INPUT_CLASS =
  "mt-2 w-full rounded-lg border border-slate-700/70 bg-slate-900/80 px-3 py-2.5 text-base text-slate-100 outline-none transition placeholder:text-slate-400 focus:border-emerald-500 disabled:cursor-not-allowed disabled:opacity-50";

function TextField({
  id,
  label,
  value,
  onChange,
  placeholder,
  hint,
  disabled,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  placeholder: string;
  hint: string;
  disabled: boolean;
}) {
  return (
    <div>
      <label htmlFor={id} className="text-base font-medium text-slate-100">
        {label}
      </label>
      <input
        id={id}
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        placeholder={placeholder}
        className={INPUT_CLASS}
      />
      <p className="mt-1 text-sm text-slate-300">{hint}</p>
    </div>
  );
}

interface AnalysisSliceOptionsProps {
  mode: SliceMode;
  state: AnalysisSliceState;
  onChange: (next: AnalysisSliceState) => void;
  disabled: boolean;
  /** True after a submit that failed on a missing field. */
  showErrors: boolean;
  fromRef: RefObject<HTMLInputElement | null>;
  toRef: RefObject<HTMLInputElement | null>;
}

export function AnalysisSliceOptions({
  mode,
  state,
  onChange,
  disabled,
  showErrors,
  fromRef,
  toRef,
}: AnalysisSliceOptionsProps) {
  if (!ANALYSIS_MODES.includes(mode)) return null;

  const set = (patch: Partial<AnalysisSliceState>) => onChange({ ...state, ...patch });

  if (mode === "code-quality") {
    return (
      <OptionsCard
        title="Code quality options"
        description="Dead-code and duplicate findings are candidates with a confidence, not proof. The slices list every finding when the analysis stored its full code-quality results."
        gridClassName="sm:grid-cols-2 lg:grid-cols-3"
        footer={
          <label className="mt-4 flex items-center gap-2 text-base text-slate-100">
            <input
              type="checkbox"
              checked={state.includeTests}
              disabled={disabled}
              onChange={(event) => set({ includeTests: event.target.checked })}
            />
            Include findings in test files
          </label>
        }
      >
        <SelectField<MinConfidence>
          id="slice-min-confidence"
          label="Dead code: minimum confidence"
          value={state.minConfidence}
          disabled={disabled}
          onChange={(value) => set({ minConfidence: value })}
        >
          <option value="0">All candidates</option>
          <option value="0.5">0.5 and above</option>
          <option value="0.7">0.7 and above</option>
        </SelectField>

        <SelectField<DuplicateMatchChoice>
          id="slice-duplicate-match"
          label="Duplicates: match"
          value={state.duplicateMatch}
          disabled={disabled}
          onChange={(value) => set({ duplicateMatch: value })}
        >
          <option value="all">Exact and near-miss</option>
          <option value="exact_normalized">Exact only</option>
          <option value="near_miss">Near-miss only</option>
        </SelectField>

        <NumberField
          label="Duplicates: minimum lines"
          value={state.minLines}
          onChange={(value) => set({ minLines: value })}
          min={0}
          disabled={disabled}
        />

        <TextField
          id="slice-quality-path-prefix"
          label="Directory (optional)"
          value={state.pathPrefix}
          onChange={(value) => set({ pathPrefix: value })}
          placeholder="src/services"
          hint="Only findings under this directory."
          disabled={disabled}
        />

        <NumberField
          label="Max rows"
          value={state.maxRows}
          onChange={(value) => set({ maxRows: value })}
          min={1}
          disabled={disabled}
        />
      </OptionsCard>
    );
  }

  if (mode === "dependency-path") {
    return (
      <OptionsCard
        title="Dependency path options"
        description="The shortest chain of file-level dependencies between two files. A path shows how one file reaches the other through imports and similar relations, not a run-time call sequence."
        gridClassName="sm:grid-cols-2"
      >
        <RequiredTextField
          id="slice-path-from"
          label="From file"
          value={state.fromNode}
          onChange={(value) => set({ fromNode: value })}
          inputRef={fromRef}
          placeholder="src/app/main.py"
          showError={showErrors && !state.fromNode.trim()}
          errorText="Required: the file the path starts from."
          hintText="A node ID/path from the bundle, or a unique ending of one."
          disabled={disabled}
        />

        <RequiredTextField
          id="slice-path-to"
          label="To file"
          value={state.toNode}
          onChange={(value) => set({ toNode: value })}
          inputRef={toRef}
          placeholder="src/lib/db.py"
          showError={showErrors && !state.toNode.trim()}
          errorText="Required: the file the path ends at."
          hintText="A node ID/path from the bundle, or a unique ending of one."
          disabled={disabled}
        />

        <SelectField<PathDirection>
          id="slice-path-direction"
          label="Direction"
          value={state.direction}
          disabled={disabled}
          onChange={(value) => set({ direction: value })}
        >
          <option value="forward">From depends on To</option>
          <option value="reverse">To depends on From</option>
          <option value="undirected">Either way</option>
        </SelectField>

        <NumberField
          label="Max paths"
          value={state.maxPaths}
          onChange={(value) => set({ maxPaths: Math.min(50, value) })}
          min={1}
          disabled={disabled}
        />
      </OptionsCard>
    );
  }

  return (
    <OptionsCard
      title="External dependency options"
      description="Packages the repository imports, grouped by package name, with the files that import each. These are imports as written in source, not a resolved dependency list."
      gridClassName="sm:grid-cols-2"
    >
      <SelectField<ExternalDepKind>
        id="slice-dependency-kind"
        label="Kind"
        value={state.dependencyKind}
        disabled={disabled}
        onChange={(value) => set({ dependencyKind: value })}
      >
        <option value="third_party">Third-party</option>
        <option value="stdlib">Standard library</option>
        <option value="all">Both</option>
      </SelectField>

      <TextField
        id="slice-dependency-package"
        label="Package (optional)"
        value={state.dependencyPackage}
        onChange={(value) => set({ dependencyPackage: value })}
        placeholder="requests"
        hint="One package: lists every file that imports it."
        disabled={disabled}
      />

      <TextField
        id="slice-dependency-path-prefix"
        label="Directory (optional)"
        value={state.pathPrefix}
        onChange={(value) => set({ pathPrefix: value })}
        placeholder="src/services"
        hint="Only imports of files under this directory."
        disabled={disabled}
      />

      <NumberField
        label="Max packages"
        value={state.topN}
        onChange={(value) => set({ topN: value })}
        min={1}
        disabled={disabled}
      />
    </OptionsCard>
  );
}
