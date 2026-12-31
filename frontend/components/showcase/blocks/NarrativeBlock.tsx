// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/NarrativeBlock.tsx
//
// Renders a prose narrative block from a markdown string: paragraphs (blank-line separated),
// **bold** and `inline code`. Built as React elements (no HTML injection). Other markdown is
// shown as written; swap in react-markdown if showcases ever need more.

import type { ReactNode } from "react";
import type { NarrativeBlock as NarrativeBlockT } from "@/lib/showcase/types";

const INLINE = /(\*\*[^*]+\*\*|`[^`]+`)/g;

function renderInline(text: string): ReactNode[] {
  return text.split(INLINE).map((part, i) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) {
      return (
        <strong key={i} className="font-semibold text-slate-100">
          {part.slice(2, -2)}
        </strong>
      );
    }
    if (part.startsWith("`") && part.endsWith("`") && part.length > 2) {
      return (
        <code key={i} className="rounded bg-slate-950/70 px-1 py-0.5 font-mono text-[0.85em] text-emerald-300">
          {part.slice(1, -1)}
        </code>
      );
    }
    return part;
  });
}

function renderMarkdownLite(md: string) {
  const paragraphs = md
    .split(/\n{2,}/g)
    .map((p) => p.trim())
    .filter(Boolean);

  return paragraphs.map((p, i) => (
    <p key={i} className="mt-3 first:mt-0 whitespace-pre-line leading-6 text-slate-300">
      {renderInline(p)}
    </p>
  ));
}

type Props = {
  block: NarrativeBlockT;
};

export function NarrativeBlock({ block }: Props) {
  return (
    <section className="rounded-2xl border border-slate-700/60 bg-slate-800/60 p-6">
      {block.title ? (
        <h2 className="text-lg font-medium text-slate-50">{block.title}</h2>
      ) : null}
      {block.caption ? (
        <p className="mt-1 text-sm text-slate-400">{block.caption}</p>
      ) : null}
      {block.markdown ? (
        <div className="mt-3 text-sm">{renderMarkdownLite(block.markdown)}</div>
      ) : null}
    </section>
  );
}