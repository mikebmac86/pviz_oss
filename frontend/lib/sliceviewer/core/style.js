// SPDX-License-Identifier: AGPL-3.0-only
// core/style.js - how nodes look: radius and colour. Pure; the renderer and the legend both use it.

import { hash32 } from "./util.js";

/** World-space radius of each node. `sizeBy`: "sloc" (bigger file, bigger dot) or "uniform". */
export function nodeRadii(graph, sizeBy = "sloc") {
  const r = new Float32Array(graph.nodes.length);
  graph.nodes.forEach((n, i) => {
    const w = n.sloc > 0 ? Math.sqrt(n.sloc) * 0.2 : Math.sqrt(n.weight || 0) * 0.9; // lines of code, else number of dependents
    r[i] = sizeBy === "uniform" ? 4.5 : 2.2 + Math.min(7, w);
  });
  if (graph.target >= 0) r[graph.target] = Math.max(r[graph.target], 9);
  return r;
}

export const COLOR_MODES = ["group", "side", "language", "directory", "cycle", "depth", "role", "overlay"];

/** What a node is, for slices whose nodes are of different kinds (`node.role`, set by the adapter). */
export const ROLE_COLORS = {
  "duplicate group: code block": "#38bdf8",
  "duplicate group: whole function or class": "#fbbf24",
  "duplicate group: boilerplate": "#fb7185",
  "file holding copies": "#94a3b8",
  "package": "#fbbf24",
  "file importing packages": "#94a3b8",
  // a route or an entry point followed through the code (framework path)
  "handler": "#fbbf24",
  "function it reaches": "#38bdf8",
  "route or entry point": "#34d399",
  "test that reaches it": "#94a3b8",
  "database table": "#a78bfa",
  "event": "#f472b6",
  "event subscriber": "#fb923c",
  "gRPC method served": "#2dd4bf",
  "call to another service or job": "#f87171",
};

/** A stable, well-spread colour for a name (same name, same colour, in every slice). */
export function hashColor(name) {
  const hue = (hash32(name) * 137.508) % 360;
  return `hsl(${hue.toFixed(0)} 70% 60%)`;
}

/** The colour of zone number `gi`: golden-angle steps of hue, so any two zones are well separated. */
export function zoneColor(gi) {
  return `hsl(${((gi * 137.508) % 360).toFixed(0)} 70% 60%)`;
}

const DEPTH_COLORS = ["#fbbf24", "#34d399", "#38bdf8", "#a78bfa", "#f472b6", "#fb923c"];

/**
 * Colour of every node, plus the legend entries [{label, color}] for the mode.
 * "group" colours a node with its zone's colour (the same colour as the zone's circle); it needs `zones`, the
 * layout's { groups, groupOf }.
 */
export function nodeColors(graph, mode = "language", zones = null) {
  const colors = new Array(graph.nodes.length);
  const legend = new Map();
  graph.nodes.forEach((n, i) => {
    let key;
    let color;
    let hub = false;
    if (mode === "group" && zones && zones.groups.length && n.isGroup && n.role) {
      // a duplicate group is not in any directory: its colour is its own category, not a zone
      key = n.role;
      color = ROLE_COLORS[key] || hashColor(key);
      hub = true;
    } else if (mode === "group" && zones && zones.groups.length) {
      const g = zones.groups[zones.groupOf[i]];
      key = g.label;
      color = zoneColor(zones.groupOf[i]);
    } else if (mode === "side" && graph.meta?.twoSided) {
      const names = graph.meta.sideNames || { target: "the target", in: "depends on the target", out: "the target depends on it" };
      key = n.depth === 0 ? names.target : n.side === "in" ? names.in : names.out;
      color = n.depth === 0 ? "#fbbf24" : n.side === "in" ? "#34d399" : "#38bdf8";
    } else if (mode === "overlay") {
      key = n.ovl?.label || "(no overlay on this slice)";
      color = n.ovl?.color || "#334155";
    } else if (mode === "role") {
      key = n.role || "(no role in this slice)";
      color = ROLE_COLORS[key] || hashColor(key);
    } else if (mode === "directory") {
      key = n.dir || "(root)";
      color = hashColor(key);
    } else if (mode === "cycle") {
      key = n.sccSize > 1 ? "in an import cycle" : "not in a cycle";
      color = n.sccSize > 1 ? "#f87171" : "#64748b";
    } else if (mode === "depth") {
      key = n.depth === 0 ? "target" : `${n.depth} step${n.depth === 1 ? "" : "s"} away`;
      color = DEPTH_COLORS[Math.min(n.depth, DEPTH_COLORS.length - 1)];
    } else {
      key = n.lang;
      color = hashColor(key);
    }
    colors[i] = color;
    if (zones?.hidden && zones.hidden[i]) return; // taken out of the picture: not counted in the legend
    if (!legend.has(key)) legend.set(key, { label: key, color, count: 0, hub });
    legend.get(key).count++;
  });
  // the categories of hubs first (they are a different kind of thing from the zones listed below them)
  const entries = [...legend.values()].sort((a, b) => Number(b.hub) - Number(a.hub) || b.count - a.count);
  return { colors, legend: entries };
}
