// SPDX-License-Identifier: AGPL-3.0-only
"use client";
// components/home/CycleArt.tsx — the import-cycle drawing.
//
// A ring of the files in the loop (a dot each, bigger when it carries more links) inside a faint band of the repository's
// other files, so the loop reads as a knot in a larger whole. The six most-linked files are numbered on the ring and named
// in a ranked list; pointing at a row shows only that file's links. That hover is a convenience: the numbers and names are
// all on the page without it.
import { useState } from "react";

import type { CycleSlide } from "@/lib/heroSlideTypes";
import { H, n, tail } from "./slideShared";

const CX = 118;
const CY = 138;
const R = 64;
const MAX_FAINT_DOTS = 140;

export function CycleArt({ s }: { s: CycleSlide }) {
  const { nodes, edges, labelled, others, files, links } = s.data;
  const [active, setActive] = useState(0);
  const k = nodes.length;
  const pos = nodes.map((_, i) => {
    const a = -Math.PI / 2 + (2 * Math.PI * i) / k;
    return { x: CX + R * Math.cos(a), y: CY + R * Math.sin(a) };
  });
  const maxDegree = Math.max(...nodes.map((p) => p.degree), 1);
  const focus = labelled[active] ?? -1;
  const dots = Math.min(others, MAX_FAINT_DOTS);
  const perDot = dots > 0 ? Math.ceil(others / dots) : 1;
  const rank = new Map(labelled.map((node, i) => [node, i]));
  const listMax = Math.max(...labelled.map((i) => nodes[i].degree), 1);
  return (
    <g>
      {Array.from({ length: dots }, (_, j) => {
        const a = -Math.PI / 2 + (2 * Math.PI * (j + 0.5)) / dots;
        const rr = 96 + (j % 2 ? 5 : 0);
        return <circle key={j} cx={CX + rr * Math.cos(a)} cy={CY + rr * Math.sin(a)} r={1.7} className="fill-slate-700" />;
      })}
      {edges.map(([a, b]) => {
        const [p, q] = [pos[a], pos[b]];
        const mx = (p.x + q.x) / 2;
        const my = (p.y + q.y) / 2;
        const on = a === focus || b === focus;
        return (
          <path
            key={`${a}-${b}`}
            d={`M${p.x} ${p.y}Q${mx + (CX - mx) * 0.8} ${my + (CY - my) * 0.8} ${q.x} ${q.y}`}
            className={on ? "fill-none stroke-amber-300" : "fill-none stroke-amber-400/25"}
            strokeWidth={on ? 1.5 : 0.9}
          />
        );
      })}
      <circle cx={CX} cy={CY} r={27} className="fill-slate-950/85" />
      <text x={CX} y={CY + 2} textAnchor="middle" className="fill-amber-300 text-[26px] font-semibold">
        {files}
      </text>
      <text x={CX} y={CY + 15} textAnchor="middle" className="fill-slate-400 text-[9px]">
        in one loop
      </text>
      {nodes.map((p, i) =>
        rank.has(i) ? null : (
          <circle key={i} cx={pos[i].x} cy={pos[i].y} r={2.6 + (3 * p.degree) / maxDegree} className="fill-amber-400/85" />
        ),
      )}
      {labelled.map((i, r) => (
        <g key={i}>
          <circle cx={pos[i].x} cy={pos[i].y} r={6.5} className="fill-slate-900 stroke-amber-400" strokeWidth={r === active ? 2 : 1} />
          <text x={pos[i].x} y={pos[i].y + 3} textAnchor="middle" className="fill-amber-200 text-[8.5px] font-bold">
            {r + 1}
          </text>
        </g>
      ))}
      <text x={CX} y={H - 8} textAnchor="middle" className="fill-slate-400 text-[9px]">
        {dots === others ? `faint dots: the other ${n(others)} files` : `faint dots: the other ${n(others)} files, about ${perDot} to a dot`}
      </text>

      <text x={246} y={30} className="fill-slate-300 text-[11px]">
        Most linked files
      </text>
      {labelled.map((i, r) => {
        const y = 56 + r * 30;
        const w = (62 * nodes[i].degree) / listMax;
        return (
          <g key={i} onMouseEnter={() => setActive(r)} onClick={() => setActive(r)} className="cursor-default">
            <rect x={240} y={y - 16} width={156} height={28} rx={5} fill="transparent" />
            <circle cx={254} cy={y - 4} r={7} className="fill-slate-900 stroke-amber-400" strokeWidth={r === active ? 2 : 1} />
            <text x={254} y={y - 1} textAnchor="middle" className="fill-amber-200 text-[8.5px] font-bold">
              {r + 1}
            </text>
            <text x={268} y={y - 1} className={`font-mono text-[10px] ${r === active ? "fill-amber-200" : "fill-slate-200"}`}>
              {tail(nodes[i].label, 20)}
            </text>
            <rect x={268} y={y + 4} width={w} height={4} rx={2} className={r === active ? "fill-amber-400" : "fill-slate-600"} />
            <text x={268 + w + 6} y={y + 9} className="fill-slate-400 text-[9px]">
              {nodes[i].degree} links
            </text>
          </g>
        );
      })}
      <text x={246} y={H - 22} className="fill-slate-400 text-[9px]">
        {n(links)} imports tie them together.
      </text>
      <text x={246} y={H - 9} className="fill-slate-500 text-[9px]">
        Point at a file to see its links.
      </text>
    </g>
  );
}
