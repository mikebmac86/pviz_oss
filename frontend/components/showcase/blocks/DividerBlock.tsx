// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/DividerBlock.tsx
//
// DividerBlock uses its own minimal type (not BaseBlock) to avoid inheriting
// title/caption fields that it doesn't use.

import type { DividerBlock as DividerBlockT } from "@/lib/showcase/types";

type Props = {
  block: DividerBlockT;
};

export function DividerBlock({ block }: Props) {
  return (
    <div className="py-2" role="separator">
      {block.label ? (
        <p className="mb-3 text-xs font-semibold uppercase tracking-widest text-slate-400">
          {block.label}
        </p>
      ) : null}
      <div className="h-px w-full bg-slate-700" />
    </div>
  );
}
