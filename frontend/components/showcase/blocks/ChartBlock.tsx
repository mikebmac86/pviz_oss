// SPDX-License-Identifier: AGPL-3.0-only
// components/showcase/blocks/ChartBlock.tsx
//
// Renders an SVG line chart for metric evolution over iterations.
// Designed specifically for the Scrapy SCC showcase but generic enough
// to accept any numeric series via the block data shape.
//
// No external dependencies — pure SVG, no chart library needed.

"use client";

import { useState } from "react";
import type { ChartBlock as ChartBlockT } from "@/lib/showcase/types";

type Props = {
  block: ChartBlockT;
};

// ─── Chart constants ──────────────────────────────────────────────────────────

const W = 800;
const H = 320;
const PAD = { top: 24, right: 24, bottom: 48, left: 48 };
const INNER_W = W - PAD.left - PAD.right;
const INNER_H = H - PAD.top - PAD.bottom;

const SERIES_COLORS: Record<string, string> = {
  // Short keys (used in metrics.json data)
  c:  "var(--color-emerald-400)", // emerald-400 — Conceptual SCC
  r:  "var(--color-blue-400)", // blue-400    — Runtime SCC
  tc: "var(--color-violet-400)", // violet-400  — TC Inflation
  // Long keys (fallback for other consumers)
  conceptual:   "var(--color-emerald-400)",
  runtime:      "var(--color-blue-400)",
  tc_inflation: "var(--color-violet-400)",
};

const SERIES_LABELS: Record<string, string> = {
  // Short keys
  c:  "Conceptual SCC",
  r:  "Runtime SCC",
  tc: "TC Inflation",
  // Long keys
  conceptual:   "Conceptual SCC",
  runtime:      "Runtime SCC",
  tc_inflation: "TC Inflation",
};

/** The label the data gives a series, else the Scrapy name of its key, else the key. */
function seriesLabel(s: { key: string; label?: string | null }): string {
  return s.label?.trim() || SERIES_LABELS[s.key] || s.key;
}

// Key events to annotate on the chart
const KEY_EVENTS = [
  { iter: 10,  label: "Runtime collapse",    side: "right" as const },
  { iter: 17,  label: "First break",         side: "right" as const },
  { iter: 27,  label: "Plateau",             side: "right" as const },
  { iter: 51,  label: "Kernel break",        side: "right" as const },
  { iter: 62,  label: "Runtime 4→2",         side: "right" as const },
];

// ─── Helpers ──────────────────────────────────────────────────────────────────

function scaleX(iter: number, minIter: number, maxIter: number): number {
  return PAD.left + ((iter - minIter) / (maxIter - minIter)) * INNER_W;
}

function scaleY(val: number, minVal: number, maxVal: number): number {
  return PAD.top + INNER_H - ((val - minVal) / (maxVal - minVal)) * INNER_H;
}

function buildPath(
  points: Array<{ iter: number; val: number }>,
  minIter: number,
  maxIter: number,
  minVal: number,
  maxVal: number
): string {
  return points
    .map((p, i) => {
      const x = scaleX(p.iter, minIter, maxIter);
      const y = scaleY(p.val, minVal, maxVal);
      return `${i === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`;
    })
    .join(" ");
}

// ─── Component ───────────────────────────────────────────────────────────────

export function ChartBlock({ block }: Props) {
  const { data, series } = block;
  const [hoveredIter, setHoveredIter] = useState<number | null>(null);
  const [activeSeries, setActiveSeries] = useState<Set<string>>(
    new Set(series.map((s) => s.key))
  );

  const allIters = data.map((d) => d.iter);
  const minIter = Math.min(...allIters);
  const maxIter = Math.max(...allIters);

  // Determine Y range across all visible series
  const allVals = data.flatMap((d) =>
    series
      .filter((s) => activeSeries.has(s.key))
      .map((s) => (d as Record<string, number>)[s.key] ?? 0)
  );
  const minVal = 0;
  const maxVal = Math.ceil(Math.max(...allVals) / 10) * 10;

  // Y axis ticks
  const yTicks = Array.from({ length: 5 }, (_, i) =>
    Math.round((maxVal / 4) * i)
  ).reverse();

  // X axis ticks — every 10 iterations
  const xTicks = allIters.filter((i) => i === 1 || i % 10 === 0);

  // Hovered point data
  const hoveredData = hoveredIter != null
    ? data.find((d) => d.iter === hoveredIter)
    : null;

  const toggleSeries = (key: string) => {
    setActiveSeries((prev) => {
      const next = new Set(prev);
      if (next.has(key)) {
        if (next.size > 1) next.delete(key); // keep at least one
      } else {
        next.add(key);
      }
      return next;
    });
  };

  return (
    <section className="rounded-2xl border border-slate-700/60 bg-slate-800/60 p-6">
      {block.title ? (
        <h2 className="text-lg font-medium text-slate-50">{block.title}</h2>
      ) : null}
      {block.caption ? (
        <p className="mt-1 text-sm text-slate-400">{block.caption}</p>
      ) : null}

      {/* Legend / toggles */}
      <div className="mt-4 flex flex-wrap gap-3">
        {series.map((s) => {
          const color = SERIES_COLORS[s.key] ?? "var(--color-slate-400)";
          const label = seriesLabel(s);
          const active = activeSeries.has(s.key);
          return (
            <button
              key={s.key}
              onClick={() => toggleSeries(s.key)}
              aria-pressed={active}
              className={`flex items-center gap-2 rounded-full border px-3 py-1 text-xs transition-all ${
                active
                  ? "border-slate-500 bg-slate-700/60 text-slate-100"
                  : "border-slate-700 bg-slate-900 text-slate-400"
              }`}
            >
              <span
                className="inline-block h-2 w-5 rounded-full"
                style={{
                  backgroundColor: active ? color : "var(--color-slate-600)",
                }}
              />
              {label}
            </button>
          );
        })}
      </div>

      {/* SVG chart */}
      <div tabIndex={0} role="region" aria-label="Scrollable chart" className="relative mt-4 w-full overflow-x-auto">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          className="w-full"
          style={{ minWidth: 480 }}
          onMouseLeave={() => setHoveredIter(null)}
        >
          {/* Grid lines */}
          {yTicks.map((tick) => {
            const y = scaleY(tick, minVal, maxVal);
            return (
              <g key={tick}>
                <line
                  x1={PAD.left}
                  y1={y}
                  x2={W - PAD.right}
                  y2={y}
                  stroke="var(--color-slate-800)"
                  strokeWidth={1}
                />
                <text
                  x={PAD.left - 8}
                  y={y + 4}
                  textAnchor="end"
                  fontSize={10}
                  fill="var(--color-slate-400)"
                >
                  {tick}
                </text>
              </g>
            );
          })}

          {/* Plateau region highlight */}
          {(() => {
            const x1 = scaleX(27, minIter, maxIter);
            const x2 = scaleX(50, minIter, maxIter);
            return (
              <>
                <rect
                  x={x1}
                  y={PAD.top}
                  width={x2 - x1}
                  height={INNER_H}
                  fill="var(--color-sky-900)"
                  opacity={0.35}
                />
                <text
                  x={(x1 + x2) / 2}
                  y={PAD.top + INNER_H - 6}
                  textAnchor="middle"
                  fontSize={9}
                  fill="var(--color-slate-400)"
                  fontStyle="italic"
                >
                  plateau
                </text>
              </>
            );
          })()}

          {/* Key event vertical markers */}
          {KEY_EVENTS.map((ev) => {
            const x = scaleX(ev.iter, minIter, maxIter);
            return (
              <g key={ev.iter}>
                <line
                  x1={x}
                  y1={PAD.top}
                  x2={x}
                  y2={PAD.top + INNER_H}
                  stroke="var(--color-slate-600)"
                  strokeWidth={1}
                  strokeDasharray="3 3"
                />
                <text
                  x={x + 3}
                  y={PAD.top + 11 + (KEY_EVENTS.indexOf(ev) % 2) * 11}
                  fontSize={9}
                  fill="var(--color-slate-400)"
                >
                  {ev.label}
                </text>
              </g>
            );
          })}

          {/* Series lines */}
          {series.map((s) => {
            if (!activeSeries.has(s.key)) return null;
            const color = SERIES_COLORS[s.key] ?? "var(--color-slate-400)";
            const points = data.map((d) => ({
              iter: d.iter,
              val: (d as Record<string, number>)[s.key] ?? 0,
            }));
            const path = buildPath(points, minIter, maxIter, minVal, maxVal);
            return (
              <path
                key={s.key}
                d={path}
                fill="none"
                stroke={color}
                strokeWidth={2.5}
                strokeLinejoin="round"
                strokeLinecap="round"
              />
            );
          })}

          {/* Invisible hover targets */}
          {data.map((d) => {
            const x = scaleX(d.iter, minIter, maxIter);
            return (
              <rect
                key={d.iter}
                x={x - 5}
                y={PAD.top}
                width={10}
                height={INNER_H}
                fill="transparent"
                onMouseEnter={() => setHoveredIter(d.iter)}
              />
            );
          })}

          {/* Hovered crosshair + dots */}
          {hoveredIter != null && hoveredData != null ? (
            <g>
              <line
                x1={scaleX(hoveredIter, minIter, maxIter)}
                y1={PAD.top}
                x2={scaleX(hoveredIter, minIter, maxIter)}
                y2={PAD.top + INNER_H}
                stroke="var(--color-slate-500)"
                strokeWidth={1}
              />
              {series.map((s) => {
                if (!activeSeries.has(s.key)) return null;
                const color = SERIES_COLORS[s.key] ?? "var(--color-slate-400)";
                const val = (hoveredData as Record<string, number>)[s.key] ?? 0;
                return (
                  <circle
                    key={s.key}
                    cx={scaleX(hoveredIter, minIter, maxIter)}
                    cy={scaleY(val, minVal, maxVal)}
                    r={4}
                    fill={color}
                    stroke="var(--color-slate-900)"
                    strokeWidth={2}
                  />
                );
              })}
            </g>
          ) : null}

          {/* X axis */}
          <line
            x1={PAD.left}
            y1={PAD.top + INNER_H}
            x2={W - PAD.right}
            y2={PAD.top + INNER_H}
            stroke="var(--color-slate-600)"
            strokeWidth={1}
          />
          {xTicks.map((iter) => {
            const x = scaleX(iter, minIter, maxIter);
            return (
              <text
                key={iter}
                x={x}
                y={PAD.top + INNER_H + 16}
                textAnchor="middle"
                fontSize={10}
                fill="var(--color-slate-400)"
              >
                {iter}
              </text>
            );
          })}

          {/* X axis label */}
          <text
            x={PAD.left + INNER_W / 2}
            y={H - 4}
            textAnchor="middle"
            fontSize={10}
            fill="var(--color-slate-400)"
          >
            Iteration
          </text>
        </svg>
      </div>

      {/* Hover tooltip */}
      {hoveredData != null ? (
        <div className="mt-3 flex flex-wrap gap-4 rounded-xl border border-slate-700/60 bg-slate-900/60 px-4 py-3">
          <span className="text-xs font-medium text-slate-400">
            Iteration {hoveredData.iter}
          </span>
          {series.map((s) => {
            if (!activeSeries.has(s.key)) return null;
            const color = SERIES_COLORS[s.key] ?? "var(--color-slate-400)";
            const val = (hoveredData as Record<string, number>)[s.key] ?? 0;
            return (
              <span key={s.key} className="flex items-center gap-1.5 text-xs">
                <span
                  className="inline-block h-2 w-2 rounded-full"
                  style={{ backgroundColor: color }}
                />
                <span className="text-slate-400">
                  {seriesLabel(s)}:
                </span>
                <span className="font-medium tabular-nums text-slate-200">
                  {val}
                </span>
              </span>
            );
          })}
        </div>
      ) : (
        <p className="mt-3 text-xs text-slate-400">
          Hover over the chart to inspect individual iterations. Click a legend
          item to toggle a series.
        </p>
      )}
    </section>
  );
}