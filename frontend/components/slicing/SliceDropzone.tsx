// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/SliceDropzone.tsx

"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ApiErrorPanel } from "@/components/ui/ApiErrorPanel";
import { SliceManifestView } from "@/components/slicing/SliceManifestView";
import { RequiredTextField, SelectField } from "@/components/slicing/SliceFields";
import {
  BlastRadiusOptions,
  DirectoryOptions,
  EntrypointOptions,
  HubOptions,
  SccGraphOptions,
  SemanticOptions,
  SymbolDetailOptions,
} from "@/components/slicing/SliceOptionPanels";
import { SliceSourcePanel } from "@/components/slicing/SliceSourcePanel";
import {
  DEFAULT_SLICE_OPTIONS,
  buildParamsBySlice,
  tryReadBundleReference,
  type SliceOptions,
} from "@/components/slicing/sliceParams";
import { SLICE_MODES } from "@/config/sliceModes";
import { type ApiError, isApiError } from "@/lib/api/client";
import { type Job, listJobs, repoDisplayName } from "@/lib/api/jobs";
import { getSliceCapabilities, getSliceJob, isSliceTerminal, submitSliceJob } from "@/lib/api/slices";
import { useSubmissionKey } from "@/lib/idempotency";
import {
  DEFAULT_REFERENCE_STATE,
  ReferenceSliceOptions,
  buildReferenceParams,
  referenceInputError,
  type ReferenceSliceState,
} from "@/components/slicing/ReferenceSliceOptions";
import {
  AnalysisSliceOptions,
  DEFAULT_ANALYSIS_STATE,
  analysisInputMissing,
  buildAnalysisParams,
  type AnalysisSliceState,
} from "@/components/slicing/AnalysisSliceOptions";
import type {
  BundleReference,
  OutputFormat,
  SliceId,
  SliceMode,
  SliceRequestPayload,
  SliceResultManifest,
} from "@/types/slicing";

interface SliceDropzoneProps {
  /** Preselected source analysis (from /slices?job=<id>). */
  initialJobId?: string;
}

// ─── Progress ─────────────────────────────────────────────────────────────────

type Stage = "idle" | "submitting" | "complete" | "failed";

const STAGE_PROGRESS: Record<Stage, number> = {
  idle: 0,
  submitting: 55,
  complete: 100,
  failed: 100,
};

// ─── Component ────────────────────────────────────────────────────────────────

export function SliceDropzone({ initialJobId }: SliceDropzoneProps) {
  const [bundleRef, setBundleRef] = useState<BundleReference | null>(initialJobId ? { jobId: initialJobId } : null);
  const [apiError, setApiError] = useState<ApiError | null>(null);
  const [sources, setSources] = useState<Job[] | null>(null);
  const { keyFor, reset: resetKey } = useSubmissionKey();
  const unmounted = useRef(false);
  const [mode, setMode] = useState<SliceMode>("nodes");
  // 2026-12-12: slices are written in the standard (readable) form only; the compressed encoding is retired.
  const outputFormat: OutputFormat = "standard";
  const [status, setStatus] = useState("Drop a full PViz bundle to begin.");
  const [manifest, setManifest] = useState<SliceResultManifest | null>(null);
  const [attemptedSubmit, setAttemptedSubmit] = useState(false);
  const [stage, setStage] = useState<Stage>("idle");

  const [options, setOptions] = useState<SliceOptions>(DEFAULT_SLICE_OPTIONS);
  const setOption = <K extends keyof SliceOptions>(key: K, value: SliceOptions[K]) =>
    setOptions((prev) => ({ ...prev, [key]: value }));

  const [referenceState, setReferenceState] =
    useState<ReferenceSliceState>(DEFAULT_REFERENCE_STATE);
  const [analysisState, setAnalysisState] = useState<AnalysisSliceState>(DEFAULT_ANALYSIS_STATE);
  // Slice ids the server's slicer can run; null until known (or if the lookup
  // fails, in which case the API still refuses unavailable slices).
  const [availableSlices, setAvailableSlices] = useState<Set<SliceId> | null>(null);

  const targetInputRef = useRef<HTMLInputElement | null>(null);
  const symbolInputRef = useRef<HTMLInputElement | null>(null);
  const referenceQueryRef = useRef<HTMLInputElement | null>(null);
  const pathFromRef = useRef<HTMLInputElement | null>(null);
  const pathToRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    unmounted.current = false;
    listJobs(0, 50)
      .then((res) => setSources(res.items.filter((j) => j.status === "completed" && j.artifacts_available)))
      .catch(() => setSources([]));
    return () => {
      unmounted.current = true;
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    getSliceCapabilities()
      .then((caps) => {
        if (!cancelled) setAvailableSlices(new Set(caps.availableSliceIds));
      })
      .catch(() => {
        if (!cancelled) setAvailableSlices(null);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const isModeAvailable = (slices: SliceId[]) =>
    availableSlices === null || slices.every((slice) => availableSlices.has(slice));

  const isRunning = stage === "submitting";

  const selectedMode = useMemo(
    () => SLICE_MODES.find((item) => item.id === mode) ?? SLICE_MODES[0],
    [mode]
  );

  const includesBlastRadius = selectedMode.slices.includes("blast-radius");
  const includesHubs = selectedMode.slices.includes("hub-summary");
  const includesSccGraph = selectedMode.slices.includes("scc-graph");
  const includesDirectories =
    selectedMode.slices.includes("directory-tree") ||
    selectedMode.slices.includes("directory-metrics");
  const includesEntrypoints = selectedMode.slices.includes("entrypoint-candidates");
  const includesLanguageFactsSummary = selectedMode.slices.includes(
    "language-facts-summary"
  );
  const includesSymbolList = selectedMode.slices.includes("symbol-list");
  const includesSymbolDetail = selectedMode.slices.includes("symbol-detail");

  const requiresTargetNode = includesBlastRadius;
  const targetNodeMissing = requiresTargetNode && !options.targetNodeId.trim();
  const showTargetNodeError = attemptedSubmit && targetNodeMissing;

  const requiresSymbol = includesSymbolDetail;
  const symbolMissing = requiresSymbol && !options.symbol.trim();
  const showSymbolError = attemptedSubmit && symbolMissing;

  const selectedModeAvailable = isModeAvailable(selectedMode.slices);
  const referenceError = referenceInputError(mode, referenceState);
  const showReferenceError = attemptedSubmit ? referenceError : null;
  const analysisMissing = analysisInputMissing(mode, analysisState);

  async function handleFile(file: File) {
    setManifest(null);
    setAttemptedSubmit(false);
    setStage("idle");
    setStatus("Validating bundle...");

    try {
      const text = await file.text();
      const parsed = JSON.parse(text);
      const ref = tryReadBundleReference(parsed);

      if (!ref) {
        setBundleRef(null);
        setStatus("Invalid bundle: missing top-level job ID.");
        return;
      }

      setBundleRef(ref);
      setStatus("Bundle recognized. Choose slicing mode.");
    } catch {
      setBundleRef(null);
      setStatus("Invalid bundle: could not parse JSON.");
    }
  }

  function handleSelectJob(jobId: string) {
    const job = sources?.find((j) => j.id === jobId);
    setManifest(null);
    setApiError(null);
    setStage("idle");
    setBundleRef(jobId ? { jobId, repo: job ? repoDisplayName(job.repo_url) : undefined } : null);
    setStatus(jobId ? "Analysis selected. Choose slicing mode." : "Choose an analysis or drop a bundle.");
  }

  function handleModeChange(nextMode: SliceMode) {
    setMode(nextMode);
    setAttemptedSubmit(false);
    setManifest(null);
    setStage("idle");
    setStatus("Bundle recognized. Choose slicing mode.");
  }

  async function submit() {
    if (!bundleRef || isRunning) return;

    setAttemptedSubmit(true);

    if (targetNodeMissing) {
      setStatus("Fix required fields.");
      requestAnimationFrame(() => targetInputRef.current?.focus());
      return;
    }

    if (symbolMissing) {
      setStatus("Fix required fields.");
      requestAnimationFrame(() => symbolInputRef.current?.focus());
      return;
    }

    if (!selectedModeAvailable) {
      setStatus("This mode is not available on this server.");
      return;
    }

    if (analysisMissing) {
      setStatus("Fix required fields.");
      const missingRef = analysisMissing === "fromNode" ? pathFromRef : pathToRef;
      requestAnimationFrame(() => missingRef.current?.focus());
      return;
    }

    if (referenceError) {
      setStatus("Fix required fields.");
      requestAnimationFrame(() => referenceQueryRef.current?.focus());
      return;
    }

    const slices = selectedMode.slices;

    const paramsBySlice = buildParamsBySlice(slices, options);
    Object.assign(paramsBySlice, buildReferenceParams(mode, referenceState));
    Object.assign(paramsBySlice, buildAnalysisParams(mode, analysisState));

    const payload: SliceRequestPayload = {
      bundleJobId: bundleRef.jobId,
      mode,
      slices,
      outputFormat,
      paramsBySlice,
    };

    setStage("submitting");
    setApiError(null);
    setManifest(null);
    setStatus("Submitting slice job…");

    try {
      // One key per identical request: retrying after a timeout cannot create a second job.
      let result = await submitSliceJob(payload, keyFor(JSON.stringify(payload)));
      setStatus(result.status === "running" ? "Slicing…" : "Queued. Waiting for a free slicer slot…");
      let delay = 2000;
      while (!isSliceTerminal(result.status) && !unmounted.current) {
        await new Promise((r) => setTimeout(r, delay));
        delay = Math.min(delay + 1000, 5000);
        result = await getSliceJob(result.sliceJobId);
        setStatus(result.status === "running" ? "Slicing…" : "Queued. Waiting for a free slicer slot…");
      }
      resetKey();
      setManifest(result);
      const expired = result.status === "expired" || result.errorCode === "ARTIFACT_EXPIRED";
      const ok = result.status === "complete" && !expired;
      setStage(ok ? "complete" : "failed");
      setStatus(ok ? "Slicing complete." : expired ? "The source analysis has expired." : "The slice job failed.");
    } catch (error) {
      setStage("failed");
      if (isApiError(error)) {
        if (!["network_error", "timeout", "idempotency_conflict"].includes(error.code) && error.status < 500) resetKey();
        setApiError(error);
        setStatus(error.message);
      } else {
        setStatus("The slice job failed.");
      }
    }
  }

  const progressPct = STAGE_PROGRESS[stage];
  const showProgress = stage !== "idle";
  const panelProps = { options, setOption, disabled: isRunning };

  return (
    <section className="rounded-2xl border border-slate-700/70 bg-slate-800/70 p-6 shadow-sm">
      <div>
        <p className="text-base font-semibold text-slate-100">
          Slice a completed analysis
        </p>
        <p className="mt-1 text-sm text-slate-400">
          Choose the analysis to slice. The slicer works on the stored results of that analysis.
        </p>
      </div>

      <SliceSourcePanel
        sources={sources}
        bundleRef={bundleRef}
        onSelectJob={handleSelectJob}
        onFile={(file) => void handleFile(file)}
      />

      {/* Status line */}
      <p
        className={`mt-4 text-base ${
          stage === "failed"
            ? "text-red-400"
            : stage === "complete"
              ? "text-emerald-400"
              : "text-slate-300"
        }`}
      >
        {status}
      </p>

      {/* Progress bar */}
      {showProgress ? (
        <div className="mt-3 space-y-1.5">
          <div className="h-1 w-full overflow-hidden rounded-full bg-slate-700/60">
            <div
              className={`h-full rounded-full transition-all duration-700 ease-out ${
                stage === "failed"
                  ? "bg-red-500"
                  : stage === "complete"
                    ? "bg-emerald-500"
                    : "animate-pulse bg-emerald-400"
              }`}
              style={{ width: `${progressPct}%` }}
            />
          </div>

          {isRunning ? (
            <p className="flex items-center gap-1.5 text-xs text-slate-400">
              <span className="inline-block h-1.5 w-1.5 animate-ping rounded-full bg-emerald-400" />
              Processing — this may take up to 30 seconds
            </p>
          ) : null}
        </div>
      ) : null}

      {bundleRef && (
        <div className="mt-6 space-y-7">
          {/* Recognized bundle */}
          <div className="rounded-xl border border-slate-700/60 bg-slate-900/40 p-4">
            <div className="text-base font-medium text-slate-200">
              Recognized bundle
            </div>

            <div className="mt-3 flex flex-wrap gap-2">
              <BundleChip>Job: {bundleRef.jobId}</BundleChip>
              {bundleRef.repo ? <BundleChip>Repo: {bundleRef.repo}</BundleChip> : null}
              {typeof bundleRef.nodeCount === "number" ? (
                <BundleChip>Nodes: {bundleRef.nodeCount.toLocaleString()}</BundleChip>
              ) : null}
              {typeof bundleRef.edgeCount === "number" ? (
                <BundleChip>Edges: {bundleRef.edgeCount.toLocaleString()}</BundleChip>
              ) : null}
            </div>
          </div>

          {/* Mode + format */}
          <div className="grid gap-5 sm:grid-cols-2">
            <SelectField<SliceMode>
              id="slice-slicing-mode"
              label="Slicing mode"
              value={mode}
              disabled={isRunning}
              onChange={handleModeChange}
              footer={
                <>
                  <p className="mt-2 text-sm text-slate-300">
                    {selectedMode.description}
                  </p>
                  {!selectedModeAvailable ? (
                    <p className="mt-1 text-sm text-amber-300">
                      This mode is not available on this server.
                    </p>
                  ) : null}
                </>
              }
            >
              {SLICE_MODES.map((item) => {
                const available = isModeAvailable(item.slices);
                return (
                  <option key={item.id} value={item.id} disabled={!available}>
                    {available ? item.label : `${item.label} (not available)`}
                  </option>
                );
              })}
            </SelectField>
          </div>

          {requiresTargetNode && (
            <RequiredTextField
              id="slice-target-node-id"
              label="Target node ID"
              value={options.targetNodeId}
              onChange={(value) => setOption("targetNodeId", value)}
              inputRef={targetInputRef}
              placeholder="src/path/to/module.ts"
              showError={showTargetNodeError}
              errorText="Required because this mode includes blast radius."
              hintText="Use the exact node ID/path from the bundle."
              disabled={isRunning}
            />
          )}

          {requiresSymbol && (
            <RequiredTextField
              id="slice-symbol"
              label="Symbol"
              value={options.symbol}
              onChange={(value) => setOption("symbol", value)}
              inputRef={symbolInputRef}
              placeholder="Assignment or AssignmentsController"
              showError={showSymbolError}
              errorText="Required because this mode includes symbol detail."
              hintText="Use a class, module, function, method, constant, or exported symbol name."
              disabled={isRunning}
            />
          )}

          <ReferenceSliceOptions
            mode={mode}
            state={referenceState}
            onChange={setReferenceState}
            disabled={isRunning}
            error={showReferenceError}
            queryRef={referenceQueryRef}
          />

          <AnalysisSliceOptions
            mode={mode}
            state={analysisState}
            onChange={setAnalysisState}
            disabled={isRunning}
            showErrors={attemptedSubmit}
            fromRef={pathFromRef}
            toRef={pathToRef}
          />

          {includesBlastRadius && <BlastRadiusOptions {...panelProps} />}
          {includesHubs && <HubOptions {...panelProps} />}
          {includesSccGraph && <SccGraphOptions {...panelProps} />}
          {includesDirectories && <DirectoryOptions {...panelProps} />}
          {includesEntrypoints && <EntrypointOptions {...panelProps} />}
          {(includesLanguageFactsSummary || includesSymbolList) && (
            <SemanticOptions
              {...panelProps}
              includesLanguageFactsSummary={includesLanguageFactsSummary}
              includesSymbolList={includesSymbolList}
            />
          )}
          {includesSymbolDetail && <SymbolDetailOptions {...panelProps} />}

          {/* Submit */}
          <button
            onClick={() => void submit()}
            disabled={isRunning}
            className="inline-flex w-full items-center justify-center gap-2 rounded-lg bg-emerald-600 px-5 py-3 text-base font-semibold text-slate-950 transition-colors hover:bg-emerald-500 disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:bg-emerald-600"
          >
            {isRunning ? (
              <>
                <svg className="h-4 w-4 animate-spin" fill="none" viewBox="0 0 24 24">
                  <circle
                    className="opacity-25"
                    cx="12"
                    cy="12"
                    r="10"
                    stroke="currentColor"
                    strokeWidth="4"
                  />
                  <path
                    className="opacity-75"
                    fill="currentColor"
                    d="M4 12a8 8 0 018-8v4a4 4 0 00-4 4H4z"
                  />
                </svg>
                Slicing...
              </>
            ) : (
              "Generate slices"
            )}
          </button>
        </div>
      )}

      {apiError && <ApiErrorPanel className="mt-6" error={apiError} />}

      {/* Outputs (download links are re-signed whenever the manifest is fetched) */}
      {manifest && (
        <div className="mt-6 rounded-xl border border-slate-700/60 bg-slate-900/40 p-4">
          <p className="mb-3 text-base font-semibold text-slate-100">Slice outputs</p>
          <SliceManifestView manifest={manifest} />
          {manifest.expiresAt ? (
            <p className="mt-3 text-sm text-slate-400">Download links expire {new Date(manifest.expiresAt).toLocaleString()}; reopen the analysis to get new links.</p>
          ) : null}
        </div>
      )}
    </section>
  );
}

function BundleChip({ children }: { children: React.ReactNode }) {
  return (
    <span className="rounded-full border border-slate-700/70 bg-slate-800/80 px-3 py-1 text-xs text-slate-300">
      {children}
    </span>
  );
}
