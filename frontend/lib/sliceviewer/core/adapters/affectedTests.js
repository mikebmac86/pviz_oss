// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/affectedTests.js - the "affected-tests" slice as a Graph: which tests reach a changed file.
//
// The changed file is the centre. Every other file is on the shell of its distance along a call chain to the changed
// file (a test file that calls into it is 1 step away; a test that reaches it through another module is further),
// and test files that only import it are 1 step away. The slice holds rows of "test -> call chain -> changed symbol"
// and a list of test files that import the file.

import { SliceError, basename, clampStr, dirname, int, isObj } from "../util.js";
import { languageOf } from "./edgeList.js";
import { relation } from "./blastRadius.js";

const MAX_STR = 400;
const fileOf = (symbolId) => {
  const s = typeof symbolId === "string" ? symbolId : "";
  const i = s.indexOf("#");
  return clampStr(i >= 0 ? s.slice(0, i) : s, MAX_STR);
};

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

export function affectedTests(doc, limits) {
  const r = doc.result;
  must(isObj(r) && isObj(r.query), "The slice has no query section.");
  const queryFile = typeof r.query.file === "string" ? clampStr(r.query.file, MAX_STR) : "";
  const seeds = (Array.isArray(r.seeds) ? r.seeds : []).filter((s) => typeof s === "string");
  const changed = queryFile || fileOf(seeds[0]);
  must(changed, "The slice does not say which file changed.");
  const testFiles = new Set((Array.isArray(r.test_files) ? r.test_files : []).filter((s) => typeof s === "string"));
  const rows = (Array.isArray(r.tests) ? r.tests : []).filter((t) => isObj(t) && Array.isArray(t.chain));
  const importers = (Array.isArray(r.file_level_test_importers) ? r.file_level_test_importers : []).filter((t) => isObj(t) && typeof t.test_file === "string");
  must(rows.length + importers.length > 0, "No tests reach this file in the slice.");

  const nodes = [];
  const index = new Map();
  const testsIn = new Map(); // file -> names of the tests in it that reach the changed file
  const node = (id, depth) => {
    const file = clampStr(id, MAX_STR);
    if (index.has(file)) {
      const n = nodes[index.get(file)];
      n.depth = Math.min(n.depth, depth);
      return index.get(file);
    }
    must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} files.`);
    index.set(file, nodes.length);
    nodes.push({ id: file, label: basename(file) || file, file, dir: dirname(file), lang: languageOf(file), sloc: 0, loc: 0, weight: 0, scc: "", sccSize: 1, depth, side: null, twoWay: false, isTest: testFiles.has(file) });
    return nodes.length - 1;
  };
  const target = node(changed, 0);
  nodes[target].isTarget = true;

  const edges = [];
  const seen = new Set();
  const link = (s, t, reason) => {
    const key = `${s}>${t}`;
    if (s === t || seen.has(key)) return;
    seen.add(key);
    must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges.`);
    edges.push({ s, t, reason: clampStr(reason, 80), depth: 1 });
  };
  for (const row of rows) {
    const chain = row.chain;
    const idx = chain.map((c, j) => node(fileOf(isObj(c) ? c.node : ""), chain.length - 1 - j));
    for (let j = 0; j + 1 < chain.length; j++) link(idx[j], idx[j + 1], isObj(chain[j]) ? `${chain[j].hop || "call"}${chain[j].reason ? `: ${chain[j].reason}` : ""}` : "call");
    const tf = typeof row.test_file === "string" ? clampStr(row.test_file, MAX_STR) : fileOf(row.test);
    if (!testsIn.has(tf)) testsIn.set(tf, []);
    testsIn.get(tf).push(clampStr(typeof row.test === "string" ? row.test.slice(row.test.indexOf("#") + 1) : "", 120));
  }
  for (const imp of importers) {
    const t = node(imp.test_file, 1);
    link(t, index.has(clampStr(imp.imports_file, MAX_STR)) ? index.get(clampStr(imp.imports_file, MAX_STR)) : target, "imports");
  }
  nodes.forEach((n, i) => {
    n.tests = testsIn.get(n.file) || [];
    n.weight = n.tests.length;
    n.summary = `${n.lang} · ${i === target ? "the changed file" : n.isTest ? `a test file${n.tests.length ? `, ${n.tests.length} test${n.tests.length === 1 ? "" : "s"} reach the change` : ""}` : `on a call chain, ${n.depth} step${n.depth === 1 ? "" : "s"} from the change`}`;
  });
  const truncated = r.tests_truncated === true || r.test_files_truncated === true;
  const total = int(r.tests_total, rows.length);
  const labels = { 1: "test files that reach it directly" };
  return {
    kind: "affected-tests",
    title: `Tests that reach ${nodes[target].label}`,
    subtitle: `${nodes.filter((n) => n.isTest).length} test files${truncated ? `, ${rows.length} of ${total} tests listed` : ""} · a test is 1 step away when it calls or imports the file directly`,
    target,
    nodes,
    edges,
    meta: { truncationNote: `The slice lists ${rows.length} of ${total} tests, so a test file may have more tests than shown.`, defaults: { edges: "all" }, direction: "incoming", depth: Math.max(...nodes.map((n) => n.depth)), truncated, totalNodes: nodes.length, totalEdges: edges.length, skippedEdges: 0, twoSided: false, shellLabels: labels, hasCycles: false, testsTotal: total, testsListed: rows.length },
  };
}

export function testsCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const isTarget = i === graph.target;
  return {
    title: n.label,
    subtitle: n.id,
    path: n.file,
    badges: isTarget ? [{ text: "the changed file", tone: "target" }] : n.isTest ? [{ text: "test file", tone: "target" }] : [],
    facts: [
      { label: "Language", value: n.lang },
      ...(ctx.group ? [{ label: "Zone", value: ctx.group }] : []),
      { label: "Directory", value: n.dir || "(root)" },
      { label: "Role", value: isTarget ? "the changed file" : n.isTest ? "a test file" : `on a call chain, ${n.depth} step${n.depth === 1 ? "" : "s"} from the change` },
      ...(n.tests.length ? [{ label: "Tests reaching the change", value: `${n.tests.length}: ${n.tests.slice(0, 6).join(", ")}${n.tests.length > 6 ? `, and ${n.tests.length - 6} more` : ""}` }] : []),
    ],
    relations: [
      ...(out.length ? [{ title: "Calls or imports, on the way to the change", tone: "out", items: out }] : []),
      ...(inn.length ? [{ title: "Reached from", tone: "in", items: inn }] : []),
    ],
    notes: graph.meta.truncated && n.isTest ? [`The slice lists ${graph.meta.testsListed} of ${graph.meta.testsTotal} tests, so a file may have more tests than shown.`] : [],
  };
}
