// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/TableBlock.tsx

import type { TableBlock as TableBlockT } from "@/lib/showcase/types";

type Props = {
  block: TableBlockT;
};

export function TableBlock({ block }: Props) {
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
              {block.columns.map((col, i) => (
                <th
                  key={i}
                  className="pb-2 pr-6 text-xs font-medium text-slate-400 last:pr-0"
                >
                  {col}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {block.rows.map((row, r) => (
              <tr
                key={r}
                className="border-b border-slate-700/60 last:border-b-0"
              >
                {row.map((cell, c) => (
                  <td
                    key={c}
                    className="py-2 pr-6 align-top text-slate-200 last:pr-0"
                  >
                    {cell === null || cell === undefined
                      ? "—"
                      : String(cell)}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
