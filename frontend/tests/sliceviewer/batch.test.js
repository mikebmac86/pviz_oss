// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// The 3D slice viewer (lib/sliceviewer), ported from the prototype's node:test suite. It reads the same samples the site serves.
// The second batch of slice types: cycles on the repository map, framework path, symbol detail, and the two overlays
// (unused code, changes). Every check reads the real sample files the slicer wrote and compares the viewer's reading with
// the slice itself, not with a number typed into the test.

import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "vitest";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { buildCard } from "@/lib/sliceviewer/core/cards.js";
import { GROUP_MODES, groupNodes } from "@/lib/sliceviewer/core/group.js";
import { computeLayers } from "@/lib/sliceviewer/core/layers.js";
import { layout } from "@/lib/sliceviewer/core/layout.js";
import { applyOverlay } from "@/lib/sliceviewer/core/overlays.js";
import { SliceError, parseDocument, parseSlice } from "@/lib/sliceviewer/core/slice.js";
import { nodeColors } from "@/lib/sliceviewer/core/style.js";
import { createRenderer } from "@/lib/sliceviewer/render/canvas.js";
import { keyRows } from "@/lib/sliceviewer/ui/key.js";

const samples = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "public", "samples", "slice-viewer");
const text = (f) => readFileSync(join(samples, f), "utf8");
const raw = (f) => JSON.parse(text(f));
const graphOf = (f) => parseSlice(text(f));
const overlayOf = (f) => {
  const out = parseDocument(text(f));
  assert.ok(out.overlay, `${f} is an overlay`);
  return out.overlay;
};
const files = () => readdirSync(samples);

/** Strongly connected components (iterative Tarjan) over the pairs a slice says count: the test's own check of the slice. */
function components(n, pairs) {
  const adj = Array.from({ length: n }, () => []);
  for (const [s, t] of pairs) adj[s].push(t);
  const idx = new Array(n).fill(-1);
  const low = new Array(n).fill(0);
  const on = new Array(n).fill(false);
  const stack = [];
  const out = [];
  let c = 0;
  for (let s = 0; s < n; s++) {
    if (idx[s] >= 0) continue;
    const work = [[s, 0]];
    idx[s] = low[s] = c++;
    stack.push(s);
    on[s] = true;
    while (work.length) {
      const [v, k] = work[work.length - 1];
      if (k < adj[v].length) {
        work[work.length - 1][1]++;
        const w = adj[v][k];
        if (idx[w] < 0) {
          idx[w] = low[w] = c++;
          stack.push(w);
          on[w] = true;
          work.push([w, 0]);
        } else if (on[w]) low[v] = Math.min(low[v], idx[w]);
      } else {
        work.pop();
        if (work.length) low[work[work.length - 1][0]] = Math.min(low[work[work.length - 1][0]], low[v]);
        if (low[v] === idx[v]) {
          const comp = [];
          let w;
          do {
            w = stack.pop();
            on[w] = false;
            comp.push(w);
          } while (w !== v);
          if (comp.length > 1) out.push(comp.sort((a, b) => a - b));
        }
      }
    }
  }
  return out.sort((a, b) => b.length - a.length || a[0] - b[0]);
}

const maps = () => files().filter((f) => f.endsWith("-map.json"));

// ---- cycles -------------------------------------------------------------------------------------------------------------

test("cycles: the viewer reads the slicer's own components, and they are what the links that count give", () => {
  for (const f of maps()) {
    const doc = raw(f);
    const g = graphOf(f);
    const c = g.meta.cycles;
    assert.ok(c, `${f} carries the cycle block`);
    // membership is the slice's: same files, same sizes, largest first
    const ids = doc.result.node_ids;
    const fromSlice = doc.result.cycles.components.map((row) => row[2].map((i) => ids[i]).sort());
    const fromViewer = c.components.map((comp) => comp.members.map((m) => g.nodes[m].id).sort());
    assert.deepEqual(
      fromViewer.map((x) => x.join("|")).sort(),
      fromSlice.map((x) => x.join("|")).sort(),
      `${f}: same components`,
    );
    assert.deepEqual(c.components.map((x) => x.size), c.components.map((x) => x.size).slice().sort((a, b) => b - a), `${f}: largest first`);
    // and rebuilding them from the links that count (everything not marked soft) gives the same components
    const counting = g.edges.filter((e) => !e.soft).map((e) => [e.s, e.t]);
    const rebuilt = components(g.nodes.length, counting).map((x) => x.map((i) => g.nodes[i].id).sort().join("|")).sort();
    assert.deepEqual(rebuilt, fromViewer.map((x) => x.join("|")).sort(), `${f}: links that count give the slicer's cycles`);
  }
});

test("cycles: tokio's loop is 307 files and 184 of its links do not count (module declarations), as the slicer says", () => {
  const g = graphOf("tokio-map.json");
  assert.equal(g.meta.cycles.components[0].size, 307);
  const soft = g.edges.filter((e) => e.soft);
  assert.ok(soft.length > 0 && soft.every((e) => e.notCycle === "non_structural"));
  const pairs = new Set(soft.map((e) => `${e.s}>${e.t}`));
  assert.equal(pairs.size, doc184("tokio-map.json"));
  // computing it from every link would find a bigger loop: that is why the viewer does not
  const all = components(g.nodes.length, g.edges.map((e) => [e.s, e.t]));
  assert.ok(all[0].length > 307, "the plain links overcount the loop");
});
function doc184(f) {
  const t = raw(f).result.cycles.not_cycle_links;
  return Object.values(t).reduce((a, by) => a + Object.values(by).reduce((b, dsts) => b + dsts.length, 0), 0);
}

test("cycles: a map offers the Cycles view when it has a loop, says so when the slice has no cycle block, and is quiet when there is none", () => {
  const flask = graphOf("flask-map.json");
  assert.deepEqual(flask.meta.views.map((v) => v.id), ["map", "layers", "cycles"]);
  assert.equal(flask.meta.notice, undefined);
  // a map made before the slicer recorded cycles: no view, and it says why (it never estimates)
  const old = raw("flask-map.json");
  delete old.result.cycles;
  const g = parseSlice(JSON.stringify(old));
  assert.deepEqual(g.meta.views.map((v) => v.id), ["map", "layers"], "the top-down view needs only the links");
  assert.match(g.meta.notice, /no cycle information/);
  assert.equal(g.meta.cycles, undefined);
  assert.ok(g.edges.every((e) => !e.soft));
  // a map with no loop at all: nothing to offer, nothing to apologise for
  const none = raw("flask-map.json");
  none.result.cycles = { basis: "x", components: [], not_cycle_links: { test_only: {}, non_structural: {} } };
  const h = parseSlice(JSON.stringify(none));
  assert.deepEqual(h.meta.views.map((v) => v.id), ["map", "layers"]);
  assert.equal(h.meta.notice, undefined);
  assert.equal(layout(h, { view: "cycles" }).kind, "sphere", "asking for the view where there is no loop gives the ordinary map");
});

test("cycles: the layout puts the chosen loop on the first shell, everything else faint on the second, and draws only links inside the loop", () => {
  for (const f of maps().filter((x) => graphOf(x).meta.cycles.components.length)) {
    const g = graphOf(f);
    for (const component of [0, g.meta.cycles.components.length - 1, 99]) {
      const L = layout(g, { view: "cycles", component });
      assert.equal(L.kind, "cycles");
      assert.ok(Array.from(L.positions).every(Number.isFinite), f);
      const comp = g.meta.cycles.components[Math.min(component, g.meta.cycles.components.length - 1)];
      assert.equal(L.component, Math.min(component, g.meta.cycles.components.length - 1), "an index past the end is the last loop");
      const inLoop = new Set(comp.members);
      g.nodes.forEach((n, i) => {
        assert.equal(L.member[i], inLoop.has(i) ? 1 : 0);
        assert.equal(L.faint[i], inLoop.has(i) ? 0 : 1);
        const r = Math.hypot(L.positions[i * 3], L.positions[i * 3 + 1], L.positions[i * 3 + 2]);
        assert.ok(Math.abs(r - (inLoop.has(i) ? 120 : 230)) < 1e-3, `${f}: shell of node ${i}`);
      });
      g.edges.forEach((e, k) => {
        const inside = inLoop.has(e.s) && inLoop.has(e.t);
        assert.equal(L.edgeKind[k], !inside ? 0 : e.soft ? 1 : 2, `${f}: edge ${k}`);
      });
    }
  }
  // the map itself is not changed by laying it out as a loop
  const g = graphOf("flask-map.json");
  const before = JSON.stringify(g.nodes.map((n) => n.depth));
  layout(g, { view: "cycles" });
  assert.equal(JSON.stringify(g.nodes.map((n) => n.depth)), before);
});

test("cycles: a file's card names its loop and the links that do not count; the key explains the lines", () => {
  const g = graphOf("tokio-map.json");
  const member = g.meta.cycles.components[0].members.find((i) => g.edges.some((e) => e.soft && (e.s === i || e.t === i)));
  const card = buildCard(g, member);
  assert.ok(card.facts.some((f) => f.label === "Import cycle" && /loop of 307 files/.test(f.value)));
  assert.ok(card.facts.some((f) => /do not count/.test(f.label)));
  const outside = g.nodes.findIndex((_n, i) => !g.meta.cycles.components[0].members.includes(i));
  assert.equal(buildCard(g, outside).facts.find((f) => f.label === "Import cycle").value, "none");
  const rows = keyRows({ graph: g, colorBy: "group", legend: [], kind: "cycles" });
  assert.ok(rows.some((r) => r.line === "amber") && rows.some((r) => r.line === "dashed"), "links that count and links that do not");
  const flask = keyRows({ graph: graphOf("flask-map.json"), colorBy: "group", legend: [], kind: "cycles" });
  assert.ok(!flask.some((r) => r.line === "dashed"), "no dashed row when nothing is marked");
});

// ---- the top-down (layers) view -----------------------------------------------------------------------------------------------

test("layers: tests are a band of their own, the entry points are files nothing depends on, and every link that counts runs to a deeper band", () => {
  for (const f of maps()) {
    const g = graphOf(f);
    const L = computeLayers(g);
    const n = g.nodes.length;
    assert.equal(L.layerOf.length, n);
    assert.deepEqual(L.bands.map((b) => b.index), L.bands.map((_, k) => k), `${f}: bands are consecutive`);
    assert.equal(L.bands.reduce((a, b) => a + b.count, 0), n, `${f}: every file is in one band`);
    const tests = g.nodes.map((x, i) => i).filter((i) => g.nodes[i].isTest);
    assert.equal(L.bands[0].kind === "tests", tests.length > 0, `${f}: a tests band exactly when there are tests`);
    for (const i of tests) assert.equal(L.layerOf[i], 0, `${f}: a test is in the top band`);
    for (let i = 0; i < n; i++) if (!g.nodes[i].isTest) assert.ok(L.layerOf[i] >= (tests.length ? 1 : 0), `${f}: code is below the tests`);
    assert.ok(!L.bands.some((b) => b.kind === "unreached"), `${f}: a slice with cycle information places every file`);
    // a loop the slicer recorded is placed together
    for (const c of g.meta.cycles.components) assert.equal(new Set(c.members.map((m) => L.layerOf[m])).size, 1, `${f}: a loop sits in one band`);
    const loopOf = new Map();
    for (const c of g.meta.cycles.components) for (const m of c.members) loopOf.set(m, c.members[0]);
    const unit = (i) => loopOf.get(i) ?? i;
    // every link that counts, between two different files or loops of code, points to a deeper band; and no file of code
    // depends on an entry point (that is what makes it one)
    const entry = L.bands.findIndex((b) => b.kind === "entry");
    for (const e of g.edges) {
      if (e.soft || unit(e.s) === unit(e.t)) continue;
      if (g.nodes[e.s].isTest) {
        assert.ok(L.layerOf[e.s] < L.layerOf[e.t] || g.nodes[e.t].isTest, `${f}: a test is above what it depends on`);
        continue;
      }
      if (g.nodes[e.t].isTest) continue;
      assert.ok(L.layerOf[e.s] < L.layerOf[e.t], `${f}: ${g.nodes[e.s].label} -> ${g.nodes[e.t].label} runs down`);
      assert.notEqual(L.layerOf[e.t], entry, `${f}: nothing of the code depends on an entry point`);
    }
    // an entry point is a file nothing of the code depends on, and every deeper file has a dependent exactly one band up
    // whose chain is the longest one (nothing is left floating)
    for (let i = 0; i < n; i++) {
      if (g.nodes[i].isTest || L.layerOf[i] <= entry) continue;
      const above = g.edges.filter((e) => !e.soft && unit(e.t) === unit(i) && unit(e.s) !== unit(i) && !g.nodes[e.s].isTest).map((e) => L.layerOf[e.s]);
      assert.equal(Math.max(...above), L.layerOf[i] - 1, `${f}: ${g.nodes[i].label} is one below its deepest dependent`);
    }
    assert.equal(L.entryPoints, L.bands[entry].count, `${f}: the entry point count`);
  }
  // one real number: Flask's 20-file loop is one unit, so 6 entry points sit above it
  const flask = computeLayers(graphOf("flask-map.json"));
  assert.equal(flask.bands.find((b) => b.kind === "entry").count, 6);
  assert.ok(flask.bands.some((b) => b.count === 20), "the 20-file loop is a band of its own here");
});

test("layers: without cycle information a loop cannot be collapsed, and the files it keeps unplaced are named, not dropped", () => {
  const old = raw("shopdemo-map.json");
  delete old.result.cycles;
  const g = parseSlice(JSON.stringify(old));
  // two files that import each other and nothing else depends on them: a loop with no entry point
  const doc = JSON.parse(JSON.stringify(old));
  doc.result.node_ids = [...doc.result.node_ids, "loop/a.py", "loop/b.py"];
  const a = doc.result.node_ids.length - 2;
  doc.result.grouped_edges[String(a)] = { "imp|py": [a + 1] };
  doc.result.grouped_edges[String(a + 1)] = { "imp|py": [a] };
  const h = parseSlice(JSON.stringify(doc));
  const L = computeLayers(h);
  assert.equal(L.bands.at(-1).kind, "unreached");
  assert.equal(L.bands.at(-1).count, 2);
  assert.equal(computeLayers(g).bands.some((b) => b.kind === "unreached"), false);
});

test("layers: the layout is stacked discs, the top band at the top; a directory keeps one sector on every disc; links run downward", () => {
  for (const f of maps()) {
    const g = graphOf(f);
    const L = layout(g, { view: "layers" });
    assert.equal(L.kind, "layers", f);
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    const lay = L.layerInfo;
    const y = (i) => L.positions[i * 3 + 1];
    const byBand = new Map();
    g.nodes.forEach((_n, i) => (byBand.get(lay.layerOf[i]) || byBand.set(lay.layerOf[i], []).get(lay.layerOf[i])).push(i));
    const ys = [...byBand.keys()].sort((a, b) => a - b).map((b) => y(byBand.get(b)[0]));
    for (const [b, list] of byBand) for (const i of list) assert.ok(Math.abs(y(i) - y(byBand.get(b)[0])) < 1e-3, `${f}: one height per band`);
    for (let k = 1; k < ys.length; k++) assert.ok(ys[k] < ys[k - 1], `${f}: each band is below the one above`);
    assert.deepEqual(Array.from(L.nodeDepth), Array.from(lay.layerOf, (b) => b + 1));
    assert.deepEqual(L.shells.map((s) => s.depth), L.shells.map((_s, k) => k + 1));
    g.nodes.forEach((_n, i) => {
      const s = L.sectors[L.groupOf[i]];
      const [x, , z] = [L.positions[i * 3], 0, L.positions[i * 3 + 2]];
      let a = Math.atan2(z, x);
      while (a < s.a0 - 1e-9) a += Math.PI * 2;
      assert.ok(a >= s.a0 - 1e-5 && a <= s.a1 + 1e-5, `${f}: a file stays in its directory's sector`);
      assert.ok(Math.hypot(x, z) <= L.shells[lay.layerOf[i]].ring, `${f}: inside its disc`);
    });
    // a link that counts between two files of code runs downward on the screen too
    const loopOf = new Map();
    for (const c of g.meta.cycles.components) for (const m of c.members) loopOf.set(m, c.members[0]);
    for (const e of g.edges) {
      if (e.soft || g.nodes[e.s].isTest || g.nodes[e.t].isTest || (loopOf.get(e.s) ?? e.s) === (loopOf.get(e.t) ?? e.t)) continue;
      assert.ok(y(e.s) > y(e.t), `${f}: ${g.nodes[e.s].label} is above ${g.nodes[e.t].label}`);
    }
  }
});

test("layers: the slider shows layers and hides the deepest first; the card names the band; the key and heading follow", () => {
  const g = graphOf("flask-map.json");
  const L = layout(g, { view: "layers" });
  const rec = recorder();
  const r = createRenderer(rec.canvas);
  const all = r.draw(stateFrom(g, L, { maxDepth: L.layerInfo.bands.length })).shown;
  assert.equal(all, g.nodes.length);
  const first = r.draw(stateFrom(g, L, { maxDepth: 1 })).shown;
  assert.equal(first, L.layerInfo.bands[0].count, "one layer shows that band only");
  const two = r.draw(stateFrom(g, L, { maxDepth: 2 })).shown;
  assert.equal(two, L.layerInfo.bands[0].count + L.layerInfo.bands[1].count);
  const card = buildCard(g, 0, { layer: L.layerInfo.bands[L.layerInfo.layerOf[0]].label });
  assert.ok(card.facts.some((f) => f.label === "Layer" && f.value.length > 3));
  assert.ok(!buildCard(g, 0).facts.some((f) => f.label === "Layer"), "no layer line outside this view");
});

// ---- the renderer: what it does with the new per-node and per-link marks -----------------------------------------------

function recorder() {
  const calls = {};
  const alphas = [];
  const dashes = [];
  const ctx = new Proxy(
    {},
    {
      get(_t, name) {
        if (name === "measureText") return (s) => ({ width: String(s).length * 6 });
        return (...args) => {
          calls[name] = (calls[name] || 0) + 1;
          if (name === "setLineDash") dashes.push(args[0].length);
        };
      },
      set(_t, name, v) {
        if (name === "globalAlpha") alphas.push(v);
        return true;
      },
    },
  );
  return { canvas: { getContext: () => ctx }, calls, alphas, dashes };
}

function stateFrom(graph, L, over = {}) {
  return {
    graph,
    positions: L.positions,
    shells: L.shells,
    groups: L.groups,
    groupOf: L.groupOf,
    groupFocus: -1,
    kind: L.kind,
    faint: L.faint || null,
    edgeKind: L.edgeKind || null,
    nodeDepth: L.nodeDepth || null,
    hidden: null,
    cam: { yaw: 0.3, pitch: 0.3, dist: 900, fov: 0.8, target: [0, 0, 0] },
    width: 900,
    height: 600,
    dpr: 1,
    hover: -1,
    selected: -1,
    style: { colorBy: "group", sizeBy: "sloc", edges: "all", maxDepth: 9, labels: true, rings: true, halos: true, groupLabels: true, ...over },
  };
}

test("renderer: faint nodes are drawn dimmer, links outside the loop are not drawn, and links that do not count are dashed only on request", () => {
  const g = graphOf("tokio-map.json");
  const L = layout(g, { view: "cycles" });
  const base = recorder();
  createRenderer(base.canvas).draw(stateFrom(g, L));
  assert.ok(base.alphas.some((a) => a > 0 && a < 0.2), "faint nodes have a low alpha");
  assert.equal(base.dashes.filter((n) => n > 0).length, 0, "no dashed pass while links that do not count are off");
  const soft = recorder();
  createRenderer(soft.canvas).draw(stateFrom(g, L, { showSoft: true }));
  assert.ok(soft.dashes.some((n) => n > 0), "the dashed pass runs when they are on");
});

test("renderer: ghost nodes get a dashed ring, new links a teal pass, and every colour mode draws", () => {
  const { graph } = applyOverlay(graphOf("pvizrev-map.json"), overlayOf("pvizrev-changes.json"));
  const L = layout(graph);
  const rec = recorder();
  const r = createRenderer(rec.canvas);
  for (const colorBy of ["group", "overlay", "role", "language"]) r.draw(stateFrom(graph, L, { colorBy }));
  assert.ok(rec.dashes.some((n) => n > 0), "dashed ring or ghost links");
  const changed = applyOverlay(graphOf("pviz-map.json"), overlayOf("pviz-changes.json")).graph;
  assert.ok(changed.edges.some((e) => e.accent));
  createRenderer(rec.canvas).draw(stateFrom(changed, layout(changed), { colorBy: "overlay" }));
});

// ---- framework path -------------------------------------------------------------------------------------------------------

const routes = () => files().filter((f) => /-route-/.test(f));

test("framework path: every sample is a consistent graph, the handler is the centre, and what the slice reaches is what is drawn", () => {
  assert.ok(routes().length >= 10);
  for (const f of routes()) {
    const doc = raw(f);
    const g = graphOf(f);
    assert.equal(g.kind, "route-path");
    assert.equal(g.nodes[g.target].depth, 0);
    assert.equal(g.nodes[g.target].id, doc.result.paths[0].handler.symbol, `${f}: the handler`);
    assert.equal(new Set(g.nodes.map((n) => n.id)).size, g.nodes.length, `${f}: a node once`);
    for (const e of g.edges) assert.ok(g.nodes[e.s] && g.nodes[e.t] && e.s !== e.t, f);
    // the functions it reaches are the slice's reach nodes, one for one (unless the slicer cut the reach short)
    const reach = doc.result.paths[0].reach;
    const drawn = g.nodes.filter((n) => n.role === "function it reaches" && n.depth === (n.depth || 1)).map((n) => n.id);
    const sliceReach = new Set(reach.nodes.map((n) => n.symbol));
    for (const id of drawn) assert.ok(sliceReach.has(id) || doc.result.paths[0].dependencies.outgoing_runtime_calls.some((c) => c.handler === id) || id.includes("#"), `${f}: ${id} comes from the slice`);
    if (!reach.nodes_truncated) for (const id of sliceReach) assert.ok(g.nodes.some((n) => n.id === id), `${f}: reach node ${id} is drawn`);
    // every route of the slice is a node leading to the handler
    const entries = g.nodes.filter((n) => n.role === "route or entry point");
    assert.equal(entries.length, doc.result.paths.length, `${f}: one entry per registration`);
    for (const n of entries) assert.ok(g.edges.some((e) => e.t === g.target && g.nodes[e.s] === n), `${f}: ${n.label} leads to the handler`);
    assert.ok(Array.from(layout(g).positions).every(Number.isFinite), f);
    assert.equal(g.meta.stepsUsed === false, false);
  }
});

test("framework path: two routes to one action are one picture with both routes", () => {
  const g = graphOf("lobsters-route-comments-index.json");
  assert.deepEqual(g.nodes.filter((n) => n.role === "route or entry point").map((n) => n.label).sort(), ["GET /comments", "GET /comments/page/:id"]);
  assert.match(buildCard(g, g.target).facts.find((f) => f.label === "Reached by").value, /GET \/comments.*GET \/comments\/page/);
});

test("framework path: what a request touches is drawn from the slice, and only where the slice has it", () => {
  // persistence and events: the synthetic app (no demo repository has either)
  const reg = graphOf("shopdemo-route-register.json");
  const table = reg.nodes.find((n) => n.role === "database table");
  assert.equal(table.label, "customers (table)");
  // the table is reached from functions of the reach that touch the entity, and from no more than 3 of them
  const into = reg.edges.filter((e) => reg.nodes[e.t] === table);
  assert.ok(into.length >= 1 && into.length <= 3, "links from the functions that touch it");
  assert.ok(into.every((e) => reg.nodes[e.s].depth < table.depth && (reg.nodes[e.s].role === "function it reaches" || e.s === reg.target)));
  const event = reg.nodes.find((n) => n.role === "event");
  const subscriber = reg.nodes.find((n) => n.role === "event subscriber");
  assert.ok(event && subscriber && subscriber.id.endsWith("WelcomeMailer.java#shop.WelcomeMailer"));
  assert.ok(reg.edges.some((e) => reg.nodes[e.s] === event && reg.nodes[e.t] === subscriber), "the event leads to its subscriber");
  // a gRPC method served (eShop) leads to the handler
  const rpc = graphOf("eshop-route-basket-get.json");
  const method = rpc.nodes.find((n) => n.role === "gRPC method served");
  assert.ok(method && rpc.edges.some((e) => rpc.nodes[e.s] === method && e.t === rpc.target));
  // a call to a job (Lobsters) leads to the job's handler, found in the repository
  const job = graphOf("lobsters-route-stories-create.json");
  const call = job.nodes.find((n) => n.role === "call to another service or job");
  assert.match(call.label, /activejob:CreateStoryCardJob/);
  assert.ok(job.edges.some((e) => job.nodes[e.s] === call && /CreateStoryCardJob#perform/.test(job.nodes[e.t].id)));
  // a section the slicer left empty draws nothing: no table where there is no persistence
  assert.ok(!graphOf("lobsters-route-search-index.json").nodes.some((n) => n.role === "database table"));
  // and a handler with no reach is still a picture: the route and the handler
  const thin = graphOf("flask-route-celery-add.json");
  assert.ok(thin.nodes.length >= 2 && thin.nodes.some((n) => n.role === "route or entry point"));
});

test("framework path: tests are drawn up to a cap, the card counts the rest, and calls outside the repository are counted, not drawn", () => {
  const f = "bookstack-route-oidc.json";
  const doc = raw(f);
  const g = graphOf(f);
  const tests = g.nodes.filter((n) => n.role === "test that reaches it");
  assert.ok(tests.length > 0 && tests.length <= 60 && tests.every((n) => n.isTest === true));
  assert.equal(g.meta.testsTotal, doc.result.paths[0].affected_tests.reach_tests_total);
  const card = buildCard(g, g.target);
  assert.match(card.facts.find((x) => x.label === "Tests that reach it").value, /\(\d+ shown\)|^\d+$/);
  assert.match(card.facts.find((x) => x.label === "Calls outside the repository").value, /^\d+/);
  assert.ok(!g.nodes.some((n) => /^(where|map|first)$/.test(n.label)), "a bare method name is not a node");
});

test("framework path: a slice that found nothing, or cut the reach short, says so; text from a slice is never markup", () => {
  const missing = raw("lobsters-route-search-index.json");
  missing.result.found = false;
  assert.throws(() => parseSlice(JSON.stringify(missing)), SliceError);
  const cut = raw("lobsters-route-search-index.json");
  cut.result.paths[0].reach.nodes_truncated = true;
  assert.match(parseSlice(JSON.stringify(cut)).meta.truncationNote, /cut the reach short/);
  const evil = raw("lobsters-route-search-index.json");
  evil.result.paths[0].registration.route.join = `http:GET:/<img src=x onerror=alert(1)>${"x".repeat(500)}`;
  const g = parseSlice(JSON.stringify(evil));
  const label = g.nodes.find((n) => n.role === "route or entry point").label;
  assert.ok(label.length <= 120 && label.includes("<img"), "kept as text and clamped");
});

// ---- symbol detail -------------------------------------------------------------------------------------------------------------

const symbols = () => files().filter((f) => /-symbol-/.test(f));

test("symbol detail: callers on one side, callees on the other, one link per call pair, the slice's own numbers on the card", () => {
  assert.ok(symbols().length >= 10);
  for (const f of symbols()) {
    const doc = raw(f);
    const g = graphOf(f);
    assert.equal(g.kind, "symbol-calls");
    const rows = doc.result.call_graph_edges;
    const pairs = new Set(rows.filter((e) => e.caller_symbol !== e.callee_symbol).map((e) => `${e.caller_symbol}>${e.callee_symbol}`));
    assert.equal(g.edges.length, pairs.size, `${f}: one link per caller and callee (a call to itself is a count on the symbol, not a line)`);
    const selfSites = rows.filter((e) => e.caller_symbol === e.callee_symbol).reduce((a, e) => a + Math.max(1, e.call_site_count || 1), 0);
    assert.equal(g.nodes.reduce((a, n) => a + n.selfCalls, 0), selfSites, `${f}: recursion counted`);
    const targets = g.nodes.filter((n) => n.depth === 0);
    assert.ok(targets.length >= 1);
    for (const e of g.edges) {
      const [s, t] = [g.nodes[e.s], g.nodes[e.t]];
      if (t.depth === 0 && s.depth > 0) assert.equal(s.side, "in", `${f}: a caller is on the in side`);
      if (s.depth === 0 && t.depth > 0) assert.equal(t.side, "out", `${f}: a callee is on the out side`);
    }
    // a link is a guess exactly when the slice's confidence is under 0.7
    const conf = new Map(rows.map((e) => [`${e.caller_symbol}>${e.callee_symbol}`, e.confidence]));
    for (const e of g.edges) assert.equal(e.soft, conf.get(`${g.nodes[e.s].id}>${g.nodes[e.t].id}`) < 0.7, f);
    assert.equal(g.meta.stepsUsed, false);
    assert.ok(Array.from(layout(g).positions).every(Number.isFinite), f);
    const card = buildCard(g, targets[0] ? g.nodes.indexOf(targets[0]) : 0);
    assert.ok(card.facts.some((x) => x.label === "Call sites into it"));
  }
});

test("symbol detail: a query by full id has no `matches` and still draws; a bare name that several symbols share says so", () => {
  const exact = raw("flask-symbol-flask-run.json");
  assert.deepEqual(exact.result.matches, [], "the slicer reports no name-level match for an exact id");
  const g = graphOf("flask-symbol-flask-run.json");
  assert.equal(g.nodes.filter((n) => n.depth === 0).length, 1);
  assert.equal(g.meta.notice, undefined, "the slicer's 'no matching symbols' warning is noise when the links are there");
  assert.equal(g.meta.multi, false);
  const union = graphOf("flask-symbol-make_response-union.json");
  assert.equal(union.meta.multi, true);
  assert.ok(union.nodes.filter((n) => n.depth === 0).length > 1);
  assert.match(union.meta.notice, /name-level union/);
  assert.match(union.title, /make_response/);
  // and a slice with no call links says what that means, not "nothing"
  const none = raw("flask-symbol-flask-run.json");
  none.result.call_graph_edges = [];
  assert.throws(() => parseSlice(JSON.stringify(none)), /no call links/);
});

test("symbol detail: the card lists calls with their lines and confidence", () => {
  const g = graphOf("flask-symbol-flask-run.json");
  const card = buildCard(g, g.nodes.findIndex((n) => n.depth === 0));
  const all = card.relations.flatMap((r) => r.items);
  assert.ok(all.length > 0 && all.every((it) => /confidence/.test(it.note)));
  assert.ok(all.some((it) => /lines? \d+/.test(it.note)));
  assert.ok(card.notes.some((x) => /one step only/.test(x)));
});

test("symbol detail: callers are a disc on the left, callees a disc on the right, the symbol at the origin, and the links run left to right", () => {
  for (const f of symbols()) {
    const g = graphOf(f);
    assert.equal(g.meta.layout, "calls", f);
    const L = layout(g);
    assert.equal(L.kind, "calls");
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    const at = (i) => [L.positions[i * 3], L.positions[i * 3 + 1], L.positions[i * 3 + 2]];
    g.nodes.forEach((n, i) => {
      const [x, y, z] = at(i);
      if (n.depth === 0) assert.ok(Math.abs(x) < 1e-6 && Math.hypot(y, z) < 60, `${f}: the symbol is at the origin`);
      else if (n.side === "in") assert.ok(Math.abs(x + L.gap) < 1e-3 && Math.hypot(y, z) <= 345, `${f}: a caller is on the left disc`);
      else assert.ok(Math.abs(x - L.gap) < 1e-3 && Math.hypot(y, z) <= 345, `${f}: a callee is on the right disc`);
    });
    // a call runs from the caller's side to the callee's side: never right to left
    for (const e of g.edges) assert.ok(at(e.s)[0] <= at(e.t)[0] + 1e-6, `${f}: ${g.nodes[e.s].label} -> ${g.nodes[e.t].label} runs left to right`);
    // a file is one sector of its disc: its functions do not share room with another file's
    const groupOf = L.groupOf;
    L.sectors.forEach((a, ga) => {
      if (!a) return;
      L.sectors.forEach((b, gb) => {
        if (!b || gb <= ga) return;
        const sameDisc = L.groups[ga].label.charAt(0) === L.groups[gb].label.charAt(0);
        if (!sameDisc) return;
        assert.ok(a.a1 <= b.a0 + 1e-9 || b.a1 <= a.a0 + 1e-9, `${f}: sectors ${ga} and ${gb} do not overlap`);
      });
    });
    g.nodes.forEach((n, i) => {
      const s = L.sectors[groupOf[i]];
      if (n.depth === 0 || !s) return;
      const [, y, z] = at(i);
      let a = Math.atan2(z, y);
      while (a < s.a0 - 1e-9) a += Math.PI * 2;
      assert.ok(a >= s.a0 - 1e-6 && a <= s.a1 + 1e-6, `${f}: ${n.label} is inside its file's sector`);
    });
    assert.ok(L.groupPoints.some(Boolean), "the files are named on the rims");
    assert.deepEqual(L.shells.map((sh) => sh.x), g.nodes.some((n) => n.side === "in") ? [-L.gap, 0, L.gap] : [0, L.gap]);
  }
  // a name several symbols share: all of them at the centre, on a small ring, none on top of another
  const u = graphOf("flask-symbol-make_response-union.json");
  const Lu = layout(u);
  const centre = u.nodes.map((n, i) => i).filter((i) => u.nodes[i].depth === 0);
  assert.ok(centre.length > 1);
  const pts = centre.map((i) => [Lu.positions[i * 3 + 1], Lu.positions[i * 3 + 2]]);
  for (let a = 0; a < pts.length; a++) for (let b = a + 1; b < pts.length; b++) assert.ok(Math.hypot(pts[a][0] - pts[b][0], pts[a][1] - pts[b][1]) > 5, "the matched symbols do not overlap");
});

test("symbol detail: files are the groups, and the grouping is on offer and remembered in the page's defaults", () => {
  const g = graphOf("flask-symbol-flask-run.json");
  assert.equal(g.meta.defaults.groupBy, "file");
  const grouping = groupNodes(g, { groupBy: "file" });
  assert.equal(grouping.mode, "file");
  const files = new Set(g.nodes.filter((n) => n.depth > 0).map((n) => n.file));
  const groupFiles = new Set(grouping.groups.flatMap((gr) => gr.members.filter((i) => g.nodes[i].depth > 0).map((i) => g.nodes[i].file)));
  assert.deepEqual([...groupFiles].sort(), [...files].sort());
  for (const gr of grouping.groups) assert.equal(new Set(gr.members.map((i) => g.nodes[i].file)).size, 1, "a group is one file");
  assert.ok(GROUP_MODES.includes("file"));
});

test("node names: auto names the selection, every node names all of them, none names nothing (the group names are a separate choice)", () => {
  const g = graphOf("flask-symbol-flask-run.json");
  const L = layout(g);
  const labels = new Set(g.nodes.map((n) => n.label));
  const named = (names) => {
    const texts = [];
    const ctx = new Proxy({}, { get: (_t, name) => (name === "measureText" ? (s) => ({ width: String(s).length * 6 }) : name === "fillText" ? (s) => texts.push(String(s)) : () => {}), set: () => true });
    createRenderer({ getContext: () => ctx }).draw(stateFrom(g, L, { names, groupLabels: false, labels: true }));
    return texts.filter((x) => labels.has(x)); // the layout's own captions ("the symbol", "callers: they call it") are not node names
  };
  assert.equal(named("none").length, 0, "none: no node is named");
  const auto = named("auto");
  assert.ok(auto.length >= 1 && auto.length <= 2, "auto: the symbol itself");
  const all = named("all");
  for (const n of g.nodes) assert.ok(all.includes(n.label), `every node names ${n.label}`);
});

// ---- overlays ---------------------------------------------------------------------------------------------------------------------

const deadFiles = () => files().filter((f) => f.endsWith("-dead-code.json"));
const changeFiles = () => files().filter((f) => f.endsWith("-changes.json"));

test("overlays: an overlay is read as an overlay and refused as a picture, with a message that says where it goes", () => {
  for (const f of [...deadFiles(), ...changeFiles()]) {
    assert.ok(parseDocument(text(f)).overlay, f);
    assert.throws(() => parseSlice(text(f)), (e) => e instanceof SliceError && /overlay/.test(e.message) && /repository map/.test(e.message), f);
  }
  assert.throws(() => applyOverlay(graphOf("flask-route-celery-add.json"), overlayOf("flask-dead-code.json")), /repository map/);
});

test("unused code: a file is coloured by its most confident candidate, files without one say so, and the map is left as it was", () => {
  for (const f of deadFiles()) {
    const repo = f.split("-")[0];
    const map = graphOf(`${repo}-map.json`);
    const ov = overlayOf(f);
    assert.equal(ov.repo, raw(`${repo}-map.json`).bundle.repo, `${f}: same repository as its map`);
    const before = JSON.stringify(map.nodes.map((n) => Object.keys(n).length));
    const res = applyOverlay(map, ov);
    assert.equal(JSON.stringify(map.nodes.map((n) => Object.keys(n).length)), before, "the map is not changed");
    assert.ok(!map.nodes.some((n) => n.ovl), "no overlay mark on the map itself");
    const byFile = new Map();
    for (const row of raw(f).result.rows) byFile.set(row.file, Math.max(byFile.get(row.file) || 0, row.confidence));
    const inMap = [...byFile.keys()].filter((file) => map.nodes.some((n) => n.id === file));
    assert.equal(res.matched, inMap.length, `${f}: files with findings that are in the map`);
    assert.equal(res.total, byFile.size);
    assert.equal(res.mismatch, false);
    for (const file of inMap) {
      const n = res.graph.nodes.find((x) => x.id === file);
      const band = byFile.get(file) >= 0.7 ? /likely/ : byFile.get(file) >= 0.5 ? /possible/ : /weak/;
      assert.match(n.ovl.label, band, `${f}: ${file}`);
      assert.ok(n.overlayCard.snippet.split("\n").length <= 30);
      assert.match(n.overlayCard.notes[0], /never proof|candidates/i);
    }
    assert.equal(res.graph.nodes.filter((n) => /no unused-code finding/.test(n.ovl.label)).length, map.nodes.length - inMap.length);
    const colours = nodeColors(res.graph, "overlay");
    assert.ok(colours.legend.length <= 4, "at most the three bands and 'no finding'");
    assert.equal(res.graph.meta.hasOverlay, "dead-code");
  }
});

test("overlays: an overlay for another repository is refused, not drawn", () => {
  const res = applyOverlay(graphOf("lobsters-map.json"), overlayOf("flask-dead-code.json"));
  assert.equal(res.mismatch, true);
});

test("changes: added and changed files are marked, new links are accented, and nothing in the older slice is lost", () => {
  for (const f of ["pviz-changes.json", "pviz2-changes.json"]) {
    const repo = f.split("-")[0];
    const doc = raw(f);
    const map = graphOf(`${repo}-map.json`);
    const res = applyOverlay(map, overlayOf(f));
    assert.equal(res.mismatch, false, f);
    const mark = (kind) => res.graph.nodes.filter((n) => n.change === kind).map((n) => n.id).sort();
    const inMap = (list) => list.filter((p) => map.nodes.some((n) => n.id === p)).sort();
    assert.deepEqual(mark("added"), inMap(doc.result.files.added), `${f}: added`);
    assert.deepEqual(mark("changed"), inMap(doc.result.files.changed), `${f}: changed`);
    // an accented link is one the slice lists as new, and every listed link between files of the map is accented
    const added = new Set(doc.result.file_edges.added.map((e) => `${e.src}>${e.dst}`));
    const accented = res.graph.edges.filter((e) => e.accent);
    for (const e of accented) assert.ok(added.has(`${res.graph.nodes[e.s].id}>${res.graph.nodes[e.t].id}`), f);
    const present = [...added].filter((p) => {
      const [a, b] = p.split(">");
      return map.nodes.some((n) => n.id === a) && map.nodes.some((n) => n.id === b);
    });
    assert.ok(present.length === 0 || accented.length >= present.length, `${f}: new links accented`);
    assert.equal(res.graph.nodes.filter((n) => n.ghost).length, 0, "nothing removed in a commit that only adds");
    assert.ok(Array.from(layout(res.graph).positions).every(Number.isFinite), f);
  }
});

test("changes: a file or link the later revision no longer has is drawn as a ghost, in its own directory, and is not counted as a change", () => {
  const doc = raw("pvizrev-changes.json");
  const map = graphOf("pvizrev-map.json");
  const res = applyOverlay(map, overlayOf("pvizrev-changes.json"));
  const removed = doc.result.files.removed.filter((p) => !map.nodes.some((n) => n.id === p) && !doc.result.files.moved.some((m) => m.from === p));
  assert.ok(removed.length >= 30, "the reversed commit removes dozens of files");
  const ghosts = res.graph.nodes.filter((n) => n.ghost);
  assert.deepEqual(ghosts.map((n) => n.id).sort(), removed.slice().sort());
  assert.ok(ghosts.every((n) => n.depth === 3 && n.change === "removed" && typeof n.isTest === "boolean" && n.dir === n.file.split("/").slice(0, -1).join("/")));
  const ghostEdges = res.graph.edges.filter((e) => e.ghost);
  assert.ok(ghostEdges.length > 0 && ghostEdges.every((e) => e.soft && res.graph.nodes[e.s] && res.graph.nodes[e.t]));
  assert.equal(res.graph.nodes.length, map.nodes.length + ghosts.length);
  // the ghosts take their place in the layout like any node, and the card says what they were
  const L = layout(res.graph);
  assert.ok(Array.from(L.positions).every(Number.isFinite));
  const card = buildCard(res.graph, res.graph.nodes.indexOf(ghosts[0]));
  assert.ok(card.badges.some((b) => b.text === "removed") && card.notes.some((x) => /ghost/.test(x)));
  const rows = keyRows({ graph: res.graph, colorBy: "overlay", legend: nodeColors(res.graph, "overlay").legend, kind: "sphere" });
  assert.ok(rows.some((r) => r.ring === "dashed"), "the key explains the dashed ring");
});

test("changes: a slice cut short says so, a hostile one is bounded, and notes from the slice travel with the overlay", () => {
  const doc = raw("pviz-changes.json");
  doc.result.files.added_total = doc.result.files.added.length + 5;
  assert.equal(parseDocument(JSON.stringify(doc)).overlay.data.truncated, true);
  const many = raw("flask-dead-code.json");
  many.result.rows = Array.from({ length: 50001 }, () => ({ file: "a.py", symbol: "x", confidence: 0.9, finding_type: "unused_function" }));
  assert.throws(() => parseDocument(JSON.stringify(many)), /more than 50000 rows/);
  const long = raw("flask-dead-code.json");
  long.result.rows[0].symbol = "s".repeat(5000);
  const ov = parseDocument(JSON.stringify(long)).overlay;
  assert.ok([...ov.data.files.values()].every((f) => f.rows.every((r) => r.symbol.length <= 160)));
  assert.ok(Array.isArray(overlayOf("pviz-changes.json").data.notes));
});
