// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/HotspotsBlock.tsx

import type { HotspotsBlock as HotspotsBlockT } from "@/lib/showcase/types";

type Props = {
  block: HotspotsBlockT;
};

export function HotspotsBlock({ block }: Props) {
  return (
    <section className="rounded-2xl border border-slate-700/60 bg-slate-800/60 p-6">
      {block.title ? (
        <h2 className="text-lg font-medium text-slate-50">{block.title}</h2>
      ) : null}
      {block.caption ? (
        <p className="mt-1 text-sm text-slate-400">{block.caption}</p>
      ) : null}

      <div tabIndex={0} role="region" aria-label="Scrollable table" className="mt-4 overflow-x-auto">
        <table className="w-full min-w-max border-collapse text-sm">
          <thead>
            <tr className="border-b border-slate-700 text-left">
              {["Path", "LOC", "Fan-in", "Fan-out", "Notes"].map((col) => (
                <th
                  key={col}
                  className="pb-2 pr-6 text-xs font-medium text-slate-400 last:pr-0"
                >
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {block.items.map((item, i) => (
              <tr
                key={i}
                className="border-b border-slate-700/60 last:border-b-0"
              >
                <td className="py-2 pr-6 align-top">
                  <code className="font-mono text-xs text-slate-200">
                    {item.path}
                  </code>
                </td>
                <td className="py-2 pr-6 align-top tabular-nums text-slate-300">
                  {item.loc ?? "—"}
                </td>
                <td className="py-2 pr-6 align-top tabular-nums text-slate-300">
                  {item.fanIn ?? "—"}
                </td>
                <td className="py-2 pr-6 align-top tabular-nums text-slate-300">
                  {item.fanOut ?? "—"}
                </td>
                <td className="py-2 align-top text-slate-400">
                  {item.note ?? ""}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
