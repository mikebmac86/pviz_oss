// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/blastRadius.js - the "pviz.slice.blast_radius.v1" slice as a Graph.
//
// A blast-radius slice is a target file plus everything within `depth` steps of it, grouped in layers by distance
// (layer 0 is the target), with the edges between them. The slicer bounds it (max_nodes / max_edges) and says
// when it was cut short, so the viewer never receives more than a few hundred nodes by default.
//
// Graph (what every adapter returns; the layout and the renderer only know this shape):
//   { kind, title, subtitle, target: index | -1,
//     nodes: [{ id, label, file, dir, lang, sloc, loc, scc, sccSize, depth, side, twoWay }],
//            side: "in" (depends on the target, or on something that does), "out" (the target depends on it, or it
//            depends on something the target depends on) or null (the target; or a one-direction slice);
//            twoWay: true when the file has both roles and was placed by majority
//     edges: [{ s, t, reason, depth }]      // s and t are indexes into nodes; s depends on t
//     meta:  { direction, depth, truncated, totalNodes, totalEdges, skippedEdges, twoSided } }

import { SliceError, basename, clampStr, dirname, int, isObj } from "../util.js";

const MAX_STR = 400;
const MAX_LAYER = 50;

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

export function blastRadius(doc, limits) {
  const r = doc.result;
  must(isObj(r), "The slice has no result section.");
  must(isObj(r.layers), "The slice has no layers.");
  must(Array.isArray(r.edges), "The slice has no edge list.");

  const nodes = [];
  const index = new Map();
  for (const key of Object.keys(r.layers)) {
    const depth = Number(key);
    must(Number.isInteger(depth) && depth >= 0 && depth <= MAX_LAYER, `Layer "${clampStr(key, 20)}" is not a depth.`);
    const layer = r.layers[key];
    must(Array.isArray(layer), `Layer ${depth} is not a list.`);
    for (const n of layer) {
      if (!isObj(n) || typeof n.id !== "string" || index.has(n.id)) continue;
      must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes, which is more than this viewer accepts.`);
      const id = clampStr(n.id, MAX_STR);
      const file = clampStr(n.file, MAX_STR, id);
      index.set(n.id, nodes.length);
      nodes.push({
        id,
        label: clampStr(n.name, 120, basename(file)),
        file,
        dir: clampStr(n.directory, MAX_STR, dirname(file)),
        lang: clampStr(n.language, 40, "unknown") || "unknown",
        sloc: Math.max(0, int(n.sloc)),
        loc: Math.max(0, int(n.loc)),
        scc: clampStr(n.scc_id, MAX_STR),
        sccSize: Math.max(1, int(n.scc_size, 1)),
        depth,
        side: null,
        twoWay: false,
      });
    }
  }
  must(nodes.length > 0, "The slice holds no nodes.");

  const edges = [];
  let skipped = 0;
  for (const e of r.edges) {
    if (!isObj(e)) continue;
    const s = index.get(e.src);
    const t = index.get(e.dst);
    if (s === undefined || t === undefined) {
      skipped++;
      continue;
    }
    must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges, which is more than this viewer accepts.`);
    edges.push({ s, t, reason: clampStr(e.reason, 80), depth: Math.max(0, int(e.depth)) });
  }

  const tgt = isObj(r.target) ? r.target : {};
  let target = [tgt.resolved, isObj(tgt.node) ? tgt.node.id : undefined, tgt.input]
    .map((k) => (typeof k === "string" ? index.get(k) : undefined))
    .find((i) => i !== undefined);
  if (target === undefined) target = nodes.findIndex((n) => n.depth === 0);

  const p = isObj(doc.params) ? doc.params : {};
  const sum = isObj(r.summary) ? r.summary : {};
  const name = target >= 0 ? nodes[target].label : "slice";
  const direction = clampStr(p.direction, 20, "incoming");
  const twoSided = direction === "both" && target >= 0 ? assignSides(nodes, edges, target) : false;
  return {
    kind: "blast-radius",
    title: twoSided ? `Neighborhood of ${name}` : `Blast radius of ${name}`,
    subtitle: twoSided
      ? `Files that depend on it (left) and files it depends on (right), up to ${int(p.depth, 2)} steps`
      : `${direction === "incoming" ? "Files that depend on it" : direction === "outgoing" ? "Files it depends on" : "Both directions"}, up to ${int(p.depth, 2)} steps`,
    target,
    nodes,
    edges,
    meta: {
      direction,
      depth: int(p.depth, 2),
      truncated: sum.truncated === true,
      totalNodes: int(sum.reachable_nodes_total, nodes.length),
      totalEdges: int(sum.reachable_edges_total, edges.length),
      skippedEdges: skipped,
      twoSided,
    },
  };
}

/**
 * Which side of the target each file is on, for a both-directions slice. An edge s -> t means s depends on t.
 *   depth 1: a file that depends on the target is on the "in" side; one the target depends on is on the "out" side;
 *            a file that does both (mutual) goes to the side with more edges (a tie: "in") and is flagged twoWay;
 *   deeper:  by the majority side of its neighbours one step closer (a tie: "in"); flagged twoWay when they disagree.
 * Returns whether both sides are present (otherwise the slice is drawn as one-sided).
 */
export function assignSides(nodes, edges, target) {
  const toward = new Map(); // node -> [edges to the target, edges from the target]
  for (const e of edges) {
    if (e.t === target && e.s !== target) toward.set(e.s, [(toward.get(e.s)?.[0] || 0) + 1, toward.get(e.s)?.[1] || 0]);
    if (e.s === target && e.t !== target) toward.set(e.t, [toward.get(e.t)?.[0] || 0, (toward.get(e.t)?.[1] || 0) + 1]);
  }
  const byDepth = nodes.map((n, i) => i).filter((i) => nodes[i].depth > 0).sort((a, b) => nodes[a].depth - nodes[b].depth || a - b);
  const adj = nodes.map(() => []);
  for (const e of edges) {
    adj[e.s].push(e.t);
    adj[e.t].push(e.s);
  }
  for (const i of byDepth) {
    const n = nodes[i];
    let votesIn = 0;
    let votesOut = 0;
    if (n.depth === 1) {
      const [asDependent, asDependency] = toward.get(i) || [0, 0];
      votesIn = asDependent;
      votesOut = asDependency;
    } else {
      for (const j of adj[i]) {
        if (nodes[j].depth === n.depth - 1 && nodes[j].side) {
          if (nodes[j].side === "in") votesIn++;
          else votesOut++;
        }
      }
    }
    n.side = votesOut > votesIn ? "out" : "in";
    n.twoWay = votesIn > 0 && votesOut > 0;
  }
  return nodes.some((n) => n.side === "in") && nodes.some((n) => n.side === "out");
}

// ---- the info card --------------------------------------------------------------------------------------------
// A card is plain data: the viewer draws it the same way for every slice type, and each adapter decides what goes
// in it from what its own nodes and edges carry.
//   { title, subtitle, path, badges: [{ text, tone }], facts: [{ label, value }],
//     relations: [{ title, tone: "out" | "in", items: [{ index, label, note }] }], notes: [string] }

const humanize = (reason) => reason.replace(/[_:]+/g, " ").trim();

export function relation(graph, i, outgoing) {
  const byOther = new Map();
  for (const e of graph.edges) {
    const mine = outgoing ? e.s : e.t;
    if (mine !== i) continue;
    const other = outgoing ? e.t : e.s;
    if (!byOther.has(other)) byOther.set(other, new Set());
    if (e.reason) byOther.get(other).add(humanize(e.reason));
  }
  return [...byOther.entries()]
    .sort((a, b) => graph.nodes[a[0]].depth - graph.nodes[b[0]].depth || graph.nodes[a[0]].file.localeCompare(graph.nodes[b[0]].file))
    .map(([index, reasons]) => ({ index, label: graph.nodes[index].label, note: [...reasons].join(", ") }));
}

export function blastRadiusCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  const isTarget = i === graph.target;
  const badges = [];
  if (isTarget) badges.push({ text: "the target", tone: "target" });
  if (n.sccSize > 1) badges.push({ text: "in an import cycle", tone: "bad" });
  if (n.twoWay) badges.push({ text: "both ways", tone: "bad" });
  const facts = [
    { label: "Language", value: n.lang },
    ...(ctx.group ? [{ label: "Zone", value: ctx.group }] : []),
    { label: "Lines of code", value: `${n.sloc} code, ${Math.max(0, n.loc - n.sloc)} other (${n.loc} total)` },
    { label: "Directory", value: n.dir || "(root)" },
    { label: "Distance", value: isTarget ? "the target" : `${n.depth} step${n.depth === 1 ? "" : "s"} from the target` },
    ...(graph.meta.twoSided && !isTarget
      ? [{ label: "Side", value: `${n.side === "in" ? "depends on the target" : "the target depends on it"}${n.depth > 1 ? ` (through ${n.depth - 1} file${n.depth === 2 ? "" : "s"})` : ""}${n.twoWay ? "; also the other way round, placed by majority" : ""}` }]
      : []),
    { label: "Import cycle", value: n.sccSize > 1 ? `with ${n.sccSize - 1} other file${n.sccSize === 2 ? "" : "s"}` : "none" },
  ];
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const relations = [];
  if (out.length) relations.push({ title: "Depends on, in this slice", tone: "out", items: out });
  if (inn.length) relations.push({ title: "Depended on by, in this slice", tone: "in", items: inn });
  const notes = [];
  if (!out.length && !inn.length) notes.push("No connections to other files in this slice.");
  if (graph.meta.truncated) notes.push("This slice was cut short, so the file may have more connections than shown.");
  return { title: n.label, subtitle: n.id, path: n.file, badges, facts, relations, notes };
}
