// SPDX-License-Identifier: AGPL-3.0-only
// components/slicing/SliceOptionPanels.tsx
//
// The per-slice option groups of the slice form. Each shows only when the selected mode runs a slice it
// applies to; values live in the form's single options object.

"use client";

import { NumberField, OptionalNumberField, OptionsCard, SelectField } from "@/components/slicing/SliceFields";
import type { SliceOptions } from "@/components/slicing/sliceParams";
import type { BlastRadiusDirection, SymbolMatchMode } from "@/types/slicing";

export interface PanelProps {
  options: SliceOptions;
  /** Set one option; every option keeps its own type. */
  setOption: <K extends keyof SliceOptions>(key: K, value: SliceOptions[K]) => void;
  disabled: boolean;
}

export function BlastRadiusOptions({ options, setOption, disabled }: PanelProps) {
  return (
    <OptionsCard
      title="Blast radius options"
      description="Controls how far dependency expansion travels from the target node."
      gridClassName="sm:grid-cols-2 lg:grid-cols-4"
    >
      <SelectField<BlastRadiusDirection>
        id="slice-direction"
        label="Direction"
        value={options.direction}
        disabled={disabled}
        onChange={(value) => setOption("direction", value)}
      >
        <option value="both">Both</option>
        <option value="outgoing">Outgoing</option>
        <option value="incoming">Incoming</option>
      </SelectField>

      <NumberField label="Depth" value={options.depth} onChange={(v) => setOption("depth", v)} min={1} disabled={disabled} />
      <NumberField label="Max nodes" value={options.maxNodes} onChange={(v) => setOption("maxNodes", v)} min={1} disabled={disabled} />
      <NumberField label="Max edges" value={options.maxEdges} onChange={(v) => setOption("maxEdges", v)} min={0} disabled={disabled} />
    </OptionsCard>
  );
}

export function HubOptions({ options, setOption, disabled }: PanelProps) {
  return (
    <OptionsCard
      title="Hub options"
      description="Controls how many hub nodes and edge reasons are included."
      gridClassName="sm:grid-cols-2"
    >
      <NumberField label="Top hubs" value={options.topN} onChange={(v) => setOption("topN", v)} min={1} disabled={disabled} />
      <NumberField label="Top reasons" value={options.topReasonN} onChange={(v) => setOption("topReasonN", v)} min={1} disabled={disabled} />
    </OptionsCard>
  );
}

export function SccGraphOptions({ options, setOption, disabled }: PanelProps) {
  return (
    <OptionsCard
      title="Cycle graph options"
      description="Applies to the SCC graph slice."
      gridClassName="sm:grid-cols-3"
    >
      <NumberField label="Top SCCs" value={options.topN} onChange={(v) => setOption("topN", v)} min={1} disabled={disabled} />
      <NumberField label="Top reasons" value={options.topReasonN} onChange={(v) => setOption("topReasonN", v)} min={1} disabled={disabled} />
      <NumberField label="Top directories" value={options.topDirectoryN} onChange={(v) => setOption("topDirectoryN", v)} min={1} disabled={disabled} />
    </OptionsCard>
  );
}

export function DirectoryOptions({ options, setOption, disabled }: PanelProps) {
  return (
    <OptionsCard
      title="Directory options"
      description="Controls directory pruning and maximum tree depth."
      gridClassName="sm:grid-cols-2"
    >
      <NumberField label="Min files" value={options.minNodes} onChange={(v) => setOption("minNodes", v)} min={1} disabled={disabled} />
      <OptionalNumberField label="Max depth" value={options.maxDepth} onChange={(v) => setOption("maxDepth", v)} min={1} disabled={disabled} />
    </OptionsCard>
  );
}

export function EntrypointOptions({ options, setOption, disabled }: PanelProps) {
  return (
    <OptionsCard
      title="Entrypoint options"
      description="Controls structural candidate thresholds."
      gridClassName="sm:grid-cols-3"
    >
      <NumberField label="Top candidates" value={options.topN} onChange={(v) => setOption("topN", v)} min={1} disabled={disabled} />
      <NumberField label="Low incoming max" value={options.lowIncomingMax} onChange={(v) => setOption("lowIncomingMax", v)} min={0} disabled={disabled} />
      <NumberField label="High outgoing min" value={options.highOutgoingMin} onChange={(v) => setOption("highOutgoingMin", v)} min={0} disabled={disabled} />
    </OptionsCard>
  );
}

export function SemanticOptions({
  options,
  setOption,
  disabled,
  includesLanguageFactsSummary,
  includesSymbolList,
}: PanelProps & { includesLanguageFactsSummary: boolean; includesSymbolList: boolean }) {
  return (
    <OptionsCard
      title="Semantic options"
      description="Controls language-facts summary size and optional symbol-list row limits."
      gridClassName="sm:grid-cols-2"
      footer={
        includesSymbolList ? (
          <p className="mt-2 text-xs text-slate-400">Max symbol rows of 0 means no cap.</p>
        ) : null
      }
    >
      {includesLanguageFactsSummary ? (
        <NumberField label="Top semantic rows" value={options.semanticTopN} onChange={(v) => setOption("semanticTopN", v)} min={1} disabled={disabled} />
      ) : null}

      {includesSymbolList ? (
        <NumberField label="Max symbol rows" value={options.symbolListMaxRows} onChange={(v) => setOption("symbolListMaxRows", v)} min={0} disabled={disabled} />
      ) : null}
    </OptionsCard>
  );
}

export function SymbolDetailOptions({ options, setOption, disabled }: PanelProps) {
  return (
    <OptionsCard
      title="Symbol detail options"
      description="Controls symbol matching and immediate graph neighbor output."
      gridClassName="sm:grid-cols-2"
    >
      <SelectField<SymbolMatchMode>
        id="slice-match-mode"
        label="Match mode"
        value={options.symbolMatch}
        disabled={disabled}
        onChange={(value) => setOption("symbolMatch", value)}
      >
        <option value="exact">Exact</option>
        <option value="suffix">Suffix</option>
        <option value="contains">Contains</option>
      </SelectField>

      <NumberField label="Max neighbor edges" value={options.symbolMaxEdges} onChange={(v) => setOption("symbolMaxEdges", v)} min={0} disabled={disabled} />
    </OptionsCard>
  );
}
