// SPDX-License-Identifier: AGPL-3.0-only
// core/layers.js - put the files of a repository map in layers, from the entry points down.
//
// A map has file-to-file dependency links and no entry point of its own, so an entry point is taken to be a file that no
// other (non-test) file depends on. A file's layer is the length of the LONGEST dependency chain from an entry point that
// leads to it, so every link runs from a layer to a deeper one and the foundation files everything shares are at the
// bottom. (The shortest distance would read better as "how far in" but leaves about half of the links pointing up or
// sideways, measured on the sample maps.) Tests are not entry points (they depend on the code, so they would fill the
// top): they are a band of their own above the code.
//
//   band 0  the test files (when the map has any)
//   band 1  the entry points: non-test files nothing non-test depends on
//   band k  files whose longest chain from an entry point is k - 1 links
//   last    files that cannot be placed (a loop with no dependent outside it, in a slice with no cycle block to collapse
//           it): named as such, not hidden
//
// Only the links that count are followed (the ones the slicer did not mark `soft`), and each import loop the slicer
// recorded (graph.meta.cycles) is one unit, so a loop sits together in one layer and cannot make the links run backwards.

/**
 * Returns { layerOf: Int32Array (band of every node), bands: [{ index, label, count }], entryPoints: number, hasTests }.
 * Band indexes are consecutive from 0 (a map with no tests starts at the entry points as band 0).
 */
export function computeLayers(graph) {
  const { nodes, edges } = graph;
  const n = nodes.length;
  const unit = Int32Array.from({ length: n }, (_, i) => i); // the unit (node, or first member of its loop) of each node
  for (const c of graph.meta?.cycles?.components || []) for (const m of c.members) unit[m] = c.members[0];
  const members = new Map();
  for (let i = 0; i < n; i++) {
    if (!members.has(unit[i])) members.set(unit[i], []);
    members.get(unit[i]).push(i);
  }
  const testUnit = new Map([...members].map(([u, list]) => [u, list.every((i) => nodes[i].isTest === true)]));
  const out = new Map([...members.keys()].map((u) => [u, new Set()]));
  const dependents = new Map([...members.keys()].map((u) => [u, new Set()]));
  for (const e of edges) {
    if (e.soft) continue;
    const a = unit[e.s];
    const b = unit[e.t];
    if (a === b) continue;
    out.get(a).add(b);
    dependents.get(b).add(a);
  }
  const code = [...members.keys()].filter((u) => !testUnit.get(u));
  const roots = code.filter((u) => ![...dependents.get(u)].some((p) => !testUnit.get(p)));
  // longest chain from an entry point: a file is placed once every (non-test) file that depends on it is placed
  const waiting = new Map(code.map((u) => [u, [...dependents.get(u)].filter((p) => !testUnit.get(p)).length]));
  const distance = new Map(roots.map((r) => [r, 0]));
  const ready = roots.slice();
  while (ready.length) {
    const v = ready.shift();
    for (const w of out.get(v)) {
      if (testUnit.get(w)) continue;
      distance.set(w, Math.max(distance.get(w) ?? 0, distance.get(v) + 1));
      waiting.set(w, waiting.get(w) - 1);
      if (waiting.get(w) === 0) ready.push(w);
    }
  }
  for (const u of [...distance.keys()]) if (waiting.get(u) > 0) distance.delete(u); // never fully placed: left for the last band
  const hasTests = [...testUnit.values()].some(Boolean);
  const deepest = Math.max(0, ...distance.values());
  const unreached = code.some((u) => !distance.has(u));
  // raw band: 0 tests, 1 entry points, 1 + d for distance d, then the unreached band
  const raw = new Int32Array(n);
  for (let i = 0; i < n; i++) {
    const u = unit[i];
    raw[i] = testUnit.get(u) ? 0 : distance.has(u) ? 1 + distance.get(u) : 2 + deepest;
  }
  // close the gaps (no tests: no band 0) so the bands are consecutive
  const used = [...new Set(raw)].sort((a, b) => a - b);
  const renumber = new Map(used.map((b, k) => [b, k]));
  const layerOf = Int32Array.from(raw, (b) => renumber.get(b));
  const label = (b) => (b === 0 ? "tests (they depend on the code)" : b === 1 ? "entry points (nothing depends on them)" : b === 2 + deepest ? "could not be placed (a loop nothing else leads to)" : `${b - 1} link${b === 2 ? "" : "s"} down`);
  const bands = used.map((b, k) => ({ index: k, label: label(b), count: layerOf.reduce((a, x) => a + (x === k ? 1 : 0), 0), kind: b === 0 ? "tests" : b === 1 ? "entry" : b === 2 + deepest && unreached ? "unreached" : "code" }));
  return { layerOf, bands, entryPoints: roots.reduce((a, u) => a + members.get(u).length, 0), hasTests };
}
