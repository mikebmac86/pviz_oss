// SPDX-License-Identifier: AGPL-3.0-only
// @vitest-environment node
// The 3D slice viewer (lib/sliceviewer), ported from the prototype's node:test suite. It reads the same samples the site serves.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "vitest";
import { fileURLToPath } from "node:url";

import { layout } from "@/lib/sliceviewer/core/layout.js";
import { parseSlice } from "@/lib/sliceviewer/core/slice.js";
import { nodeColors } from "@/lib/sliceviewer/core/style.js";
import { keyRows } from "@/lib/sliceviewer/ui/key.js";

const samples = join(dirname(fileURLToPath(import.meta.url)), "..", "..", "public", "samples", "slice-viewer");
const graphOf = (f) => parseSlice(readFileSync(join(samples, f), "utf8"));
/** The legend the renderer would report for this graph and colour mode. */
function legendOf(g, colorBy, view) {
  const L = layout(g, { view });
  return nodeColors(g, colorBy, { groups: L.groups, groupOf: L.groupOf, hidden: L.hidden }).legend;
}
const rowsFor = (f, colorBy, view) => {
  const g = graphOf(f);
  return keyRows({ graph: g, colorBy, legend: legendOf(g, colorBy, view), kind: layout(g, { view }).kind });
};

test("duplicates: the key names the group categories and says files keep their zone colours; the zones are not in it", () => {
  const rows = rowsFor("bookstack-dups.json", "group");
  assert.ok(rows.some((r) => r.ring === "light" && /^duplicate group: code block$/.test(r.text)), "a category, ringed like the group dots");
  assert.ok(rows.some((r) => /file holding copies/.test(r.text) && /zone/.test(r.text)));
  assert.ok(rows.length <= 5 && !rows.some((r) => /^(app|resources|tests|lang)/.test(r.text)), "no zone entries");
  // every row of colour has the colour the side legend uses for it
  const g = graphOf("bookstack-dups.json");
  const legend = legendOf(g, "group");
  for (const r of rows.filter((x) => x.ring === "light")) assert.equal(legend.find((e) => e.label === r.text).color, r.color);
});

test("the minefield's key explains the amber ring and the white rim; not shown for the facing discs (no rings there)", () => {
  const rows = rowsFor("gitbucket-deps.json", "group");
  assert.ok(rows.some((r) => r.ring === "amber" && /package/.test(r.text)));
  assert.ok(rows.some((r) => r.ring === "white" && /other listed packages/.test(r.text)));
  const discs = rowsFor("gitbucket-deps.json", "group", "bipartite");
  assert.ok(!discs.some((r) => r.ring === "amber"));
});

test("small colour modes are in the key; the long ones (zone, directory, language) never are", () => {
  const g = graphOf("lobsters-neighborhood.json");
  for (const mode of ["group", "directory", "language"]) {
    const legend = legendOf(g, mode);
    if (mode !== "language") assert.ok(legend.length > 6, `${mode} has a long legend here`);
    assert.ok(!keyRows({ graph: g, colorBy: mode, legend, kind: "sphere" }).some((r) => r.color && !r.ring), `${mode}: no colour rows`);
  }
  const depth = keyRows({ graph: g, colorBy: "depth", legend: legendOf(g, "depth"), kind: "sphere" });
  const colours = (rows) => rows.filter((r) => r.color && !r.ring);
  assert.equal(colours(depth).length, legendOf(g, "depth").length, "every distance colour is in the key");
  assert.ok(depth.every((r) => r.text));
  const side = keyRows({ graph: g, colorBy: "side", legend: legendOf(g, "side"), kind: "sphere" });
  assert.equal(colours(side).length, 3);
  assert.ok(colours(side).some((r) => /depends on the target/.test(r.text)));
});

test("rims that are drawn are explained: import cycles and both-ways files, only where they exist", () => {
  const withCycle = graphOf("bookstack-blast-radius.json");
  if (withCycle.nodes.some((n) => n.sccSize > 1)) assert.ok(keyRows({ graph: withCycle, colorBy: "group", legend: legendOf(withCycle, "group"), kind: "sphere" }).some((r) => r.ring === "red"));
  const cyc = graphOf("flask-blast-radius.json");
  cyc.nodes[1].sccSize = 2; // make sure there is one
  assert.ok(keyRows({ graph: cyc, colorBy: "group", legend: [], kind: "sphere" }).some((r) => r.ring === "red"), "a cycle rim is explained");
  assert.ok(!keyRows({ graph: cyc, colorBy: "cycle", legend: [], kind: "sphere" }).some((r) => r.ring === "red"), "but not when the colour already says it");
  const none = graphOf("flask-map.json");
  none.nodes.forEach((n) => (n.sccSize = 1));
  assert.deepEqual(keyRows({ graph: none, colorBy: "group", legend: [], kind: "sphere" }), [], "nothing to say: no key");
  const two = graphOf("lobsters-neighborhood.json");
  two.nodes.forEach((n) => (n.sccSize = 1));
  const twoWay = two.nodes.some((n) => n.twoWay);
  assert.equal(keyRows({ graph: two, colorBy: "group", legend: [], kind: "sphere" }).some((r) => /both ways/.test(r.text)), twoWay && Boolean(two.meta.twoSided));
});

test("a key that would be long is not shown at all", () => {
  const g = graphOf("flask-blast-radius.json");
  const many = Array.from({ length: 7 }, (_, i) => ({ label: `x${i}`, color: "#fff", count: 1, hub: false }));
  assert.equal(keyRows({ graph: g, colorBy: "depth", legend: many, kind: "sphere" }).filter((r) => r.color).length, 0, "a colour mode of seven entries is left to the side legend");
  const hubs = Array.from({ length: 7 }, (_, i) => ({ label: `hub${i}`, color: "#fff", count: 1, hub: true }));
  assert.equal(keyRows({ graph: g, colorBy: "group", legend: hubs, kind: "sphere" }).filter((r) => r.ring === "light").length, 0);
  // never more than eight rows in all
  const dense = graphOf("gitbucket-deps.json");
  dense.nodes.forEach((n) => (n.sccSize = 2));
  const six = Array.from({ length: 6 }, (_, i) => ({ label: `y${i}`, color: "#fff", count: 1, hub: false }));
  assert.ok(keyRows({ graph: dense, colorBy: "depth", legend: six, kind: "field" }).length === 0 || keyRows({ graph: dense, colorBy: "depth", legend: six, kind: "field" }).length <= 8);
  assert.equal(keyRows({ graph: dense, colorBy: "depth", legend: six, kind: "field" }).length, 0, "six colours + three symbols = nine rows: no key");
});
