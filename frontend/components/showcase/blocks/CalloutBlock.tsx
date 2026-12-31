// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/CalloutBlock.tsx

import type { CalloutBlock as CalloutBlockT } from "@/lib/showcase/types";

type Props = {
  block: CalloutBlockT;
};

const TONE_CLASSES: Record<string, string> = {
  info:    "bg-sky-950/[.08] border border-sky-400/20 border-l-4 border-l-sky-400 rounded-r-2xl",
  warning: "bg-amber-950/[.08] border border-amber-400/20 border-l-4 border-l-amber-400 rounded-r-2xl",
  success: "bg-emerald-950/[.08] border border-emerald-400/20 border-l-4 border-l-emerald-400 rounded-r-2xl",
};

const TONE_ICON_CLASSES: Record<string, string> = {
  info:    "text-sky-400",
  warning: "text-amber-400",
  success: "text-emerald-400",
};

const TONE_ICON: Record<string, string> = {
  info:    "ℹ",
  warning: "⚠",
  success: "✓",
};

export function CalloutBlock({ block }: Props) {
  const tone = block.tone ?? "info";
  const colorClass = TONE_CLASSES[tone] ?? TONE_CLASSES.info;
  const iconClass = TONE_ICON_CLASSES[tone] ?? TONE_ICON_CLASSES.info;
  const icon = TONE_ICON[tone] ?? TONE_ICON.info;

  return (
    <section className={`p-6 ${colorClass}`}>
      <div className="flex items-start gap-3">
        <span className={`mt-0.5 text-sm font-medium ${iconClass}`} aria-hidden>
          {icon}
        </span>
        <div>
          {block.title ? (
            <h2 className="text-base font-medium text-slate-100">{block.title}</h2>
          ) : null}
          {block.text ? (
            <p className={`text-sm leading-6 text-slate-400 ${block.title ? "mt-1" : ""}`}>
              {block.text}
            </p>
          ) : null}
        </div>
      </div>
    </section>
  );
}