// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/TimelineBlock.tsx

import type { TimelineBlock as TimelineBlockT } from "@/lib/showcase/types";

type Props = {
  block: TimelineBlockT;
};

function severityClass(severity: string | null | undefined): string {
  switch (severity) {
    case "major":
      return "border-amber-500/40 bg-amber-950/40 text-amber-200";
    case "moderate":
      return "border-sky-500/40 bg-sky-950/40 text-sky-200";
    case "minor":
      return "border-slate-600 bg-slate-900/60 text-slate-300";
    default:
      return "border-slate-600 bg-slate-900/60 text-slate-300";
  }
}

export function TimelineBlock({ block }: Props) {
  return (
    <section className="rounded-2xl border border-slate-700/60 bg-slate-800/60 p-6">
      {block.title ? (
        <h2 className="text-lg font-medium text-slate-50">{block.title}</h2>
      ) : null}
      {block.caption ? (
        <p className="mt-1 text-sm text-slate-400">{block.caption}</p>
      ) : null}

      <div className="relative mt-5">
        {/* Vertical connector line */}
        <div className="absolute left-[7px] top-2 bottom-2 w-px bg-slate-700" />

        <ol className="grid gap-4 pl-6">
          {block.events.map((event, i) => (
            <li key={i} className="relative">
              {/* Dot on the line */}
              <span className="absolute -left-6 top-1.5 h-3.5 w-3.5 rounded-full border-2 border-slate-500 bg-slate-900" />

              <div className="rounded-xl border border-slate-700/60 bg-slate-900/60 p-4">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div>
                    <span className="text-sm font-medium text-slate-50">
                      {event.label}
                    </span>
                    {event.version ? (
                      <span className="ml-2 font-mono text-xs text-slate-400">
                        {event.version}
                      </span>
                    ) : null}
                  </div>

                  {event.severity ? (
                    <span
                      className={`rounded-full border px-2.5 py-0.5 text-xs font-medium ${severityClass(
                        event.severity
                      )}`}
                    >
                      {event.severity}
                    </span>
                  ) : null}
                </div>

                {event.detail ? (
                  <p className="mt-2 text-sm leading-5 text-slate-300">
                    {event.detail}
                  </p>
                ) : null}
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  );
}
