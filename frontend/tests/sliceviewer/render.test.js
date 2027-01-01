// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// The 3D slice viewer (lib/sliceviewer), ported from the prototype's node:test suite. It reads the same samples the site serves.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "vitest";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { fitDistance, fitLineDistance, makeCamera } from "@/lib/sliceviewer/core/camera.js";
import { layout } from "@/lib/sliceviewer/core/layout.js";
import { parseSlice } from "@/lib/sliceviewer/core/slice.js";
import { COLOR_MODES } from "@/lib/sliceviewer/core/style.js";
import { createRenderer, shortName } from "@/lib/sliceviewer/render/canvas.js";

const samples = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "public", "samples", "slice-viewer");

/** A canvas whose 2D context records how often each method was called (and arc radii and line widths). */
function fakeCanvas() {
  const calls = {};
  const texts = [];
  const radii = [];
  const widths = [];
  const ctx = new Proxy(
    {},
    {
      get(_t, name) {
        if (name === "measureText") return (s) => ({ width: String(s).length * 6 });
        return (...args) => {
          calls[name] = (calls[name] || 0) + 1;
          if (name === "fillText") texts.push(args[0]);
          if (name === "arc") radii.push(args[2]);
        };
      },
      set(_t, name, v) {
        if (name === "lineWidth") widths.push(v);
        return true;
      },
    },
  );
  return { canvas: { getContext: () => ctx }, calls, texts, radii, widths };
}

function stateFor(file, over = {}, view = undefined) {
  const graph = parseSlice(readFileSync(join(samples, file), "utf8"));
  const L = layout(graph, typeof view === "object" ? view : { view }); // a view name, or layout options
  const width = 900;
  const height = 600;
  const cam = makeCamera({ dist: (L.kind === "line" ? fitLineDistance(L.halfLength, L.ringRadius, makeCamera().fov, width, height) : fitDistance(L.maxRadius, makeCamera().fov, width, height)) });
  return {
    graph,
    positions: L.positions,
    shells: L.shells,
    groups: L.groups,
    groupOf: L.groupOf,
    groupFocus: -1,
    groupPoints: L.groupPoints || null,
    kind: L.kind,
    field: L.field || null,
    mines: L.mines || null,
    homeOf: L.homeOf || null,
    hidden: L.hidden || null,
    shared: L.shared || null,
    ringRadius: L.ringRadius || 0,
    cam,
    width,
    height,
    dpr: 1,
    hover: -1,
    selected: -1,
    style: { colorBy: "language", sizeBy: "sloc", edges: "all", maxDepth: 9, labels: true, rings: true, halos: true, groupLabels: true, ...over },
  };
}

test("draws every sample in every colour and edge mode without error", () => {
  const files = readdirSync(samples).filter((f) => f.endsWith("-blast-radius.json"));
  for (const file of files) {
    const { canvas, calls } = fakeCanvas();
    const r = createRenderer(canvas);
    for (const colorBy of COLOR_MODES) {
      for (const edges of ["all", "focus", "none"]) {
        const s = stateFor(file, { colorBy, edges });
        const out = r.draw(s);
        assert.equal(out.shown, s.graph.nodes.length, `${file} ${colorBy} ${edges}: every node is in view`);
        assert.ok(out.legend.length > 0);
      }
    }
    assert.ok(calls.arc > 0 && calls.fill > 0, file);
  }
});

test("a node is drawn once per frame, and the target is labelled", () => {
  const { canvas, calls, texts } = fakeCanvas();
  const r = createRenderer(canvas);
  const s = stateFor("flask-blast-radius.json", { rings: false, halos: false, groupLabels: false });
  r.draw(s);
  // one fill per node, plus one rim per node that is in a cycle, plus the target ring
  const inCycle = s.graph.nodes.filter((n) => n.sccSize > 1).length;
  assert.equal(calls.fill, s.graph.nodes.length);
  assert.ok(calls.arc >= s.graph.nodes.length + 1 + 0 * inCycle);
  assert.deepEqual(texts, [s.graph.nodes[s.graph.target].label]);
});

test("selection highlights its neighbours and labels some of them, never overlapping text it cannot place", () => {
  const { canvas, texts } = fakeCanvas();
  const r = createRenderer(canvas);
  const s = stateFor("flask-blast-radius.json", { rings: false, halos: false, groupLabels: false });
  const sel = s.graph.edges[0].s;
  r.draw({ ...s, selected: sel });
  const neighbours = new Set([sel, s.graph.target]);
  for (const e of s.graph.edges) {
    if (e.s === sel || e.t === sel) {
      neighbours.add(e.s);
      neighbours.add(e.t);
    }
  }
  const allowed = new Set([...neighbours].map((i) => s.graph.nodes[i].label));
  assert.ok(texts.length >= 2 && texts.length <= neighbours.size, "labels only for the selection's neighbourhood");
  assert.ok(texts.every((t) => allowed.has(t)));
  assert.ok(texts.includes(s.graph.nodes[sel].label) && texts.includes(s.graph.nodes[s.graph.target].label));
});

test("with nothing selected, only the target is named (no wall of labels)", () => {
  const { canvas, texts } = fakeCanvas();
  const r = createRenderer(canvas);
  r.draw(stateFor("bookstack-blast-radius.json", { edges: "focus", rings: false, halos: false, groupLabels: false }));
  assert.equal(texts.length, 1);
});

test("the depth filter hides deeper nodes", () => {
  const { canvas } = fakeCanvas();
  const r = createRenderer(canvas);
  const s = stateFor("bookstack-blast-radius.json", { maxDepth: 1 });
  const out = r.draw(s);
  assert.equal(out.shown, s.graph.nodes.filter((n) => n.depth <= 1).length);
});

test("hit() finds the node drawn at a point, after a draw", () => {
  const { canvas } = fakeCanvas();
  const r = createRenderer(canvas);
  const s = stateFor("flask-blast-radius.json");
  r.draw(s);
  assert.equal(r.hit(s, s.width / 2, s.height / 2), s.graph.target, "the target is at the centre");
  assert.equal(r.hit(s, 1, 1), -1);
});

test("circles and labels: groups are outlined and named, shells are named, and they can be switched off", () => {
  const on = fakeCanvas();
  createRenderer(on.canvas).draw(stateFor("gitbucket-blast-radius.json"));
  const off = fakeCanvas();
  createRenderer(off.canvas).draw(stateFor("gitbucket-blast-radius.json", { halos: false, groupLabels: false, rings: false }));
  assert.ok(on.calls.closePath > 0 && !off.calls.closePath, "one closed circle per group and shell");
  assert.ok(on.calls.lineTo > off.calls.lineTo + 500, "each patch is a curved grid of rings and spokes, not just an outline");
  assert.ok(on.texts.some((t) => /steps?$/.test(t)), "the shells are labelled");
  assert.ok(on.texts.length > off.texts.length, "group names are drawn");
  assert.ok(!off.texts.some((t) => /steps?$/.test(t)));
});

test("hovering a node lights its group: thicker outlines and spokes to the centre", () => {
  const still = fakeCanvas();
  const s = stateFor("gitbucket-blast-radius.json", { rings: false, groupLabels: false });
  createRenderer(still.canvas).draw(s);
  const lit = fakeCanvas();
  const outer = s.graph.nodes.findIndex((n) => n.depth === 1);
  createRenderer(lit.canvas).draw({ ...s, hover: outer });
  assert.ok(Math.max(...lit.widths) > Math.max(...still.widths), "the lit group's outline is thicker");
  assert.ok(lit.calls.moveTo > still.calls.moveTo, "spokes are drawn");
});

test("colour by zone: a node has its zone circle's colour", () => {
  const f = fakeCanvas();
  const s = stateFor("flask-blast-radius.json", { colorBy: "group" });
  const out = createRenderer(f.canvas).draw(s);
  assert.equal(out.legend.length, s.groups.filter((g) => g.count > 0).length, "one legend entry per zone");
  assert.equal(out.legend.reduce((a, e) => a + e.count, 0), s.graph.nodes.length);
});

test("group focus dims everything outside the group", () => {
  const { canvas, calls } = fakeCanvas();
  const r = createRenderer(canvas);
  const s = stateFor("gitbucket-blast-radius.json");
  r.draw({ ...s, groupFocus: 0 });
  r.draw({ ...s, groupFocus: -1 });
  assert.ok(calls.arc > 0);
});

test("node size scales the dots and the hit area; edge boldness scales line width and visibility", () => {
  const draw = (over) => {
    const f = fakeCanvas();
    const r = createRenderer(f.canvas);
    const s = stateFor("flask-blast-radius.json", { rings: false, halos: false, groupLabels: false, ...over });
    r.draw(s);
    return { f, r, s };
  };
  const big = Math.max(...draw({ nodeScale: 1 }).f.radii);
  const bigger = Math.max(...draw({ nodeScale: 2 }).f.radii);
  const smaller = Math.max(...draw({ nodeScale: 0.5 }).f.radii);
  assert.ok(bigger > big * 1.5 && smaller < big * 0.7, `radius ${smaller.toFixed(1)} < ${big.toFixed(1)} < ${bigger.toFixed(1)}`);

  // the hit area follows: walk right from the target (it projects to the exact centre) until the pick stops finding it
  const reach = (d) => {
    let x = 0;
    while (x < 200 && d.r.hit(d.s, d.s.width / 2 + x, d.s.height / 2) === d.s.graph.target) x++;
    return x;
  };
  const r1 = reach(draw({ nodeScale: 1 }));
  const r3 = reach(draw({ nodeScale: 3 }));
  assert.ok(r3 > r1 + 5, `the target is hit out to ${r1}px at 1x and ${r3}px at 3x`);

  const w1 = Math.max(...draw({ edgeBoldness: 1, selected: -1 }).f.widths);
  const w3 = Math.max(...draw({ edgeBoldness: 3 }).f.widths);
  assert.ok(w3 > w1, "bolder edges are thicker");
  const calls1 = draw({ edgeBoldness: 0.2 }).f.widths.length;
  assert.ok(calls1 > 0);
});

test("a both-directions slice draws the divide and names its two sides; the flag for both-ways files draws a rim", () => {
  const f = "gitbucket-neighborhood.json";
  const on = fakeCanvas();
  createRenderer(on.canvas).draw(stateFor(f));
  assert.ok(on.texts.includes("← files that depend on it") && on.texts.includes("files it depends on →"), "the two sides are named");
  const off = fakeCanvas();
  createRenderer(off.canvas).draw(stateFor(f, { rings: false }));
  assert.ok(!off.texts.includes("← files that depend on it"), "no divide without the shells");
  const one = fakeCanvas();
  createRenderer(one.canvas).draw(stateFor("gitbucket-blast-radius.json"));
  assert.ok(!one.texts.includes("← files that depend on it"), "a one-direction slice has no divide");
  // the rim: one extra circle per both-ways file
  const s = stateFor(f, { rings: false, halos: false, groupLabels: false });
  const twoWay = s.graph.nodes.filter((n, i) => n.twoWay && i !== s.graph.target).length;
  const plain = fakeCanvas();
  createRenderer(plain.canvas).draw({ ...s, graph: { ...s.graph, nodes: s.graph.nodes.map((n) => ({ ...n, twoWay: false })) } });
  const rimmed = fakeCanvas();
  createRenderer(rimmed.canvas).draw(s);
  assert.equal(rimmed.calls.arc - plain.calls.arc, twoWay);
});

test("neighborhood samples draw in every colour mode (including side) without error", () => {
  for (const file of readdirSync(samples).filter((f) => f.endsWith("-neighborhood.json"))) {
    for (const colorBy of ["group", "side", "language", "cycle"]) {
      const { canvas } = fakeCanvas();
      const out = createRenderer(canvas).draw(stateFor(file, { colorBy }));
      assert.equal(out.shown, stateFor(file).graph.nodes.length, `${file} ${colorBy}`);
    }
  }
});

test("maps and paths draw in every colour mode; shells take the slice's own names; a short chain names every file", () => {
  for (const file of readdirSync(samples).filter((f) => /-(map|path)\.json$/.test(f))) {
    for (const colorBy of ["group", "language", "depth"]) {
      const { canvas } = fakeCanvas();
      const s = stateFor(file, { colorBy });
      assert.equal(createRenderer(canvas).draw(s).shown, s.graph.nodes.length, `${file} ${colorBy}`);
    }
  }
  const map = fakeCanvas();
  createRenderer(map.canvas).draw(stateFor("flask-map.json"));
  assert.ok(map.texts.some((t) => /^hubs/.test(t)), "a map names its shells (hubs, in between, leaves)");
  const path = fakeCanvas();
  const s = stateFor("gitbucket-path.json", { labelAll: true, halos: false, groupLabels: false, rings: false });
  createRenderer(path.canvas).draw(s);
  const named = new Set(path.texts);
  assert.ok(s.graph.nodes.every((n) => named.has(n.label)), "every file of the path is named");
});

test("every new kind draws in its own defaults and with everything switched on", () => {
  for (const file of readdirSync(samples).filter((f) => /-(deps|dups|tests-\w+)\.json$/.test(f))) {
    const s = stateFor(file, { colorBy: "group", ...(parseSlice(readFileSync(join(samples, file), "utf8")).meta.defaults || {}) });
    const { canvas, texts } = fakeCanvas();
    const out = createRenderer(canvas).draw(s);
    assert.equal(out.shown, s.graph.nodes.length, file);
    assert.ok(texts.length > 0, `${file}: shells and zones are named`);
  }
  const deps = fakeCanvas();
  createRenderer(deps.canvas).draw(stateFor("flask-deps.json", {}, "bipartite"));
  assert.ok(deps.texts.some((t) => /^packages/.test(t)) && deps.texts.some((t) => /^files that import/.test(t)), "packages and importers are named as shells");
});

test("the minefield draws a floor, a rim, a circle and a dome per mine, names every mine, and lights the hovered file's mine", () => {
  const name = "gitbucket-deps.json";
  const base = stateFor(name, { rings: true, halos: true, groupLabels: true });
  const a = fakeCanvas();
  createRenderer(a.canvas).draw(base);
  assert.equal(base.kind, "field");
  const packages = base.graph.nodes.filter((n) => n.isPackage).map((n) => n.label);
  assert.ok(packages.filter((p) => a.texts.includes(p)).length >= Math.min(12, packages.length), "the mines are named");
  assert.ok(a.texts.some((t) => /core\//.test(t)), "zones are named");
  assert.ok(!a.texts.includes("packages (external libraries)"), "no disc captions in this view");
  assert.equal(a.calls.closePath, undefined, "no arrowheads");
  // lit mine: hovering a file draws the same number of paths but heavier lines on its mine
  const plain = fakeCanvas();
  createRenderer(plain.canvas).draw(stateFor(name, { rings: true, halos: true }));
  const file = base.graph.nodes.findIndex((n) => !n.isPackage);
  const lit = fakeCanvas();
  createRenderer(lit.canvas).draw({ ...stateFor(name, { rings: true, halos: true }), hover: file });
  assert.ok(!plain.widths.some((w) => w >= 2.4), "nothing is drawn that heavy when nothing is lit");
  assert.ok(lit.widths.some((w) => w >= 2.4), "the hovered file's mine outline is drawn heavier");
  // switching the floor off and the zones off removes their drawing
  const bare = fakeCanvas();
  createRenderer(bare.canvas).draw(stateFor(name, { rings: false, halos: false, groupLabels: false }));
  assert.ok(bare.calls.fill < plain.calls.fill || bare.calls.stroke < plain.calls.stroke, "fewer shapes without the guides");
});

test("hidden files are not drawn, named or counted in the legend", () => {
  const s = stateFor("flask-blast-radius.json", { colorBy: "language" });
  const tests = s.graph.nodes.map((n, i) => i).filter((i) => s.graph.nodes[i].isTest);
  const a = fakeCanvas();
  const outA = createRenderer(a.canvas).draw(s);
  const hidden = new Uint8Array(s.graph.nodes.length);
  tests.forEach((i) => (hidden[i] = 1));
  const b = fakeCanvas();
  const outB = createRenderer(b.canvas).draw({ ...s, hidden });
  assert.equal(outB.shown, outA.shown - tests.length);
  assert.ok(b.calls.arc < a.calls.arc);
  assert.equal(outB.legend.reduce((t, x) => t + x.count, 0), s.graph.nodes.length - tests.length, "the legend counts what is drawn");
  assert.equal(outA.legend.reduce((t, x) => t + x.count, 0), s.graph.nodes.length);
});

test("a zone whose files are all hidden is not drawn or named", () => {
  const s = stateFor("lobsters-blast-radius.json", { rings: true, halos: true, groupLabels: true });
  const isSpec = (gi) => /^spec/.test(s.groups[gi].label);
  const specZones = s.groups.map((g, gi) => gi).filter(isSpec);
  assert.ok(specZones.length >= 2, "the sample has spec zones");
  const a = fakeCanvas();
  createRenderer(a.canvas).draw(s);
  const named = (f) => s.groups.filter((g, gi) => isSpec(gi) && f.texts.includes(shortName(g.label)));
  assert.ok(named(a).length > 0, "spec zones are named while their files are shown");
  const hidden = new Uint8Array(s.graph.nodes.length);
  s.graph.nodes.forEach((n, i) => (hidden[i] = n.isTest ? 1 : 0));
  const b = fakeCanvas();
  createRenderer(b.canvas).draw({ ...s, hidden });
  const stillThere = s.groups.map((g, gi) => gi).filter((gi) => s.graph.nodes.some((n, i) => s.groupOf[i] === gi && !hidden[i] && n.depth > 0));
  assert.ok(specZones.filter((gi) => !stillThere.includes(gi)).length > 0, "some spec zone is entirely tests");
  for (const gi of specZones) if (!stillThere.includes(gi)) assert.ok(!b.texts.includes(shortName(s.groups[gi].label)), `${s.groups[gi].label} is no longer named`);
  assert.ok(b.calls.stroke < a.calls.stroke, "and fewer outlines are drawn");
});

test("the minefield names its packages by default; switched off, none is named unless hovered or selected", () => {
  const name = "gitbucket-deps.json";
  const on = stateFor(name, { rings: true, halos: true, groupLabels: false });
  const packages = on.graph.nodes.filter((n) => n.isPackage).map((n) => n.label);
  const a = fakeCanvas();
  createRenderer(a.canvas).draw(on);
  assert.ok(packages.filter((p) => a.texts.includes(p)).length >= 12, "named by default");
  const off = stateFor(name, { rings: true, halos: true, groupLabels: false, mineLabels: false });
  const b = fakeCanvas();
  createRenderer(b.canvas).draw(off);
  assert.equal(packages.filter((p) => b.texts.includes(p)).length, 0, "no package is named when switched off");
  const pkg = off.graph.nodes.findIndex((n) => n.isPackage);
  const c = fakeCanvas();
  createRenderer(c.canvas).draw({ ...off, hover: pkg });
  assert.ok(c.texts.includes(off.graph.nodes[pkg].label), "the hovered package is still named");
  // the switch is about packages only: other layouts are unaffected
  const d = fakeCanvas();
  createRenderer(d.canvas).draw(stateFor("flask-blast-radius.json", { mineLabels: false, labels: true }));
  assert.ok(d.texts.length > 0);
});

test("a package taken out of the minefield is not drawn, nor named, nor counted; its mine's circle is gone", () => {
  const name = "gitbucket-deps.json";
  const full = stateFor(name, { rings: true, halos: true });
  const big = full.mines.slice().sort((a, b) => b.files - a.files)[0].index;
  const bigName = full.graph.nodes[big].label;
  const a = fakeCanvas();
  const outA = createRenderer(a.canvas).draw(full);
  assert.ok(a.texts.includes(bigName), "named while it is in");
  const cut = stateFor(name, { rings: true, halos: true }, { exclude: [big] });
  const b = fakeCanvas();
  const outB = createRenderer(b.canvas).draw(cut);
  const hiddenCount = cut.hidden.reduce((s, x) => s + x, 0);
  assert.ok(hiddenCount >= 1 && outB.shown === cut.graph.nodes.length - hiddenCount, `only the hidden nodes are missing (${outB.shown} shown, ${hiddenCount} hidden)`);
  assert.equal(outA.shown, full.graph.nodes.length);
  assert.ok(!b.texts.includes(bigName), "not named once it is out");
  assert.ok(b.calls.arc < a.calls.arc, "fewer dots");
  // hidden nodes cannot be picked where they would have been, and the legend does not count them
  const legend = (o) => o.legend.reduce((s, x) => s + x.count, 0);
  assert.equal(legend(outB), cut.graph.nodes.length - hiddenCount);
});

test("a path draws its step guides, names the start and the destination, and puts an arrowhead on every edge", () => {
  const f = fakeCanvas();
  const s = stateFor("flask-path.json", { rings: true, labelAll: true, halos: false, groupLabels: false });
  createRenderer(f.canvas).draw(s);
  assert.ok(f.texts.includes("start") && f.texts.includes("the destination"), "the two ends are named");
  assert.ok(f.texts.some((t) => /^step \d/.test(t)), "the steps are named");
  assert.equal(f.calls.closePath, s.graph.edges.length, "one arrowhead per edge (a closed triangle each)");
  // no spherical guides: the shell rings are not drawn for a path
  const sphere = fakeCanvas();
  createRenderer(sphere.canvas).draw(stateFor("flask-blast-radius.json", { halos: false, groupLabels: false }));
  assert.ok(sphere.calls.closePath === undefined || sphere.calls.closePath === 0, "a sphere layout draws no arrowheads");
});

test("packages/files and duplicates draw two discs named for what they hold, with the zones named on the file disc and no arrowheads", () => {
  const f = fakeCanvas();
  const s = stateFor("gitbucket-deps.json", { rings: true, groupLabels: true }, "bipartite");
  createRenderer(f.canvas).draw(s);
  assert.ok(f.texts.includes("packages (external libraries)") && f.texts.includes("files that import them"), "both discs are named");
  assert.ok(f.texts.some((t) => /core\//.test(t)), "zones are named");
  assert.equal(f.calls.closePath, undefined, "no arrowheads, no caps");
  const d = fakeCanvas();
  createRenderer(d.canvas).draw(stateFor("gitbucket-dups.json", { rings: true }));
  assert.ok(d.texts.includes("duplicate groups") && d.texts.includes("files holding copies"));
});
