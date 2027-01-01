// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/edgeList.js - the "edge-list" slice (the whole file graph) as a Graph: a repository map.
//
// The slice is indexed: node_ids[i] is a node, grouped_edges maps a source index to { reason: [destination indexes] }.
// It has no target, no depth and no sizes, so the geometry is chosen here:
//   - shells by how many files depend on a file (the centre holds the most depended-on files, the rim the leaves);
//   - dot size by that same number;
// and the zones (directory) come from the layout as for any slice. Names that are not files (external symbols such as
// java.lang.Override) are left out and counted.

import { SliceError, basename, clampStr, dirname, isObj } from "../util.js";
import { relation } from "./blastRadius.js";

const MAX_STR = 400;
const EXT = /\.(py|js|jsx|mjs|cjs|ts|tsx|go|rs|rb|java|kt|kts|scala|c|cc|cpp|cxx|h|hh|hpp|php|swift|cs|m|mm|sh|vue|svelte)$/i;
const LANG = { py: "python", js: "javascript", jsx: "javascript", mjs: "javascript", cjs: "javascript", ts: "typescript", tsx: "typescript", go: "go", rs: "rust", rb: "ruby", java: "java", kt: "kotlin", kts: "kotlin", scala: "scala", c: "c", cc: "cpp", cpp: "cpp", cxx: "cpp", h: "c/c++ header", hh: "c/c++ header", hpp: "c/c++ header", php: "php", swift: "swift", cs: "csharp", m: "objective-c", mm: "objective-c", sh: "shell", vue: "vue", svelte: "svelte" };

export const SHELL_LABELS = { 1: "hubs: the most depended-on files", 2: "in between", 3: "leaves: little or nothing depends on them" };

export function languageOf(path) {
  const m = /\.([A-Za-z0-9]+)$/.exec(path);
  return (m && LANG[m[1].toLowerCase()]) || "unknown";
}

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

export function edgeList(doc, limits) {
  const r = doc.result;
  must(isObj(r) && Array.isArray(r.node_ids) && isObj(r.grouped_edges), "The slice has no indexed edge list.");
  const ids = r.node_ids.map((x) => clampStr(typeof x === "string" ? x : String(x), MAX_STR));
  const sources = new Set(Object.keys(r.grouped_edges).map(Number));
  const internal = (i) => Number.isInteger(i) && i >= 0 && i < ids.length && (ids[i].includes("/") || sources.has(i) || EXT.test(ids[i]));

  // decode: source index -> { "reason|evidence|...": [destination indexes] }
  const raw = [];
  let dropped = 0;
  for (const [srcKey, groups] of Object.entries(r.grouped_edges)) {
    const s = Number(srcKey);
    if (!isObj(groups)) continue;
    for (const [reasonKey, dsts] of Object.entries(groups)) {
      if (!Array.isArray(dsts)) continue;
      for (const t of dsts) {
        if (s === t) continue;
        if (!internal(s) || !internal(t)) {
          dropped++;
          continue;
        }
        must(raw.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges, which is more than this viewer accepts.`);
        raw.push([s, t, clampStr(reasonKey.split("|")[0], 80)]);
      }
    }
  }
  const used = new Set();
  for (const [s, t] of raw) {
    used.add(s);
    used.add(t);
  }
  for (let i = 0; i < ids.length; i++) if (internal(i) && sources.has(i)) used.add(i); // a file with only external imports still counts
  const order = [...used].sort((a, b) => a - b);
  must(order.length > 0, "The edge list holds no files.");
  must(order.length <= limits.maxNodes, `The slice has more than ${limits.maxNodes} files, which is more than this viewer accepts.`);
  const index = new Map(order.map((orig, k) => [orig, k]));

  const edges = raw.map(([s, t, reason]) => ({ s: index.get(s), t: index.get(t), reason, depth: 1 }));
  const dependents = order.map(() => new Set());
  const dependencies = order.map(() => new Set());
  for (const e of edges) {
    dependents[e.t].add(e.s);
    dependencies[e.s].add(e.t);
  }

  // shells by how many files depend on the file: top 15% of the depended-on files are hubs, the next 35% in between
  const ranked = order.map((o, k) => k).filter((k) => dependents[k].size > 0).sort((a, b) => dependents[b].size - dependents[a].size || a - b);
  const hubs = Math.max(1, Math.ceil(ranked.length * 0.15));
  const middle = Math.ceil(ranked.length * 0.5);
  const shell = new Map(ranked.map((k, rank) => [k, rank < hubs ? 1 : rank < middle ? 2 : 3]));

  const nodes = order.map((orig, k) => {
    const id = ids[orig];
    const depth = shell.get(k) || 3;
    const inN = dependents[k].size;
    const outN = dependencies[k].size;
    return {
      id,
      label: basename(id) || id,
      file: id,
      dir: dirname(id),
      lang: languageOf(id),
      sloc: 0,
      loc: 0,
      weight: inN,
      scc: "",
      sccSize: 1,
      depth,
      side: null,
      twoWay: false,
      inN,
      outN,
      summary: `${languageOf(id)} · depended on by ${inN} file${inN === 1 ? "" : "s"} · depends on ${outN}`,
    };
  });

  return {
    kind: "map",
    title: "Repository map",
    subtitle: `${nodes.length} files, ${edges.length} dependencies · the centre holds the files most others depend on`,
    target: -1,
    nodes,
    edges,
    meta: { defaults: { edges: edges.length > 1500 ? "focus" : "all" }, direction: "map", depth: 3, truncated: false, totalNodes: nodes.length, totalEdges: edges.length, skippedEdges: dropped, twoSided: false, shellLabels: SHELL_LABELS, droppedExternal: dropped, hasCycles: false },
  };
}

export function mapCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const relations = [];
  if (out.length) relations.push({ title: "Depends on", tone: "out", items: out });
  if (inn.length) relations.push({ title: "Depended on by", tone: "in", items: inn });
  return {
    title: n.label,
    subtitle: n.id,
    path: n.file,
    badges: n.depth === 1 ? [{ text: "a hub", tone: "target" }] : [],
    facts: [
      { label: "Language", value: n.lang },
      ...(ctx.group ? [{ label: "Zone", value: ctx.group }] : []),
      { label: "Directory", value: n.dir || "(root)" },
      { label: "Role", value: SHELL_LABELS[n.depth] },
      { label: "Depended on by", value: `${n.inN} file${n.inN === 1 ? "" : "s"}` },
      { label: "Depends on", value: `${n.outN} file${n.outN === 1 ? "" : "s"}` },
    ],
    relations,
    notes: graph.meta.droppedExternal ? [`${graph.meta.droppedExternal} connections to names that are not files in the repository (external libraries) are not drawn.`] : [],
  };
}
