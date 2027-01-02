// SPDX-License-Identifier: AGPL-3.0-only
// render/canvas.js - draw a laid-out Graph on a 2D canvas with a perspective camera.
//
// The renderer is the only part that touches a canvas; it takes everything it needs in `state` and keeps no
// other state than caches. Replacing it (for example with WebGL) does not touch core/.
//
// state = {
//   graph, positions, shells, cam, width, height,
//   style:  { colorBy, sizeBy, nodeScale, edgeBoldness, edges: "all" | "focus" | "none", maxDepth, labels, rings, halos, groupLabels },
//   groups, groupOf, groupFocus          // the layout's groups (round patches), the group of each node, the group to
//                                        // emphasise (-1: none; else the hovered or selected node's group is lit)
//   hover, selected                      // node indexes or -1
// }

import { cameraFrame, makeProjection, pick, project } from "../core/camera.js";
import { onCap, tangentBasis } from "../core/layout.js";
import { nodeColors, nodeRadii, zoneColor } from "../core/style.js";

const BG = "#020617";
const EDGE_DIM = "#94a3b8";
const EDGE_OUT = "#38bdf8"; // the selected file depends on the other end
const EDGE_IN = "#34d399"; //  the other end depends on the selected file
const CYCLE_RIM = "#f87171";
const CYCLE_LINK = "#f59e0b"; // a link that counts toward the selected import cycle
const ACCENT_LINK = "#2dd4bf"; // a link that is new in a revision
const RING_SEGMENTS = 96;
const CAP_SEGMENTS = 44;
const CAP_RINGS = 3; // the outline and two rings inside it
const CAP_SPOKES = 8;
const CAP_POINTS = CAP_RINGS * (CAP_SEGMENTS + 1) + CAP_SPOKES * (CAP_RINGS + 1);

/** The last two path segments of a group name, with an ellipsis when something was cut off. */
export function shortName(label) {
  const arrow = /^([←→]) /.exec(label);
  const text = arrow ? label.slice(2) : label;
  const parts = text.split("/").filter(Boolean);
  const short = parts.length > 2 ? `…/${parts.slice(-2).join("/")}` : text;
  return arrow ? `${arrow[1]} ${short}` : short;
}

export function createRenderer(canvas) {
  const ctx = canvas.getContext("2d");
  let proj = makeProjection(0);
  let visible = new Uint8Array(0);
  let emptyZone = null; // per group: true when every one of its files is hidden (its circle and name are not drawn)
  let cache = { graph: null, colorBy: null, sizeBy: null, scale: null, colors: [], legend: [], radii: new Float32Array(0) };
  const ringPts = new Float32Array((RING_SEGMENTS + 1) * 3);
  const ringProj = makeProjection(RING_SEGMENTS + 1);
  const capPts = new Float32Array(CAP_POINTS * 3);
  const capProj = makeProjection(CAP_POINTS);
  const spokePts = new Float32Array(9 * 3);
  const spokeProj = makeProjection(9);
  const tipPt = new Float32Array(3);
  const tipProj = makeProjection(1);
  const FIELD_SEG = 40;
  const fieldPts = new Float32Array((FIELD_SEG + 1) * 3 * 3);
  const fieldProj = makeProjection((FIELD_SEG + 1) * 3);
  const postPts = new Float32Array(48 * 2 * 3);
  const postProj = makeProjection(48 * 2);

  function prepare(state) {
    const { graph, style } = state;
    const scale = style.nodeScale ?? 1;
    if (cache.graph !== graph || cache.colorBy !== style.colorBy || cache.sizeBy !== style.sizeBy || cache.scale !== scale || cache.groups !== state.groups || cache.hidden !== state.hidden) {
      const c = nodeColors(graph, style.colorBy, { groups: state.groups, groupOf: state.groupOf, hidden: state.hidden });
      // the user's node-size factor is in the radii, so drawing, labels and picking all use the same size
      const radii = nodeRadii(graph, style.sizeBy).map((r) => r * scale);
      cache = { graph, colorBy: style.colorBy, sizeBy: style.sizeBy, scale, groups: state.groups, hidden: state.hidden, colors: c.colors, legend: c.legend, radii };
    }
    const n = graph.nodes.length;
    if (proj.x.length !== n) {
      proj = makeProjection(n);
      visible = new Uint8Array(n);
    }
  }

  function drawRings(state) {
    const { shells, cam, width, height } = state;
    ctx.lineWidth = 1;
    for (const sh of shells) {
      if (sh.radius === 0 || sh.depth > state.style.maxDepth) continue;
      ctx.strokeStyle = "rgba(148,163,184,0.10)";
      for (let plane = 0; plane < 3; plane++) {
        for (let k = 0; k <= RING_SEGMENTS; k++) {
          const a = (k / RING_SEGMENTS) * Math.PI * 2;
          const c = Math.cos(a) * sh.radius;
          const s = Math.sin(a) * sh.radius;
          ringPts[k * 3] = plane === 2 ? 0 : c;
          ringPts[k * 3 + 1] = plane === 0 ? 0 : plane === 1 ? s : c;
          ringPts[k * 3 + 2] = plane === 2 ? s : plane === 0 ? s : 0;
        }
        project(ringPts, RING_SEGMENTS + 1, cam, width, height, ringProj);
        ctx.beginPath();
        let pen = false;
        for (let k = 0; k <= RING_SEGMENTS; k++) {
          if (!ringProj.v[k]) {
            pen = false;
            continue;
          }
          if (pen) ctx.lineTo(ringProj.x[k], ringProj.y[k]);
          else ctx.moveTo(ringProj.x[k], ringProj.y[k]);
          pen = true;
        }
        ctx.stroke();
      }
    }
  }

  // Shell labels: "1 step", "2 steps" at the top of each shell, so the layers are named.
  function drawShellLabels(state) {
    const { shells, cam, width, height } = state;
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "rgba(148,163,184,0.75)";
    for (const sh of shells) {
      if (sh.radius === 0 || sh.depth > state.style.maxDepth) continue;
      tipPt[0] = 0;
      tipPt[1] = sh.radius;
      tipPt[2] = 0;
      project(tipPt, 1, cam, width, height, tipProj);
      const name = (state.shellLabels || state.graph.meta?.shellLabels)?.[sh.depth] ?? `${sh.depth} step${sh.depth === 1 ? "" : "s"}`;
      if (tipProj.v[0]) ctx.fillText(name, tipProj.x[0] + 6, tipProj.y[0]);
    }
  }

  // The line layout's guides: the axis, one vertical ring per step at its position, and the step names above them.
  function drawSteps(state) {
    const { shells, cam, width, height, style } = state;
    const steps = shells.filter((s) => s.depth <= style.maxDepth);
    if (!steps.length) return;
    const xs = steps.map((s) => s.x);
    const a = Math.min(...xs) - 70;
    const z = Math.max(...xs) + 70;
    ctx.lineWidth = 1;
    ctx.strokeStyle = "rgba(148,163,184,0.3)";
    spokePts.set([a, 0, 0, z, 0, 0]);
    project(spokePts, 2, cam, width, height, spokeProj);
    if (state.graph.meta?.layout === "line" && spokeProj.v[0] && spokeProj.v[1]) {
      ctx.beginPath();
      ctx.moveTo(spokeProj.x[0], spokeProj.y[0]);
      ctx.lineTo(spokeProj.x[1], spokeProj.y[1]);
      ctx.stroke();
    }
    ctx.strokeStyle = "rgba(148,163,184,0.16)";
    for (const sh of steps) {
      const ring = (sh.ring ?? (state.ringRadius || 0) + 26);
      for (let k = 0; k <= RING_SEGMENTS; k++) {
        const t = (k / RING_SEGMENTS) * Math.PI * 2;
        ringPts[k * 3] = sh.x;
        ringPts[k * 3 + 1] = Math.cos(t) * ring;
        ringPts[k * 3 + 2] = Math.sin(t) * ring;
      }
      project(ringPts, RING_SEGMENTS + 1, cam, width, height, ringProj);
      ctx.beginPath();
      let pen = false;
      for (let k = 0; k <= RING_SEGMENTS; k++) {
        if (!ringProj.v[k]) {
          pen = false;
          continue;
        }
        if (pen) ctx.lineTo(ringProj.x[k], ringProj.y[k]);
        else ctx.moveTo(ringProj.x[k], ringProj.y[k]);
        pen = true;
      }
      ctx.stroke();
    }
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "rgba(148,163,184,0.85)";
    for (const sh of steps) {
      const ring = (sh.ring ?? (state.ringRadius || 0) + 26);
      tipPt[0] = sh.x;
      tipPt[1] = ring + 14;
      tipPt[2] = 0;
      project(tipPt, 1, cam, width, height, tipProj);
      if (!tipProj.v[0]) continue;
      const name = sh.label ?? (sh.depth === 0 ? "start" : (state.shellLabels || state.graph.meta?.shellLabels)?.[sh.depth] ?? `step ${sh.depth}`);
      const w = ctx.measureText(name).width;
      ctx.fillText(name, Math.max(4, Math.min(width - w - 4, tipProj.x[0] - w / 2)), tipProj.y[0]);
    }
  }

  // The layers layout's guides: one horizontal ring per band, stacked, and the name of each band (with its file count) at its rim.
  function drawLayers(state) {
    const { shells, cam, width, height, style } = state;
    const bands = shells.filter((s) => s.depth <= style.maxDepth);
    ctx.lineWidth = 1;
    ctx.strokeStyle = "rgba(148,163,184,0.16)";
    for (const sh of bands) {
      for (let k = 0; k <= RING_SEGMENTS; k++) {
        const t = (k / RING_SEGMENTS) * Math.PI * 2;
        ringPts[k * 3] = Math.cos(t) * sh.ring;
        ringPts[k * 3 + 1] = sh.y;
        ringPts[k * 3 + 2] = Math.sin(t) * sh.ring;
      }
      project(ringPts, RING_SEGMENTS + 1, cam, width, height, ringProj);
      ctx.beginPath();
      let pen = false;
      for (let k = 0; k <= RING_SEGMENTS; k++) {
        if (!ringProj.v[k]) {
          pen = false;
          continue;
        }
        if (pen) ctx.lineTo(ringProj.x[k], ringProj.y[k]);
        else ctx.moveTo(ringProj.x[k], ringProj.y[k]);
        pen = true;
      }
      ctx.stroke();
    }
    ctx.font = "11px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "rgba(148,163,184,0.9)";
    for (const sh of bands) {
      tipPt[0] = sh.ring + 6;
      tipPt[1] = sh.y;
      tipPt[2] = 0;
      project(tipPt, 1, cam, width, height, tipProj);
      if (!tipProj.v[0]) continue;
      const w = ctx.measureText(sh.label).width;
      ctx.fillText(sh.label, Math.max(4, Math.min(width - w - 4, tipProj.x[0] + 6)), tipProj.y[0]);
    }
  }

  /** A small filled triangle at the end (x2, y2) of an edge, pointing along it, stopping short of the dot. */
  function arrowhead(x1, y1, x2, y2, gap, size) {
    const dx = x2 - x1;
    const dy = y2 - y1;
    const len = Math.hypot(dx, dy);
    if (len < gap + size) return;
    const ux = dx / len;
    const uy = dy / len;
    const tx = x2 - ux * gap;
    const ty = y2 - uy * gap;
    ctx.beginPath();
    ctx.moveTo(tx, ty);
    ctx.lineTo(tx - ux * size + uy * size * 0.5, ty - uy * size - ux * size * 0.5);
    ctx.lineTo(tx - ux * size - uy * size * 0.5, ty - uy * size + ux * size * 0.5);
    ctx.closePath();
    ctx.fill();
  }

  // The divide of a both-directions slice: the great circle x = 0 on every shell, and the names of the two sides.
  function drawSides(state) {
    const { graph, shells, cam, width, height, style } = state;
    if (!graph.meta?.twoSided || !style.rings) return;
    const visibleShells = shells.filter((s) => s.radius > 0 && s.depth <= style.maxDepth);
    ctx.strokeStyle = "#fbbf24";
    ctx.lineWidth = 1.4;
    for (const sh of visibleShells) {
      for (let k = 0; k <= RING_SEGMENTS; k++) {
        const a = (k / RING_SEGMENTS) * Math.PI * 2;
        ringPts[k * 3] = 0;
        ringPts[k * 3 + 1] = Math.cos(a) * sh.radius;
        ringPts[k * 3 + 2] = Math.sin(a) * sh.radius;
      }
      project(ringPts, RING_SEGMENTS + 1, cam, width, height, ringProj);
      ctx.beginPath();
      let pen = false;
      for (let k = 0; k <= RING_SEGMENTS; k++) {
        if (!ringProj.v[k]) {
          pen = false;
          continue;
        }
        if (pen) ctx.lineTo(ringProj.x[k], ringProj.y[k]);
        else ctx.moveTo(ringProj.x[k], ringProj.y[k]);
        pen = true;
      }
      ctx.globalAlpha = 0.4;
      ctx.stroke();
    }
    const outer = Math.max(0, ...visibleShells.map((s) => s.radius));
    ctx.font = "600 12px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    ctx.fillStyle = "#fbbf24";
    ctx.globalAlpha = 0.9;
    const names = state.graph.meta?.sideCaptions || { in: "files that depend on it", out: "files it depends on" };
    for (const [sign, text] of [[-1, `← ${names.in}`], [1, `${names.out} →`]]) {
      tipPt[0] = sign * outer * 1.22;
      tipPt[1] = 0;
      tipPt[2] = 0;
      project(tipPt, 1, cam, width, height, tipProj);
      if (!tipProj.v[0]) continue;
      const w = ctx.measureText(text).width;
      ctx.fillText(text, Math.max(4, Math.min(width - w - 4, tipProj.x[0] - w / 2)), Math.max(12, Math.min(height - 12, tipProj.y[0])));
    }
    ctx.globalAlpha = 1;
  }

  // Caps: each group's round patch, drawn as a curved piece of the shell itself: an outline, two rings inside it and
  // spokes, all lying on the sphere, with a tint inside. The near side is drawn strongly and the far side faintly, and
  // the tint is brighter where the patch faces the camera, so it reads as a surface bulging along the shell. The group
  // of the hovered (else selected) node is lit: heavier lines, a stronger tint and spokes to the centre.
  function drawCaps(state) {
    const { groups, shells, cam, width, height, style } = state;
    if (!groups || !style.halos) return;
    const lit = state.groupFocus >= 0 ? state.groupFocus : state.hover >= 0 ? state.groupOf[state.hover] : state.selected >= 0 ? state.groupOf[state.selected] : -1;
    const fc = state.groupFocus ?? -1;
    const F = cameraFrame(cam);
    const camLen = Math.hypot(F.px, F.py, F.pz) || 1;
    const visibleShells = shells.filter((s) => s.radius > 0 && s.depth <= style.maxDepth);
    for (let gi = 0; gi < groups.length; gi++) {
      const g = groups[gi];
      if (!g.outer || g.alpha >= Math.PI - 1e-6 || emptyZone?.[gi]) continue; // one group covering the whole sphere has no outline
      const basis = tangentBasis(g.anchor);
      const color = zoneColor(gi);
      const on = lit === gi;
      const dim = fc >= 0 && fc !== gi ? 0.4 : 1;
      const facing = (g.anchor[0] * F.px + g.anchor[1] * F.py + g.anchor[2] * F.pz) / camLen; // 1: facing the camera
      for (const sh of visibleShells) {
        const r = sh.radius;
        // points: RINGS rings (the last one is the outline), then SPOKES spokes from the centre to the outline
        let n = 0;
        const put = (theta, phi) => {
          const p = onCap(g.anchor, basis, theta, phi);
          capPts[n * 3] = p[0] * r;
          capPts[n * 3 + 1] = p[1] * r;
          capPts[n * 3 + 2] = p[2] * r;
          n++;
        };
        for (let j = 1; j <= CAP_RINGS; j++) for (let k = 0; k <= CAP_SEGMENTS; k++) put((g.alpha * j) / CAP_RINGS, (k / CAP_SEGMENTS) * Math.PI * 2);
        for (let s = 0; s < CAP_SPOKES; s++) for (let j = 0; j <= CAP_RINGS; j++) put((g.alpha * j) / CAP_RINGS, (s / CAP_SPOKES) * Math.PI * 2);
        project(capPts, CAP_POINTS, cam, width, height, capProj);
        const front = (pt) => capPts[pt * 3] * F.px + capPts[pt * 3 + 1] * F.py + capPts[pt * 3 + 2] * F.pz > r * r;
        const outline = (CAP_RINGS - 1) * (CAP_SEGMENTS + 1);

        // tint, inside the outline
        let all = true;
        for (let k = 0; k <= CAP_SEGMENTS; k++) if (!capProj.v[outline + k]) all = false;
        if (all) {
          ctx.beginPath();
          ctx.moveTo(capProj.x[outline], capProj.y[outline]);
          for (let k = 1; k < CAP_SEGMENTS; k++) ctx.lineTo(capProj.x[outline + k], capProj.y[outline + k]);
          ctx.closePath();
          ctx.fillStyle = color;
          ctx.globalAlpha = (on ? 0.14 : 0.05) * (0.45 + 0.55 * Math.max(0, facing)) * dim;
          ctx.fill();
        }

        // the curved grid: near side strong, far side faint; the outline heavier than the inner rings and spokes
        ctx.strokeStyle = color;
        for (const nearSide of [false, true]) {
          for (const heavy of [false, true]) {
            ctx.beginPath();
            let any = false;
            const seg = (a, c) => {
              if (!capProj.v[a] || !capProj.v[c] || front(a) !== nearSide) return;
              ctx.moveTo(capProj.x[a], capProj.y[a]);
              ctx.lineTo(capProj.x[c], capProj.y[c]);
              any = true;
            };
            for (let j = 0; j < CAP_RINGS; j++) {
              if ((j === CAP_RINGS - 1) !== heavy) continue;
              for (let k = 0; k < CAP_SEGMENTS; k++) seg(j * (CAP_SEGMENTS + 1) + k, j * (CAP_SEGMENTS + 1) + k + 1);
            }
            if (!heavy) {
              const base = CAP_RINGS * (CAP_SEGMENTS + 1);
              for (let s = 0; s < CAP_SPOKES; s++) for (let j = 0; j < CAP_RINGS; j++) seg(base + s * (CAP_RINGS + 1) + j, base + s * (CAP_RINGS + 1) + j + 1);
            }
            if (!any) continue;
            ctx.globalAlpha = (nearSide ? (heavy ? (on ? 0.95 : 0.6) : on ? 0.5 : 0.22) : heavy ? 0.2 : 0.07) * dim;
            ctx.lineWidth = heavy ? (on ? 2.4 : 1.4) : on ? 1.2 : 0.8;
            ctx.stroke();
          }
        }
      }
      if (on && visibleShells.length) {
        // spokes from the centre to the edge of the zone on the outermost shell: the zone is a cone
        const outer = visibleShells[visibleShells.length - 1].radius;
        spokePts.fill(0);
        for (let k = 0; k < 8; k++) {
          const p = onCap(g.anchor, basis, g.alpha, (k / 8) * Math.PI * 2);
          spokePts[(k + 1) * 3] = p[0] * outer;
          spokePts[(k + 1) * 3 + 1] = p[1] * outer;
          spokePts[(k + 1) * 3 + 2] = p[2] * outer;
        }
        project(spokePts, 9, cam, width, height, spokeProj);
        ctx.beginPath();
        for (let k = 1; k < 9; k++) {
          if (!spokeProj.v[0] || !spokeProj.v[k]) continue;
          ctx.moveTo(spokeProj.x[0], spokeProj.y[0]);
          ctx.lineTo(spokeProj.x[k], spokeProj.y[k]);
        }
        ctx.strokeStyle = color;
        ctx.globalAlpha = 0.4;
        ctx.lineWidth = 1;
        ctx.stroke();
      }
    }
    ctx.globalAlpha = 1;
  }

  // The minefield: a round floor with a rim and fence posts, and for every mine (package) its blast circle on the floor
  // and a dome over it (two vertical half-circles). The mine of the hovered or selected node, or of the focused zone, is lit.
  function drawField(state) {
    const { cam, width, height, style } = state;
    const F = state.field?.radius;
    if (!F) return;
    const loop = (radius, y, count, px) => {
      for (let k = 0; k <= count; k++) {
        const a = (k / count) * Math.PI * 2;
        px.set([Math.cos(a) * radius, y, Math.sin(a) * radius], k * 3);
      }
    };
    const strokeLoop = (proj, count, closeFill) => {
      ctx.beginPath();
      let pen = false;
      let first = -1;
      for (let k = 0; k <= count; k++) {
        if (!proj.v[k]) {
          pen = false;
          continue;
        }
        if (first < 0) first = k;
        if (pen) ctx.lineTo(proj.x[k], proj.y[k]);
        else ctx.moveTo(proj.x[k], proj.y[k]);
        pen = true;
      }
      if (closeFill) ctx.fill();
      else ctx.stroke();
    };
    if (style.rings) {
      loop(F, 0, RING_SEGMENTS, ringPts);
      project(ringPts, RING_SEGMENTS + 1, cam, width, height, ringProj);
      let all = true;
      for (let k = 0; k <= RING_SEGMENTS; k++) if (!ringProj.v[k]) all = false;
      if (all) {
        ctx.fillStyle = "#94a3b8";
        ctx.globalAlpha = 0.05;
        strokeLoop(ringProj, RING_SEGMENTS, true);
      }
      ctx.strokeStyle = "#94a3b8";
      ctx.lineWidth = 1.6;
      ctx.globalAlpha = 0.55;
      strokeLoop(ringProj, RING_SEGMENTS, false);
      // fence posts along the rim
      for (let k = 0; k < 48; k++) {
        const a = (k / 48) * Math.PI * 2;
        postPts.set([Math.cos(a) * F, 0, Math.sin(a) * F, Math.cos(a) * F, 14, Math.sin(a) * F], k * 6);
      }
      project(postPts, 96, cam, width, height, postProj);
      ctx.beginPath();
      for (let k = 0; k < 48; k++) {
        if (!postProj.v[k * 2] || !postProj.v[k * 2 + 1]) continue;
        ctx.moveTo(postProj.x[k * 2], postProj.y[k * 2]);
        ctx.lineTo(postProj.x[k * 2 + 1], postProj.y[k * 2 + 1]);
      }
      ctx.lineWidth = 1;
      ctx.globalAlpha = 0.35;
      ctx.stroke();
    }
    if (!style.halos || !state.mines) return;
    const node = state.hover >= 0 ? state.hover : state.selected;
    const litMine = node >= 0 && state.homeOf ? state.homeOf[node] : -1;
    const fc = state.groupFocus ?? -1;
    for (const m of state.mines) {
      if (state.graph.nodes[m.index].depth > style.maxDepth) continue;
      const gi = state.groupOf[m.index];
      const color = zoneColor(gi);
      const on = litMine === m.index || (fc >= 0 && fc === gi);
      const dim = fc >= 0 && fc !== gi ? 0.35 : 1;
      // the floor circle, then the two half-circles of the dome
      for (let part = 0; part < 3; part++) {
        for (let k = 0; k <= FIELD_SEG; k++) {
          const a = part === 0 ? (k / FIELD_SEG) * Math.PI * 2 : (k / FIELD_SEG) * Math.PI;
          const o = (part * (FIELD_SEG + 1) + k) * 3;
          if (part === 0) fieldPts.set([m.x + Math.cos(a) * m.radius, 0, m.z + Math.sin(a) * m.radius], o);
          else if (part === 1) fieldPts.set([m.x + Math.cos(a) * m.radius, Math.sin(a) * m.radius, m.z], o);
          else fieldPts.set([m.x, Math.sin(a) * m.radius, m.z + Math.cos(a) * m.radius], o);
        }
      }
      project(fieldPts, (FIELD_SEG + 1) * 3, cam, width, height, fieldProj);
      const seg = (part) => {
        const sub = { x: fieldProj.x.subarray(part * (FIELD_SEG + 1)), y: fieldProj.y.subarray(part * (FIELD_SEG + 1)), v: fieldProj.v.subarray(part * (FIELD_SEG + 1)) };
        return sub;
      };
      const floor = seg(0);
      let all = true;
      for (let k = 0; k <= FIELD_SEG; k++) if (!floor.v[k]) all = false;
      if (all) {
        ctx.fillStyle = color;
        ctx.globalAlpha = (on ? 0.2 : 0.07) * dim;
        strokeLoop(floor, FIELD_SEG, true);
      }
      ctx.strokeStyle = color;
      ctx.lineWidth = on ? 2.4 : 1.4;
      ctx.globalAlpha = (on ? 0.95 : 0.55) * dim;
      strokeLoop(floor, FIELD_SEG, false);
      ctx.lineWidth = on ? 1.4 : 0.8;
      ctx.globalAlpha = (on ? 0.7 : 0.22) * dim;
      strokeLoop(seg(1), FIELD_SEG, false);
      strokeLoop(seg(2), FIELD_SEG, false);
    }
    ctx.globalAlpha = 1;
  }

  function draw(state) {
    prepare(state);
    const { graph, positions, cam, width, height, style } = state;
    const { nodes, edges } = graph;
    const n = nodes.length;
    const dpr = state.dpr || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.globalAlpha = 1;
    ctx.fillStyle = BG;
    ctx.fillRect(0, 0, width, height);

    project(positions, n, cam, width, height, proj);
    let zmin = Infinity;
    let zmax = -Infinity;
    let shown = 0;
    for (let i = 0; i < n; i++) {
      visible[i] = proj.v[i] && (state.nodeDepth ? state.nodeDepth[i] : nodes[i].depth) <= style.maxDepth && !(state.hidden && state.hidden[i]) ? 1 : 0;
      if (visible[i]) {
        shown++;
        if (proj.z[i] < zmin) zmin = proj.z[i];
        if (proj.z[i] > zmax) zmax = proj.z[i];
      }
    }

    const kind = state.kind || graph.meta?.layout;
    // a zone whose files are all hidden (tests switched off, a package taken out) has nothing to mark
    emptyZone = null;
    if (state.hidden && state.groups?.length) {
      const left = new Int32Array(state.groups.length);
      for (let i = 0; i < n; i++) if (!state.hidden[i] && nodes[i].depth > 0) left[state.groupOf[i]]++;
      emptyZone = Array.from(left, (c) => c === 0);
    }
    const linear = kind === "line";
    const minefield = kind === "field";
    const calls = kind === "calls"; // one function between its callers (left) and its callees (right)
    const layers = kind === "layers"; // the files in bands from the entry points down
    const planar = linear || minefield || calls || layers || kind === "bipartite"; // a layout with guides of its own, not spheres
    if (minefield) drawField(state);
    else if (planar) {
      if (style.rings) (layers ? drawLayers : drawSteps)(state);
    } else {
      if (style.rings) drawRings(state);
      drawCaps(state);
      drawSides(state);
      if (style.rings) drawShellLabels(state);
    }

    // The node whose connections are emphasised: the selection, else the hover, else (in "focus" mode) the target.
    const focus = state.selected >= 0 ? state.selected : state.hover >= 0 ? state.hover : style.edges === "focus" ? graph.target : -1;
    const near = new Uint8Array(n); // focus and its direct neighbours
    if (focus >= 0) near[focus] = 1;

    // edges. In the cycles view `edgeKind` says which links are drawn (2 counts toward the cycle, 1 does not, 0 is not
    // drawn); a link the slice marks `soft` is drawn dashed, one marked `accent` (new in a revision) in teal, a `ghost`
    // (removed in a revision) dashed and grey.
    const ek = state.edgeKind || null;
    const live = (e, k) => !ek || ek[k] === 2 || (ek[k] === 1 && (style.showSoft || e.s === focus || e.t === focus));
    let dimCount = 0;
    for (let k = 0; k < edges.length; k++) {
      const e = edges[k];
      if (!visible[e.s] || !visible[e.t] || !live(e, k)) continue;
      if (e.s === focus || e.t === focus) {
        near[e.s] = 1;
        near[e.t] = 1;
      } else dimCount++;
    }
    const line = (from, to) => {
      ctx.moveTo(proj.x[from], proj.y[from]);
      ctx.lineTo(proj.x[to], proj.y[to]);
    };
    const bold = Math.max(0.1, style.edgeBoldness ?? 1);
    const gf = state.groupFocus ?? -1;
    const inGroup = (i) => gf < 0 || state.groupOf[i] === gf;
    if (style.edges === "all" && dimCount) {
      const base = Math.min(0.9, Math.min(0.35, Math.max(focus >= 0 ? 0.04 : 0.07, 90 / dimCount)) * bold);
      const width1 = Math.min(4, Math.max(0.5, bold));
      // one stroke per kind of link, so a kind is a single path
      const pass = (pick, color, dash, alpha, w) => {
        const chosen = [];
        for (let k = 0; k < edges.length; k++) {
          const e = edges[k];
          if (visible[e.s] && visible[e.t] && e.s !== focus && e.t !== focus && (inGroup(e.s) || inGroup(e.t)) && live(e, k) && pick(e, k)) chosen.push(e);
        }
        if (!chosen.length) return; // nothing of this kind: no state to set
        ctx.globalAlpha = alpha;
        ctx.strokeStyle = color;
        ctx.lineWidth = w;
        ctx.setLineDash(dash);
        ctx.beginPath();
        for (const e of chosen) line(e.s, e.t);
        ctx.stroke();
        ctx.setLineDash([]);
      };
      pass((e, k) => !e.soft && !e.accent && !e.ghost && !(ek && ek[k] === 2), EDGE_DIM, [], base, width1);
      if (ek) pass((e, k) => !e.soft && ek[k] === 2, CYCLE_LINK, [], Math.min(0.9, base * 2.5), width1);
      pass((e) => e.soft && !e.ghost && !e.accent, EDGE_DIM, [4, 4], Math.min(0.9, base * 1.6), width1);
      pass((e) => e.accent, ACCENT_LINK, [], Math.min(0.9, base * 3), Math.min(5, width1 * 1.4));
      pass((e) => e.ghost, "#94a3b8", [3, 5], 0.45, 1);
    }
    if (focus >= 0) {
      ctx.globalAlpha = 0.9;
      ctx.lineWidth = Math.min(6, Math.max(0.8, 1.5 * bold));
      ctx.strokeStyle = EDGE_OUT;
      ctx.beginPath();
      for (let k = 0; k < edges.length; k++) {
        const e = edges[k];
        if (e.s === focus && visible[e.s] && visible[e.t] && live(e, k)) line(e.s, e.t);
      }
      ctx.stroke();
      ctx.strokeStyle = EDGE_IN;
      ctx.beginPath();
      for (let k = 0; k < edges.length; k++) {
        const e = edges[k];
        if (e.t === focus && visible[e.s] && visible[e.t] && live(e, k)) line(e.s, e.t);
      }
      ctx.stroke();
    }

    // a path runs one way: an arrow at the dependency end of each edge
    if (linear || calls || layers) {
      ctx.fillStyle = "#cbd5e1";
      ctx.globalAlpha = 0.9;
      for (const e of edges) {
        if (!visible[e.s] || !visible[e.t]) continue;
        if (layers && e.s !== focus && e.t !== focus) continue; // thousands of links: an arrow on each would hide the files
        arrowhead(proj.x[e.s], proj.y[e.s], proj.x[e.t], proj.y[e.t], Math.max(4, cache.radii[e.t] * proj.s[e.t]) + 3, Math.max(6, 8 * Math.sqrt(bold)));
      }
    }

    // nodes, far to near
    const order = [];
    for (let i = 0; i < n; i++) if (visible[i]) order.push(i);
    order.sort((a, b) => proj.z[b] - proj.z[a]);
    const zspan = zmax - zmin || 1;
    for (const i of order) {
      const r = Math.max(1.6, Math.min(80, cache.radii[i] * proj.s[i]));
      const fog = 1 - 0.5 * ((proj.z[i] - zmin) / zspan);
      ctx.globalAlpha = (focus >= 0 && !near[i] ? fog * 0.25 : fog) * (inGroup(i) ? 1 : 0.12) * (state.faint && state.faint[i] ? 0.16 : 1) * (nodes[i].ghost ? 0.6 : 1);
      ctx.fillStyle = cache.colors[i];
      ctx.beginPath();
      ctx.arc(proj.x[i], proj.y[i], r, 0, Math.PI * 2);
      ctx.fill();
      if (nodes[i].ghost) {
        // removed in this revision: a dashed ring, so it reads as a ghost whatever its colour
        ctx.globalAlpha = 0.9;
        ctx.strokeStyle = "#cbd5e1";
        ctx.lineWidth = 1.2;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.arc(proj.x[i], proj.y[i], r + 2, 0, Math.PI * 2);
        ctx.stroke();
        ctx.setLineDash([]);
      }
      if (nodes[i].sccSize > 1 && style.colorBy !== "cycle") {
        ctx.strokeStyle = CYCLE_RIM;
        ctx.lineWidth = 1.5;
        ctx.stroke();
      }
      if (kind === "bipartite" && nodes[i].isGroup) {
        // a duplicate group: a light ring, so it reads as a different kind of node whatever its colour
        ctx.globalAlpha = 1;
        ctx.strokeStyle = "#e2e8f0";
        ctx.lineWidth = 1.4;
        ctx.beginPath();
        ctx.arc(proj.x[i], proj.y[i], r + 2, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (minefield && nodes[i].isPackage) {
        // a mine: an amber ring, so it reads as the centre of its blast zone
        ctx.globalAlpha = 1;
        ctx.strokeStyle = "#f59e0b";
        ctx.lineWidth = 2.2;
        ctx.beginPath();
        ctx.arc(proj.x[i], proj.y[i], r + 3, 0, Math.PI * 2);
        ctx.stroke();
      }
      if ((nodes[i].twoWay && i !== graph.target) || (minefield && (state.shared ? state.shared[i] : nodes[i].shared))) {
        // placed by majority although it also has the other role: a thin white outer rim
        ctx.strokeStyle = "#f8fafc";
        ctx.lineWidth = 1;
        ctx.globalAlpha *= 0.8;
        ctx.beginPath();
        ctx.arc(proj.x[i], proj.y[i], r + 2, 0, Math.PI * 2);
        ctx.stroke();
      }
      if (i === graph.target || i === state.selected || i === state.hover) {
        ctx.globalAlpha = 1;
        ctx.strokeStyle = i === graph.target ? "#fbbf24" : "#ffffff";
        ctx.lineWidth = i === state.selected ? 2.5 : 2;
        ctx.beginPath();
        ctx.arc(proj.x[i], proj.y[i], r + 3, 0, Math.PI * 2);
        ctx.stroke();
      }
    }

    // labels (canvas text only: a file name is never interpreted as markup). The target, the selection and the hover
    // are always named; the neighbours of an explicit selection or hover are named where they do not collide.
    ctx.globalAlpha = 1;
    ctx.font = "12px system-ui, sans-serif";
    ctx.textBaseline = "middle";
    const taken = [];
    // A label goes to the right of its dot; if that collides with one already placed it tries the left, above and
    // below. `force` draws it at the first choice regardless (the target, the selection); `fallback` does so only when
    // every side is taken (a short chain, where a missing name is worse than a tight one).
    const place = (i, force, fallback = false) => {
      if (!visible[i]) return;
      const text = nodes[i].label;
      const w = ctx.measureText(text).width + 8;
      const r = Math.max(1.6, Math.min(80, cache.radii[i] * proj.s[i]));
      const cy = Math.max(10, Math.min(height - 10, proj.y[i]));
      const fits = (x, y) => ({ x1: x, y1: y - 9, x2: x + w, y2: y + 9 });
      const right = proj.x[i] + r + 5;
      const candidates = [
        [right + w > width ? proj.x[i] - r - 5 - w : right, cy],
        [proj.x[i] - r - 5 - w, cy],
        [proj.x[i] - w / 2, Math.max(10, proj.y[i] - r - 14)],
        [proj.x[i] - w / 2, Math.min(height - 10, proj.y[i] + r + 14)],
      ].map(([x, y]) => [Math.max(2, Math.min(width - w - 2, x)), y]);
      let choice = candidates.find(([x, y]) => !taken.some((t) => fits(x, y).x1 < t.x2 && fits(x, y).x2 > t.x1 && fits(x, y).y1 < t.y2 && fits(x, y).y2 > t.y1));
      if (!choice) {
        if (!force && !fallback) return;
        choice = candidates[0];
      }
      const box = fits(choice[0], choice[1]);
      taken.push(box);
      ctx.fillStyle = "rgba(2,6,23,0.85)";
      ctx.fillRect(box.x1, box.y1, w, 18);
      ctx.fillStyle = i === graph.target ? "#fbbf24" : "#e2e8f0";
      ctx.fillText(text, choice[0] + 4, choice[1]);
    };
    // Node names: "auto" names the target, the selection and the hover (and a short slice's every node, see labelAll), "all"
    // names every node that fits, "none" names none (the tooltip and the card still say what a node is).
    const names = style.names || (style.labelAll ? "all" : "auto");
    const always = new Set(names === "none" ? [] : [graph.target, state.selected, state.hover].filter((i) => i >= 0));
    for (const i of always) place(i, true);
    // name every mine (unless switched off; a hovered or selected package is named either way)
    if (minefield && style.mineLabels !== false) for (const i of order.slice().reverse()) if (nodes[i].isPackage && !always.has(i)) place(i, false, true);
    if (names === "all" && n <= 160) for (const i of order.slice().reverse()) if (!always.has(i)) place(i, false, true); // name every node that fits
    if (names !== "none" && style.labels && (state.selected >= 0 || state.hover >= 0)) {
      let k = 0;
      for (const i of order.slice().reverse()) {
        if (k >= 40) break;
        if (near[i] && !always.has(i)) {
          const before = taken.length;
          place(i, false);
          if (taken.length > before) k++;
        }
      }
    }
    // group names, largest first, where they do not collide with the file names
    if (style.groupLabels && !linear && state.groups && state.groups.length > 1 && (planar ? state.groupPoints : true)) {
      const outerR = Math.max(0, ...state.shells.filter((s) => s.depth <= style.maxDepth).map((s) => s.radius));
      const order2 = state.groups.map((g, gi) => gi).filter((gi) => state.groups[gi].outer > 0 && !emptyZone?.[gi]).sort((a, b) => state.groups[b].outer - state.groups[a].outer);
      ctx.font = "italic 11px system-ui, sans-serif";
      let placed = 0;
      for (const gi of order2) {
        if (placed >= 14) break;
        const g = state.groups[gi];
        const gp = state.groupPoints ? state.groupPoints[gi] : null;
        if (state.groupPoints && !gp) continue;
        tipPt[0] = gp ? gp[0] : g.anchor[0] * outerR * 1.14;
        tipPt[1] = gp ? gp[1] : g.anchor[1] * outerR * 1.14;
        tipPt[2] = gp ? gp[2] : g.anchor[2] * outerR * 1.14;
        project(tipPt, 1, cam, width, height, tipProj);
        if (!tipProj.v[0]) continue;
        const text = shortName(g.label);
        const w = ctx.measureText(text).width + 6;
        const x = Math.max(4, Math.min(width - w - 4, tipProj.x[0] - w / 2));
        const y = Math.max(10, Math.min(height - 10, tipProj.y[0]));
        const box = { x1: x, y1: y - 8, x2: x + w, y2: y + 8 };
        if (taken.some((t) => box.x1 < t.x2 && box.x2 > t.x1 && box.y1 < t.y2 && box.y2 > t.y1)) continue;
        taken.push(box);
        placed++;
        ctx.globalAlpha = gf >= 0 && gf !== gi ? 0.25 : 0.9;
        ctx.fillStyle = zoneColor(gi);
        ctx.fillText(text, x + 3, y);
      }
    }
    ctx.globalAlpha = 1;
    return { shown, legend: cache.legend };
  }

  /** The front-most node drawn under (mx, my), as of the last draw. */
  function hit(state, mx, my) {
    if (proj.x.length !== state.graph.nodes.length) return -1;
    return pick(proj, state.graph.nodes.length, mx, my, cache.radii, visible);
  }

  return { draw, hit };
}
