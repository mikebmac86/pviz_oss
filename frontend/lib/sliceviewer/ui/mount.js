// SPDX-License-Identifier: AGPL-3.0-only
// lib/sliceviewer/ui/mount.js - the viewer's page: load a slice, drive the viewer, show the legend, details and file list.
// Everything a slice contributes is put on the page with textContent (never innerHTML); the only innerHTML is the
// fixed template (ui/template.js).
//
// mountSliceViewer(root, { fileLoading, samplesBase }) builds the page inside `root` and returns { setFileLoading, destroy }.
// `fileLoading: false` leaves only the samples (no file picker, no drop). The slices are read in the browser and nothing
// is sent anywhere, so this gates a feature, it is not a security boundary: the signed-in route is what keeps it from
// anonymous visitors.

import { buildCard } from "../core/cards.js";
import { chooseView } from "../core/layout.js";
import { applyOverlay } from "../core/overlays.js";
import { LIMITS, SliceError, parseDocument } from "../core/slice.js";
import { zoneColor } from "../core/style.js";
import { shortName } from "../render/canvas.js";
import { keyRows } from "./key.js";
import { TEMPLATE } from "./template.js";
import { mountViewer } from "./viewer.js";

export function mountSliceViewer(root, options = {}) {
  root.innerHTML = TEMPLATE;
  const $ = (id) => root.querySelector(`#${id}`);
  const base = (options.samplesBase || "/samples/slice-viewer").replace(/\/+$/, "");
  const stopListening = new AbortController(); // page-level listeners end with the mount

  let fileLoading = options.fileLoading !== false;
  function applyConfig() {
    $("fileBlock").hidden = !fileLoading;
    $("emptyHelp").textContent = fileLoading
      ? "Pick a sample, choose a file, or drop a slice here. The file is read in your browser; nothing is uploaded."
      : "Pick a sample to explore it. Sign in to load your own slices.";
  }
  const canvas = $("canvas");
  let graph = null;
  let listItems = [];

  const viewer = mountViewer(canvas, {
    onSelect: (i) => {
      renderCard(i);
      markList(i);
      hideTip();
    },
    onHover: showTip,
    onLegend: renderLegend,
    onGroups: renderGroups,
    onGroupFocus: markGroups,
    onMines: updatePackages,
  });

  function el(tag, props = {}, text) {
    const e = document.createElement(tag);
    Object.assign(e, props);
    if (text !== undefined) e.textContent = text;
    return e;
  }

  function showMessage(text) {
    const m = $("message");
    m.textContent = text || "";
    m.hidden = !text;
  }

  const STANDARD = { colorBy: "group", groupBy: "directory", nodeScale: 1, edgeBoldness: 1, halos: true, groupLabels: true, labelAll: false, edges: "all" };
  let lastKind = null;
  /** When the kind of slice changes, start from that kind's own settings (a path wants big bold dots, a map does not). */
  function applyDefaults(g) {
    // import cycles exist only in slices that carry them (a blast radius); elsewhere that choice would mean nothing
    const cycles = g.meta.hasCycles !== false;
    for (const [id, value] of [["groupBy", "cycle"], ["colorBy", "cycle"]]) $(id).querySelector(`option[value="${value}"]`).disabled = !cycles;
    if (!cycles && $("groupBy").value === "cycle") {
      $("groupBy").value = "directory";
      viewer.setGrouping({ groupBy: "directory" });
    }
    if (!cycles && $("colorBy").value === "cycle") {
      $("colorBy").value = "group";
      viewer.setStyle({ colorBy: "group" });
    }
    // "what it is" needs nodes of different kinds (packages and files, duplicate groups and files)
    const roles = g.meta.hasRoles === true;
    $("colorBy").querySelector('option[value="role"]').disabled = !roles;
    if (!roles && $("colorBy").value === "role") {
      $("colorBy").value = "group";
      viewer.setStyle({ colorBy: "group" });
    }
    // the overlay colours exist only while an overlay (unused code, changes) is on the map
    const overlaid = Boolean(g.meta.hasOverlay);
    $("colorBy").querySelector('option[value="overlay"]').disabled = !overlaid;
    if (!overlaid && $("colorBy").value === "overlay") {
      $("colorBy").value = "group";
      viewer.setStyle({ colorBy: "group" });
    }
    // a slice that can be laid out in more than one way offers the choice (the user's choice is kept between such slices)
    const views = g.meta.views || [];
    $("viewRow").hidden = views.length < 2;
    if (views.length > 1) {
      const sel = $("view");
      sel.replaceChildren(...views.map((v) => el("option", { value: v.id }, v.label)));
      sel.value = chooseView(g, viewer.grouping.view) || views[0].id; // a map has no layout name of its own: its first view is the map
    }
    // whether every node is named follows the slice's size (a short slice names them all), until the user chooses
    if (!namesTouched) {
      $("names").value = g.meta.defaults?.labelAll ? "all" : "auto";
      viewer.setStyle({ names: $("names").value, labelAll: Boolean(g.meta.defaults?.labelAll) });
    }
    const kind = g.kind;
    if (kind === lastKind) return; // the same kind of slice: keep what the user chose
    lastKind = kind;
    const d = { ...STANDARD, ...(g.meta.defaults || {}) };
    $("colorBy").value = d.colorBy;
    $("nodeScale").value = String(d.nodeScale);
    $("nodeScaleOut").textContent = `${Number(d.nodeScale).toFixed(1)}×`;
    $("edgeBold").value = String(d.edgeBoldness);
    $("edgeBoldOut").textContent = `${Number(d.edgeBoldness).toFixed(1)}×`;
    $("halos").checked = d.halos;
    $("edges").value = d.edges;
    $("names").value = d.labelAll ? "all" : "auto";
    $("groupBy").value = d.groupBy;
    $("levels").disabled = d.groupBy !== "directory";
    viewer.setGrouping({ groupBy: d.groupBy });
    viewer.setStyle({ colorBy: d.colorBy, nodeScale: d.nodeScale, edgeBoldness: d.edgeBoldness, halos: d.halos, groupLabels: d.groupLabels, labelAll: d.labelAll, names: $("names").value, edges: d.edges });
  }

  /** Read a slice the user or a sample gives: a picture of its own is shown; an overlay goes on the map on show. */
  function load(text, label, { own = false } = {}) {
    try {
      const out = parseDocument(text);
      if (out.overlay) return addOverlay(out.overlay, label);
      if (own) leaveSamples(); // the sample list no longer describes what is shown
      baseGraph = out.graph;
      showOverlayRow(null);
      show(out.graph);
    } catch (err) {
      showMessage(err instanceof SliceError ? err.message : `Could not read "${label}".`);
      if (!(err instanceof SliceError)) console.error(err);
    }
  }

  /** The steps slider: how far from the target a slice goes, or (in the layers view) how many layers are shown. */
  function syncDepthSlider() {
    if (!graph) return;
    const layers = viewer.kind === "layers" ? viewer.layers : null;
    const max = layers ? layers.bands.length : Math.max(...graph.nodes.map((n) => n.depth));
    $("depthBox").hidden = graph.meta.stepsUsed === false;
    $("depth").max = String(max);
    $("depth").value = String(max);
    $("depthOut").textContent = String(max);
    $("depthUnit").textContent = layers ? "layers" : "steps";
    viewer.setStyle({ maxDepth: max });
  }

  /** The title and the line under it. The cycles view is about one loop, so it names the loop, not the whole map. */
  function setHeading(g) {
    const loop = viewer.kind === "cycles" && g.meta.cycles ? g.meta.cycles.components[viewer.cycle.component] : null;
    if (loop) {
      $("title").textContent = `Import loop: ${loop.size} files`;
      $("subtitle").textContent = `One import cycle of this repository, as the slicer recorded it · ${loop.size} of the ${g.nodes.length} files, grouped by directory`;
      return;
    }
    if (viewer.kind === "layers" && viewer.layers) {
      const lay = viewer.layers;
      const code = lay.bands.filter((b) => b.kind !== "tests").length;
      $("title").textContent = "Top-down from the entry points";
      $("subtitle").textContent = `${lay.entryPoints} entry points (files nothing depends on), then ${Math.max(0, code - 1)} layers down: a file is as deep as the longest dependency chain that reaches it${lay.bands[0].kind === "tests" ? "; tests are above, since they depend on the code" : ""}`;
      return;
    }
    $("title").textContent = g.title;
    // packages and duplicate groups are nodes too: call the count files only when every node is one
    const noun = g.meta.nodeNoun || (g.nodes.some((n) => n.isPackage || n.isGroup) ? "nodes" : "files");
    $("subtitle").textContent = `${g.subtitle} · ${g.nodes.length} ${noun}, ${g.edges.length} connections`;
  }

  let baseGraph = null; // the slice on show without an overlay

  function show(g) {
    try {
      showMessage("");
      graph = g;
      applyDefaults(g);
      viewer.setGraph(g);
      refreshKindUi();
      // a slice of hubs and the files that use them (duplicate groups, packages) has no steps to limit: step 1 alone would
      // show the hubs with none of their connections
      syncDepthSlider();
      setHeading(g);
      const badge = $("badge");
      const notice = g.meta.truncated
        ? g.meta.truncationNote ||
          `The slicer cut this slice short: showing ${g.nodes.length} of ${g.meta.totalNodes} files. ` +
            `${g.meta.skippedEdges} connections lead to files that are not shown.`
        : g.meta.notice;
      badge.hidden = !notice;
      badge.textContent = notice || "";
      for (const id of ["hud", "hint"]) $(id).hidden = false;
      for (const id of ["controls", "legendBox", "listBox", "groupsBox"]) $(id).hidden = false;
      $("empty").hidden = true;
      $("search").value = "";
      buildList();
      canvas.focus({ preventScroll: true });
    } catch (err) {
      showMessage(err instanceof SliceError ? err.message : "Could not show this slice.");
      if (!(err instanceof SliceError)) console.error(err);
    }
  }

  // ---- overlays: unused code and changes go on the repository map on show ------------------------------------------
  /** Put an overlay (already read) on the map on show, or take it off (null). */
  function setOverlay(overlay, label) {
    if (!baseGraph) return;
    if (!overlay) {
      show(baseGraph);
      showOverlayRow(currentEntry, "");
      return;
    }
    try {
      const res = applyOverlay(baseGraph, overlay);
      const note = `${res.graph.meta.overlay.summary}. ${res.matched} of the ${res.total} files it names are in this map (a map holds only files that have links).`;
      if (res.mismatch) {
        showMessage(`This overlay is probably for another repository or revision: only ${res.matched} of the ${res.total} files it names are in this map.`);
        showOverlayRow(currentEntry, "");
        return;
      }
      show(res.graph);
      $("colorBy").value = "overlay";
      viewer.setStyle({ colorBy: "overlay" });
      showOverlayRow(currentEntry, `${label ? `${label}: ` : ""}${note}${res.graph.meta.overlay.truncated ? " The slicer cut the overlay short." : ""}`, overlay.id);
    } catch (err) {
      showMessage(err instanceof SliceError ? err.message : "Could not apply this overlay.");
      if (!(err instanceof SliceError)) console.error(err);
    }
  }
  /** A file the user loaded that is an overlay: it goes on the map on show (and is added to the Overlay list). */
  function addOverlay(overlay, label) {
    if (!baseGraph || baseGraph.kind !== "map") {
      showMessage(`This is an overlay (${overlay.name}): it goes on a repository map. Open the map of the same repository first, then add this file.`);
      return;
    }
    userOverlay = { overlay, label };
    showOverlayRow(currentEntry, "", overlay.id);
    setOverlay(overlay, label);
  }
  let userOverlay = null;
  /** The Overlay menu: None, the overlays of the sample on show, and the user's own. `chosen` is the overlay type in use. */
  function showOverlayRow(entry, note = "", chosen = "") {
    const opts = [...(entry?.overlays || [])];
    const own = userOverlay && baseGraph && !entry?.overlays?.some((o) => o.type === userOverlay.overlay.id);
    $("overlayRow").hidden = !(opts.length || own);
    $("overlayNote").hidden = !note;
    $("overlayNote").textContent = note;
    if ($("overlayRow").hidden) return;
    $("overlay").replaceChildren(
      el("option", { value: "" }, "None"),
      ...opts.map((o) => el("option", { value: o.file }, o.label)),
      ...(own ? [el("option", { value: "@file" }, `Your file: ${userOverlay.label}`)] : []),
    );
    $("overlay").value = chosen ? opts.find((o) => o.type === chosen)?.file ?? (own ? "@file" : "") : "";
  }
  $("overlay").addEventListener("change", async (e) => {
    const v = e.target.value;
    if (!v) return setOverlay(null);
    if (v === "@file") return setOverlay(userOverlay.overlay, userOverlay.label);
    const entry = currentEntry?.overlays?.find((o) => o.file === v);
    try {
      const out = parseDocument(await readSample(v));
      if (!out.overlay) throw new SliceError("This file is not an overlay.");
      setOverlay(out.overlay, entry?.label);
    } catch (err) {
      showMessage(err instanceof SliceError ? err.message : `Could not load "${v}".`);
    }
  });

  async function loadFile(file) {
    if (file.size > LIMITS.maxBytes) return showMessage("This file is too large to be a slice.");
    load(await file.text(), file.name, { own: true });
  }

  // ---- load: samples, file picker, drag and drop ----------------------------------------------------------------
  let sampleIndex = [];
  let wantFull = false; // the Detail choice, kept from sample to sample
  let currentEntry = null; // the sample on show (null for a file of the user's)
  fetch(`${base}/index.json`)
    .then((r) => {
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      return r.json();
    })
    .then((items) => {
      sampleIndex = items;
      // one heading per slice type, in the order the list gives them
      const groups = new Map();
      for (const it of items) {
        const title = it.typeTitle || "Other";
        if (!groups.has(title)) groups.set(title, el("optgroup", { label: title }));
        groups.get(title).append(el("option", { value: it.file }, it.label));
      }
      for (const g of groups.values()) $("sample").append(g);
    })
    .catch(() => showMessage("The sample list could not be loaded. Reload the page to try again."));
  /** Offer Reduced / Full for a sample that has both, with the size of each, and show which one is on. */
  function showDetail(entry, usedFull) {
    $("detailRow").hidden = !entry?.full;
    if (!entry?.full) return;
    const n = (x) => x.toLocaleString("en-US");
    $("detail").replaceChildren(el("option", { value: "reduced" }, `Reduced: ${n(entry.nodes)} nodes`), el("option", { value: "full" }, `Full: ${n(entry.fullNodes)} nodes`));
    $("detail").title = "Reduced is the slice as the slicer writes it by default (capped); Full is the same slice with the caps lifted.";
    $("detail").value = usedFull ? "full" : "reduced";
  }
  $("detail").addEventListener("change", (e) => {
    wantFull = e.target.value === "full";
    if (currentEntry) openSample(currentEntry, $("sample"));
  });
  $("sample").addEventListener("change", (e) => {
    const entry = sampleIndex.find((x) => x.file === e.target.value);
    if (entry) openSample(entry, e.target);
  });
  /** The text of a sample file (or of an overlay): from the page when it was built in, else fetched. */
  async function readSample(name) {
    const r = await fetch(`${base}/${encodeURIComponent(name)}`);
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.text();
  }
  async function openSample(entry, select) {
    const usedFull = wantFull && Boolean(entry.full);
    const name = usedFull ? entry.full : entry.file;
    let text;
    try {
      text = await readSample(name);
    } catch (err) {
      // say what failed, and clear the choice so picking the same sample again tries again
      select.value = "";
      showMessage(
        err.message.startsWith("HTTP")
          ? `Could not load "${name}": the server answered ${err.message}.`
          : `Could not load "${name}": the server did not answer. Check your connection, then pick the sample again.`,
      );
      return;
    }
    currentEntry = entry;
    userOverlay = null;
    showDetail(entry, usedFull);
    $("sampleNote").hidden = !entry.synthetic;
    $("sampleNote").textContent = entry.synthetic ? "A synthetic example: a small app written to show what the slicer does with a database and events. It is not a real repository." : "";
    load(text, name);
    showOverlayRow(entry);
  }
  function leaveSamples() {
    $("sample").value = ""; // the sample list no longer describes what is shown
    currentEntry = null;
    userOverlay = null;
    showDetail(null);
    $("sampleNote").hidden = true;
    showOverlayRow(null);
  }
  $("file").addEventListener("change", (e) => {
    if (!fileLoading || !e.target.files[0]) return;
    loadFile(e.target.files[0]).finally(() => (e.target.value = "")); // so choosing the same file again loads it again
  });
  const stage = $("stage");
  stage.addEventListener("dragover", (e) => {
    e.preventDefault();
    if (fileLoading) stage.classList.add("drop");
  });
  stage.addEventListener("dragleave", () => stage.classList.remove("drop"));
  stage.addEventListener("drop", (e) => {
    e.preventDefault();
    stage.classList.remove("drop");
    if (fileLoading && e.dataTransfer.files[0]) loadFile(e.dataTransfer.files[0]);
  });

  // ---- controls -------------------------------------------------------------------------------------------------
  for (const id of ["colorBy", "sizeBy", "edges"]) $(id).addEventListener("change", (e) => viewer.setStyle({ [id]: e.target.value }));
  $("depth").addEventListener("input", (e) => {
    $("depthOut").textContent = e.target.value;
    viewer.setStyle({ maxDepth: Number(e.target.value) });
  });
  $("labels").addEventListener("change", (e) => viewer.setStyle({ labels: e.target.checked }));
  let namesTouched = false;
  $("names").addEventListener("change", (e) => {
    namesTouched = true;
    viewer.setStyle({ names: e.target.value });
  });
  $("nodeScale").addEventListener("input", (e) => {
    $("nodeScaleOut").textContent = `${Number(e.target.value).toFixed(1)}×`;
    viewer.setStyle({ nodeScale: Number(e.target.value) });
  });
  $("edgeBold").addEventListener("input", (e) => {
    $("edgeBoldOut").textContent = `${Number(e.target.value).toFixed(1)}×`;
    viewer.setStyle({ edgeBoldness: Number(e.target.value) });
  });
  $("halos").addEventListener("change", (e) => viewer.setStyle({ halos: e.target.checked, groupLabels: e.target.checked }));
  $("groupBy").addEventListener("change", (e) => {
    $("levels").disabled = e.target.value !== "directory";
    viewer.setGrouping({ groupBy: e.target.value });
  });
  $("view").addEventListener("change", (e) => {
    viewer.setGrouping({ view: e.target.value });
    refreshKindUi();
  });
  for (const id of ["showSource", "showTests"]) {
    $(id).addEventListener("change", () => {
      viewer.setFilters({ source: $("showSource").checked, tests: $("showTests").checked });
      if (graph) buildList(); // the file list follows what is drawn
    });
  }
  $("mineNames").addEventListener("change", (e) => viewer.setStyle({ mineLabels: e.target.checked }));
  $("follow").addEventListener("change", (e) => viewer.setFollowFiles(e.target.checked));
  $("levels").addEventListener("change", (e) => viewer.setGrouping({ pathDepth: e.target.value === "auto" ? "auto" : Number(e.target.value) }));
  $("cardClose").addEventListener("click", () => viewer.select(-1));
  document.addEventListener(
    "keydown",
    (e) => {
      if (e.key === "Escape" && !$("card").hidden) viewer.select(-1);
    },
    { signal: stopListening.signal },
  );
  $("rings").addEventListener("change", (e) => viewer.setStyle({ rings: e.target.checked }));
  $("spin").addEventListener("change", (e) => viewer.setSpin(e.target.checked));
  $("reset").addEventListener("click", () => viewer.resetView());
  $("png").addEventListener("click", async () => {
    const blob = await viewer.toPNG();
    if (!blob) return;
    const a = el("a", { href: URL.createObjectURL(blob), download: "pviz-slice.png" });
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  });

  // ---- legend ---------------------------------------------------------------------------------------------------
  let lastLegend = [];
  /** The short key over the view (ui/key.js decides what is worth saying there). */
  function renderKey() {
    const box = $("key");
    const rows = graph && $("showKey").checked ? keyRows({ graph, colorBy: $("colorBy").value, legend: lastLegend, kind: viewer.kind }) : [];
    box.hidden = rows.length === 0;
    box.replaceChildren(
      ...rows.map((r) => {
        const dot = el("span", { className: r.line ? `keyline ${r.line}` : `keydot${r.ring ? ` ring-${r.ring}` : ""}` });
        if (r.color) dot.style.background = r.color;
        const row = el("div", { className: "keyrow" });
        row.append(dot, el("span", {}, r.text));
        return row;
      }),
    );
  }
  $("showKey").addEventListener("change", renderKey);

  function renderLegend(entries) {
    lastLegend = entries;
    renderKey();
    const ul = $("legend");
    ul.replaceChildren();
    for (const e of entries.slice(0, 14)) {
      const li = el("li");
      const sw = el("span", { className: "swatch" });
      sw.style.background = e.color;
      li.append(sw, el("span", { className: "name", title: e.label }, e.label), el("span", { className: "count" }, String(e.count)));
      ul.append(li);
    }
    if (entries.length > 14) ul.append(el("li", { className: "muted" }, `and ${entries.length - 14} more`));
  }

  // ---- hover tooltip: the node's id (its full path) and a line of facts ----------------------------------------------
  const tip = $("tip");
  function hideTip() {
    tip.hidden = true;
  }
  function showTip(i, p) {
    if (!graph || i < 0 || !p) return hideTip();
    const n = graph.nodes[i];
    const away = n.depth === 0 ? "the target" : `${n.depth} step${n.depth === 1 ? "" : "s"} away`;
    const zone = zoneLabel(i);
    tip.replaceChildren(
      el("div", { className: "tip-id" }, n.id),
      el("div", { className: "tip-sub" }, n.summary || `${n.lang} · ${n.sloc} lines of code · ${away}`),
      ...(zone ? [el("div", { className: "tip-sub" }, `zone: ${zone}`)] : []),
      ...(graph.meta.twoSided && n.side ? [el("div", { className: "tip-sub" }, `${n.side === "in" ? graph.meta.sideNames?.in || "depends on the target" : graph.meta.sideNames?.out || "the target depends on it"}${n.twoWay ? " (both ways)" : ""}`)] : []),
      ...(n.ovl ? [el("div", { className: "tip-sub" }, n.ovl.label)] : []),
    );
    tip.hidden = false;
    const w = tip.offsetWidth;
    const h = tip.offsetHeight;
    let x = p.x + 14;
    let y = p.y + 16;
    if (x + w > stage.clientWidth - 4) x = p.x - w - 14;
    if (y + h > stage.clientHeight - 4) y = p.y - h - 12;
    tip.style.left = `${Math.max(4, x)}px`;
    tip.style.top = `${Math.max(4, y)}px`;
  }

  // ---- the info card: what it holds is decided by the slice type (core/cards.js) ---------------------------------
  function renderCard(i) {
    const box = $("card");
    const body = $("cardBody");
    body.replaceChildren();
    const layers = viewer.kind === "layers" && i >= 0 ? viewer.layers : null;
    const card = graph && i >= 0 ? buildCard(graph, i, { group: zoneLabel(i), layer: layers ? layers.bands[layers.layerOf[i]].label : "" }) : null;
    box.hidden = !card;
    if (!card) return;
    body.append(el("h2", {}, card.title), el("p", { className: "path" }, card.path));
    if (card.badges.length) {
      const row = el("div", { className: "badges" });
      for (const bd of card.badges) row.append(el("span", { className: `badge-pill ${bd.tone}` }, bd.text));
      body.append(row);
    }
    const dl = el("dl");
    for (const f of card.facts) dl.append(el("dt", {}, f.label), el("dd", {}, f.value));
    body.append(dl);
    for (const rel of card.relations) {
      body.append(el("h3", { className: rel.tone }, `${rel.title} (${rel.items.length})`));
      const ul = el("ul");
      for (const it of rel.items.slice(0, 60)) {
        const b = el("button", { type: "button", title: graph.nodes[it.index].file });
        b.append(el("span", {}, it.label), el("span", { className: "why" }, it.note));
        b.addEventListener("click", () => viewer.select(it.index, { face: true }));
        const li = el("li");
        li.append(b);
        ul.append(li);
      }
      body.append(ul);
      if (rel.items.length > 60) body.append(el("p", { className: "muted" }, `and ${rel.items.length - 60} more`));
    }
    if (card.snippet) {
      if (card.snippetLabel) body.append(el("p", { className: "muted snippet-label" }, card.snippetLabel));
      body.append(el("pre", { className: "snippet" }, card.snippet));
    }
    for (const note of card.notes) body.append(el("p", { className: "note" }, note));
    box.scrollTop = 0;
  }

  // ---- groups: what the grouping is, and a list to focus one -----------------------------------------------------
  let groupList = [];
  let groupOfNode = new Int32Array(0);
  let groupingMode = "directory";
  /** The name of the zone a node is in (nothing when the files are not grouped). */
  function zoneLabel(i) {
    if (graph?.nodes[i]?.isGroup) return ""; // a duplicate group is not in any directory
    return groupingMode === "none" || !groupList.length ? "" : groupList[groupOfNode[i]]?.label || "";
  }
  function renderGroups(groups, grouping, groupOf) {
    groupList = groups;
    groupOfNode = groupOf;
    groupingMode = grouping.mode;
    if (graph && viewer.selected >= 0) renderCard(viewer.selected); // its Zone line follows the new grouping
    $("groupsNote").textContent =
      grouping.field
        ? "Each package is a mine on the floor, with the files that import it in a dome over it; the circle on the floor is its reach. " +
          "A file that imports several listed packages sits in the dome of the one with the most importers (its home mine, fixed when the field is laid out) and has a white rim; its other connections cross the field. " +
          "Drag a mine to move it; its files follow unless you turn that off. Reset view puts the mines back. " +
          "Mines of the same zone are kept together; zone names ring the edge."
        : grouping.bipartite
        ? "Each zone is a pie sector of both discs, the same angles on each, so a package faces the files that use it. The heaviest are nearest the centre."
        : grouping.line
        ? "A path runs left to right, one position per step; zones are not drawn, but files are still coloured by their zone."
        : grouping.mode === "none"
        ? "No grouping: files are spread evenly over each shell."
        : `Grouped by ${grouping.description}: ${grouping.groups} group${grouping.groups === 1 ? "" : "s"}. ` +
          "Each group has a patch of every shell, sized by how many files it holds; inside it the files are spread evenly. " +
          "Distance from the centre is steps from the target.";
    const ul = $("groups");
    ul.replaceChildren();
    if (grouping.mode === "none") return;
    const order = groups.map((g, gi) => gi).sort((a, c) => groups[c].count - groups[a].count);
    for (const gi of order) {
      const g = groups[gi];
      const sw = el("span", { className: "swatch" });
      sw.style.background = zoneColor(gi);
      const b = el("button", { type: "button", title: g.label });
      b.dataset.group = String(gi);
      b.setAttribute("aria-pressed", "false");
      b.append(sw, el("span", { className: "name" }, shortName(g.label)), el("span", { className: "count" }, String(g.count)));
      b.addEventListener("click", () => viewer.setGroupFocus(gi));
      const li = el("li");
      li.append(b);
      ul.append(li);
    }
  }
  function markGroups(focus) {
    for (const b of $("groups").querySelectorAll("button")) b.setAttribute("aria-pressed", String(Number(b.dataset.group) === focus));
  }

  // ---- file list ------------------------------------------------------------------------------------------------
  function buildList() {
    const hidden = viewer.hiddenNodes; // files taken out of the picture are not listed either
    listItems = graph.nodes.map((n, i) => ({ i, n })).filter((x) => !hidden || !hidden[x.i]).sort((a, b) => a.n.depth - b.n.depth || a.n.file.localeCompare(b.n.file));
    renderList();
  }

  function renderList() {
    const q = $("search").value.trim().toLowerCase();
    const items = q ? listItems.filter((x) => x.n.file.toLowerCase().includes(q)) : listItems;
    const ul = $("list");
    ul.replaceChildren();
    for (const { i, n } of items.slice(0, 400)) {
      const b = el("button", { type: "button", title: n.file });
      b.dataset.index = String(i);
      b.append(el("span", { className: "d" }, String(n.depth)), el("span", { className: "p" }, n.file));
      b.addEventListener("click", () => viewer.select(i, { face: true }));
      const li = el("li");
      li.append(b);
      ul.append(li);
    }
    const more = $("listMore");
    more.hidden = items.length <= 400;
    more.textContent = `${items.length - 400} more: narrow the search.`;
    markList(viewer.selected);
  }

  function markList(i) {
    for (const b of $("list").querySelectorAll("button")) b.setAttribute("aria-current", String(Number(b.dataset.index) === i));
  }
  $("search").addEventListener("input", renderList);

  // ---- what the current layout allows ---------------------------------------------------------------------------
  /** The minefield can move its mines: say so in the hint and offer the "files follow" switch; other layouts have neither. */
  function refreshKindUi() {
    const field = viewer.kind === "field";
    renderKey();
    syncDepthSlider();
    renderCycleControls();
    const tests = Boolean(graph?.meta.hasTests); // the choice exists only where there are test files to switch off
    $("sourceRow").hidden = !tests;
    $("testRow").hidden = !tests;
    $("followRow").hidden = !field;
    $("mineNamesRow").hidden = !field;
    renderPackages();
    $("hint").textContent =
      "Drag to rotate · scroll to zoom · hover for the file · click for details · " + (field ? "drag a mine to move it · double-click to reset the view and the mines" : "double-click to reset");
  }

  // ---- the cycles view: which loop, and whether to show the links that do not count --------------------------------
  /** The most common first two path levels among the files, for naming a loop ("app/models"). */
  function mainDirectory(indexes) {
    const counts = new Map();
    for (const i of indexes) {
      const d = graph.nodes[i].dir.split("/").filter(Boolean).slice(0, 2).join("/") || "(root)";
      counts.set(d, (counts.get(d) || 0) + 1);
    }
    return [...counts.entries()].sort((a, b) => b[1] - a[1] || (a[0] < b[0] ? -1 : 1))[0]?.[0] || "";
  }
  function renderCycleControls() {
    const cycles = viewer.kind === "cycles" && graph?.meta.cycles ? graph.meta.cycles : null;
    $("cycleRow").hidden = !cycles;
    $("cycleNote").hidden = !cycles;
    $("softRow").hidden = !(cycles && graph.edges.some((e) => e.soft));
    if (graph) setHeading(graph);
    if (!cycles) return;
    const current = viewer.cycle.component;
    $("cycle").replaceChildren(...cycles.components.map((c, k) => el("option", { value: String(k) }, `${c.size} files · ${mainDirectory(c.members)}`)));
    $("cycle").value = String(current);
    const members = viewer.cycle.members;
    const counting = new Set();
    const notCounting = new Set();
    for (const e of graph.edges) if (members[e.s] && members[e.t]) (e.soft ? notCounting : counting).add(`${e.s}>${e.t}`);
    for (const k of counting) notCounting.delete(k); // a pair with one counting import counts
    $("cycleNote").textContent =
      `${cycles.components[current].size} of the ${graph.nodes.length} files are in this loop; ${counting.size} imports tie them together` +
      (notCounting.size ? `, and ${notCounting.size} more links inside it do not count (test-only code, or a declaration that is not an import)` : "") +
      ". The faint dots are the other files of the repository.";
  }
  $("cycle").addEventListener("change", (e) => {
    viewer.setGrouping({ component: Number(e.target.value) });
    refreshKindUi();
  });
  $("showSoft").addEventListener("change", (e) => viewer.setStyle({ showSoft: e.target.checked }));

  // ---- the packages of the minefield: which mines are out -------------------------------------------------------
  /** One tick box per package, most imported first. Unticking one takes its mine out; its files go to their next package. */
  function renderPackages() {
    const field = viewer.kind === "field" && graph;
    $("packagesBox").hidden = !field;
    if (!field) return;
    const ul = $("pkgs");
    ul.replaceChildren();
    const packages = graph.nodes.map((n, i) => ({ i, n })).filter((x) => x.n.isPackage).sort((a, b) => b.n.weight - a.n.weight || a.n.label.localeCompare(b.n.label));
    for (const { i, n } of packages) {
      const box = el("input", { type: "checkbox", checked: true });
      box.dataset.index = String(i);
      box.addEventListener("change", () => viewer.setExcluded([...ul.querySelectorAll("input")].filter((c) => !c.checked).map((c) => Number(c.dataset.index))));
      const label = el("label", { title: n.summary });
      label.append(box, el("span", { className: "name" }, n.label), el("span", { className: "count" }));
      const li = el("li");
      li.append(label);
      ul.append(li);
    }
    updatePackages(viewer.fieldInfo);
  }
  /** Refresh the counts (files now in each mine's dome), the ticks and the note after the field was laid out again. */
  function updatePackages(info) {
    if (!info || !$("pkgs").children.length) return;
    const files = new Map(info.mines.map((m) => [m.index, m.files]));
    for (const box of $("pkgs").querySelectorAll("input")) {
      const i = Number(box.dataset.index);
      box.checked = !info.excluded.includes(i);
      box.closest("li").querySelector(".count").textContent = files.has(i) ? String(files.get(i)) : "out";
    }
    const out = info.excluded.length;
    $("pkgNote").textContent = out
      ? `${out} package${out === 1 ? "" : "s"} taken out. ${out === 1 ? "Its" : "Their"} files moved to the next package they import; ${info.hiddenFiles} file${info.hiddenFiles === 1 ? "" : "s"} imported nothing else and ${info.hiddenFiles === 1 ? "is" : "are"} hidden. The number is the files in each mine.`
      : "Untick a package to take its mine out: its files move to the next package they import. The number is the files in each mine.";
    $("pkgAll").disabled = out === 0;
    if (graph && viewer.hiddenNodes) buildList(); // the file list follows what is drawn
  }
  $("pkgAll").addEventListener("click", () => viewer.setExcluded([]));

  applyConfig();
  if (/[?&]debug\b/.test(location.search)) window.pvizViewer = viewer; // lets a browser test reach the viewer

  return {
    /** Show or hide the file picker and the drop target (for example after signing in). */
    setFileLoading(on) {
      fileLoading = Boolean(on);
      applyConfig();
    },
    destroy() {
      stopListening.abort();
      viewer.destroy();
      if (window.pvizViewer === viewer) delete window.pvizViewer;
      root.replaceChildren();
    },
  };
}
