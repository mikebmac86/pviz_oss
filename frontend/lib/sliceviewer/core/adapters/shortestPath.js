// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/shortestPath.js - the "shortest-path" slice as a Graph: how one file reaches another.
//
// The slice lists the shortest dependency paths between two files (usually one, up to a few). The graph is their union.
// meta.layout = "line": the path runs left to right, the source at one end and the destination at the other, every
// file at the position of its step number (files of the same step sit on a small ring around the axis).

import { SliceError, basename, clampStr, dirname, int, isObj } from "../util.js";
import { languageOf } from "./edgeList.js";
import { relation } from "./blastRadius.js";

const MAX_STR = 400;

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

export function shortestPath(doc, limits) {
  const r = doc.result;
  must(isObj(r) && isObj(r.summary), "The slice has no summary.");
  must(Array.isArray(r.paths), "The slice has no paths.");
  must(r.summary.path_found !== false && r.paths.length > 0, "This slice found no path between the two files, so there is nothing to draw.");

  const nodes = [];
  const index = new Map();
  const add = (id, depth) => {
    if (typeof id !== "string") return -1;
    if (index.has(id)) {
      nodes[index.get(id)].depth = Math.min(nodes[index.get(id)].depth, depth);
      return index.get(id);
    }
    must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} files, which is more than this viewer accepts.`);
    const file = clampStr(id, MAX_STR);
    index.set(id, nodes.length);
    nodes.push({ id: file, label: basename(file) || file, file, dir: dirname(file), lang: languageOf(file), sloc: 0, loc: 0, weight: 0, scc: "", sccSize: 1, depth, side: null, twoWay: false });
    return nodes.length - 1;
  };

  const edges = [];
  const seen = new Set();
  for (const p of r.paths) {
    must(isObj(p) && Array.isArray(p.nodes), "A path is malformed.");
    p.nodes.forEach((id, k) => add(id, k));
    for (const step of Array.isArray(p.steps) ? p.steps : []) {
      if (!isObj(step) || !isObj(step.edge)) continue;
      const s = index.get(step.edge.src);
      const t = index.get(step.edge.dst);
      if (s === undefined || t === undefined || seen.has(`${s}>${t}`)) continue;
      seen.add(`${s}>${t}`);
      const ev = Array.isArray(step.evidence) && isObj(step.evidence[0]) ? step.evidence[0] : {};
      must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges.`);
      edges.push({ s, t, reason: clampStr(ev.reason || ev.kind, 80), depth: 1 });
    }
  }
  const from = nodes[index.get(r.summary.source)] ?? nodes[0];
  const to = nodes[index.get(r.summary.target)] ?? nodes[nodes.length - 1];
  const length = int(r.summary.length, Math.max(...nodes.map((n) => n.depth)));
  const labels = Object.fromEntries(nodes.map((n) => n.depth).filter((d) => d > 0).map((d) => [d, d === length ? "the destination" : `step ${d}`]));
  nodes.forEach((n) => {
    n.summary = `${n.lang} · ${n.depth === 0 ? "the start" : n.depth === length ? "the end of the path" : `step ${n.depth} of ${length}`}`;
  });

  return {
    kind: "shortest-path",
    title: `How ${from.label} reaches ${to.label}`,
    subtitle: `Shortest dependency path: ${length} step${length === 1 ? "" : "s"}, ${r.paths.length} path${r.paths.length === 1 ? "" : "s"}${r.summary.more_shortest_paths_may_exist ? " shown (more exist)" : ""}`,
    target: nodes.indexOf(from),
    nodes,
    edges,
    meta: { truncationNote: "Other shortest paths of the same length exist; only some are shown.", layout: "line", defaults: { colorBy: "depth", nodeScale: 2.6, edgeBoldness: 2.8, halos: false, groupLabels: false, labelAll: true, edges: "all" }, direction: clampStr(r.summary.direction, 20, "forward"), depth: length, truncated: r.summary.more_shortest_paths_may_exist === true, totalNodes: nodes.length, totalEdges: edges.length, skippedEdges: 0, twoSided: false, shellLabels: labels, length, hasCycles: false },
  };
}

export function pathCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const last = n.depth === graph.meta.length;
  return {
    title: n.label,
    subtitle: n.id,
    path: n.file,
    badges: n.depth === 0 ? [{ text: "the start", tone: "target" }] : last ? [{ text: "the destination", tone: "target" }] : [],
    facts: [
      { label: "Language", value: n.lang },
      ...(ctx.group ? [{ label: "Zone", value: ctx.group }] : []),
      { label: "Directory", value: n.dir || "(root)" },
      { label: "Position", value: n.depth === 0 ? "where the path starts" : last ? `the end, ${n.depth} steps from the start` : `step ${n.depth} of ${graph.meta.length}` },
    ],
    relations: [
      ...(out.length ? [{ title: "Depends on, on the path", tone: "out", items: out }] : []),
      ...(inn.length ? [{ title: "Depended on by, on the path", tone: "in", items: inn }] : []),
    ],
    notes: graph.meta.truncated ? ["Other shortest paths of the same length exist; only some are shown."] : [],
  };
}
