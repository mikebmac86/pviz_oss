// SPDX-License-Identifier: AGPL-3.0-only
// core/layout.js - place a Graph in 3D without a physics simulation, so the same slice gives the same picture.
//
// What the geometry means:
//   - distance from the centre = steps from the target (the target sits at the origin, each step out is a shell);
//   - direction from the centre = the group the file belongs to (by directory, language, cycle, or none; see group.js).
//     Each group owns a round patch of the sphere (a spherical cap), the same patch on every shell, so a group is a
//     cone from the centre out. The patch's area is proportional to the group's file count, and patches do not
//     overlap; there may be gaps between them;
//   - inside its patch on a shell, a group's files are spread evenly (equal area per file).
// A both-directions slice splits the sphere in two along the x axis: the files that depend on the target live in the
// hemisphere x < 0 (the left), the files it depends on in x > 0 (the right), and every circle lies wholly inside its
// own hemisphere, so no circle crosses the divide.
// Returns the positions, the shells, and the groups with their patches (for drawing the circles).

import { groupNodes } from "./group.js";
import { computeLayers } from "./layers.js";

const GOLDEN = Math.PI * (3 - Math.sqrt(5));

/** `m` evenly spread unit vectors along a spiral from pole to pole. */
export function fibonacciSphere(m) {
  const out = [];
  for (let i = 0; i < m; i++) {
    const y = m === 1 ? 0 : 1 - (i / (m - 1)) * 2;
    const r = Math.sqrt(Math.max(0, 1 - y * y));
    const a = i * GOLDEN;
    out.push([Math.cos(a) * r, y, Math.sin(a) * r]);
  }
  return out;
}

const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
function normalize(v) {
  const l = Math.hypot(v[0], v[1], v[2]) || 1;
  return [v[0] / l, v[1] / l, v[2] / l];
}

/** Two unit vectors perpendicular to `a` and to each other. */
export function tangentBasis(a) {
  const up = Math.abs(a[1]) > 0.95 ? [1, 0, 0] : [0, 1, 0];
  const t1 = normalize(cross(a, up));
  return { t1, t2: cross(a, t1) };
}

/** The unit vector at angle `theta` from the anchor `a`, in direction `phi` around it. */
export function onCap(a, basis, theta, phi) {
  const c = Math.cos(theta);
  const s = Math.sin(theta);
  const cp = Math.cos(phi);
  const sp = Math.sin(phi);
  return [
    c * a[0] + s * (cp * basis.t1[0] + sp * basis.t2[0]),
    c * a[1] + s * (cp * basis.t1[1] + sp * basis.t2[1]),
    c * a[2] + s * (cp * basis.t1[2] + sp * basis.t2[2]),
  ];
}

export function shellRadius(depth, opts) {
  return depth <= 0 ? 0 : opts.firstShell + (depth - 1) * opts.shellGap;
}

const HEMISPHERE_MARGIN = 0.04;
const POLES = { in: [-1, 0, 0], out: [1, 0, 0] };

/** `m` evenly spread unit vectors over the hemisphere around `pole` (index 0 nearest the pole). */
function hemisphere(m, pole) {
  const [X, Y, Z] = [pole, [0, 1, 0], [0, 0, 1]];
  const out = [];
  for (let i = 0; i < m; i++) {
    const cosT = 1 - (i + 0.5) / m; // equal area from the pole to the rim
    const sinT = Math.sqrt(Math.max(0, 1 - cosT * cosT));
    const a = i * GOLDEN;
    out.push([0, 1, 2].map((k) => cosT * X[k] + sinT * (Math.cos(a) * Y[k] + Math.sin(a) * Z[k])));
  }
  return out;
}

/**
 * Spread the group anchors so their patches do not overlap (deterministic relaxation). With `pole`, the anchors live
 * in the hemisphere around it and each patch is kept wholly inside the hemisphere; `members` are the group indexes
 * of that hemisphere (the others are left alone).
 */
function placeAnchors(alpha, counts, members = null, pole = null, anchors = null) {
  const ids = members || counts.map((c, i) => i);
  const order = ids.slice().sort((a, b) => counts[b] - counts[a] || a - b);
  anchors = anchors || new Array(counts.length);
  const start = pole ? hemisphere(Math.max(1, order.length), pole) : fibonacciSphere(Math.max(1, order.length));
  order.forEach((gi, rank) => (anchors[gi] = start[rank].slice()));
  const keepInside = (gi) => {
    if (!pole) return;
    const a = anchors[gi];
    const limit = Math.PI / 2 - alpha[gi] - HEMISPHERE_MARGIN; // the farthest the centre may be from the pole
    const cosT = Math.max(-1, Math.min(1, dot(a, pole)));
    if (Math.acos(cosT) <= limit) return;
    const perp = normalize([a[0] - cosT * pole[0], a[1] - cosT * pole[1], a[2] - cosT * pole[2]]);
    anchors[gi] = [0, 1, 2].map((k) => Math.cos(limit) * pole[k] + Math.sin(limit) * perp[k]);
  };
  for (let iter = 0; iter < 300; iter++) {
    let moved = 0;
    for (const gi of ids) if (counts[gi]) keepInside(gi);
    for (let ii = 0; ii < ids.length; ii++) {
      const i = ids[ii];
      if (!counts[i]) continue;
      for (let jj = ii + 1; jj < ids.length; jj++) {
        const j = ids[jj];
        if (!counts[j]) continue;
        const d = Math.acos(Math.max(-1, Math.min(1, dot(anchors[i], anchors[j]))));
        const need = alpha[i] + alpha[j] + 0.03;
        if (d >= need) continue;
        const chord = Math.hypot(anchors[i][0] - anchors[j][0], anchors[i][1] - anchors[j][1], anchors[i][2] - anchors[j][2]);
        const push = (0.3 * (need - d)) / Math.max(chord, 0.05);
        for (let k = 0; k < 3; k++) {
          const diff = anchors[i][k] - anchors[j][k];
          anchors[i][k] += diff * push;
          anchors[j][k] -= diff * push;
        }
        anchors[i] = normalize(anchors[i]);
        anchors[j] = normalize(anchors[j]);
        moved++;
      }
    }
    if (!moved) break;
  }
  for (const gi of ids) if (counts[gi]) keepInside(gi);
  return anchors;
}

/**
 * The line layout (meta.layout === "line", used for a path): step k sits at x = (k - last/2) * spacing, so the path
 * runs left to right and is centred on the origin; files of the same step are spread on a ring around the axis.
 */
function lineLayout(graph, opts) {
  const spacing = opts.stepSpacing ?? 170;
  const { nodes } = graph;
  const grouping = groupNodes(graph, opts);
  const last = Math.max(0, ...nodes.map((n) => n.depth));
  const xOf = (d) => (d - last / 2) * spacing;
  const byStep = new Map();
  nodes.forEach((n, i) => {
    if (!byStep.has(n.depth)) byStep.set(n.depth, []);
    byStep.get(n.depth).push(i);
  });
  const pos = new Float32Array(nodes.length * 3);
  let ringMax = 0;
  for (const [d, idxs] of byStep) {
    idxs.sort((a, b) => (nodes[a].file < nodes[b].file ? -1 : nodes[a].file > nodes[b].file ? 1 : 0));
    const m = idxs.length;
    const ring = m === 1 ? 0 : Math.min(150, 34 + 16 * m);
    ringMax = Math.max(ringMax, ring);
    idxs.forEach((idx, k) => {
      const a = (k / m) * Math.PI * 2 + d * 0.7; // each step is turned a little so the rings do not line up
      pos.set([xOf(d), Math.cos(a) * ring, Math.sin(a) * ring], idx * 3);
    });
  }
  const depths = [...byStep.keys()].sort((a, b) => a - b);
  return {
    positions: pos,
    maxRadius: Math.hypot((last / 2) * spacing, ringMax) + 20,
    halfLength: (last / 2) * spacing,
    shells: depths.map((d) => ({ depth: d, radius: 0, x: xOf(d) })),
    groups: grouping.groups.map((g) => ({ key: g.key, label: g.label, count: g.count, outer: 0, anchor: [0, 1, 0], alpha: 0, side: null })),
    groupOf: grouping.groupOf,
    grouping: { description: grouping.description, pathDepth: grouping.pathDepth, mode: grouping.mode, groups: grouping.groups.length, line: true },
    twoSided: false,
    line: true,
    ringRadius: ringMax,
  };
}

/**
 * The bipartite layout (meta.layout === "bipartite": packages and the files that import them, duplicate groups and the
 * files holding copies): the hubs (depth 1) on a disc at x = -gap, the files (depth 2) on a disc at x = +gap, the
 * edges running between the two. Each zone (group) is a pie sector of both discs, the same angles on both, so the
 * directory that owns a package faces the files that import it; inside a sector the heavier nodes sit nearer the
 * centre. Returns where to name each zone (on the rim of the file disc) and the sectors, for drawing and for tests.
 */
function bipartiteLayout(graph, opts) {
  const gap = opts.planeGap ?? 250;
  const { nodes } = graph;
  const grouping = groupNodes(graph, opts);
  const { groups } = grouping;
  const files = groups.map((g) => g.members.filter((i) => nodes[i].depth === 2));
  const hubs = groups.map((g) => g.members.filter((i) => nodes[i].depth === 1));
  const nFiles = files.reduce((a, m) => a + m.length, 0);
  const nHubs = hubs.reduce((a, m) => a + m.length, 0);
  const radiusFiles = Math.max(130, Math.min(300, 70 + 11 * Math.sqrt(nFiles)));
  const radiusHubs = Math.max(100, Math.min(260, 60 + 9 * Math.sqrt(nHubs)));

  // angular share of each zone: its files, plus half a share per hub (a zone with hubs only still gets room)
  const weight = groups.map((g, gi) => files[gi].length + 0.5 * hubs[gi].length);
  const live = groups.map((g, gi) => gi).filter((gi) => weight[gi] > 0);
  const total = live.reduce((a, gi) => a + weight[gi], 0) || 1;
  const sectors = new Array(groups.length).fill(null);
  let angle = -Math.PI / 2;
  const gapAngle = live.length > 1 ? 0.03 : 0;
  for (const gi of live) {
    const span = (weight[gi] / total) * (Math.PI * 2 - gapAngle * live.length);
    sectors[gi] = { a0: angle + gapAngle / 2, a1: angle + span + gapAngle / 2 };
    angle += span + gapAngle;
  }

  const pos = new Float32Array(nodes.length * 3);
  const CONJ = 0.6180339887498949;
  const place = (members, gi, radius, x) => {
    const s = sectors[gi];
    // heavier nodes first, so they take the smallest radii
    const order = members.slice().sort((p, q) => nodes[q].weight - nodes[p].weight || (nodes[p].file < nodes[q].file ? -1 : 1));
    order.forEach((idx, k) => {
      const u = (k + 0.5) / order.length;
      const r = radius * (0.12 + 0.88 * Math.sqrt(u));
      const frac = ((k + 0.5) * CONJ) % 1;
      const a = s.a0 + (s.a1 - s.a0) * (0.07 + 0.86 * frac);
      pos.set([x, Math.cos(a) * r, Math.sin(a) * r], idx * 3);
    });
  };
  for (const gi of live) {
    place(files[gi], gi, radiusFiles, gap);
    place(hubs[gi], gi, radiusHubs, -gap);
  }
  const groupPoints = groups.map((g, gi) => {
    const s = sectors[gi];
    if (!s) return null;
    const mid = (s.a0 + s.a1) / 2;
    return [gap, Math.cos(mid) * (radiusFiles + 22), Math.sin(mid) * (radiusFiles + 22)];
  });
  return {
    positions: pos,
    maxRadius: Math.hypot(gap, Math.max(radiusFiles, radiusHubs)) + 30,
    shells: [
      { depth: 1, radius: 0, x: -gap, ring: radiusHubs + 26 },
      { depth: 2, radius: 0, x: gap, ring: radiusFiles + 26 },
    ],
    groups: groups.map((g, gi) => ({ key: g.key, label: g.label, count: g.count, outer: files[gi].length + hubs[gi].length, anchor: [0, 1, 0], alpha: 0, side: null })),
    groupOf: grouping.groupOf,
    grouping: { description: grouping.description, pathDepth: grouping.pathDepth, mode: grouping.mode, groups: groups.length, bipartite: true },
    twoSided: false,
    bipartite: true,
    sectors,
    groupPoints,
    gap,
    radiusFiles,
    radiusHubs,
  };
}

/**
 * The calls layout (meta.layout === "calls": one function and its callers and callees). The symbol is at the origin, the
 * functions that call it are on a disc at x = -gap (the left) and the functions it calls on a disc at x = +gap (the right),
 * so the links run left to right, the way a call does. Functions of one group (a file, by default) are one pie sector of
 * their disc, the heavier (more call sites) nearer the centre. More than one symbol (a name several share) sit together at
 * the origin. Returns the sectors and where to name each group (on the rim of its disc), for drawing and for tests.
 */
function callsLayout(graph, opts) {
  const gap = opts.planeGap ?? 240;
  const { nodes } = graph;
  const grouping = groupNodes(graph, opts);
  const { groups } = grouping;
  const sideOf = (i) => (nodes[i].side === "out" ? 1 : -1); // callees on the right, callers on the left
  const members = groups.map((g) => g.members.filter((i) => nodes[i].depth > 0));
  const perSide = { "-1": 0, 1: 0 };
  members.forEach((m) => m.forEach((i) => (perSide[sideOf(i)] += 1)));
  const radiusOf = (count) => (count ? Math.max(100, Math.min(340, 60 + 16 * Math.sqrt(count))) : 0);
  const R = { "-1": radiusOf(perSide[-1]), 1: radiusOf(perSide[1]) };

  // each group is a pie sector of its side's disc, as wide as its share of that side's functions
  const sectors = new Array(groups.length).fill(null);
  const groupSide = groups.map((g, gi) => (members[gi].length ? sideOf(members[gi][0]) : 0));
  for (const side of [-1, 1]) {
    const live = groups.map((g, gi) => gi).filter((gi) => groupSide[gi] === side);
    const total = live.reduce((a, gi) => a + members[gi].length, 0) || 1;
    const gapAngle = live.length > 1 ? 0.04 : 0;
    let angle = -Math.PI / 2;
    for (const gi of live.sort((a, b) => members[b].length - members[a].length || a - b)) {
      const span = (members[gi].length / total) * (Math.PI * 2 - gapAngle * live.length);
      sectors[gi] = { a0: angle + gapAngle / 2, a1: angle + span + gapAngle / 2 };
      angle += span + gapAngle;
    }
  }
  const pos = new Float32Array(nodes.length * 3);
  const CONJ = 0.6180339887498949;
  groups.forEach((g, gi) => {
    const s = sectors[gi];
    if (!s) return;
    const side = groupSide[gi];
    const order = members[gi].slice().sort((p, q) => nodes[q].weight - nodes[p].weight || (nodes[p].id < nodes[q].id ? -1 : 1));
    order.forEach((idx, k) => {
      const u = (k + 0.5) / order.length;
      const r = R[side] * (0.14 + 0.86 * Math.sqrt(u));
      const a = s.a0 + (s.a1 - s.a0) * (0.07 + 0.86 * (((k + 0.5) * CONJ) % 1));
      pos.set([side * gap, Math.cos(a) * r, Math.sin(a) * r], idx * 3);
    });
  });
  // the symbol (or the symbols a name matched) at the origin, on a tiny ring when there are several
  const centre = nodes.map((n, i) => i).filter((i) => nodes[i].depth === 0);
  centre.forEach((idx, k) => {
    const rho = centre.length === 1 ? 0 : (opts.spacing ?? 14) * Math.sqrt(k + 0.5);
    pos.set([0, Math.cos(k * GOLDEN) * rho, Math.sin(k * GOLDEN) * rho], idx * 3);
  });
  const groupPoints = groups.map((g, gi) => {
    const s = sectors[gi];
    if (!s) return null;
    const mid = (s.a0 + s.a1) / 2;
    return [groupSide[gi] * gap, Math.cos(mid) * (R[groupSide[gi]] + 22), Math.sin(mid) * (R[groupSide[gi]] + 22)];
  });
  const shells = [];
  if (R[-1]) shells.push({ depth: 1, radius: 0, x: -gap, ring: R[-1] + 26, label: "callers: they call it" });
  shells.push({ depth: 0, radius: 0, x: 0, ring: centre.length > 1 ? 40 + 8 * Math.sqrt(centre.length) : 34, label: centre.length > 1 ? "the symbols" : "the symbol" });
  if (R[1]) shells.push({ depth: 1, radius: 0, x: gap, ring: R[1] + 26, label: "callees: it calls them" });
  return {
    positions: pos,
    maxRadius: Math.hypot(gap * 0.9, Math.max(R[-1], R[1], 40)) + 30,
    shells,
    groups: groups.map((g, gi) => ({ key: g.key, label: g.label, count: g.count, outer: members[gi].length, anchor: [0, 1, 0], alpha: 0, side: null })),
    groupOf: grouping.groupOf,
    grouping: { description: grouping.description, pathDepth: grouping.pathDepth, mode: grouping.mode, groups: groups.length, calls: true },
    twoSided: false,
    calls: true,
    sectors,
    groupPoints,
    gap,
  };
}

/**
 * The minefield layout (meta.layout === "field", used for external packages): one round floor with a rim, the packages
 * on it as mines, and each mine's importing files on a dome (a blast zone) over it. The floor circle of a dome grows
 * with its file count and the circles never overlap. A file that imports several packages sits in the dome of the
 * one with the most importers (its home mine); its other edges cross the field. Mines of the same zone (directory)
 * are drawn towards the same part of the field; zone names ring the rim.
 *
 * Options: `exclude` (package node indexes): those packages are taken out. Their mines go, and every file that had one
 * as its home moves to the next-best home, the most-imported package it still imports; a file that imports none of
 * the remaining packages has no place and is hidden. `hide` (Uint8Array over the nodes): files switched off (tests or
 * source) take no room: they are not placed, and the domes are sized by the files that remain. `seed` (Map: package index -> [x, z]): start from these places
 * instead of the zones' (mines stay where they are unless the domes that grew need the room).
 * Returns the mines (centre on the floor, radius), the home mine of every node, which nodes are hidden, which files
 * still import several packages, the field radius and the zone names' places.
 */
function fieldLayout(graph, opts) {
  const { nodes, edges } = graph;
  const n = nodes.length;
  const grouping = groupNodes(graph, opts);
  const { groups } = grouping;
  const excluded = new Set(opts.exclude || []);
  const hide = opts.hide || null;
  const pkgs = nodes.map((nd, i) => i).filter((i) => nodes[i].isPackage && !excluded.has(i));
  const listed = new Map(pkgs.map((p) => [p, 0]));
  for (const e of edges) if (listed.has(e.t)) listed.set(e.t, listed.get(e.t) + 1);
  // the package with the most importers: its full importer count (the slice's weight for the package), then the
  // importers listed in the slice, then the name
  const moreImported = (a, b) => nodes[a].weight - nodes[b].weight || listed.get(a) - listed.get(b) || (nodes[a].id < nodes[b].id ? 1 : -1);
  const home = new Int32Array(n).fill(-1);
  const imports = new Int32Array(n); // how many of the remaining packages a file imports
  for (const p of pkgs) home[p] = p;
  for (const e of edges) {
    if (!listed.has(e.t) || nodes[e.s].isPackage || hide?.[e.s]) continue;
    imports[e.s]++;
    if (home[e.s] < 0 || moreImported(e.t, home[e.s]) > 0) home[e.s] = e.t;
  }
  const hidden = new Uint8Array(n);
  const shared = new Uint8Array(n);
  let hiddenFiles = 0;
  for (let i = 0; i < n; i++) {
    if (nodes[i].isPackage) hidden[i] = excluded.has(i) ? 1 : 0;
    else if (hide?.[i]) hidden[i] = 1; // switched off: not counted among the files that lost their package
    else if (home[i] < 0) {
      hidden[i] = 1;
      hiddenFiles++;
    }
    else shared[i] = imports[i] > 1 ? 1 : 0;
  }

  const files = new Map(pkgs.map((p) => [p, []]));
  for (let i = 0; i < n; i++) if (!nodes[i].isPackage && home[i] >= 0) files.get(home[i]).push(i);
  const PAD = 10;
  const radius = new Map(pkgs.map((p) => [p, files.get(p).length ? Math.min(110, 20 + 8 * Math.sqrt(files.get(p).length)) : 18]));
  const area = pkgs.reduce((a, p) => a + Math.PI * (radius.get(p) + PAD) ** 2, 0);
  const biggest = Math.max(0, ...pkgs.map((p) => radius.get(p) + PAD));
  const seed = opts.seed instanceof Map ? opts.seed : null;
  const seeded = (p) => seed?.has(p);
  let F = Math.max(biggest * 1.4, Math.sqrt(area / 0.45 / Math.PI), ...pkgs.filter(seeded).map((p) => Math.hypot(...seed.get(p)) + radius.get(p) + PAD));

  // zone sectors, by the floor area their mines need; each mine's target is a point of its zone's sector
  const zoneOf = (p) => grouping.groupOf[p];
  const need = groups.map(() => 0);
  for (const p of pkgs) need[zoneOf(p)] += (radius.get(p) + PAD) ** 2;
  const live = groups.map((g, gi) => gi).filter((gi) => need[gi] > 0);
  const totalNeed = live.reduce((a, gi) => a + need[gi], 0) || 1;
  const sectors = new Array(groups.length).fill(null);
  let angle = -Math.PI / 2;
  for (const gi of live) {
    const span = (need[gi] / totalNeed) * Math.PI * 2;
    sectors[gi] = { a0: angle, a1: angle + span };
    angle += span;
  }
  const unit = new Map(); // a mine's zone target, as a fraction of the field radius
  for (const gi of live) {
    const ps = pkgs.filter((p) => zoneOf(p) === gi).sort((a, b) => radius.get(b) - radius.get(a) || (nodes[a].id < nodes[b].id ? -1 : 1));
    const s = sectors[gi];
    ps.forEach((p, k) => {
      const a = s.a0 + (s.a1 - s.a0) * (0.12 + 0.76 * ((k * 0.6180339887498949 + 0.5 / ps.length) % 1));
      const rr = 0.25 + 0.6 * Math.sqrt((k + 0.5) / ps.length);
      unit.set(p, [Math.cos(a) * rr, Math.sin(a) * rr]);
    });
  }
  const target = (p) => (seeded(p) ? seed.get(p) : [unit.get(p)[0] * F, unit.get(p)[1] * F]);

  // relax: push overlapping circles apart, pull each gently to its target, keep every circle inside the rim
  const pos = new Map(pkgs.map((p) => [p, target(p).slice()]));
  const overlaps = () => {
    for (let i = 0; i < pkgs.length; i++)
      for (let j = i + 1; j < pkgs.length; j++) {
        const a = pos.get(pkgs[i]);
        const b = pos.get(pkgs[j]);
        if (Math.hypot(a[0] - b[0], a[1] - b[1]) < radius.get(pkgs[i]) + radius.get(pkgs[j]) + PAD - 0.5) return true;
      }
    return false;
  };
  for (let attempt = 0; attempt < 12; attempt++) {
    for (let iter = 0; iter < 500; iter++) {
      let moved = 0;
      const pull = 0.03 * Math.max(0, 1 - iter / 350); // the pull to the target fades, the last passes only separate
      for (const p of pkgs) {
        const a = pos.get(p);
        const t = target(p);
        a[0] += (t[0] - a[0]) * pull;
        a[1] += (t[1] - a[1]) * pull;
      }
      for (let i = 0; i < pkgs.length; i++)
        for (let j = i + 1; j < pkgs.length; j++) {
          const a = pos.get(pkgs[i]);
          const b = pos.get(pkgs[j]);
          let dx = a[0] - b[0];
          let dz = a[1] - b[1];
          let d = Math.hypot(dx, dz);
          const want = radius.get(pkgs[i]) + radius.get(pkgs[j]) + PAD;
          if (d >= want) continue;
          if (d < 1e-6) {
            dx = 1;
            dz = 0;
            d = 1;
          }
          const push = (want - d) / 2 / d;
          a[0] += dx * push;
          a[1] += dz * push;
          b[0] -= dx * push;
          b[1] -= dz * push;
          moved++;
        }
      for (const p of pkgs) {
        const a = pos.get(p);
        const lim = F - radius.get(p) - 6;
        const d = Math.hypot(a[0], a[1]);
        if (d > lim && d > 0) {
          a[0] *= lim / d;
          a[1] *= lim / d;
        }
      }
      if (!moved && pull === 0) break;
    }
    if (!overlaps()) break;
    F *= 1.08; // still crowded: a bigger field (zone targets scale with it)
    for (const p of pkgs) pos.set(p, target(p).slice());
  }
  // the rim hugs the mines
  F = pkgs.length ? Math.max(...pkgs.map((p) => Math.hypot(...pos.get(p)) + radius.get(p))) + 14 : 80;

  const out = new Float32Array(n * 3); // hidden nodes stay at the origin; they are not drawn
  const mines = [];
  for (const p of pkgs) {
    const [cx, cz] = pos.get(p);
    const R = radius.get(p);
    out.set([cx, 0, cz], p * 3);
    const mem = files.get(p).slice().sort((a, b) => nodes[b].weight - nodes[a].weight || (nodes[a].file < nodes[b].file ? -1 : 1));
    mem.forEach((idx, k) => {
      const cosT = 1 - ((k + 0.5) / mem.length) * 0.88; // equal area over the dome, down to about 28 degrees above the floor
      const sinT = Math.sqrt(Math.max(0, 1 - cosT * cosT));
      const phi = k * GOLDEN;
      out.set([cx + R * sinT * Math.cos(phi), R * cosT, cz + R * sinT * Math.sin(phi)], idx * 3);
    });
    mines.push({ index: p, x: cx, z: cz, radius: R, files: mem.length });
  }
  const groupPoints = groups.map((g, gi) => {
    const s = sectors[gi];
    if (!s) return null;
    const mid = (s.a0 + s.a1) / 2;
    return [Math.cos(mid) * (F + 26), 0, Math.sin(mid) * (F + 26)];
  });
  const shown = (g) => g.members.filter((i) => !hidden[i]).length;
  return {
    positions: out,
    maxRadius: F + 40,
    kind: "field",
    shells: [],
    groups: groups.map((g) => ({ key: g.key, label: g.label, count: shown(g), outer: shown(g), anchor: [0, 1, 0], alpha: 0, side: null })),
    groupOf: grouping.groupOf,
    grouping: { description: grouping.description, pathDepth: grouping.pathDepth, mode: grouping.mode, groups: groups.length, field: true },
    twoSided: false,
    field: { radius: F },
    mines,
    homeOf: home,
    hidden,
    shared,
    hiddenFiles,
    excluded: [...excluded],
    sectors,
    groupPoints,
  };
}

/**
 * Move a mine of a minefield layout (in place) so its centre is at (x, z) on the floor, kept inside the rim. With
 * `withFiles` the files whose home it is (L.homeOf) move by the same amount; without, only the mine does. Returns the
 * place it ended up.
 */
export function moveMine(L, index, x, z, { withFiles = true } = {}) {
  const m = L.mines.find((q) => q.index === index);
  if (!m) return null;
  const limit = Math.max(0, L.field.radius - m.radius - 6);
  const d = Math.hypot(x, z);
  if (d > limit && d > 0) {
    x *= limit / d;
    z *= limit / d;
  }
  const dx = x - m.x;
  const dz = z - m.z;
  const pos = L.positions;
  const shift = (i) => {
    pos[i * 3] += dx;
    pos[i * 3 + 2] += dz;
  };
  shift(index);
  if (withFiles) for (let i = 0; i < L.homeOf.length; i++) if (i !== index && L.homeOf[i] === index) shift(i);
  m.x = x;
  m.z = z;
  return { x, z };
}

/** The layout to use for a graph: the caller's `view` when the slice offers it (meta.views), else the slice's own. */
export function chooseView(graph, view) {
  const views = graph.meta?.views;
  return Array.isArray(views) && views.some((v) => v.id === view) ? view : graph.meta?.layout;
}

/**
 * The layers view (a map's "layers" view): the files in bands from the entry points down (see core/layers.js). Each band is a
 * horizontal disc, the test band and then the entry points at the top and the deeper layers below, so the links run downward.
 * A directory keeps the same pie sector on every disc (its share of all the files), so a directory is a column through the
 * discs and the flow between directories can be followed; inside a sector the most depended-on files sit nearest the centre.
 * `nodeDepth` is the band of every node, counted from 1, for the layers slider.
 */
function layersLayout(graph, opts) {
  const gapY = opts.layerGap ?? 120;
  const { nodes } = graph;
  const layers = computeLayers(graph);
  const nb = layers.bands.length;
  const grouping = groupNodes(graph, opts);
  const { groups } = grouping;
  const yOf = (b) => ((nb - 1) / 2 - b) * gapY; // band 0 at the top
  const byBand = groups.map(() => Array.from({ length: nb }, () => []));
  groups.forEach((g, gi) => g.members.forEach((i) => byBand[gi][layers.layerOf[i]].push(i)));
  const radiusOf = (count) => (count ? Math.max(130, Math.min(340, 90 + 12 * Math.sqrt(count))) : 110);
  const R = layers.bands.map((b) => radiusOf(b.count));
  // one pie sector per group, the same on every disc, as wide as the group's share of all the files
  const live = groups.map((g, gi) => gi).filter((gi) => groups[gi].count > 0).sort((a, b) => groups[b].count - groups[a].count || a - b);
  const total = live.reduce((a, gi) => a + groups[gi].count, 0) || 1;
  const sectors = new Array(groups.length).fill(null);
  const gapAngle = live.length > 1 ? 0.03 : 0;
  let angle = -Math.PI / 2;
  for (const gi of live) {
    const span = (groups[gi].count / total) * (Math.PI * 2 - gapAngle * live.length);
    sectors[gi] = { a0: angle + gapAngle / 2, a1: angle + span + gapAngle / 2 };
    angle += span + gapAngle;
  }
  const pos = new Float32Array(nodes.length * 3);
  const CONJ = 0.6180339887498949;
  groups.forEach((g, gi) => {
    const s = sectors[gi];
    if (!s) return;
    for (let b = 0; b < nb; b++) {
      const order = byBand[gi][b].slice().sort((p, q) => nodes[q].weight - nodes[p].weight || (nodes[p].file < nodes[q].file ? -1 : 1));
      order.forEach((idx, k) => {
        const u = (k + 0.5) / order.length;
        const r = R[b] * (0.12 + 0.88 * Math.sqrt(u));
        const a = s.a0 + (s.a1 - s.a0) * (0.07 + 0.86 * (((k + 0.5) * CONJ) % 1));
        pos.set([Math.cos(a) * r, yOf(b), Math.sin(a) * r], idx * 3);
      });
    }
  });
  // name each group at the rim of the disc where it has the most files
  const groupPoints = groups.map((g, gi) => {
    const s = sectors[gi];
    if (!s) return null;
    let best = 0;
    for (let b = 1; b < nb; b++) if (byBand[gi][b].length > byBand[gi][best].length) best = b;
    const mid = (s.a0 + s.a1) / 2;
    return [Math.cos(mid) * (R[best] + 22), yOf(best), Math.sin(mid) * (R[best] + 22)];
  });
  const nodeDepth = Int32Array.from(layers.layerOf, (b) => b + 1);
  return {
    positions: pos,
    maxRadius: Math.hypot(Math.max(...R), ((nb - 1) / 2) * gapY) + 40,
    shells: layers.bands.map((b, k) => ({ depth: k + 1, radius: 0, y: yOf(k), ring: R[k] + 24, label: `${b.label} · ${b.count}` })),
    groups: groups.map((g) => ({ key: g.key, label: g.label, count: g.count, outer: g.count, anchor: [0, 1, 0], alpha: 0, side: null })),
    groupOf: grouping.groupOf,
    grouping: { description: grouping.description, pathDepth: grouping.pathDepth, mode: grouping.mode, groups: groups.length, layers: true },
    twoSided: false,
    layers: true,
    layerInfo: layers,
    nodeDepth,
    sectors,
    groupPoints,
  };
}

/**
 * The cycles view (a map's "cycles" view): one import loop, as the slicer recorded it (graph.meta.cycles). The files of
 * the loop are on the first shell and every other file of the repository on the second, where it is drawn faint, so
 * the loop reads as a knot in a larger whole. Directories keep their cones, so the loop shows which directories it is
 * made of. Only links between two files of the loop are drawn (`edgeKind`: 2 counts toward the cycle, 1 does not, 0 is
 * not drawn). Options: `component`, the loop's index (0 is the largest).
 */
function cyclesLayout(graph, options) {
  const comps = graph.meta.cycles?.components || [];
  const pick = comps.length ? Math.min(comps.length - 1, Math.max(0, Math.trunc(Number(options.component) || 0))) : 0;
  const member = new Uint8Array(graph.nodes.length);
  for (const m of comps[pick]?.members || []) member[m] = 1;
  const nodes = graph.nodes.map((nd, i) => ({ ...nd, depth: member[i] ? 1 : 2 }));
  const L = layout({ ...graph, target: -1, nodes, meta: { ...graph.meta, views: undefined, layout: undefined, twoSided: false } }, { ...options, view: undefined });
  const edgeKind = new Uint8Array(graph.edges.length);
  graph.edges.forEach((e, k) => (edgeKind[k] = member[e.s] && member[e.t] ? (e.soft ? 1 : 2) : 0));
  const faint = new Uint8Array(graph.nodes.length);
  for (let i = 0; i < faint.length; i++) faint[i] = member[i] ? 0 : 1;
  return { ...L, kind: "cycles", faint, member, edgeKind, component: pick, components: comps.length };
}

export function layout(graph, options = {}) {
  const kind = chooseView(graph, options.view);
  if (kind === "cycles" && graph.meta.cycles?.components?.length) return cyclesLayout(graph, options);
  if (kind === "layers") return { ...layersLayout(graph, options), kind };
  if (kind === "field") return fieldLayout(graph, options);
  if (kind === "bipartite") return { ...bipartiteLayout(graph, { planeGap: 250, ...options }), kind };
  if (kind === "calls") return { ...callsLayout(graph, { planeGap: 240, ...options }), kind };
  if (kind === "line") return { ...lineLayout(graph, { stepSpacing: 170, ...options }), kind };
  const opts = { firstShell: 120, shellGap: 110, fill: 0.6, spacing: 11, ...options };
  const { nodes } = graph;
  const grouping = groupNodes(graph, opts);
  const { groups } = grouping;
  const pos = new Float32Array(nodes.length * 3);

  // only files off the centre take room on the sphere
  const counts = groups.map((g) => g.members.filter((i) => nodes[i].depth > 0).length);
  const total = counts.reduce((a, b) => a + b, 0) || 1;
  const twoSided = grouping.twoSided === true;
  let alpha;
  let anchors;
  if (twoSided) {
    // each hemisphere is shared among its own groups: a patch takes the fraction fill * count/side-total of it
    const sideTotal = { in: 0, out: 0 };
    groups.forEach((g, gi) => (sideTotal[g.side] += counts[gi]));
    alpha = groups.map((g, gi) => (counts[gi] === 0 ? 0 : Math.min(Math.PI / 2 - 0.08, Math.max(0.1, Math.acos(Math.max(-1, 1 - (opts.fill * counts[gi]) / (sideTotal[g.side] || 1)))))));
    anchors = new Array(groups.length);
    for (const side of ["in", "out"]) {
      const members = groups.map((g, gi) => gi).filter((gi) => groups[gi].side === side);
      if (members.length) placeAnchors(alpha, counts, members, POLES[side], anchors);
    }
    groups.forEach((g, gi) => (anchors[gi] ||= POLES[g.side || "in"].slice()));
  } else {
    // a patch covering the fraction fill * count/total of the sphere: the area fraction of a cap is (1 - cos(alpha)) / 2
    alpha = counts.map((c) => (c === 0 ? 0 : Math.max(0.1, Math.acos(Math.max(-1, 1 - (2 * opts.fill * c) / total)))));
    anchors = counts.length === 1 ? [[0, 1, 0]] : placeAnchors(alpha, counts);
    if (counts.length === 1) alpha[0] = Math.PI; // one group: the whole sphere
  }

  let maxRadius = 0;
  groups.forEach((g, gi) => {
    const byDepth = new Map();
    for (const i of g.members) {
      const d = nodes[i].depth;
      if (!byDepth.has(d)) byDepth.set(d, []);
      byDepth.get(d).push(i);
    }
    for (const [depth, members] of byDepth) {
      members.sort((a, b) => (nodes[a].file < nodes[b].file ? -1 : nodes[a].file > nodes[b].file ? 1 : 0));
      const r = shellRadius(depth, opts);
      maxRadius = Math.max(maxRadius, r);
      if (r === 0) {
        // the target (normally one node) is the origin; any more sit on a tiny ring so they do not overlap
        members.forEach((idx, k) => {
          const a = k * GOLDEN;
          const rho = members.length === 1 ? 0 : opts.spacing * Math.sqrt(k + 0.5);
          pos.set([Math.cos(a) * rho, 0, Math.sin(a) * rho], idx * 3);
        });
        continue;
      }
      const a = anchors[gi];
      const basis = tangentBasis(a);
      const m = members.length;
      const cosA = Math.cos(alpha[gi]);
      members.forEach((idx, k) => {
        const cosT = 1 - (1 - cosA) * ((k + 0.5) / m); // equal area per file inside the patch
        const theta = Math.acos(Math.max(-1, Math.min(1, cosT)));
        const p = onCap(a, basis, theta, k * GOLDEN + depth * 0.9);
        pos.set([p[0] * r, p[1] * r, p[2] * r], idx * 3);
      });
    }
  });

  const depths = [...new Set(nodes.map((n) => n.depth))].sort((x, y) => x - y);
  return {
    positions: pos,
    maxRadius,
    shells: depths.map((d) => ({ depth: d, radius: shellRadius(d, opts) })),
    groups: groups.map((g, gi) => ({ key: g.key, label: g.label, count: g.count, outer: counts[gi], anchor: anchors[gi], alpha: alpha[gi], side: g.side })),
    twoSided,
    kind: "sphere",
    groupOf: grouping.groupOf,
    grouping: { description: grouping.description, pathDepth: grouping.pathDepth, mode: grouping.mode, groups: groups.length },
  };
}
