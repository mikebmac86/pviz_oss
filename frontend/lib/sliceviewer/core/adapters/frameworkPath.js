// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/frameworkPath.js - the "pviz.slice.framework_path.v1" slice as a Graph: one entry point (a route, a
// command, a hook) followed through the code it runs.
//
// The slice names an entry and the framework registration behind it, the handler, the functions the handler reaches
// (each with the function that called it), what the request touches on the way (database tables, events, gRPC
// methods served, calls to other services or jobs) and the tests that reach the handler. The handler is the centre;
// what it reaches is drawn out from it in shells by call depth, and what leads to it (the route, the tests) sits on
// the other side, so the picture reads like a both-directions neighborhood.
//
// Several registrations can share one handler (two routes to one action): the slice then holds several `paths` with
// the same reach, and they are merged here into one picture with all the routes.
//
// What the slice does not carry is not invented: the handler's calls to names outside the repository are a count on
// the card (they are method names, not files), and a dependency section the slicer left empty draws nothing.

import { SliceError, clampStr, dirname, int, isObj, symbolFile, symbolName } from "../util.js";
import { languageOf } from "./edgeList.js";
import { relation } from "./blastRadius.js";

const MAX_STR = 400;
const MAX_TESTS = 60;

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

const humanize = (s) => String(s || "").replace(/[_:]+/g, " ").trim();

/** "http:POST:/add" -> "POST /add"; anything else is shown as it is. */
export function routeLabel(join) {
  const m = /^(?:http|https):([A-Z*]+):(.*)$/.exec(join || "");
  return m ? `${m[1]} ${m[2]}` : clampStr(join, 120);
}

export function frameworkPath(doc, limits) {
  const r = doc.result;
  must(isObj(r), "The slice has no result section.");
  must(r.found !== false, "The slicer did not find this entry point, so the slice is empty.");
  must(Array.isArray(r.paths) && r.paths.length > 0, "The slice holds no path.");

  const nodes = [];
  const index = new Map();
  const edges = [];
  const edgeSeen = new Set();
  const add = (n) => {
    if (index.has(n.id)) return index.get(n.id);
    must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes, which is more than this viewer accepts.`);
    const id = clampStr(n.id, MAX_STR);
    const file = clampStr(n.file, MAX_STR, symbolFile(id));
    index.set(n.id, nodes.length);
    nodes.push({
      id,
      label: clampStr(n.label, 120, symbolName(id)),
      file,
      dir: dirname(file),
      lang: languageOf(file),
      sloc: 0,
      loc: 0,
      weight: n.weight || 1,
      scc: "",
      sccSize: 1,
      depth: n.depth,
      side: n.side ?? null,
      twoWay: false,
      role: n.role,
      summary: clampStr(n.summary, 200),
      detail: n.detail || null,
    });
    return nodes.length - 1;
  };
  const link = (s, t, reason, depth) => {
    if (s === undefined || t === undefined || s === t) return;
    const key = `${s}>${t}`;
    if (edgeSeen.has(key)) return;
    must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges, which is more than this viewer accepts.`);
    edgeSeen.add(key);
    edges.push({ s, t, reason: clampStr(reason, 80), depth });
  };

  // ---- the handler and what it reaches (the same in every path of the slice) -------------------------------
  const first = r.paths[0];
  must(isObj(first) && isObj(first.handler) && typeof first.handler.symbol === "string", "The slice has no handler.");
  const handlerId = first.handler.symbol;
  const reach = isObj(first.reach) && Array.isArray(first.reach.nodes) ? first.reach.nodes : [];
  const depthOf = new Map();
  const handler = add({ id: handlerId, depth: 0, role: "handler", summary: "the handler: the code the framework runs for this entry" });
  depthOf.set(handlerId, 0);
  for (const n of reach) {
    if (!isObj(n) || typeof n.symbol !== "string" || n.symbol === handlerId) continue;
    const d = Math.max(1, int(n.depth, 1));
    depthOf.set(n.symbol, d);
    add({ id: n.symbol, depth: d, side: "out", role: "function it reaches", summary: `called ${d} step${d === 1 ? "" : "s"} from the handler` });
  }
  for (const n of reach) {
    if (!isObj(n) || typeof n.symbol !== "string" || typeof n.from !== "string") continue;
    link(index.get(n.from), index.get(n.symbol), humanize(n.reason), Math.max(1, int(n.depth, 1)));
  }

  // ---- the entries that lead to it ----------------------------------------------------------------------------------
  const entries = [];
  const labelOf = (p) => {
    const reg = p.registration;
    const route = isObj(reg.route) ? reg.route : null;
    return route?.join ? routeLabel(route.join) : `${humanize(reg.kind).toLowerCase()} (${clampStr(reg.framework, 40, "framework")})`;
  };
  // in a fixed order (by route), so the same slice is always the same picture
  const registered = r.paths.filter((p) => isObj(p) && isObj(p.registration)).map((p) => [labelOf(p), p]).sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : 0));
  for (const [label, p] of registered) {
    const reg = p.registration;
    const site = isObj(reg.site) ? reg.site : {};
    const entry = {
      label,
      kind: clampStr(reg.kind, 40),
      framework: clampStr(reg.framework, 40),
      mechanism: clampStr(reg.mechanism, 40),
      file: clampStr(site.file, MAX_STR, symbolFile(handlerId)),
      line: int(site.line, 0),
      how: isObj(p.entry) ? clampStr(p.entry.note || humanize(p.entry.kind), 200) : "",
      status: clampStr(reg.status, 20),
    };
    entries.push(entry);
    const at = add({
      id: `entry:${label}|${entry.kind}`,
      label,
      file: entry.file,
      depth: 1,
      side: "in",
      role: "route or entry point",
      summary: `${entry.kind ? humanize(entry.kind).toLowerCase() : "entry"} registered in ${entry.file}${entry.line ? `:${entry.line}` : ""}`,
      detail: entry,
    });
    link(at, handler, "the framework calls the handler", 1);
  }

  // ---- what the request touches ---------------------------------------------------------------------------------------
  const dep = isObj(first.dependencies) ? first.dependencies : {};
  const list = (k) => (Array.isArray(dep[k]) ? dep[k].filter(isObj) : []);
  const at = (symbol) => (typeof symbol === "string" && index.has(symbol) ? index.get(symbol) : handler);
  const below = (symbol) => Math.min(99, (depthOf.get(symbol) ?? 0) + 1);

  for (const e of list("persistence")) {
    if (typeof e.entity !== "string") continue;
    // the functions of the reach that touch the entity (the slice lists them as `via`): the nearest to the handler, up to 3
    const touching = (Array.isArray(e.via) ? e.via : []).filter((v) => typeof v === "string" && depthOf.has(v)).sort((a, b) => depthOf.get(a) - depthOf.get(b) || (a < b ? -1 : 1)).slice(0, 3);
    const via = touching[0] ?? handlerId;
    const table = clampStr(e.table, 120);
    const name = symbolName(e.entity);
    const id = add({
      id: e.entity,
      label: table ? `${table} (table)` : name,
      depth: below(via),
      side: "out",
      role: "database table",
      summary: `${clampStr(e.kind, 40, "entity")} ${name}${table ? `, table ${table}` : ""}`,
      detail: { table, entity: name, framework: clampStr(e.framework, 40), basis: Array.isArray(e.basis) ? e.basis.map((b) => clampStr(b, 40)) : [] },
    });
    for (const v of touching.length ? touching : [handlerId]) link(at(v), id, "reads or writes", below(v));
  }

  for (const e of list("events_published")) {
    if (typeof e.key !== "string") continue;
    const publisher = typeof e.publisher === "string" ? e.publisher : handlerId;
    const ev = add({ id: e.key, label: symbolName(e.key), depth: below(publisher), side: "out", role: "event", summary: `event published by ${symbolName(publisher)}`, detail: { framework: clampStr(e.framework, 40) } });
    link(at(publisher), ev, "publishes", below(publisher));
    for (const sub of Array.isArray(e.subscribers) ? e.subscribers : []) {
      if (typeof sub !== "string") continue;
      // the slice names a subscriber by its registration, `fw:<framework>:<KIND>:<file>#<Class>:<Mechanism>#<n>`: the class it is in
      const sym = sub.replace(/^fw:[^:]+:[A-Z_]+:/, "").replace(/:[A-Za-z_]+#\d+$/, "");
      const sid = add({ id: sym, depth: Math.min(99, below(publisher) + 1), side: "out", role: "event subscriber", summary: "runs when the event is published" });
      nodes[sid].role = "event subscriber";
      nodes[sid].summary = "runs when the event is published";
      link(ev, sid, "delivered to", below(publisher) + 1);
    }
  }

  for (const e of list("rpc_served")) {
    if (typeof e.idl_method !== "string") continue;
    const impl = typeof e.implementation === "string" ? e.implementation : handlerId;
    const rpc = add({ id: e.idl_method, label: symbolName(e.idl_method), depth: below(impl), side: "in", role: "gRPC method served", summary: `served by ${symbolName(impl)}`, detail: { framework: clampStr(e.framework, 40) } });
    link(rpc, at(impl), "is served by", below(impl));
  }

  for (const e of list("outgoing_runtime_calls")) {
    if (typeof e.key !== "string") continue;
    const caller = typeof e.caller === "string" ? e.caller : handlerId;
    const resolved = typeof e.handler === "string" && e.status === "EXACT";
    const id = add({
      id: `call:${e.key}`,
      label: clampStr(e.key.replace(/^(http|job):/, ""), 90),
      file: resolved ? symbolFile(e.handler) : symbolFile(caller),
      depth: below(caller),
      side: "out",
      role: "call to another service or job",
      summary: `${clampStr(e.channel, 20, "call")} call, ${resolved ? "the receiving code is in this repository" : "the receiving code is not found"}`,
      detail: { channel: clampStr(e.channel, 20), status: clampStr(e.status, 20), keyStatus: clampStr(e.key_status, 20), reason: humanize(e.reason), handler: resolved ? e.handler : "" },
    });
    link(at(caller), id, `${clampStr(e.channel, 20, "call")} call`, below(caller));
    if (resolved) {
      const h = add({ id: e.handler, depth: below(caller) + 1, side: "out", role: "function it reaches", summary: "receives the call (found in this repository)" });
      link(id, h, "handled by", below(caller) + 1);
    }
  }

  // ---- the tests that reach the handler --------------------------------------------------------------------------------
  const tests = isObj(first.affected_tests) && Array.isArray(first.affected_tests.reach_tests) ? first.affected_tests.reach_tests.filter(isObj) : [];
  let testsShown = 0;
  for (const t of tests) {
    if (testsShown >= MAX_TESTS || typeof t.test !== "string") continue;
    testsShown++;
    const tid = add({
      id: t.test,
      label: symbolName(t.test) === "<file>" ? symbolFile(t.test).split("/").pop() : symbolName(t.test),
      file: clampStr(t.test_file, MAX_STR, symbolFile(t.test)),
      depth: 1,
      side: "in",
      role: "test that reaches it",
      summary: `a test that reaches ${typeof t.seed === "string" ? symbolName(t.seed) : "the handler"} by ${humanize(t.basis) || "calls"}`,
      detail: { chain: Array.isArray(t.chain) ? t.chain.filter(isObj).slice(0, 8).map((c) => ({ node: clampStr(c.node, MAX_STR), hop: humanize(c.hop) })) : [] },
    });
    nodes[tid].isTest = true;
    link(tid, at(typeof t.seed === "string" ? t.seed : handlerId), humanize(t.basis) || "calls", 1);
  }

  const totals = {
    tests: int(isObj(first.affected_tests) ? first.affected_tests.reach_tests_total : 0, tests.length),
    external: int(dep.external_calls_total, 0),
    incomplete: int(dep.incomplete_call_sites_total, 0),
  };
  const externalTop = isObj(dep.external_calls) ? Object.entries(dep.external_calls).filter(([, v]) => Number.isFinite(v)).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([k, v]) => `${clampStr(k, 40)} ×${v}`) : [];
  nodes[handler].detail = {
    entries,
    external: totals.external,
    externalTop,
    incomplete: isObj(dep.incomplete_call_sites) ? Object.fromEntries(Object.entries(dep.incomplete_call_sites).filter(([, v]) => Number.isFinite(v)).map(([k, v]) => [clampStr(k, 20), v])) : {},
    testsTotal: totals.tests,
  };

  const twoSided = nodes.some((n) => n.side === "in") && nodes.some((n) => n.side === "out");
  const name = nodes[handler].label;
  const truncated = isObj(first.reach) && first.reach.nodes_truncated === true;
  return {
    kind: "route-path",
    title: `Path through ${name}`,
    subtitle: entries.length === 1 ? `${entries[0].label}: what it reaches and the tests that reach it` : `${entries.length} entries lead to it (${entries.map((e) => e.label).slice(0, 3).join(", ")}${entries.length > 3 ? ", …" : ""})`,
    target: handler,
    nodes,
    edges,
    meta: {
      direction: "both",
      depth: Math.max(1, ...nodes.map((n) => n.depth)),
      truncated,
      truncationNote: truncated ? `The slicer cut the reach short: showing ${reach.length} of ${int(first.reach.nodes_total, reach.length)} functions.` : undefined,
      totalNodes: int(isObj(first.reach) ? first.reach.nodes_total : 0, nodes.length),
      totalEdges: edges.length,
      skippedEdges: 0,
      twoSided,
      hasRoles: true,
      hasCycles: false,
      defaults: { colorBy: "role", edges: "all" },
      sideNames: { in: "leads to the handler", out: "the handler reaches it", target: "the handler" },
      sideCaptions: { in: "routes and tests that lead to it", out: "what it reaches" },
      nodeNoun: "nodes",
      testsShown,
      testsTotal: totals.tests,
    },
  };
}

// ---- the info card -----------------------------------------------------------------------------------------------------

export function pathCardFor(graph, i) {
  const n = graph.nodes[i];
  const isHandler = i === graph.target;
  const badges = [{ text: n.role, tone: isHandler ? "target" : n.role === "test that reaches it" ? "in" : "out" }];
  const facts = [];
  if (n.role === "route or entry point" && n.detail) {
    const d = n.detail;
    facts.push({ label: "Kind", value: `${humanize(d.kind).toLowerCase()}${d.framework ? ` (${d.framework})` : ""}` });
    facts.push({ label: "Registered in", value: `${d.file}${d.line ? `:${d.line}` : ""}` });
    if (d.how) facts.push({ label: "How it is reached", value: d.how });
  } else if (n.role === "database table" && n.detail) {
    if (n.detail.table) facts.push({ label: "Table", value: n.detail.table });
    facts.push({ label: "Entity", value: n.detail.entity });
    if (n.detail.framework) facts.push({ label: "Framework", value: humanize(n.detail.framework) });
  } else if (n.role === "call to another service or job" && n.detail) {
    facts.push({ label: "Channel", value: n.detail.channel || "unknown" });
    facts.push({ label: "Receiver", value: n.detail.handler ? n.detail.handler : `not found in this repository (${n.detail.reason || n.detail.status.toLowerCase()})` });
  } else if (n.role === "test that reaches it" && n.detail?.chain?.length) {
    facts.push({ label: "File", value: n.file });
    facts.push({ label: "Reaches it through", value: n.detail.chain.map((c) => symbolName(c.node)).join(" → ") });
  } else {
    facts.push({ label: "Language", value: n.lang });
    facts.push({ label: "File", value: n.file });
    if (n.depth > 0 && n.side === "out") facts.push({ label: "Distance", value: `${n.depth} step${n.depth === 1 ? "" : "s"} from the handler` });
  }
  const notes = [];
  if (isHandler && n.detail) {
    const d = n.detail;
    if (d.entries.length > 1) facts.push({ label: "Reached by", value: d.entries.map((e) => e.label).join(", ") });
    else if (d.entries.length === 1) facts.push({ label: "Reached by", value: d.entries[0].label });
    facts.push({ label: "Calls outside the repository", value: d.external ? `${d.external}${d.externalTop.length ? ` (most often: ${d.externalTop.join(", ")})` : ""}` : "none found" });
    const inc = Object.entries(d.incomplete).map(([k, v]) => `${v} ${k.toLowerCase()}`);
    if (inc.length) facts.push({ label: "Calls not fully resolved", value: inc.join(", ") });
    facts.push({ label: "Tests that reach it", value: graph.meta.testsTotal > graph.meta.testsShown ? `${graph.meta.testsTotal} (${graph.meta.testsShown} shown)` : String(graph.meta.testsTotal) });
    notes.push("Names outside the repository (where, map, first…) are method names, not files, so they are counted here and not drawn.");
  }
  if (graph.meta.truncated) notes.push("The slicer cut this slice short, so the handler may reach more than is shown.");
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const relations = [];
  if (out.length) relations.push({ title: isHandler ? "Reaches" : "Leads to", tone: "out", items: out });
  if (inn.length) relations.push({ title: isHandler ? "Reached from" : "Comes from", tone: "in", items: inn });
  return { title: n.label, subtitle: n.id, path: n.file, badges, facts, relations, notes };
}
