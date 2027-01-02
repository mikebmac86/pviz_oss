// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// The 3D slice viewer (lib/sliceviewer), ported from the prototype's node:test suite. It reads the same samples the site serves.
import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { test } from "vitest";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

import { cameraFrame, fitDistance, fitLineDistance, groundPoint, makeCamera, makeProjection, pick, project } from "@/lib/sliceviewer/core/camera.js";
import { buildCard } from "@/lib/sliceviewer/core/cards.js";
import { GROUP_MODES, groupNodes } from "@/lib/sliceviewer/core/group.js";
import { shortName } from "@/lib/sliceviewer/render/canvas.js";
import { layout, moveMine } from "@/lib/sliceviewer/core/layout.js";
import { isTestPath } from "@/lib/sliceviewer/core/testpath.js";
import { LIMITS, SliceError, parseSlice } from "@/lib/sliceviewer/core/slice.js";
import { ROLE_COLORS, nodeColors, nodeRadii, zoneColor } from "@/lib/sliceviewer/core/style.js";

const here = dirname(fileURLToPath(import.meta.url));
const samples = join(here, "..", "..", "public", "samples", "slice-viewer");
const load = (name) => readFileSync(join(samples, name), "utf8");
// an overlay (unused code, changes) is not a picture of its own: it goes on a map
const isOverlay = (f) => /-(dead-code|changes)\.json$/.test(f);
const graphFiles = () => readdirSync(samples).filter((x) => x.endsWith(".json") && x !== "index.json" && !x.endsWith(".full.json") && !isOverlay(x));

test("every sample parses, and the graph is consistent", () => {
  const files = readdirSync(samples).filter((f) => f.endsWith("-blast-radius.json"));
  assert.equal(files.length, 14);
  for (const f of files) {
    const g = parseSlice(load(f));
    assert.ok(g.nodes.length > 0, f);
    assert.ok(g.target >= 0 && g.nodes[g.target].depth === 0, `${f}: target is the depth-0 node`);
    for (const e of g.edges) {
      assert.ok(e.s >= 0 && e.s < g.nodes.length && e.t >= 0 && e.t < g.nodes.length, f);
    }
    // edges can lead to a file the slicer cut from the node list, and only a truncated slice cuts any
    if (!g.meta.truncated) assert.equal(g.meta.skippedEdges, 0, `${f}: every edge end is a known node`);
    else assert.ok(g.meta.skippedEdges > 0, `${f}: a truncated slice has edges that lead outside it`);
  }
});

test("bookstack: 300 nodes, flagged as truncated, 204 of its 1500 edges lead outside the 300", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  assert.equal(g.nodes.length, 300);
  assert.equal(g.edges.length, 1296);
  assert.equal(g.meta.skippedEdges, 204);
  assert.equal(g.meta.truncated, true);
  assert.equal(g.meta.totalNodes, 429);
  assert.equal(g.nodes[g.target].label, "User.php");
});

test("rejects what is not a supported slice", () => {
  assert.throws(() => parseSlice("not json"), SliceError);
  assert.throws(() => parseSlice("[]"), SliceError);
  assert.throws(() => parseSlice(JSON.stringify({ hello: 1 })), /does not look like a PViz slice/);
  assert.throws(
    () => parseSlice(JSON.stringify({ pviz_slice: true, result: { schema: "pviz.slice.hub_summary.v1" } })),
    /not supported yet/,
  );
  assert.throws(() => parseSlice(JSON.stringify({ pviz_slice: true, result: { schema: "__proto__" } })), /not supported yet/);
  assert.throws(() => parseSlice("x".repeat(100), { ...LIMITS, maxBytes: 10 }), /too large/);
});

test("enforces node and edge caps, skips dangling edges, clamps strings", () => {
  const doc = JSON.parse(load("flask-blast-radius.json"));
  assert.throws(() => parseSlice(doc, { ...LIMITS, maxNodes: 10 }), /more than 10 nodes/);
  assert.throws(() => parseSlice(doc, { ...LIMITS, maxEdges: 5 }), /more than 5 edges/);
  doc.result.edges.push({ src: "nope", dst: "also-nope", reason: "x", depth: 1 });
  doc.result.layers["0"][0].name = "n".repeat(5000);
  const g = parseSlice(doc);
  assert.equal(g.meta.skippedEdges, 1);
  assert.ok(g.nodes[g.target].label.length <= 120);
});

test("layout: deterministic, finite, target at the origin, shells by depth", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  const a = layout(g);
  const b = layout(g);
  assert.deepEqual(Array.from(a.positions), Array.from(b.positions));
  assert.ok(Array.from(a.positions).every(Number.isFinite));
  const t = g.target * 3;
  assert.deepEqual([a.positions[t], a.positions[t + 1], a.positions[t + 2]], [0, 0, 0]);
  g.nodes.forEach((n, i) => {
    if (n.depth === 0) return;
    const r = Math.hypot(a.positions[i * 3], a.positions[i * 3 + 1], a.positions[i * 3 + 2]);
    const want = a.shells.find((s) => s.depth === n.depth).radius;
    assert.ok(Math.abs(r - want) < 0.01, `node ${i} sits on its shell`);
  });
});

test("grouping: modes give sensible groups, and 'auto' picks a readable number of path levels", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  const dir = groupNodes(g, { groupBy: "directory" });
  assert.ok(dir.groups.length >= 3 && dir.groups.length <= 25, `auto gives ${dir.groups.length} groups`);
  assert.equal(dir.groups.reduce((a, x) => a + x.count, 0), g.nodes.length);
  const exact = groupNodes(g, { groupBy: "directory", pathDepth: 99 });
  assert.ok(exact.groups.length > dir.groups.length, "more path levels, more groups");
  const one = groupNodes(g, { groupBy: "directory", pathDepth: 1 });
  assert.ok(one.groups.length < dir.groups.length + 1);
  assert.equal(groupNodes(g, { groupBy: "none" }).groups.length, 1);
  const lang = groupNodes(g, { groupBy: "language" });
  assert.deepEqual(lang.groups.map((x) => x.key), [...new Set(g.nodes.map((n) => n.lang))].sort());
  for (const mode of GROUP_MODES) {
    const r = groupNodes(g, { groupBy: mode });
    assert.ok(Array.from(r.groupOf).every((v) => v >= 0 && v < r.groups.length));
  }
});

test("layout: every grouping mode is deterministic and keeps nodes on their shells", () => {
  const g = parseSlice(load("gitbucket-blast-radius.json"));
  for (const groupBy of GROUP_MODES) {
    const a = layout(g, { groupBy });
    const b = layout(g, { groupBy });
    assert.deepEqual(Array.from(a.positions), Array.from(b.positions), groupBy);
    assert.ok(Array.from(a.positions).every(Number.isFinite), groupBy);
    g.nodes.forEach((n, i) => {
      if (n.depth === 0) return;
      const r = Math.hypot(a.positions[i * 3], a.positions[i * 3 + 1], a.positions[i * 3 + 2]);
      assert.ok(Math.abs(r - a.shells.find((s) => s.depth === n.depth).radius) < 0.01, groupBy);
    });
  }
});

test("circles: a group's files stay inside its circle, and a bigger group gets a bigger circle", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  const L = layout(g, { groupBy: "directory" });
  const cosAngle = (p, a) => (p[0] * a[0] + p[1] * a[1] + p[2] * a[2]) / (Math.hypot(...p) || 1);
  g.nodes.forEach((n, i) => {
    if (n.depth === 0) return;
    const grp = L.groups[L.groupOf[i]];
    const p = [L.positions[i * 3], L.positions[i * 3 + 1], L.positions[i * 3 + 2]];
    assert.ok(Math.acos(Math.max(-1, Math.min(1, cosAngle(p, grp.anchor)))) <= grp.alpha + 1e-6, `node ${i} is inside its group's circle`);
  });
  const live = L.groups.filter((x) => x.outer > 0);
  const big = live.reduce((m, x) => (x.outer > m.outer ? x : m));
  const small = live.reduce((m, x) => (x.outer < m.outer ? x : m));
  assert.ok(big.alpha > small.alpha, "circle size follows file count");
});

test("circles: no two circles overlap, so a file is never inside two", () => {
  for (const f of ["bookstack", "gitbucket", "fastify", "tokio", "eshop"]) {
    const g = parseSlice(load(`${f}-blast-radius.json`));
    const L = layout(g);
    const live = L.groups.filter((x) => x.outer > 0);
    let worst = -9;
    for (let i = 0; i < live.length; i++) {
      for (let j = i + 1; j < live.length; j++) {
        const a = live[i].anchor;
        const b2 = live[j].anchor;
        const d = Math.acos(Math.max(-1, Math.min(1, a[0] * b2[0] + a[1] * b2[1] + a[2] * b2[2])));
        worst = Math.max(worst, live[i].alpha + live[j].alpha - d);
      }
    }
    assert.ok(worst < 0.001, `${f}: circles overlap by ${worst.toFixed(3)} rad`);
    // and every file is in exactly its own circle
    g.nodes.forEach((n, i) => {
      if (n.depth === 0) return;
      const p = [L.positions[i * 3], L.positions[i * 3 + 1], L.positions[i * 3 + 2]];
      const len = Math.hypot(...p);
      const inside = live.filter((x) => Math.acos(Math.max(-1, Math.min(1, (p[0] * x.anchor[0] + p[1] * x.anchor[1] + p[2] * x.anchor[2]) / len))) <= x.alpha + 1e-6);
      assert.equal(inside.length, 1, `${f}: node ${i} is in exactly one circle`);
      assert.equal(inside[0].key, L.groups[L.groupOf[i]].key);
    });
  }
});

test("layout: files of one group are closer to each other than to other groups", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  const { positions, groupOf, groups } = layout(g, { groupBy: "directory" });
  const d = (i, j) => Math.hypot(...[0, 1, 2].map((k) => positions[i * 3 + k] - positions[j * 3 + k]));
  const byGroup = groups.map((gr, gi) => g.nodes.map((n, i) => i).filter((i) => groupOf[i] === gi && g.nodes[i].depth === 1));
  const big = byGroup.filter((m) => m.length >= 4).slice(0, 5);
  assert.ok(big.length >= 2);
  let within = 0, wc = 0, across = 0, ac = 0;
  big.forEach((m, a) => {
    for (let i = 0; i < m.length; i++) {
      for (let j = i + 1; j < m.length; j++) {
        within += d(m[i], m[j]);
        wc++;
      }
      big.forEach((o, b) => {
        if (b !== a) {
          for (const k of o) {
            across += d(m[i], k);
            ac++;
          }
        }
      });
    }
  });
  assert.ok(within / wc < across / ac, "a group clusters");
});

test("layout: with no grouping, files spread over the whole sphere", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  const L = layout(g, { groupBy: "none" });
  assert.equal(L.groups.length, 1);
  const outer = g.nodes.map((n, i) => i).filter((i) => g.nodes[i].depth === 1);
  const sum = [0, 1, 2].map((k) => outer.reduce((a, i) => a + L.positions[i * 3 + k], 0) / outer.length);
  assert.ok(Math.hypot(...sum) < 35, "an even spread has its centre of mass near the middle");
});

test("camera: the origin projects to the centre; farther things are smaller; picking finds the front node", () => {
  const cam = makeCamera({ dist: 500 });
  const pos = new Float32Array([0, 0, 0, 100, 0, 0]);
  const proj = project(pos, 2, cam, 800, 600, makeProjection(2));
  assert.ok(Math.abs(proj.x[0] - 400) < 1e-3 && Math.abs(proj.y[0] - 300) < 1e-3);
  assert.ok(Math.abs(proj.z[0] - 500) < 1e-3, "origin is `dist` in front");
  assert.equal(pick(proj, 2, 400, 300, new Float32Array([5, 5])), 0);
  assert.equal(pick(proj, 2, 5, 5, new Float32Array([5, 5])), -1);

  // two nodes on the same sight line: the nearer one is picked
  const F = cameraFrame(cam);
  const near = [F.px * 0.5, F.py * 0.5, F.pz * 0.5];
  const line = project(new Float32Array([0, 0, 0, ...near]), 2, cam, 800, 600, makeProjection(2));
  assert.equal(pick(line, 2, 400, 300, new Float32Array([6, 6])), 1);

  // behind the camera is not visible
  const behind = project(new Float32Array([F.px * 2, F.py * 2, F.pz * 2]), 1, cam, 800, 600, makeProjection(1));
  assert.equal(behind.v[0], 0);
});

test("camera: right/up/forward are an orthonormal frame at any angle", () => {
  for (const yaw of [0, 1, 2.5, -3]) {
    for (const pitch of [-1.2, 0, 0.6, 1.4]) {
      const F = cameraFrame(makeCamera({ yaw, pitch }));
      const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
      const f = [F.fx, F.fy, F.fz];
      const r = [F.rx, F.ry, F.rz];
      const u = [F.ux, F.uy, F.uz];
      for (const v of [f, r, u]) assert.ok(Math.abs(dot(v, v) - 1) < 1e-9);
      assert.ok(Math.abs(dot(f, r)) < 1e-9 && Math.abs(dot(f, u)) < 1e-9 && Math.abs(dot(r, u)) < 1e-9);
      assert.ok(u[1] > 0, "up stays up");
    }
  }
});

test("fitDistance keeps the whole layout in view", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  const L = layout(g);
  const cam = makeCamera({ dist: fitDistance(L.maxRadius, makeCamera().fov, 900, 600) });
  const n = g.nodes.length;
  const proj = project(L.positions, n, cam, 900, 600, makeProjection(n));
  for (let i = 0; i < n; i++) {
    assert.ok(proj.v[i] === 1 && proj.x[i] > 0 && proj.x[i] < 900 && proj.y[i] > 0 && proj.y[i] < 600, `node ${i}`);
  }
});

test("style: radii and colours cover every node in every mode", () => {
  const g = parseSlice(load("gitbucket-blast-radius.json"));
  const r = nodeRadii(g);
  assert.ok(Array.from(r).every((x) => x > 0 && x < 20));
  assert.ok(r[g.target] >= 9);
  const L = layout(g);
  for (const mode of ["group", "language", "directory", "cycle", "depth"]) {
    const { colors, legend } = nodeColors(g, mode, { groups: L.groups, groupOf: L.groupOf });
    assert.equal(colors.length, g.nodes.length);
    assert.ok(colors.every((c) => typeof c === "string" && c.length > 3));
    assert.equal(legend.reduce((a, e) => a + e.count, 0), g.nodes.length);
  }
});

test("cards: a blast-radius card names the file, its facts and both directions of relations", () => {
  const g = parseSlice(load("flask-blast-radius.json"));
  const t = buildCard(g, g.target);
  assert.equal(t.title, g.nodes[g.target].label);
  assert.equal(t.path, g.nodes[g.target].file);
  assert.ok(t.badges.some((x) => x.tone === "target"));
  assert.ok(t.facts.some((f) => f.label === "Distance" && f.value === "the target"));
  const inc = t.relations.find((r) => r.tone === "in");
  assert.ok(inc && inc.items.length > 0, "the target is depended on by others");
  assert.ok(inc.items.every((it) => it.index >= 0 && it.index < g.nodes.length && it.note.length > 0), "each relation says why");
  // a file that depends on the target shows it under "depends on"
  const e = g.edges.find((x) => x.t === g.target);
  const dependent = buildCard(g, e.s);
  const out = dependent.relations.find((r) => r.tone === "out");
  assert.ok(out.items.some((it) => it.index === g.target));
  assert.equal(buildCard(g, 99999), null);
  // every node of every sample builds a card without error
  for (const f of readdirSync(samples).filter((x) => x.endsWith("-blast-radius.json"))) {
    const gg = parseSlice(load(f));
    for (let i = 0; i < gg.nodes.length; i++) assert.ok(buildCard(gg, i).title.length > 0);
  }
});

test("cards: a truncated slice says the file may have more connections", () => {
  const g = parseSlice(load("bookstack-blast-radius.json"));
  assert.ok(buildCard(g, 5).notes.some((s) => /cut short/.test(s)));
});

test("cards: the viewer can add the zone the node is in", () => {
  const g = parseSlice(load("flask-blast-radius.json"));
  const plain = buildCard(g, 1);
  const zoned = buildCard(g, 1, { group: "src/flask" });
  assert.ok(!plain.facts.some((f) => f.label === "Zone"));
  assert.ok(zoned.facts.some((f) => f.label === "Zone" && f.value === "src/flask"));
});

test("zone colours: any two of the first 30 zones differ clearly in hue, and a node has its zone's colour", () => {
  const hue = (i) => Number(/hsl\((\d+)/.exec(zoneColor(i))[1]);
  let least = 360;
  for (let i = 0; i < 30; i++) {
    for (let j = i + 1; j < 30; j++) {
      const d = Math.abs(hue(i) - hue(j));
      least = Math.min(least, d, 360 - d);
    }
  }
  assert.ok(least >= 6, `closest pair is ${least} degrees apart`);
  const g = parseSlice(load("gitbucket-blast-radius.json"));
  const L = layout(g);
  const { colors } = nodeColors(g, "group", { groups: L.groups, groupOf: L.groupOf });
  g.nodes.forEach((n, i) => assert.equal(colors[i], zoneColor(L.groupOf[i])));
});

// ---- both-directions slices (the neighborhood) -----------------------------------------------------------------
const neighbourhoods = () => readdirSync(samples).filter((f) => f.endsWith("-neighborhood.json"));

test("neighborhood: samples parse; one-direction results are not drawn as two-sided", () => {
  assert.equal(neighbourhoods().length, 6);
  const sided = neighbourhoods().map((f) => [f, parseSlice(load(f))]);
  for (const [f, g] of sided) {
    assert.ok(g.target >= 0 && g.nodes[g.target].depth === 0, f);
    if (g.meta.twoSided) {
      assert.match(g.title, /^Neighborhood of /, f);
      assert.ok(g.nodes.every((n, i) => i === g.target || n.side === "in" || n.side === "out"), `${f}: every file has a side`);
      assert.ok(g.nodes.some((n) => n.side === "in") && g.nodes.some((n) => n.side === "out"), f);
    } else assert.match(g.title, /^Blast radius of /, f);
  }
  // jq's jv.h depends on nothing in its slice, so asking for both directions still gives one side
  assert.equal(sided.find(([f]) => f.startsWith("jq"))[1].meta.twoSided, false);
  assert.equal(sided.filter(([, g]) => g.meta.twoSided).length, 5);
});

test("neighborhood: depth-1 sides follow the edges to the target; deeper files follow the majority of their neighbours", () => {
  const g = parseSlice(load("flask-neighborhood.json"));
  const dependents = new Set(g.edges.filter((e) => e.t === g.target && e.s !== g.target).map((e) => e.s));
  const dependencies = new Set(g.edges.filter((e) => e.s === g.target && e.t !== g.target).map((e) => e.t));
  g.nodes.forEach((n, i) => {
    if (n.depth !== 1) return;
    if (dependents.has(i) && !dependencies.has(i)) assert.equal(n.side, "in", `${n.id} depends on the target`);
    if (dependencies.has(i) && !dependents.has(i)) assert.equal(n.side, "out", `${n.id} is depended on by the target`);
    assert.equal(n.twoWay, dependents.has(i) && dependencies.has(i), `${n.id}: mutual files are flagged`);
  });
  // a file that only touches "out" files one step closer is "out"
  const sideOf = (i) => g.nodes[i].side;
  g.nodes.forEach((n, i) => {
    if (n.depth < 2) return;
    const closer = g.edges.flatMap((e) => (e.s === i ? [e.t] : e.t === i ? [e.s] : [])).filter((j) => g.nodes[j].depth === n.depth - 1);
    const ins = closer.filter((j) => sideOf(j) === "in").length;
    const outs = closer.filter((j) => sideOf(j) === "out").length;
    assert.equal(n.side, outs > ins ? "out" : "in");
    assert.equal(n.twoWay, ins > 0 && outs > 0);
  });
});

test("neighborhood: zones never mix sides, are labelled with an arrow, and the sides are on their own hemispheres", () => {
  for (const f of neighbourhoods()) {
    const g = parseSlice(load(f));
    if (!g.meta.twoSided) continue;
    const L = layout(g);
    assert.equal(L.twoSided, true);
    assert.deepEqual(Array.from(L.positions), Array.from(layout(g).positions), `${f}: deterministic`);
    g.nodes.forEach((n, i) => {
      if (n.depth === 0) return;
      const grp = L.groups[L.groupOf[i]];
      assert.equal(grp.side, n.side, `${f}: a zone holds one side only`);
      assert.ok(grp.label.startsWith(n.side === "in" ? "←" : "→"), `${f}: ${grp.label}`);
      const x = L.positions[i * 3];
      assert.ok(n.side === "in" ? x < 0 : x > 0, `${f}: ${n.id} is on the ${n.side} side of x = 0`);
    });
    // every circle lies inside its own hemisphere, and the circles do not overlap
    const live = L.groups.filter((x) => x.outer > 0);
    for (const x of live) {
      const pole = x.side === "in" ? [-1, 0, 0] : [1, 0, 0];
      const angleFromPole = Math.acos(Math.max(-1, Math.min(1, x.anchor[0] * pole[0] + x.anchor[1] * pole[1] + x.anchor[2] * pole[2])));
      assert.ok(angleFromPole + x.alpha <= Math.PI / 2 + 1e-6, `${f}: ${x.label} stays inside its hemisphere`);
    }
    for (let i = 0; i < live.length; i++) {
      for (let j = i + 1; j < live.length; j++) {
        const d = Math.acos(Math.max(-1, Math.min(1, live[i].anchor[0] * live[j].anchor[0] + live[i].anchor[1] * live[j].anchor[1] + live[i].anchor[2] * live[j].anchor[2])));
        assert.ok(live[i].alpha + live[j].alpha - d < 0.001, `${f}: ${live[i].label} and ${live[j].label} do not overlap`);
      }
    }
  }
});

test("neighborhood: cards say which side, and flag files that work both ways; zone labels keep their arrow when shortened", () => {
  const g = parseSlice(load("lobsters-neighborhood.json"));
  const both = g.nodes.findIndex((n) => n.twoWay && n.depth === 1);
  assert.ok(both >= 0);
  const card = buildCard(g, both);
  assert.ok(card.badges.some((b) => b.text === "both ways"));
  assert.ok(card.facts.some((f) => f.label === "Side" && /also the other way round/.test(f.value)));
  const plain = g.nodes.findIndex((n) => !n.twoWay && n.depth === 1 && n.side === "out");
  assert.match(buildCard(g, plain).facts.find((f) => f.label === "Side").value, /the target depends on it/);
  assert.equal(shortName("← app/Access/Controllers/Auth"), "← …/Controllers/Auth");
  assert.equal(shortName("→ src/test"), "→ src/test");
  assert.equal(shortName("app/Access/Controllers"), "…/Access/Controllers");
  const { colors, legend } = nodeColors(g, "side");
  assert.equal(legend.length, 3);
  assert.equal(colors[g.target], "#fbbf24");
});

// ---- the repository map (edge list) and the shortest path -------------------------------------------------------
const byKind = (suffix) => readdirSync(samples).filter((f) => f.endsWith(suffix));

test("registry: an edge list has no schema tag but is recognised by its shape; other summary slices are still refused", () => {
  const g = parseSlice(load("flask-map.json"));
  assert.equal(g.kind, "map");
  assert.equal(parseSlice(load("flask-path.json")).kind, "shortest-path");
  assert.throws(() => parseSlice(JSON.stringify({ pviz_slice: true, result: { schema: "pviz.slice.hub_summary.v1" } })), /Supported: .*repository map/);
});

test("map: files only, shells by how many files depend on them, sizes follow that, every sample lays out", () => {
  const maps = byKind("-map.json");
  assert.equal(maps.length, 12);
  for (const f of maps) {
    const g = parseSlice(load(f));
    assert.equal(g.target, -1, "a map has no target");
    assert.ok(g.nodes.every((n) => n.depth >= 1 && n.depth <= 3), f);
    assert.ok(g.nodes.every((n) => n.id.includes("/") || /\.[a-z]+$/i.test(n.id) || n.outN > 0), `${f}: external names are left out`);
    for (const e of g.edges) assert.ok(e.s !== e.t && g.nodes[e.s] && g.nodes[e.t], f);
    // hubs are at least as depended-on as the files in between, and those as the leaves
    const minIn = (d) => Math.min(...g.nodes.filter((n) => n.depth === d).map((n) => n.inN));
    const maxIn = (d) => Math.max(...g.nodes.filter((n) => n.depth === d).map((n) => n.inN));
    assert.ok(minIn(1) >= maxIn(2), `${f}: hubs above middle`);
    assert.ok(minIn(2) >= maxIn(3), `${f}: middle above leaves`);
    const L = layout(g);
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    const radii = nodeRadii(g);
    const hub = g.nodes.findIndex((n) => n.depth === 1);
    const leaf = g.nodes.findIndex((n) => n.depth === 3 && n.inN === 0);
    if (leaf >= 0) assert.ok(radii[hub] > radii[leaf], `${f}: a hub is drawn bigger than a leaf`);
  }
  assert.equal(parseSlice(load("gitbucket-map.json")).meta.droppedExternal, 3, "gitbucket's three external names are counted, not drawn");
  assert.equal(parseSlice(load("flask-map.json")).meta.defaults.edges, "all");
  // every sample map starts with all its links drawn, the densest included (8.5k links turn at 40 fps with software rendering)
  for (const f of byKind("-map.json")) assert.equal(parseSlice(load(f)).meta.defaults.edges, "all", f);
  // only a map past the limit starts with the selected file's links alone
  const dense = JSON.parse(load("flask-map.json"));
  const n = dense.result.node_ids.length;
  const more = {};
  for (let s = 0; s < n; s++) more[String(s)] = { "imp|py": Array.from({ length: n }, (_, t) => t).filter((t) => t !== s) };
  dense.result.grouped_edges = more; // every file imports every other: n * (n - 1) links
  assert.ok(n * (n - 1) > 5000 && n * (n - 1) <= 12000, "the test map sits below the limit");
  assert.equal(parseSlice(JSON.stringify(dense)).meta.defaults.edges, "all");
  dense.result.node_ids = dense.result.node_ids.concat(Array.from({ length: 40 }, (_, i) => `extra/f${i}.py`));
  const m = dense.result.node_ids.length;
  dense.result.grouped_edges = Object.fromEntries(Array.from({ length: m }, (_, s) => [String(s), { "imp|py": Array.from({ length: m }, (_, t) => t).filter((t) => t !== s) }]));
  assert.ok(m * (m - 1) > 12000 && m * (m - 1) <= LIMITS.maxEdges, "the dense map is over the limit and under the viewer's cap");
  assert.equal(parseSlice(JSON.stringify(dense)).meta.defaults.edges, "focus", "a map past 12,000 links starts with the selection's links only");
});

test("map: the card says how many files depend on a file, and lists both directions", () => {
  const g = parseSlice(load("leveldb-map.json"));
  const hub = g.nodes.findIndex((n) => n.depth === 1);
  const card = buildCard(g, hub, { group: "include/leveldb" });
  assert.ok(card.badges.some((b) => b.text === "a hub"));
  assert.ok(card.facts.some((f) => f.label === "Depended on by" && f.value.startsWith(String(g.nodes[hub].inN))));
  assert.ok(card.facts.some((f) => f.label === "Zone"));
  assert.ok(card.relations.some((r) => r.tone === "in" && r.items.length === g.nodes[hub].inN || r.items.length > 0));
  assert.ok(g.nodes[hub].summary.includes("depended on by"));
});

test("shortest path: the start is the centre, each file sits on the shell of its step, and the path's edges are there", () => {
  for (const f of byKind("-path.json")) {
    const g = parseSlice(load(f));
    assert.equal(g.kind, "shortest-path");
    assert.equal(g.nodes[g.target].depth, 0, "the source is the centre");
    const length = g.meta.length;
    assert.ok(g.nodes.some((n) => n.depth === length), `${f}: the destination is on the last shell`);
    assert.ok(g.nodes.every((n) => n.depth >= 0 && n.depth <= length));
    // every file other than the start is connected to a file one step closer
    g.nodes.forEach((n, i) => {
      if (n.depth === 0) return;
      assert.ok(g.edges.some((e) => (e.s === i && g.nodes[e.t].depth === n.depth - 1) || (e.t === i && g.nodes[e.s].depth === n.depth - 1)), `${f}: ${n.id} follows a step`);
    });
    assert.equal(g.meta.defaults.halos, false);
    assert.ok(g.meta.defaults.labelAll);
    assert.match(g.title, /^How .+ reaches .+$/);
  }
  const doc = JSON.parse(load("flask-path.json"));
  doc.result.paths = [];
  doc.result.summary.path_found = false;
  assert.throws(() => parseSlice(doc), /found no path/);
  const card = buildCard(parseSlice(load("flask-path.json")), 0);
  assert.ok(card.badges.some((b) => b.text === "the start"));
});

// ---- external dependencies, duplicated code, affected tests -----------------------------------------------------
test("external deps: packages on shell 1, their importing files on shell 2, joined by imports", () => {
  const files = byKind("-deps.json");
  assert.equal(files.length, 5);
  for (const f of files) {
    const g = parseSlice(load(f));
    assert.equal(g.kind, "external-deps");
    assert.equal(g.target, -1);
    assert.ok(g.nodes.every((n) => (n.isPackage ? n.depth === 1 : n.depth === 2)), f);
    assert.ok(g.edges.every((e) => !g.nodes[e.s].isPackage && g.nodes[e.t].isPackage && e.reason === "imports"), `${f}: each edge runs from a file to a package`);
    assert.ok(g.nodes.filter((n) => n.isPackage).every((n) => g.edges.some((e) => e.t === g.nodes.indexOf(n))), `${f}: a package has an importer`);
    assert.equal(g.meta.hasCycles, false);
    const L = layout(g);
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    // a package sits in the zone of the directory that imports it most
    const pkg = g.nodes.findIndex((n) => n.isPackage);
    const importers = g.edges.filter((e) => e.t === pkg).map((e) => g.nodes[e.s].dir);
    assert.ok(importers.includes(g.nodes[pkg].dir), `${f}: the package's zone is one of its importers'`);
  }
  const g = parseSlice(load("flask-deps.json"));
  const p = g.nodes.findIndex((n) => n.isPackage);
  const card = buildCard(g, p);
  assert.ok(card.badges.some((b) => b.text === "package") && card.facts.some((x) => x.label === "Imported by"));
  assert.ok(card.relations[0].items.length > 0);
  const fileCard = buildCard(g, g.nodes.findIndex((n) => !n.isPackage));
  assert.ok(fileCard.relations.some((r) => r.tone === "out"));
});

test("duplicates: groups on shell 1, files with a copy on shell 2, the preview is on the group's card", () => {
  const files = byKind("-dups.json");
  assert.equal(files.length, 5);
  for (const f of files) {
    const g = parseSlice(load(f));
    assert.equal(g.kind, "duplicates");
    assert.ok(g.nodes.every((n) => (n.isGroup ? n.depth === 1 : n.depth === 2)), f);
    assert.ok(g.edges.every((e) => !g.nodes[e.s].isGroup && g.nodes[e.t].isGroup && /cop(y|ies), lines \d/.test(e.reason)), `${f}: each edge says how many copies and which lines`);
    const L = layout(g);
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
  }
  const g = parseSlice(load("gitbucket-dups.json"));
  const grp = g.nodes.findIndex((n) => n.isGroup);
  const card = buildCard(g, grp);
  assert.ok(card.facts.some((x) => x.label === "Match") && card.facts.some((x) => x.label === "Severity"));
  assert.ok(typeof card.snippet === "string" && card.snippet.length > 0, "the code preview is shown");
  assert.match(card.snippetLabel, /first line only/, "and it says it is only the first line");
  assert.ok(card.snippet.length <= 1200);
  const file = g.nodes.findIndex((n) => !n.isGroup);
  assert.equal(buildCard(g, file).snippet, undefined);
  assert.ok(buildCard(g, file).relations[0].items.every((it) => it.note.includes("lines")));
  // bigger duplicates are drawn bigger
  const radii = nodeRadii(g);
  const sev = g.nodes.map((n, i) => [n.isGroup ? n.weight : -1, i]).filter((x) => x[0] >= 0).sort((a, b) => b[0] - a[0]);
  assert.ok(radii[sev[0][1]] >= radii[sev[sev.length - 1][1]]);
});

test("affected tests: the changed file is the centre, test files are around it, steps follow the call chain", () => {
  const files = byKind("-tests-app.json").concat(byKind("-tests-helpers.json"), byKind("-tests-user.json"), byKind("-tests-slice.json"));
  assert.equal(files.length, 4);
  for (const f of files) {
    const g = parseSlice(load(f));
    assert.equal(g.kind, "affected-tests");
    assert.equal(g.nodes[g.target].depth, 0);
    assert.ok(g.nodes[g.target].isTarget);
    assert.ok(g.nodes.some((n) => n.isTest), `${f}: has test files`);
    assert.match(g.title, /^Tests that reach /);
    g.nodes.forEach((n, i) => {
      if (i === g.target) return;
      assert.ok(n.depth >= 1, f);
      assert.ok(g.edges.some((e) => (e.s === i && g.nodes[e.t].depth <= n.depth) || (e.t === i && g.nodes[e.s].depth >= n.depth - 1 || e.s === i)), `${f}: ${n.id} is connected towards the change`);
    });
    assert.ok(Array.from(layout(g).positions).every(Number.isFinite), f);
  }
  const g = parseSlice(load("flask-tests-helpers.json"));
  assert.ok(g.nodes.some((n) => n.depth >= 2), "a call chain through another file puts a file further out");
  assert.equal(g.meta.truncated, true, "the slice lists only the first 100 tests, and says so");
  const testFile = g.nodes.findIndex((n) => n.isTest && n.tests.length > 0);
  const card = buildCard(g, testFile);
  assert.ok(card.badges.some((b) => b.text === "test file"));
  assert.ok(card.facts.some((x) => x.label === "Tests reaching the change"));
  assert.ok(buildCard(g, g.target).badges.some((b) => b.text === "the changed file"));
  const doc = JSON.parse(load("flask-tests-app.json"));
  doc.result.tests = [];
  doc.result.file_level_test_importers = [];
  assert.throws(() => parseSlice(doc), /No tests reach/);
});

test("import cycles are only on offer where a slice has them (a blast radius); every other kind says it has none", () => {
  for (const f of graphFiles()) {
    const g = parseSlice(load(f));
    if (g.kind === "blast-radius") assert.notEqual(g.meta.hasCycles, false, f);
    else assert.equal(g.meta.hasCycles, false, `${f} (${g.kind})`);
  }
});

test("a path runs left to right: one position per step along x, files of a step on a ring around the axis, and it fills the view", () => {
  for (const f of byKind("-path.json")) {
    const g = parseSlice(load(f));
    assert.equal(g.meta.layout, "line");
    const L = layout(g);
    assert.equal(L.line, true);
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    const X = (i) => L.positions[i * 3];
    const last = g.meta.length;
    const xOfStep = new Map();
    g.nodes.forEach((n, i) => {
      if (!xOfStep.has(n.depth)) xOfStep.set(n.depth, X(i));
      assert.ok(Math.abs(X(i) - xOfStep.get(n.depth)) < 1e-3, `${f}: files of step ${n.depth} share a position along the path`);
    });
    const steps = [...xOfStep.keys()].sort((a, b) => a - b);
    for (let k = 1; k < steps.length; k++) assert.ok(xOfStep.get(steps[k]) > xOfStep.get(steps[k - 1]) + 100, `${f}: step ${steps[k]} is to the right of step ${steps[k - 1]}`);
    assert.ok(Math.abs(xOfStep.get(0) + xOfStep.get(last)) < 1e-3, `${f}: the path is centred on the origin`);
    assert.ok(xOfStep.get(0) < 0 && xOfStep.get(last) > 0, "the start is on the left, the destination on the right");
    // the same-step files are on a ring around the axis, not stacked on it
    g.nodes.forEach((n, i) => {
      const peers = g.nodes.filter((m) => m.depth === n.depth).length;
      const off = Math.hypot(L.positions[i * 3 + 1], L.positions[i * 3 + 2]);
      if (peers === 1) assert.ok(off < 1e-3, f);
      else assert.ok(off > 20, `${f}: ${n.id} is off the axis`);
    });
    // the camera fits the whole line and fills the width
    const cam = makeCamera({ yaw: 0.05, pitch: 0.16 });
    cam.dist = fitLineDistance(L.halfLength, L.ringRadius, cam.fov, 1000, 650);
    const n = g.nodes.length;
    const proj = project(L.positions, n, cam, 1000, 650, makeProjection(n));
    let lo = Infinity;
    let hi = -Infinity;
    for (let i = 0; i < n; i++) {
      assert.ok(proj.v[i] && proj.x[i] > 0 && proj.x[i] < 1000 && proj.y[i] > 0 && proj.y[i] < 650, `${f}: node ${i} is in view`);
      lo = Math.min(lo, proj.x[i]);
      hi = Math.max(hi, proj.x[i]);
    }
    assert.ok(hi - lo > 1000 * 0.6, `${f}: the path fills most of the width (${(hi - lo).toFixed(0)} px)`);
  }
  // the other kinds keep their spherical layout
  assert.equal(layout(parseSlice(load("flask-blast-radius.json"))).line, undefined);
  assert.equal(layout(parseSlice(load("flask-map.json"))).line, undefined);
});

test("two-sided kinds (packages, duplicate groups) use two facing discs: hubs on one, files on the other, in shared zone sectors", () => {
  for (const f of byKind("-deps.json").concat(byKind("-dups.json"))) {
    const g = parseSlice(load(f));
    assert.ok(g.meta.layout === "bipartite" || g.meta.views.some((v) => v.id === "bipartite"), f);
    const L = layout(g, { view: "bipartite" });
    assert.equal(L.bipartite, true);
    assert.equal(L.kind, "bipartite");
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    const [hubPlane, filePlane] = L.shells;
    assert.ok(hubPlane.x < 0 && filePlane.x > 0 && hubPlane.x === -filePlane.x, `${f}: hubs left, files right`);
    const angleOf = (i) => Math.atan2(L.positions[i * 3 + 2], L.positions[i * 3 + 1]);
    const inSector = (a, s) => {
      const lift = (x) => ((x % (Math.PI * 2)) + Math.PI * 2) % (Math.PI * 2);
      const lo = lift(s.a0);
      const span = s.a1 - s.a0;
      return lift(a) >= lo - 1e-6 ? lift(a) - lo <= span + 1e-6 : lift(a) + Math.PI * 2 - lo <= span + 1e-6;
    };
    g.nodes.forEach((n, i) => {
      const x = L.positions[i * 3];
      assert.ok(Math.abs(x - (n.depth === 1 ? hubPlane.x : filePlane.x)) < 1e-3, `${f}: ${n.id} is on its own disc`);
      const off = Math.hypot(L.positions[i * 3 + 1], L.positions[i * 3 + 2]);
      assert.ok(off <= (n.depth === 1 ? hubPlane.ring : filePlane.ring) + 1e-3, `${f}: inside its disc`);
      const s = L.sectors[L.groupOf[i]];
      assert.ok(s && inSector(angleOf(i), s), `${f}: ${n.id} is inside its zone's sector, the same angles on both discs`);
    });
    // a heavier hub is never farther from the centre than a lighter one in the same zone
    const hubs = g.nodes.map((n, i) => i).filter((i) => g.nodes[i].depth === 1);
    const radius = (i) => Math.hypot(L.positions[i * 3 + 1], L.positions[i * 3 + 2]);
    for (const a of hubs) for (const b of hubs) if (a !== b && L.groupOf[a] === L.groupOf[b] && g.nodes[a].weight > g.nodes[b].weight) assert.ok(radius(a) <= radius(b) + 1e-3, `${f}: heavier hubs sit nearer the centre`);
    assert.equal(L.groupPoints.filter(Boolean).length, L.sectors.filter(Boolean).length, `${f}: each zone has a place to be named`);
  }
});

test("external packages: the minefield is the default view and the facing discs stay available; other kinds offer one view", () => {
  for (const f of byKind("-deps.json")) {
    const g = parseSlice(load(f));
    assert.deepEqual(g.meta.views.map((v) => v.id), ["field", "bipartite"], f);
    assert.equal(layout(g).kind, "field");
    assert.equal(layout(g, { view: "bipartite" }).kind, "bipartite");
    assert.equal(layout(g, { view: "nonsense" }).kind, "field", "an unknown view falls back to the slice's own");
  }
  assert.equal(layout(parseSlice(load("gitbucket-dups.json")), { view: "field" }).kind, "bipartite", "a view the slice does not offer is ignored");
  assert.equal(layout(parseSlice(load("flask-blast-radius.json")), { view: "field" }).kind, "sphere");
  assert.equal(layout(parseSlice(load("flask-path.json"))).kind, "line");
});

test("the minefield: packages are mines on one contained floor, each with its importers in a dome over it", () => {
  for (const f of byKind("-deps.json")) {
    const g = parseSlice(load(f));
    const L = layout(g);
    assert.equal(L.kind, "field");
    assert.ok(Array.from(L.positions).every(Number.isFinite), f);
    const P = (i) => [L.positions[i * 3], L.positions[i * 3 + 1], L.positions[i * 3 + 2]];
    const pkgs = g.nodes.map((n, i) => i).filter((i) => g.nodes[i].isPackage);
    assert.equal(L.mines.length, pkgs.length, `${f}: one mine per package`);
    // every mine is on the floor, inside the rim, and the circles do not overlap
    for (const m of L.mines) {
      assert.equal(P(m.index)[1], 0, `${f}: a mine sits on the floor`);
      assert.ok(Math.hypot(m.x, m.z) + m.radius <= L.field.radius + 1e-3, `${f}: ${g.nodes[m.index].id} is inside the field`);
    }
    for (const a of L.mines) for (const b of L.mines) if (a.index < b.index) assert.ok(Math.hypot(a.x - b.x, a.z - b.z) >= a.radius + b.radius, `${f}: blast circles do not overlap`);
    // every file is in the dome of its home mine, one of the packages it imports: the one with the most importers
    const mineOf = new Map(L.mines.map((m) => [m.index, m]));
    g.nodes.forEach((n, i) => {
      if (n.isPackage) return assert.equal(L.homeOf[i], i);
      const mine = mineOf.get(L.homeOf[i]);
      const imports = g.edges.filter((e) => e.s === i).map((e) => e.t);
      assert.ok(imports.includes(mine.index), `${f}: ${n.id} sits under a package it imports`);
      assert.ok(imports.every((p) => g.nodes[p].weight <= g.nodes[mine.index].weight), `${f}: and under the one with the most importers`);
      const [x, y, z] = P(i);
      assert.ok(y > 0, "above the floor");
      assert.ok(Math.abs(Math.hypot(x - mine.x, y, z - mine.z) - mine.radius) < 1e-2, `${f}: on the dome of radius ${mine.radius}`);
      assert.ok(Math.hypot(x, z) <= L.field.radius + 1e-3, `${f}: inside the rim`);
      assert.equal(n.shared, imports.length > 1, "files that import several listed packages are marked");
    });
    // a bigger blast zone for a mine with more files
    for (const a of L.mines) for (const b of L.mines) if (a.files > b.files) assert.ok(a.radius >= b.radius);
    assert.equal(L.groupPoints.filter(Boolean).length, L.sectors.filter(Boolean).length, `${f}: zones are named on the rim`);
  }
});

test("moving a mine: its files follow by the same amount or stay, it stays inside the rim, and the files' home never changes", () => {
  const g = parseSlice(load("gitbucket-deps.json"));
  const fresh = () => layout(g);
  const copy = (L) => Float32Array.from(L.positions);
  const L = fresh();
  const big = L.mines.slice().sort((a, b) => b.files - a.files)[0];
  const homeBefore = Int32Array.from(L.homeOf);
  const before = copy(L);
  const target = [L.field.radius * 0.2, -L.field.radius * 0.1];
  const placed = moveMine(L, big.index, target[0], target[1]);
  assert.deepEqual(placed, { x: target[0], z: target[1] });
  const dx = target[0] - before[big.index * 3];
  const dz = target[1] - before[big.index * 3 + 2];
  g.nodes.forEach((n, i) => {
    const moved = i === big.index || L.homeOf[i] === big.index;
    const d = [L.positions[i * 3] - before[i * 3], L.positions[i * 3 + 1] - before[i * 3 + 1], L.positions[i * 3 + 2] - before[i * 3 + 2]];
    if (moved) assert.ok(Math.abs(d[0] - dx) < 1e-2 && d[1] === 0 && Math.abs(d[2] - dz) < 1e-2, `${n.id} moved with its mine`);
    else assert.deepEqual(d, [0, 0, 0], `${n.id} stayed`);
  });
  assert.deepEqual(Array.from(L.homeOf), Array.from(homeBefore), "homes are fixed");
  // files stay when they are not linked
  const M = fresh();
  const was = copy(M);
  moveMine(M, big.index, target[0], target[1], { withFiles: false });
  g.nodes.forEach((n, i) => {
    if (i === big.index) assert.ok(Math.abs(M.positions[i * 3] - target[0]) < 1e-2);
    else assert.equal(M.positions[i * 3], was[i * 3], `${n.id} did not move`);
  });
  // a mine cannot be dragged out of the field: it stops at the rim
  const R = fresh();
  const out = moveMine(R, big.index, 5000, 0);
  assert.ok(Math.hypot(out.x, out.z) + big.radius <= R.field.radius + 1e-3);
  assert.equal(moveMine(R, 999999, 0, 0), null, "an unknown mine is ignored");
});

test("taking a package out of the minefield: its mine goes, its files move to the next package they import, files with none are hidden", () => {
  const g = parseSlice(load("gitbucket-deps.json"));
  const L0 = layout(g);
  const big = L0.mines.slice().sort((a, b) => b.files - a.files)[0].index;
  const pkgs = g.nodes.map((n, i) => i).filter((i) => g.nodes[i].isPackage);
  const importsOf = (i, without) => g.edges.filter((e) => e.s === i && g.nodes[e.t].isPackage && !without.includes(e.t)).map((e) => e.t);
  const L1 = layout(g, { exclude: [big] });
  assert.deepEqual(L1.excluded, [big]);
  assert.ok(!L1.mines.some((m) => m.index === big), "the mine is gone");
  assert.equal(L1.hidden[big], 1, "and it is not drawn");
  assert.ok(Array.from(L1.positions).every(Number.isFinite));
  let moved = 0;
  let lost = 0;
  g.nodes.forEach((n, i) => {
    if (n.isPackage) return;
    const others = importsOf(i, [big]);
    if (L0.homeOf[i] !== big) {
      assert.equal(L1.homeOf[i], L0.homeOf[i], `${n.id} keeps its home`); // its best package is still there
      assert.equal(L1.hidden[i], 0);
    } else if (others.length) {
      moved++;
      const h = L1.homeOf[i];
      assert.ok(others.includes(h) && h !== big, `${n.id} moved to a package it imports`);
      assert.ok(others.every((p) => g.nodes[p].weight <= g.nodes[h].weight), `${n.id} went to the most imported of those`);
      assert.equal(L1.hidden[i], 0);
    } else {
      lost++;
      assert.equal(L1.homeOf[i], -1, `${n.id} imports nothing else`);
      assert.equal(L1.hidden[i], 1, "and is hidden");
    }
    assert.equal(L1.shared[i], importsOf(i, [big]).length > 1 ? 1 : 0, `${n.id}: the shared flag counts only the packages that remain`);
  });
  assert.ok(moved > 0, "some files had somewhere else to go");
  assert.equal(L1.hiddenFiles, lost);
  // the field still holds: circles apart, inside the rim, files on the dome of their (new) home
  for (const a of L1.mines) for (const b of L1.mines) if (a.index < b.index) assert.ok(Math.hypot(a.x - b.x, a.z - b.z) >= a.radius + b.radius);
  for (const m of L1.mines) assert.ok(Math.hypot(m.x, m.z) + m.radius <= L1.field.radius + 1e-3);
  const mineOf = new Map(L1.mines.map((m) => [m.index, m]));
  g.nodes.forEach((n, i) => {
    if (n.isPackage || L1.hidden[i]) return;
    const m = mineOf.get(L1.homeOf[i]);
    const d = Math.hypot(L1.positions[i * 3] - m.x, L1.positions[i * 3 + 1], L1.positions[i * 3 + 2] - m.z);
    assert.ok(Math.abs(d - m.radius) < 1e-2, `${n.id} is on its new dome`);
  });
  // zone counts follow what is drawn
  assert.equal(L1.groups.reduce((a, x) => a + x.count, 0), g.nodes.length - L1.hidden.reduce((a, x) => a + x, 0));
  // everything out: an empty field, no crash
  const none = layout(g, { exclude: pkgs });
  assert.equal(none.mines.length, 0);
  assert.ok(none.hidden.every((x) => x === 1) && none.field.radius > 0 && Array.from(none.positions).every(Number.isFinite));
  // seeded by the places the mines were in: most of them stay exactly where they were
  const seed = new Map(L0.mines.map((m) => [m.index, [m.x, m.z]]));
  const L2 = layout(g, { exclude: [big], seed });
  const stayed = L2.mines.filter((m) => Math.hypot(m.x - seed.get(m.index)[0], m.z - seed.get(m.index)[1]) < 1).length;
  assert.ok(stayed >= L2.mines.length / 2, `${stayed} of ${L2.mines.length} mines stayed put`);
  for (const a of L2.mines) for (const b of L2.mines) if (a.index < b.index) assert.ok(Math.hypot(a.x - b.x, a.z - b.z) >= a.radius + b.radius, "still no overlap");
  // putting it back (nothing excluded) gives the original layout again
  assert.deepEqual(Array.from(layout(g, { exclude: [] }).positions), Array.from(L0.positions));
});

test("test files: the slicer's path rule, so the viewer and the slicer agree", () => {
  for (const yes of ["tests/test_app.py", "src/app/tests/x.ts", "spec/models/user_spec.rb", "web/foo.spec.ts", "a/__tests__/b.js", "pkg/db_test.go", "test_x.py", "x_test.py", "db/db_test.cc", "util/arena_unittest.cc", "lib/Foo.test.js", "src/commonTest/kotlin/A.kt", "Tests\\Unit\\A.php", "spec/fixtures/a.yml", "app/fixtures/data.json"]) assert.ok(isTestPath(yes), yes);
  // lookalikes are not tests (the slicer's own list of them)
  for (const no of ["src/contests/a.go", "src/latest/x.py", "src/attests/a.py", "contest.go", "attest_x.py", "latest.py", "testing.py", "my__tests__x/a.js", "test_.py", "src/app.py", "lib/testimonials.rb", "", null, undefined]) assert.ok(!isTestPath(no), String(no));
});

test("every node says whether it is a test: the adapter's word where it has one (affected tests), the path rule elsewhere; packages and groups never are", () => {
  for (const f of graphFiles()) {
    const g = parseSlice(load(f));
    assert.ok(g.nodes.every((n) => typeof n.isTest === "boolean"), f);
    assert.equal(g.meta.hasTests, g.nodes.some((n) => n.isTest), f);
    assert.ok(g.nodes.filter((n) => n.isPackage || n.isGroup).every((n) => !n.isTest), `${f}: hubs are not files`);
    if (!/-tests-/.test(f)) assert.ok(g.nodes.filter((n) => !n.isPackage && !n.isGroup).every((n) => n.isTest === isTestPath(n.file)), `${f}: by path`);
  }
  // affected tests keep the slice's own list of test files (the count is what the sample list shows)
  const idx = JSON.parse(readFileSync(join(samples, "index.json"), "utf8"));
  const e = idx.find((x) => x.file === "flask-tests-app.json");
  assert.match(e.label, new RegExp(`${parseSlice(load("flask-tests-app.json")).nodes.filter((n) => n.isTest).length} test files`));
  assert.ok(parseSlice(load("flask-blast-radius.json")).meta.hasTests);
});

test("files switched off take no room in the minefield: the domes are sized by the files that remain", () => {
  const g = parseSlice(load("gitbucket-deps.json"));
  const L0 = layout(g);
  const hide = new Uint8Array(g.nodes.length);
  g.nodes.forEach((n, i) => (hide[i] = n.isTest ? 1 : 0));
  const nTests = hide.reduce((a, x) => a + x, 0);
  assert.ok(nTests > 0);
  const seed = new Map(L0.mines.map((m) => [m.index, [m.x, m.z]]));
  const L1 = layout(g, { hide, seed });
  assert.equal(L1.mines.length, L0.mines.length, "every package stays");
  assert.equal(L1.hiddenFiles, 0, "switched-off files are not counted among the files left with no package");
  g.nodes.forEach((n, i) => {
    if (hide[i]) assert.ok(L1.hidden[i] === 1 && L1.homeOf[i] < 0 && L1.positions[i * 3] === 0 && L1.positions[i * 3 + 1] === 0, `${n.id} is not placed`);
  });
  // a dome is sized by its remaining files: never bigger, and smaller where tests lived in it
  const r0 = new Map(L0.mines.map((m) => [m.index, m]));
  let smaller = 0;
  for (const m of L1.mines) {
    const before = r0.get(m.index);
    assert.ok(m.radius <= before.radius + 1e-9, `${g.nodes[m.index].id} did not grow`);
    assert.ok(m.files <= before.files);
    if (m.radius < before.radius) smaller++;
    assert.ok(Math.hypot(m.x - before.x, m.z - before.z) < 1e-6, "and the mine stayed where it was");
  }
  assert.ok(smaller > 0, "some domes shrank");
  assert.equal(L0.mines.reduce((a, m) => a + m.files, 0) - L1.mines.reduce((a, m) => a + m.files, 0), g.nodes.filter((n, i) => hide[i] && L0.homeOf[i] >= 0).length, "exactly the switched-off files left the domes");
  // what remains sits on its dome; circles do not overlap; inside the rim
  const mineOf = new Map(L1.mines.map((m) => [m.index, m]));
  g.nodes.forEach((n, i) => {
    if (n.isPackage || L1.hidden[i]) return;
    const m = mineOf.get(L1.homeOf[i]);
    assert.ok(Math.abs(Math.hypot(L1.positions[i * 3] - m.x, L1.positions[i * 3 + 1], L1.positions[i * 3 + 2] - m.z) - m.radius) < 1e-2);
  });
  for (const m of L1.mines) assert.ok(Math.hypot(m.x, m.z) + m.radius <= L1.field.radius + 1e-3);
  // the same switch on its own changes nothing; an empty mask is the full layout again
  assert.deepEqual(Array.from(layout(g, { hide: new Uint8Array(g.nodes.length), seed }).positions), Array.from(L0.positions));
});

test("groundPoint is the inverse of project for points on the floor, and gives nothing when looking at the sky", () => {
  const cam = makeCamera({ yaw: 0.5, pitch: 0.7, dist: 900 });
  for (const [x, z] of [[0, 0], [120, -80], [-200, 150]]) {
    const p = project(new Float32Array([x, 0, z]), 1, cam, 1000, 650, makeProjection(1));
    const [gx, gz] = groundPoint(cam, 1000, 650, p.x[0], p.y[0]);
    assert.ok(Math.abs(gx - x) < 0.05 && Math.abs(gz - z) < 0.05, `(${x}, ${z}) -> (${gx}, ${gz})`);
  }
  assert.equal(groundPoint(makeCamera({ pitch: -0.5 }), 1000, 650, 500, 325), null, "from below the floor, no point");
  assert.equal(groundPoint(makeCamera({ pitch: 0.01 }), 1000, 650, 500, 0), null, "above the horizon");
});

test("slices of hubs and their files have no steps to limit; every other kind keeps the choice", () => {
  for (const f of graphFiles()) {
    const g = parseSlice(load(f));
    const hubs = g.kind === "duplicates" || g.kind === "external-deps";
    // a symbol's calls are one step by construction, so there is nothing to limit either
    assert.equal(g.meta.stepsUsed === false, hubs || g.kind === "symbol-calls", `${f}: stepsUsed is false exactly for hub-and-file kinds and one-step call slices`);
    if (!hubs) continue;
    // the reason: with only step 1 (the hubs) drawn, not one connection is left
    const shown = new Set(g.nodes.map((n, i) => i).filter((i) => g.nodes[i].depth <= 1));
    assert.equal(g.edges.filter((e) => shown.has(e.s) && shown.has(e.t)).length, 0, `${f}: step 1 alone has no edges`);
  }
  for (const f of ["flask-blast-radius.json", "flask-path.json", "flask-map.json", "flask-tests-app.json"]) {
    const g = parseSlice(load(f));
    assert.notEqual(g.meta.stepsUsed, false, f);
    const shown = new Set(g.nodes.map((n, i) => i).filter((i) => g.nodes[i].depth <= 1));
    assert.ok(g.edges.some((e) => shown.has(e.s) && shown.has(e.t)), `${f}: step 1 still shows connections`);
  }
});

test("duplicate groups are coloured by their category, not by a directory zone; files keep their zone colours; packages keep theirs", () => {
  const names = { block: "duplicate group: code block", body: "duplicate group: whole function or class", boilerplate: "duplicate group: boilerplate" };
  for (const f of byKind("-dups.json")) {
    const g = parseSlice(load(f));
    assert.equal(g.meta.hasRoles, true);
    assert.notEqual(g.meta.defaults.colorBy, "role", "the default is still the zone colours");
    const raw = JSON.parse(load(f)).result.groups;
    const groups = g.nodes.filter((n) => n.isGroup);
    for (const cat of new Set(raw.map((x) => x.category))) assert.equal(groups.filter((n) => n.role === names[cat]).length, raw.filter((x) => x.category === cat).length, `${f}: ${cat} groups`);
    assert.ok(g.nodes.filter((n) => !n.isGroup).every((n) => n.role === "file holding copies"));
    // in the default (zone) colouring: a group has its category's colour, a file its zone's
    const { groups: zg, groupOf } = layout(g);
    const z = nodeColors(g, "group", { groups: zg, groupOf });
    g.nodes.forEach((n, i) => {
      if (n.isGroup) assert.equal(z.colors[i], ROLE_COLORS[n.role], `${f}: ${n.id} is coloured by its category`);
      else assert.equal(z.colors[i], zoneColor(groupOf[i]), `${f}: ${n.id} keeps its zone colour`);
    });
    assert.ok(z.legend.some((e) => /^duplicate group: /.test(e.label)) && z.legend.some((e) => !/^duplicate group: /.test(e.label)), "the legend lists the categories and the zones");
    const groupColors = new Set(groups.map((n) => z.colors[g.nodes.indexOf(n)]));
    assert.equal(groupColors.size, new Set(groups.map((n) => n.role)).size, "one colour per category");
    // the "what it is" mode: categories, and files as files
    const legend = nodeColors(g, "role").legend;
    assert.ok(legend.every((e) => /^duplicate group: |^file holding/.test(e.label)), `${f}: the legend says what each colour is`);
    assert.equal(new Set(legend.map((e) => e.color)).size, legend.length, "each role has its own colour");
    assert.equal(legend.reduce((a, e) => a + e.count, 0), g.nodes.length);
  }
  for (const f of byKind("-deps.json")) {
    const g = parseSlice(load(f));
    assert.equal(g.meta.hasRoles, true);
    assert.notEqual(g.meta.defaults.colorBy, "role", "packages keep the zone colours by default");
    assert.ok(g.nodes.every((n) => (n.isPackage ? n.role === "package" : n.role === "file importing packages")));
  }
  for (const f of ["flask-blast-radius.json", "flask-map.json", "flask-path.json", "flask-tests-app.json"]) assert.notEqual(parseSlice(load(f)).meta.hasRoles, true, f);
});

test("a duplicate group has no zone: its tooltip text and card say its kind and its match in words", () => {
  const g = parseSlice(load("bookstack-dups.json"));
  const i = g.nodes.findIndex((n) => n.isGroup && n.lang === "block" && n.info.match === "exact_normalized");
  assert.match(g.nodes[i].summary, /^code block · exact copies \(same after normalising\) · \d+ copies in \d+ files$/);
  const card = buildCard(g, i, { group: "" });
  assert.ok(!card.facts.some((f) => f.label === "Zone"), "no Zone line on a group");
  assert.deepEqual(card.facts.slice(0, 2).map((f) => f.label), ["Kind of group", "Match"]);
  assert.equal(card.facts[0].value, "code block");
  // a file holding copies still shows its zone
  const f = g.nodes.findIndex((n) => !n.isGroup);
  assert.ok(buildCard(g, f, { group: "app" }).facts.some((x) => x.label === "Zone" && x.value === "app"));
});

test("a duplicate card does not pass one line off as the whole duplicate: it says it is the first line and that more lines follow", () => {
  const g = parseSlice(load("flask-dups.json"));
  const i = g.nodes.findIndex((n) => n.isGroup && n.id === "duplicate group G0053");
  assert.ok(i >= 0, "the group from the report");
  const c = buildCard(g, i, { group: "" });
  assert.equal(g.nodes[i].info.lines, 5);
  assert.equal(c.snippet, "):\n… 4 more lines in each copy");
  assert.match(c.snippetLabel, /first line only, of 5 lines, with names shown as ID/);
  assert.match(c.snippetLabel, /code itself is not in the slice/);
  // the file locations (the part that is in the slice) are on the card
  assert.ok(c.relations[0].items.some((it) => /app\.py/.test(it.label) && /320-324/.test(it.note)));
  // a one-line block has no "more lines" line
  const one = g.nodes.findIndex((n) => n.isGroup && n.info.lines === 1);
  if (one >= 0) assert.ok(!/more line/.test(buildCard(g, one, { group: "" }).snippet));
  // every group's card: one line of preview, never more than what the slice holds
  for (const [k, n] of g.nodes.entries()) if (n.isGroup) assert.ok(buildCard(g, k, { group: "" }).snippet.startsWith(n.info.preview.split("\n")[0]));
});

test("the sample list: one entry per file, grouped by slice type in a fixed order, with readable labels", () => {
  const idx = JSON.parse(readFileSync(join(samples, "index.json"), "utf8"));
  const files = graphFiles();
  assert.deepEqual(idx.map((e) => e.file).sort(), files.sort(), "every sample is listed exactly once");
  // an overlay is listed under the map of its own repository, and every overlay file is on exactly one map
  const listedOverlays = idx.flatMap((e) => (e.overlays || []).map((o) => o.file)).sort();
  assert.deepEqual(listedOverlays, readdirSync(samples).filter(isOverlay).sort(), "every overlay is on a map");
  for (const e of idx.filter((x) => x.overlays)) assert.equal(e.type, "map", `${e.file}: only a map has overlays`);
  const order = idx.map((e) => e.type).filter((t, i, a) => a.indexOf(t) === i);
  assert.deepEqual(order, ["blast-radius", "neighborhood", "map", "route-path", "symbol-calls", "shortest-path", "affected-tests", "duplicates", "external-deps"]);
  const contiguous = idx.every((e, i) => i === 0 || e.type === idx[i - 1].type || !idx.slice(0, i).some((p) => p.type === e.type));
  assert.ok(contiguous, "a type is never split into two runs");
  assert.ok(idx.every((e) => e.typeTitle && e.label && e.label.length > 6));
  assert.equal(new Set(idx.map((e) => `${e.type}|${e.label}`)).size, idx.length, "labels are unique within a type");
});

test("full versions: each trimmed sample has one, listed on its entry, complete, and the same slice with more in it", () => {
  const idx = JSON.parse(readFileSync(join(samples, "index.json"), "utf8"));
  const fullFiles = readdirSync(samples).filter((f) => f.endsWith(".full.json")).sort();
  assert.deepEqual(idx.filter((e) => e.full).map((e) => e.full).sort(), fullFiles, "every full file is on an entry, and every entry's file exists");
  assert.ok(fullFiles.length >= 10, "the samples the slicer trimmed have a full version");
  for (const e of idx) {
    const reduced = parseSlice(load(e.file));
    // a trimmed sample is offered in full; a complete one has nothing to add
    assert.equal(Boolean(e.full), reduced.meta.truncated, `${e.file}: a full version exactly when the reduced one was trimmed`);
    if (!e.full) continue;
    const full = parseSlice(load(e.full));
    assert.equal(full.kind, reduced.kind);
    assert.equal(full.meta.truncated, false, `${e.full} is complete`);
    assert.equal(e.fullNodes, full.nodes.length);
    assert.ok(full.nodes.length > reduced.nodes.length && full.edges.length >= reduced.edges.length, `${e.full} holds more`);
    if (reduced.target >= 0) assert.equal(full.nodes[full.target].file, reduced.nodes[reduced.target].file, "the same target");
    // everything in the reduced slice is in the full one
    const ids = new Set(full.nodes.map((n) => n.id));
    const missing = reduced.nodes.filter((n) => !ids.has(n.id));
    assert.equal(missing.length, 0, `${e.full} keeps every node of ${e.file} (missing ${missing.slice(0, 3).map((n) => n.id)})`);
    // and it lays out (every layout it can be shown in) with finite coordinates
    for (const view of reduced.meta.views ? reduced.meta.views.map((v) => v.id) : [undefined]) assert.ok(Array.from(layout(full, { view }).positions).every(Number.isFinite), `${e.full} ${view ?? ""}`);
  }
  // the minefield's invariants hold on the bigger packages slices too
  for (const f of fullFiles.filter((x) => x.includes("-deps."))) {
    const g = parseSlice(load(f));
    const L = layout(g);
    for (const a of L.mines) for (const b of L.mines) if (a.index < b.index) assert.ok(Math.hypot(a.x - b.x, a.z - b.z) >= a.radius + b.radius, `${f}: blast circles do not overlap`);
    for (const m of L.mines) assert.ok(Math.hypot(m.x, m.z) + m.radius <= L.field.radius + 1e-3, `${f}: inside the field`);
  }
});

test("each kind of slice says what its own truncation means; the blast-radius wording is not reused", () => {
  const say = (f) => parseSlice(load(f)).meta;
  assert.match(say("gitbucket-dups.json").truncationNote, /largest of \d+ duplicate groups/);
  assert.match(say("gitbucket-deps.json").truncationNote, /sample of the files that import/);
  assert.match(say("flask-tests-helpers.json").truncationNote, /\d+ of \d+ tests/);
  assert.equal(say("bookstack-blast-radius.json").truncationNote, undefined, "a blast radius keeps the default wording");
  for (const f of graphFiles()) {
    const m = say(f);
    if (m.truncated && !/-blast-radius|-neighborhood/.test(f)) assert.ok(m.truncationNote, `${f} has a truncation note`);
  }
});
