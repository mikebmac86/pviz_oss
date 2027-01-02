// SPDX-License-Identifier: AGPL-3.0-only
// ui/viewer.js - the interactive 3D view: layout, camera controls, selection, the draw loop.
//
//   const v = mountViewer(canvasElement, { onSelect, onHover, onLegend });
//   v.setGraph(graph);  v.setStyle({ colorBy: "directory" });  v.select(3);  v.destroy();
//
// This is the unit to embed in another page (for the site: a component that mounts it in an effect and calls
// destroy() on cleanup). It touches the DOM only through the one canvas it is given, keeps no module-level state,
// and draws text on the canvas, never as HTML. The panel, file loading and details live in ui/app.js.

import { clampCamera, fitDistance, fitLineDistance, groundPoint, makeCamera, makeProjection, project } from "../core/camera.js";
import { layout, moveMine } from "../core/layout.js";
import { createRenderer } from "../render/canvas.js";

export function mountViewer(canvas, callbacks = {}) {
  const renderer = createRenderer(canvas);
  const st = {
    graph: null,
    positions: null,
    shells: [],
    cam: makeCamera(),
    width: 1,
    height: 1,
    dpr: 1,
    hover: -1,
    selected: -1,
    groups: [],
    groupOf: new Int32Array(0),
    groupFocus: -1,
    style: { colorBy: "group", sizeBy: "sloc", nodeScale: 1, edgeBoldness: 1, edges: "all", maxDepth: 99, labels: true, rings: true, halos: true, groupLabels: true, mineLabels: true },
  };
  let layoutOpts = { groupBy: "directory", pathDepth: "auto" };
  let maxRadius = 0;
  let halfLength = 0; // of a path's line layout
  let current = null; // the layout in use (a minefield's mines are moved in place)
  let followFiles = true; // a dragged mine takes the files whose home it is along
  let excluded = new Set(); // packages taken out of the minefield
  let layoutHidden = null; // nodes the layout took out (packages unticked, files left with no package)
  let filters = { source: true, tests: true }; // which kinds of file are shown
  let mineDirty = false; // a mine was dragged, or the field was re-laid around the mines
  const spot = makeProjection(1);
  let raf = 0;
  let spin = false;
  let lastT = 0;
  let legendKey = "";
  const pointers = new Map();
  let drag = null;
  let pinch = 0;

  function resize() {
    const r = canvas.getBoundingClientRect();
    st.dpr = Math.min(window.devicePixelRatio || 1, 2);
    st.width = Math.max(1, Math.round(r.width));
    st.height = Math.max(1, Math.round(r.height));
    canvas.width = Math.round(st.width * st.dpr);
    canvas.height = Math.round(st.height * st.dpr);
    request();
  }

  function request() {
    if (!raf) raf = requestAnimationFrame(tick);
  }

  function tick(t) {
    raf = 0;
    if (!st.graph) return;
    if (spin) {
      st.cam.yaw += (lastT ? Math.min(50, t - lastT) : 16) * 0.00022;
      lastT = t;
    } else lastT = 0;
    const out = renderer.draw(st);
    const key = `${st.style.colorBy}|${st.graph.nodes.length}|${st.graph.title}`;
    if (key !== legendKey) {
      legendKey = key;
      callbacks.onLegend?.(out.legend);
    }
    if (spin) request();
  }

  /** Put the mines (and their files) back where the layout places them: a fresh layout, with the same packages taken out. */
  function restoreMines() {
    if (!mineDirty) return;
    mineDirty = false;
    applyLayout();
  }

  /**
   * The mine whose dot is under the screen point (or within a few pixels of it). A mine sits at the foot of its own
   * dome, so from above the dome's files can be drawn over it: the front-most node would then be a file, not the mine.
   */
  function mineAt(mx, my) {
    let best = null;
    let bestD = 13;
    for (const m of current?.mines || []) {
      if (st.graph.nodes[m.index].depth > st.style.maxDepth) continue;
      const s = viewerScreenPoint(m.index);
      if (!s) continue;
      const d = Math.hypot(s.x - mx, s.y - my);
      if (d < bestD) {
        best = m;
        bestD = d;
      }
    }
    return best;
  }

  function viewerScreenPoint(i) {
    if (!st.graph || i < 0 || i >= st.graph.nodes.length) return null;
    project(st.positions.subarray(i * 3, i * 3 + 3), 1, st.cam, st.width, st.height, spot);
    return spot.v[0] ? { x: spot.x[0], y: spot.y[0] } : null;
  }

  function resetView() {
    restoreMines();
    // a both-directions slice has its sides left to right; a path (line layout) runs along x, seen from the side
    const kind = st.kind;
    st.cam = makeCamera(kind === "line" ? { yaw: 0.05, pitch: 0.16 } : kind === "bipartite" ? { yaw: 0.85, pitch: 0.22 } : kind === "calls" ? { yaw: 0.6, pitch: 0.18 } : kind === "layers" ? { yaw: 0.45, pitch: 0.62 } : kind === "field" ? { yaw: 0.5, pitch: 0.7 } : st.graph?.meta?.twoSided ? { yaw: 0.25, pitch: 0.3 } : {});
    st.cam.dist = kind === "line" ? fitLineDistance(halfLength, st.ringRadius, st.cam.fov, st.width, st.height) : fitDistance(maxRadius, st.cam.fov, st.width, st.height);
    request();
  }

  function localPoint(e) {
    const r = canvas.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  }

  // `p` is the pointer position (for a tooltip that follows it); the view is redrawn only when the node changes.
  function setHover(i, p = null) {
    const changed = i !== st.hover;
    st.hover = i;
    if (changed) {
      canvas.classList.toggle("over", i >= 0);
      request();
    }
    callbacks.onHover?.(i, p);
  }

  /** Lay the graph out; with `seed` (package -> [x, z]) the mines of a minefield start where they are now. */
  function applyLayout(seed = null) {
    const mask = filterMask();
    const L = layout(st.graph, { ...layoutOpts, exclude: [...excluded], hide: mask, ...(seed ? { seed } : {}) });
    current = L;
    layoutHidden = L.hidden || null;
    refreshHidden(mask);
    st.shared = L.shared || null;
    st.positions = L.positions;
    st.shells = L.shells;
    st.groups = L.groups;
    st.groupOf = L.groupOf;
    st.groupPoints = L.groupPoints || null;
    st.kind = L.kind;
    st.field = L.field || null;
    st.mines = L.mines || null;
    st.homeOf = L.homeOf || null;
    st.ringRadius = L.ringRadius || 0;
    // the cycles view: files outside the chosen loop are faint, only the links inside it are drawn
    st.faint = L.faint || null;
    st.nodeDepth = L.nodeDepth || null; // the layout's own depth of each node (the bands of the layers view)
    st.layerInfo = L.layers ? { bands: L.layerInfo.bands, layerOf: L.layerInfo.layerOf, entryPoints: L.layerInfo.entryPoints } : null;
    st.edgeKind = L.edgeKind || null;
    st.shellLabels = L.kind === "cycles" ? { 1: "the files of the chosen loop", 2: "the rest of the repository (faint)" } : null;
    st.cycle = L.kind === "cycles" ? { component: L.component, components: L.components, members: L.member } : null;
    halfLength = L.halfLength || 0;
    st.groupFocus = -1;
    maxRadius = L.maxRadius;
    legendKey = ""; // the legend lists the zones when colouring by zone
    callbacks.onGroups?.(L.groups, L.grouping, L.groupOf);
    if (L.mines) callbacks.onMines?.({ mines: L.mines, hiddenFiles: L.hiddenFiles, excluded: L.excluded });
  }

  /** The source or test files switched off (never the target, packages or groups), or null when none is. */
  function filterMask() {
    const f = st.graph.meta.hasTests ? filters : { source: true, tests: true }; // a slice with no test files has no such choice
    if (f.source && f.tests) return null;
    const h = new Uint8Array(st.graph.nodes.length);
    st.graph.nodes.forEach((n, i) => {
      if (i === st.graph.target || n.isPackage || n.isGroup) return;
      if (n.isTest ? !f.tests : !f.source) h[i] = 1;
    });
    return h;
  }

  /** What is not drawn: what the layout took out, and the files switched off. */
  function refreshHidden(mask = filterMask()) {
    if (!mask) {
      st.hidden = layoutHidden;
      return;
    }
    const h = layoutHidden ? Uint8Array.from(layoutHidden) : new Uint8Array(mask.length);
    for (let i = 0; i < h.length; i++) if (mask[i]) h[i] = 1;
    st.hidden = h;
  }

  function select(i, { face = false } = {}) {
    if (i >= 0 && st.hidden?.[i]) return; // a node that is not drawn cannot be chosen
    st.selected = i;
    // turning to face a node suits a sphere; in the stacked-disc views (layers, calls) it would look along the discs
    if (face && i >= 0 && st.kind !== "layers" && st.kind !== "calls") {
      const o = i * 3;
      const [x, y, z] = [st.positions[o], st.positions[o + 1], st.positions[o + 2]];
      const len = Math.hypot(x, y, z);
      if (len > 1) {
        st.cam.yaw = Math.atan2(x, z);
        st.cam.pitch = Math.asin(y / len);
        clampCamera(st.cam);
      }
    }
    callbacks.onSelect?.(i);
    request();
  }

  const on = (type, fn, opts) => {
    canvas.addEventListener(type, fn, opts);
    return () => canvas.removeEventListener(type, fn, opts);
  };
  const offs = [
    on("pointerdown", (e) => {
      canvas.focus({ preventScroll: true });
      canvas.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, localPoint(e));
      setHover(-1);
      if (pointers.size === 1) {
        const p = localPoint(e);
        drag = { sx: p.x, sy: p.y, moved: false };
        // a mine of a minefield is picked up instead of turning the view; it stays under the pointer where it was grabbed
        const m = st.graph && st.kind === "field" ? mineAt(p.x, p.y) : null;
        const g = m ? groundPoint(st.cam, st.width, st.height, p.x, p.y) : null;
        if (m && g) drag.mine = { index: m.index, dx: m.x - g[0], dz: m.z - g[1] };
      } else {
        drag = null;
        const [a, b] = [...pointers.values()];
        pinch = Math.hypot(a.x - b.x, a.y - b.y);
      }
    }),
    on("pointermove", (e) => {
      const p = localPoint(e);
      if (pointers.has(e.pointerId)) {
        const prev = pointers.get(e.pointerId);
        pointers.set(e.pointerId, p);
        if (pointers.size >= 2) {
          const [a, b] = [...pointers.values()];
          const d = Math.hypot(a.x - b.x, a.y - b.y);
          if (pinch > 0 && d > 0) st.cam.dist *= pinch / d;
          pinch = d;
          clampCamera(st.cam);
        } else if (drag) {
          if (Math.hypot(p.x - drag.sx, p.y - drag.sy) > 3) {
            drag.moved = true;
            canvas.classList.add("dragging");
          }
          if (drag.moved && drag.mine) {
            const g = groundPoint(st.cam, st.width, st.height, p.x, p.y);
            if (g) {
              moveMine(current, drag.mine.index, g[0] + drag.mine.dx, g[1] + drag.mine.dz, { withFiles: followFiles });
              mineDirty = true;
            }
          } else if (drag.moved) {
            st.cam.yaw -= (p.x - prev.x) * 0.008;
            st.cam.pitch += (p.y - prev.y) * 0.008;
            clampCamera(st.cam);
          }
        }
        request();
      } else if (st.graph) {
        setHover(renderer.hit(st, p.x, p.y), p);
      }
    }),
    on("pointerup", (e) => {
      const p = localPoint(e);
      if (drag && !drag.moved && st.graph) select(renderer.hit(st, p.x, p.y));
      pointers.delete(e.pointerId);
      if (pointers.size < 2) pinch = 0;
      drag = null;
      canvas.classList.remove("dragging");
    }),
    on("pointercancel", (e) => {
      pointers.delete(e.pointerId);
      drag = null;
      pinch = 0;
      canvas.classList.remove("dragging");
    }),
    on("pointerleave", () => setHover(-1, null)),
    on(
      "wheel",
      (e) => {
        e.preventDefault();
        st.cam.dist *= Math.exp(e.deltaY * 0.0012);
        clampCamera(st.cam);
        request();
      },
      { passive: false },
    ),
    on("dblclick", () => resetView()),
    on("keydown", (e) => {
      const c = st.cam;
      const k = e.key;
      if (k === "ArrowLeft") c.yaw += 0.08;
      else if (k === "ArrowRight") c.yaw -= 0.08;
      else if (k === "ArrowUp") c.pitch += 0.08;
      else if (k === "ArrowDown") c.pitch -= 0.08;
      else if (k === "+" || k === "=") c.dist *= 0.9;
      else if (k === "-" || k === "_") c.dist *= 1.1;
      else if (k === "Home") return void resetView();
      else if (k === "Escape") return void select(-1);
      else return;
      e.preventDefault();
      clampCamera(c);
      request();
    }),
  ];
  const ro = new ResizeObserver(resize);
  ro.observe(canvas);
  resize();

  return {
    setGraph(graph) {
      st.graph = graph;
      layoutOpts = { ...layoutOpts, component: 0 }; // loops are numbered per map
      excluded = new Set(); // package indexes belong to one slice
      mineDirty = false;
      applyLayout();
      st.hover = -1;
      st.selected = -1;
      st.style.maxDepth = Math.max(...graph.nodes.map((n) => n.depth));
      legendKey = "";
      resetView();
      callbacks.onSelect?.(-1);
    },
    /** Change how files are grouped ({ groupBy, pathDepth }); the camera stays where it is. */
    setGrouping(partial) {
      const { view, component } = layoutOpts;
      layoutOpts = { ...layoutOpts, ...partial };
      if (!st.graph) return;
      applyLayout();
      if (layoutOpts.view !== view || layoutOpts.component !== component) resetView(); // another layout: the old camera would not fit it
      request();
    },
    /** Emphasise one group (index) and dim the rest; pass -1 or the same index again to clear. */
    setGroupFocus(i) {
      st.groupFocus = st.groupFocus === i ? -1 : i;
      callbacks.onGroupFocus?.(st.groupFocus);
      request();
    },
    get grouping() {
      return { ...layoutOpts };
    },
    setStyle(partial) {
      Object.assign(st.style, partial);
      request();
    },
    select,
    resetView,
    setSpin(on) {
      spin = on;
      request();
    },
    /** A PNG of the current view (a Blob). */
    toPNG() {
      renderer.draw(st);
      return new Promise((resolve) => canvas.toBlob(resolve, "image/png"));
    },
    /**
     * Take packages (node indexes) out of the minefield, or put them back: pass every package that should be out. The
     * mines that stay keep their places; the files of a package that went move to their next-best package, and those
     * that import no other listed package are hidden.
     */
    setExcluded(list) {
      excluded = new Set(list);
      if (!st.graph || st.kind !== "field") return;
      applyLayout(new Map((current?.mines || []).map((m) => [m.index, [m.x, m.z]])));
      mineDirty = true;
      if (st.selected >= 0 && st.hidden?.[st.selected]) select(-1);
      if (st.hover >= 0 && st.hidden?.[st.hover]) setHover(-1);
      request();
    },
    get excluded() {
      return [...excluded];
    },
    /** Show or hide the source files and the test files ({ source, tests }); the target, packages and groups always stay. */
    setFilters(partial) {
      filters = { ...filters, ...partial };
      if (!st.graph) return;
      if (st.kind === "field") {
        // the domes are sized by the files that remain: lay the field out again, the mines where they are
        applyLayout(new Map((current?.mines || []).map((m) => [m.index, [m.x, m.z]])));
        mineDirty = true;
      } else refreshHidden();
      if (st.selected >= 0 && st.hidden?.[st.selected]) select(-1);
      if (st.hover >= 0 && st.hidden?.[st.hover]) setHover(-1);
      request();
    },
    get filters() {
      return { ...filters };
    },
    /** The minefield's mines and how many files each holds, the files hidden, the packages out; null for other layouts. */
    get fieldInfo() {
      return current?.mines ? { mines: current.mines, hiddenFiles: current.hiddenFiles, excluded: current.excluded } : null;
    },
    /** Per node, 1 when it is not drawn (a package taken out, or a file left with no package), else 0; null for other layouts. */
    get hiddenNodes() {
      return st.hidden;
    },
    /** Whether a dragged mine takes its files with it (on by default). */
    setFollowFiles(on) {
      followFiles = Boolean(on);
    },
    get followFiles() {
      return followFiles;
    },
    /** In the layers view, { bands: [{ label, count, kind }], layerOf (band of each node), entryPoints }; null elsewhere. */
    get layers() {
      return st.layerInfo;
    },
    /** In the cycles view, { component, components, members }: the loop on show, how many there are, and its files (1 per node). */
    get cycle() {
      return st.cycle;
    },
    /** The layout in use: "sphere", "cycles", "line", "bipartite" or "field". */
    get kind() {
      return st.kind;
    },
    /** Where node `i` is on the canvas right now ({x, y}, in CSS pixels), or null when it is out of view. */
    screenPoint: viewerScreenPoint,
    get selected() {
      return st.selected;
    },
    get style() {
      return { ...st.style };
    },
    destroy() {
      offs.forEach((off) => off());
      ro.disconnect();
      if (raf) cancelAnimationFrame(raf);
      raf = 0;
    },
  };
}
