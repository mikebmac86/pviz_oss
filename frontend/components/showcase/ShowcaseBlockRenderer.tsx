// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/ShowcaseBlockRenderer.tsx
//
// Central dispatch for all block types.
// Adding a new block type = one new case here + one new component.
// Nothing else in the system changes.

import type { ShowcaseBlock } from "@/lib/showcase/types";
import { NarrativeBlock } from "@/components/showcase/blocks/NarrativeBlock";
import { TableBlock } from "@/components/showcase/blocks/TableBlock";
import { TimelineBlock } from "@/components/showcase/blocks/TimelineBlock";
import { HotspotsBlock } from "@/components/showcase/blocks/HotspotsBlock";
import { CalloutBlock } from "@/components/showcase/blocks/CalloutBlock";
import { DividerBlock } from "@/components/showcase/blocks/DividerBlock";
import { ChartBlock } from "@/components/showcase/blocks/ChartBlock";

type Props = {
  blocks: ShowcaseBlock[];
};

export function ShowcaseBlockRenderer({ blocks }: Props) {
  return (
    // grid-cols-1 = minmax(0, 1fr): a wide table or chart scrolls inside its own block instead of
    // widening the whole column (V-01, P1-V01).
    <div className="grid grid-cols-1 gap-6 [&>*]:min-w-0">
      {blocks.map((block, idx) => {
        const key = block.id ?? `${block.type}:${idx}`;

        switch (block.type) {
          case "narrative":
            return <NarrativeBlock key={key} block={block} />;
          case "table":
            return <TableBlock key={key} block={block} />;
          case "timeline":
            return <TimelineBlock key={key} block={block} />;
          case "hotspots":
            return <HotspotsBlock key={key} block={block} />;
          case "callout":
            return <CalloutBlock key={key} block={block} />;
          case "divider":
            return <DividerBlock key={key} block={block} />;
          case "chart":
            return <ChartBlock key={key} block={block} />;
          default: {
            const unknownType = (block as { type: string }).type;
            return (
              <div
                key={key}
                className="rounded-xl border border-dashed border-slate-700 bg-slate-800/40 p-6"
              >
                <p className="text-sm font-medium text-slate-400">
                  Unsupported block type:{" "}
                  <code className="rounded bg-slate-700/60 px-1 py-0.5 font-mono text-xs text-slate-300">
                    {unknownType}
                  </code>
                </p>
                <p className="mt-1 text-xs text-slate-400">
                  Add a case to ShowcaseBlockRenderer and a matching component
                  to render this block.
                </p>
              </div>
            );
          }
        }
      })}
    </div>
  );
}