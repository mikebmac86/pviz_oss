// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/symbolDetail.js - the "pviz.slice.symbol_detail.v1" slice as a Graph: one function or method and the
// code that calls it and the code it calls, one step out. This is the viewer's only function-level picture; every
// other slice is about files.
//
// The slice's `call_graph_edges` are the call links that touch the symbol the query matched: caller and callee
// symbols (`path#Owner.method`), a confidence, the reason the engine gave, and the lines of the call sites. Which end
// of a link is the matched symbol is said by `match_basis`. A name that several symbols share (a query for a bare
// name) matches all of them; they are then drawn together as the centre, and the slice's own warning is shown.
// The slice holds one step only, so there is no step control.

import { SliceError, clampStr, dirname, int, isObj, symbolFile, symbolName } from "../util.js";
import { languageOf } from "./edgeList.js";

const MAX_STR = 400;

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

const humanize = (s) => String(s || "").replace(/[_:]+/g, " ").trim();

export function symbolDetail(doc, limits) {
  const r = doc.result;
  must(isObj(r), "The slice has no result section.");
  must(Array.isArray(r.call_graph_edges), "The slice has no call links.");
  const rows = r.call_graph_edges.filter((e) => isObj(e) && typeof e.caller_symbol === "string" && typeof e.callee_symbol === "string");
  must(rows.length > 0, "The slice holds no call links for this symbol: it matched nothing, or nothing calls it and it calls nothing the engine could resolve.");

  // the matched symbol(s): the end of a link that `match_basis` names
  const targetIds = new Set();
  for (const e of rows) {
    const mb = isObj(e.match_basis) ? e.match_basis : {};
    if ("callee_symbol" in mb) targetIds.add(e.callee_symbol);
    if ("caller_symbol" in mb) targetIds.add(e.caller_symbol);
  }
  must(targetIds.size > 0, "The slice does not say which symbol the query matched.");

  const nodes = [];
  const index = new Map();
  const add = (id, language) => {
    if (index.has(id)) return index.get(id);
    must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes, which is more than this viewer accepts.`);
    const safe = clampStr(id, MAX_STR);
    const file = symbolFile(safe);
    index.set(id, nodes.length);
    nodes.push({
      id: safe,
      label: clampStr(symbolName(safe), 120),
      file,
      dir: dirname(file),
      lang: clampStr(language, 40) || languageOf(file),
      sloc: 0,
      loc: 0,
      weight: 1,
      scc: "",
      sccSize: 1,
      depth: targetIds.has(id) ? 0 : 1,
      side: null,
      twoWay: false,
      callsIn: 0,
      callsOut: 0,
      selfCalls: 0,
    });
    return nodes.length - 1;
  };

  const edges = [];
  const seen = new Set();
  for (const e of rows) {
    const s = add(e.caller_symbol, e.language);
    const t = add(e.callee_symbol, e.language);
    const key = `${s}>${t}`;
    if (s === t) {
      nodes[s].selfCalls += Math.max(1, int(e.call_site_count, 1)); // a recursive call is a fact about the symbol, not a line
      continue;
    }
    if (seen.has(key)) continue;
    must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges, which is more than this viewer accepts.`);
    seen.add(key);
    const conf = Number.isFinite(e.confidence) ? e.confidence : null;
    const sites = Math.max(1, int(e.call_site_count, 1));
    edges.push({
      s,
      t,
      reason: humanize(clampStr(e.reason, 80)),
      depth: 1,
      conf,
      sites,
      lines: Array.isArray(e.lines) ? e.lines.filter((x) => Number.isInteger(x)).slice(0, 12) : [],
      soft: conf !== null && conf < 0.7, // a guess: drawn dashed
    });
    nodes[s].callsOut += sites;
    nodes[t].callsIn += sites;
  }

  // which side of the symbol each neighbour is on: callers on the "in" side, callees on the "out" side
  const isTarget = (i) => nodes[i].depth === 0;
  const votes = nodes.map(() => [0, 0]); // [calls a target, called by a target]
  for (const e of edges) {
    if (isTarget(e.t) && !isTarget(e.s)) votes[e.s][0]++;
    if (isTarget(e.s) && !isTarget(e.t)) votes[e.t][1]++;
  }
  nodes.forEach((n, i) => {
    if (n.depth === 0) return;
    n.side = votes[i][1] > votes[i][0] ? "out" : "in";
    n.twoWay = votes[i][0] > 0 && votes[i][1] > 0;
    n.weight = n.callsIn + n.callsOut || 1;
    n.summary = `${n.side === "in" ? "calls" : "called by"} the symbol${n.twoWay ? " (and the other way round)" : ""} · ${n.lang}`;
  });
  const targets = nodes.map((n, i) => i).filter(isTarget);
  for (const i of targets) {
    nodes[i].weight = Math.max(4, nodes[i].callsIn + nodes[i].callsOut);
    nodes[i].summary = `the symbol · called from ${nodes[i].callsIn} call site${nodes[i].callsIn === 1 ? "" : "s"}, makes ${nodes[i].callsOut}`;
  }
  const twoSided = nodes.some((n) => n.side === "in") && nodes.some((n) => n.side === "out");
  const warnings = (Array.isArray(r.warnings) ? r.warnings : []).filter((w) => typeof w === "string").map((w) => clampStr(w, 400));
  const multi = targets.length > 1;
  const name = nodes[targets[0]].label;
  return {
    kind: "symbol-calls",
    title: multi ? `Symbols named like "${name.split(".").pop()}"` : `Calls around ${name}`,
    subtitle: multi ? `${targets.length} symbols matched the name: all are drawn in the centre` : "Who calls it (one side) and what it calls (the other), one step out",
    target: targets[0],
    nodes,
    edges,
    meta: {
      direction: "both",
      depth: 1,
      truncated: false,
      totalNodes: nodes.length,
      totalEdges: edges.length,
      skippedEdges: 0,
      twoSided,
      stepsUsed: false,
      hasCycles: false,
      notice: multi && warnings.length ? warnings[0] : undefined,
      layout: "calls",
      sideNames: { in: "calls it", out: "called by it", target: "the symbol" },
      sideCaptions: { in: "what calls it", out: "what it calls" },
      nodeNoun: "symbols",
      defaults: { colorBy: "group", groupBy: "file", edges: "all", labelAll: nodes.length <= 40 },
      multi,
    },
  };
}

// ---- the info card -----------------------------------------------------------------------------------------------------

export function symbolCard(graph, i) {
  const n = graph.nodes[i];
  const isTarget = n.depth === 0;
  const badges = [{ text: isTarget ? "the symbol" : n.side === "in" ? "calls it" : "called by it", tone: isTarget ? "target" : n.side === "in" ? "in" : "out" }];
  if (n.twoWay) badges.push({ text: "both ways", tone: "bad" });
  const facts = [
    { label: "File", value: n.file },
    { label: "Language", value: n.lang },
    { label: "Call sites into it", value: String(n.callsIn) },
    { label: "Call sites it makes here", value: String(n.callsOut) },
    ...(n.selfCalls ? [{ label: "Calls itself", value: `${n.selfCalls} call site${n.selfCalls === 1 ? "" : "s"} (recursion)` }] : []),
  ];
  const items = (outgoing) => {
    const by = [];
    for (const e of graph.edges) {
      if ((outgoing ? e.s : e.t) !== i) continue;
      const other = outgoing ? e.t : e.s;
      const bits = [e.reason];
      if (e.conf !== null) bits.push(`confidence ${e.conf}`);
      if (e.lines.length) bits.push(`line${e.lines.length === 1 ? "" : "s"} ${e.lines.join(", ")}`);
      by.push({ index: other, label: graph.nodes[other].label, note: bits.filter(Boolean).join(" · ") });
    }
    return by;
  };
  const relations = [];
  const out = items(true);
  const inn = items(false);
  if (out.length) relations.push({ title: "Calls", tone: "out", items: out });
  if (inn.length) relations.push({ title: "Called by", tone: "in", items: inn });
  const notes = ["This slice holds one step only: the links that touch the symbol. Calls between the neighbours are not in it."];
  if (graph.edges.some((e) => e.soft)) notes.push("Dashed links are guesses (confidence under 0.7): the engine could not prove the call.");
  if (graph.meta.notice) notes.push(graph.meta.notice);
  return { title: n.label, subtitle: n.id, path: n.file, badges, facts, relations, notes };
}
