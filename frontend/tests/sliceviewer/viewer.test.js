// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// The 3D slice viewer (lib/sliceviewer), ported from the prototype's node:test suite. It reads the same samples the site serves.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "vitest";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { parseSlice } from "@/lib/sliceviewer/core/slice.js";

const sample = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "public", "samples", "slice-viewer", "flask-blast-radius.json");

// Just enough of a browser for ui/viewer.js: a canvas with listeners, a frame queue, a ResizeObserver.
function setup() {
  const frames = [];
  globalThis.window = { devicePixelRatio: 1 };
  globalThis.requestAnimationFrame = (fn) => frames.push(fn) && frames.length;
  globalThis.cancelAnimationFrame = () => {};
  globalThis.ResizeObserver = class {
    observe() {}
    disconnect() {}
  };
  const listeners = {};
  const classes = new Set();
  const ctx = new Proxy({}, { get: (_t, n) => (n === "measureText" ? () => ({ width: 40 }) : () => {}), set: () => true });
  const canvas = {
    width: 0,
    height: 0,
    getContext: () => ctx,
    getBoundingClientRect: () => ({ left: 0, top: 0, width: 800, height: 600 }),
    addEventListener: (t, fn) => (listeners[t] ||= []).push(fn),
    removeEventListener: (t, fn) => (listeners[t] = (listeners[t] || []).filter((f) => f !== fn)),
    setPointerCapture() {},
    focus() {},
    classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
    toBlob: (cb) => cb({ size: 1, type: "image/png" }),
  };
  const fire = (type, ev = {}) => (listeners[type] || []).forEach((fn) => fn({ preventDefault() {}, pointerId: 1, ...ev }));
  // run the queued frames; a spinning viewer asks for another frame every time, so run a few rounds, not forever
  const flush = (rounds = 3) => {
    for (let r = 0; r < rounds && frames.length; r++) frames.splice(0).forEach((fn) => fn(16 * (r + 1)));
  };
  return { canvas, fire, flush, listeners, classes };
}

test("viewer: load, click the target, drag, zoom, keys, reset, cleanup", async () => {
  const { mountViewer } = await import("@/lib/sliceviewer/ui/viewer.js");
  const { canvas, fire, flush, listeners, classes } = setup();
  const picked = [];
  const legends = [];
  const v = mountViewer(canvas, { onSelect: (i) => picked.push(i), onLegend: (l) => legends.push(l) });
  const g = parseSlice(readFileSync(sample, "utf8"));
  v.setGraph(g);
  flush();
  assert.ok(legends.length === 1 && legends[0].length > 0, "legend reported once after the first draw");

  // click at the centre (the target sits there)
  fire("pointerdown", { clientX: 400, clientY: 300 });
  fire("pointerup", { clientX: 400, clientY: 300 });
  assert.equal(picked.at(-1), g.target, "clicking the target selects it");
  assert.equal(v.selected, g.target);

  // a click on empty space clears it
  fire("pointerdown", { clientX: 5, clientY: 5 });
  fire("pointerup", { clientX: 5, clientY: 5 });
  assert.equal(picked.at(-1), -1);

  // a drag rotates and does not select
  const before = picked.length;
  fire("pointerdown", { clientX: 400, clientY: 300 });
  fire("pointermove", { clientX: 460, clientY: 330 });
  assert.ok(classes.has("dragging"));
  fire("pointerup", { clientX: 460, clientY: 330 });
  assert.equal(picked.length, before, "a drag is not a click");
  assert.ok(!classes.has("dragging"));

  // wheel zoom, keys, style changes, reset all draw without error
  fire("wheel", { deltaY: 200 });
  fire("keydown", { key: "ArrowLeft" });
  fire("keydown", { key: "+" });
  fire("keydown", { key: "Escape" });
  v.setStyle({ colorBy: "directory", edges: "focus", maxDepth: 1 });
  v.setSpin(true);
  flush();
  v.setSpin(false);
  fire("dblclick");
  v.select(1, { face: true });
  flush();
  assert.equal(picked.at(-1), 1);
  assert.equal(legends.length, 2, "the legend is reported again when the colours change");
  const png = await v.toPNG();
  assert.equal(png.type, "image/png");

  v.destroy();
  assert.ok(Object.values(listeners).every((l) => l.length === 0), "every listener is removed on destroy");
});

test("viewer: source and test files can be switched off; the target, packages and groups stay; no choice where there are no tests", async () => {
  const { mountViewer } = await import("@/lib/sliceviewer/ui/viewer.js");
  const { canvas, flush } = setup();
  const picked = [];
  const v = mountViewer(canvas, { onSelect: (i) => picked.push(i) });
  const g = parseSlice(readFileSync(sample, "utf8")); // flask blast radius: has tests/ files
  v.setGraph(g);
  flush();
  const tests = g.nodes.map((n, i) => i).filter((i) => g.nodes[i].isTest);
  const source = g.nodes.map((n, i) => i).filter((i) => !g.nodes[i].isTest);
  assert.ok(tests.length > 0 && source.length > 0);
  assert.equal(v.hiddenNodes, null, "nothing hidden at first");
  assert.deepEqual(v.filters, { source: true, tests: true });

  v.setFilters({ tests: false });
  assert.ok(tests.every((i) => v.hiddenNodes[i] === 1), "the tests are hidden");
  assert.ok(source.every((i) => v.hiddenNodes[i] === 0), "the source files are not");
  v.setFilters({ tests: true, source: false });
  assert.ok(source.filter((i) => i !== g.target).every((i) => v.hiddenNodes[i] === 1) && v.hiddenNodes[g.target] === 0, "source hidden, but never the target");
  assert.ok(tests.every((i) => v.hiddenNodes[i] === 0));
  v.setFilters({ source: true });
  assert.equal(v.hiddenNodes, null, "both on: nothing hidden again");

  // a hidden node cannot be chosen, and a choice that becomes hidden is dropped
  const aTest = tests[0];
  v.select(aTest);
  assert.equal(v.selected, aTest);
  v.setFilters({ tests: false });
  assert.equal(v.selected, -1);
  v.select(aTest);
  assert.equal(v.selected, -1, "not selectable while hidden");

  // the choice is kept for the next slice that has tests, and ignored for one that has none
  v.setGraph(parseSlice(readFileSync(join(dirname(sample), "flask-path.json"), "utf8"))); // one test file (the start), the rest source
  assert.equal(v.hiddenNodes?.[0] ?? 0, 0, "the start of a path is the target: shown");
  const noTests = parseSlice(readFileSync(join(dirname(sample), "flask-path.json"), "utf8"));
  noTests.nodes.forEach((n) => (n.isTest = false));
  noTests.meta.hasTests = false;
  v.setGraph(noTests);
  assert.equal(v.hiddenNodes, null, "with no test files the switch does nothing (it could otherwise hide everything)");
  v.setFilters({ source: false });
  assert.equal(v.hiddenNodes, null);
  v.destroy();
});

test("viewer: in the minefield, switching tests off shrinks the domes and switching them on restores them; mines keep their places", async () => {
  const { mountViewer } = await import("@/lib/sliceviewer/ui/viewer.js");
  const { canvas, flush } = setup();
  const infos = [];
  const v = mountViewer(canvas, { onMines: (i) => infos.push(i) });
  const g = parseSlice(readFileSync(join(dirname(sample), "gitbucket-deps.json"), "utf8"));
  v.setGraph(g);
  flush();
  const snap = () => v.fieldInfo.mines.map((m) => ({ i: m.index, x: m.x, z: m.z, r: m.radius, f: m.files }));
  const before = snap();
  v.setFilters({ tests: false });
  flush();
  const during = snap();
  assert.ok(during.some((m, k) => m.r < before[k].r), "some dome is smaller");
  assert.ok(during.every((m, k) => m.r <= before[k].r && Math.hypot(m.x - before[k].x, m.z - before[k].z) < 1e-6), "none is bigger, and no mine moved");
  assert.ok(infos.at(-1).mines.reduce((a, m) => a + m.files, 0) < before.reduce((a, m) => a + m.f, 0), "the page is told the new counts");
  assert.ok(g.nodes.every((n, i) => !n.isTest || v.hiddenNodes[i] === 1), "the tests are hidden");
  // a mine the user moved stays there when the domes are sized again
  v.setFilters({ tests: true });
  flush();
  assert.deepEqual(snap(), before, "tests back: the domes are as they were");
  v.setFilters({ source: false });
  flush();
  assert.ok(snap().every((m, k) => Math.hypot(m.x - before[k].x, m.z - before[k].z) < 1e-6));
  assert.ok(snap().some((m, k) => m.r < before[k].r), "source files off shrinks domes too");
  v.destroy();
});

test("viewer: packages can be taken out and put back; the mines that stay keep their places; reset keeps the choice", async () => {
  const { mountViewer } = await import("@/lib/sliceviewer/ui/viewer.js");
  const { layout } = await import("@/lib/sliceviewer/core/layout.js");
  const { canvas, flush } = setup();
  const picked = [];
  const reported = [];
  const v = mountViewer(canvas, { onSelect: (i) => picked.push(i), onMines: (info) => reported.push(info) });
  const g = parseSlice(readFileSync(join(dirname(sample), "gitbucket-deps.json"), "utf8"));
  v.setGraph(g);
  flush();
  assert.deepEqual(v.excluded, []);
  assert.ok(v.hiddenNodes.every((x) => x === 0), "nothing hidden at first");
  const L = layout(g);
  const order = L.mines.slice().sort((a, b) => b.files - a.files);
  const big = order[0].index;
  const small = order.at(-1).index;
  const placeOf = (i) => v.screenPoint(i);

  v.select(big);
  assert.equal(picked.at(-1), big);
  const bystander = L.mines.find((m) => m.index !== big && m.files > 0).index;
  const before = placeOf(bystander);
  const calls = reported.length;
  v.setExcluded([big]);
  flush();
  assert.deepEqual(v.excluded, [big]);
  assert.equal(v.hiddenNodes[big], 1, "the mine is hidden");
  assert.equal(picked.at(-1), -1, "a selection that is taken out is cleared");
  assert.ok(reported.length > calls && reported.at(-1).excluded.includes(big), "the page is told (for its counts)");
  assert.ok(!v.fieldInfo.mines.some((m) => m.index === big));
  const after = placeOf(bystander);
  assert.ok(Math.hypot(after.x - before.x, after.y - before.y) < 25, "a mine that is not near the change stays where it was");

  // a second one out, then all back
  v.setExcluded([big, small]);
  flush();
  assert.equal(v.hiddenNodes[small], 1);
  v.resetView();
  flush();
  assert.deepEqual(v.excluded, [big, small], "Reset view keeps the choice of packages");
  assert.equal(v.hiddenNodes[big], 1);
  v.setExcluded([]);
  flush();
  assert.ok(v.hiddenNodes.every((x) => x === 0), "everything is back");

  // a new slice starts with every package in
  v.setExcluded([big]);
  v.setGraph(parseSlice(readFileSync(join(dirname(sample), "flask-deps.json"), "utf8")));
  assert.deepEqual(v.excluded, []);
  v.destroy();
});

test("viewer: a mine of the minefield can be dragged across the floor; its files follow unless that is off; reset puts it back", async () => {
  const { mountViewer } = await import("@/lib/sliceviewer/ui/viewer.js");
  const { layout } = await import("@/lib/sliceviewer/core/layout.js");
  const { canvas, fire, flush } = setup();
  const v = mountViewer(canvas, {});
  const g = parseSlice(readFileSync(join(dirname(sample), "gitbucket-deps.json"), "utf8"));
  v.setGraph(g);
  flush();
  assert.equal(v.kind, "field");
  assert.equal(v.followFiles, true, "files follow by default");
  // a mine with files, near the middle of the field so the drag has room (the layout is deterministic)
  const L = layout(g);
  const mine = L.mines.filter((m) => m.files > 3).sort((a, b) => Math.hypot(a.x, a.z) - Math.hypot(b.x, b.z))[0].index;
  const files = g.nodes.map((n, i) => i).filter((i) => !g.nodes[i].isPackage);
  const at = (i) => v.screenPoint(i);
  const drag = (from, to) => {
    fire("pointerdown", { clientX: from.x, clientY: from.y });
    fire("pointermove", { clientX: (from.x + to.x) / 2, clientY: (from.y + to.y) / 2 });
    fire("pointermove", { clientX: to.x, clientY: to.y });
    fire("pointerup", { clientX: to.x, clientY: to.y });
    flush();
  };
  const shifted = (before) => files.filter((i, k) => before[k] && at(i) && Math.hypot(at(i).x - before[k].x, at(i).y - before[k].y) > 15);
  const everyone = () => files.map(at);
  const start = at(mine);
  const home = everyone();

  drag(start, { x: start.x + 60, y: start.y + 20 });
  const end = at(mine);
  assert.ok(Math.hypot(end.x - start.x - 60, end.y - start.y - 20) < 2, `the mine follows the pointer (moved ${(end.x - start.x).toFixed(1)}, ${(end.y - start.y).toFixed(1)})`);
  const moved = shifted(home);
  assert.ok(moved.length > 0 && moved.length < files.length, `its files moved with it, the others' did not (${moved.length} of ${files.length})`);

  // turned off: only the mine moves
  v.setFollowFiles(false);
  const mid = at(mine);
  const frozen = everyone();
  drag(mid, { x: mid.x - 50, y: mid.y });
  assert.ok(Math.abs(at(mine).x - (mid.x - 50)) < 2, "the mine moved");
  assert.deepEqual(everyone(), frozen, "no file moved");
  v.setFollowFiles(true);

  // reset view puts the mine and its files back
  v.resetView();
  flush();
  const back = at(mine);
  assert.ok(Math.hypot(back.x - start.x, back.y - start.y) < 2, "the mine is home again");
  assert.deepEqual(everyone(), home, "and so are its files");

  // a drag that starts on empty floor still turns the view instead
  const turned = at(mine);
  fire("pointerdown", { clientX: 20, clientY: 580 });
  fire("pointermove", { clientX: 120, clientY: 560 });
  fire("pointerup", { clientX: 120, clientY: 560 });
  flush();
  assert.notDeepEqual(at(mine), turned, "the view turned");
  v.destroy();
});
