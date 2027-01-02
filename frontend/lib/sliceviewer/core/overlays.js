// SPDX-License-Identifier: AGPL-3.0-only
// core/overlays.js - slices that are not a picture of their own but say something about the files of a repository map:
// unused code (dead-code) and what changed between two revisions (the symbol diff). They are read into an Overlay and
// applied to a map of the same repository, which gives a new Graph.
//
//   Overlay { id, label, repo, ... }                 parseOverlay(doc, limits)
//   applyOverlay(graph, overlay) -> { graph, matched, total, mismatch }
//
// Applying never changes the map it is given. A file of the map gets `n.ovl = { label, color }` (what the "overlay"
// colour mode draws) and `n.overlayCard` (plain data for the info card). A removed file has no place in the newer map,
// so it is added as a ghost node (`ghost: true`) on the outer shell, and a removed link as a ghost link.
//
// Everything in an overlay is untrusted text: strings are clamped, counts are bounded, and nothing is evaluated.

import { SliceError, clampStr, dirname, int, isObj, symbolFile, symbolName } from "./util.js";
import { languageOf } from "./adapters/edgeList.js";
import { isTestPath } from "./testpath.js";

const MAX_STR = 400;
const MAX_ROWS = 50000;
const MAX_CARD_ROWS = 30;

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

// ---- unused code ----------------------------------------------------------------------------------------------------

export const DEAD_BANDS = [
  { min: 0.7, label: "unused code, likely (0.7 and up)", color: "#fb7185" },
  { min: 0.5, label: "unused code, possible (0.5 to 0.69)", color: "#fbbf24" },
  { min: 0, label: "unused code, weak signal (under 0.5)", color: "#a8a29e" },
];
export const NONE_COLOR = "#334155";

function deadCode(doc) {
  const r = doc.result;
  must(isObj(r) && Array.isArray(r.rows), "The slice has no rows.");
  const files = new Map();
  let rows = 0;
  for (const x of r.rows) {
    if (!isObj(x) || typeof x.file !== "string") continue;
    must(++rows <= MAX_ROWS, `The slice has more than ${MAX_ROWS} rows, which is more than this viewer accepts.`);
    const file = clampStr(x.file, MAX_STR);
    if (!files.has(file)) files.set(file, { rows: [], max: 0 });
    const f = files.get(file);
    const conf = Number.isFinite(x.confidence) ? x.confidence : 0;
    f.max = Math.max(f.max, conf);
    f.rows.push({
      type: clampStr(x.finding_type, 40),
      symbol: clampStr(x.symbol, 160),
      owner: clampStr(x.owner_class, 120),
      kind: clampStr(x.kind, 40),
      line: int(x.line, 0),
      confidence: conf,
      reason: clampStr(x.reason, 240),
    });
  }
  const sum = isObj(r.summary) ? r.summary : {};
  return {
    files,
    rows,
    rowsTotal: int(sum.rows_matched, rows),
    truncated: sum.rows_truncated === true,
    caveat: clampStr(r.caveat, 400, "Dead-code findings are candidates, never proof that a symbol is unused."),
  };
}

function applyDeadCode(graph, ov) {
  const byPath = new Map(graph.nodes.map((n, i) => [n.id, i]));
  let matched = 0;
  const nodes = graph.nodes.map((n) => ({ ...n }));
  for (const [file, f] of ov.data.files) {
    const i = byPath.get(file);
    if (i === undefined) continue;
    matched++;
    const band = DEAD_BANDS.find((b) => f.max >= b.min) || DEAD_BANDS[2];
    const rows = f.rows.slice().sort((a, b) => b.confidence - a.confidence || a.line - b.line);
    const types = {};
    for (const x of rows) types[x.type || "finding"] = (types[x.type || "finding"] || 0) + 1;
    nodes[i].ovl = { label: band.label, color: band.color };
    nodes[i].overlayCard = {
      facts: [
        { label: "Unused-code candidates", value: `${rows.length} (${Object.entries(types).map(([k, v]) => `${v} ${k.replace(/_/g, " ")}`).join(", ")})` },
        { label: "Highest confidence", value: String(f.max) },
      ],
      snippetLabel: `Candidates in this file, most confident first${rows.length > MAX_CARD_ROWS ? ` (first ${MAX_CARD_ROWS} of ${rows.length})` : ""}`,
      snippet: rows
        .slice(0, MAX_CARD_ROWS)
        .map((x) => `${String(x.line || "-").padStart(5)}  ${x.confidence.toFixed(2)}  ${x.kind || x.type}  ${x.owner ? `${x.owner}.` : ""}${x.symbol}`)
        .join("\n"),
      notes: [ov.data.caveat],
    };
  }
  for (const n of nodes) if (!n.ovl) n.ovl = { label: "no unused-code finding", color: NONE_COLOR };
  return { nodes, edges: graph.edges, matched, total: ov.data.files.size, summary: `${ov.data.rowsTotal} candidates in ${ov.data.files.size} files` };
}

// ---- changes between two revisions ------------------------------------------------------------------------------------

export const CHANGE_STYLES = {
  added: { label: "added in this revision", color: "#2dd4bf" },
  changed: { label: "changed in this revision", color: "#fbbf24" },
  moved: { label: "moved (same content, new path)", color: "#a78bfa" },
  removed: { label: "removed in this revision (ghost)", color: "#94a3b8" },
  same: { label: "not changed", color: NONE_COLOR },
};

const paths = (v) => (Array.isArray(v) ? v.filter((x) => typeof x === "string").map((x) => clampStr(x, MAX_STR)) : []);

function changes(doc) {
  const r = doc.result;
  must(isObj(r) && isObj(r.files) && isObj(r.summary), "The slice has no file changes section.");
  const f = r.files;
  const moved = (Array.isArray(f.moved) ? f.moved : []).filter((m) => isObj(m) && typeof m.from === "string" && typeof m.to === "string").map((m) => ({ from: clampStr(m.from, MAX_STR), to: clampStr(m.to, MAX_STR) }));
  const by = (list) => {
    const out = new Map();
    for (const s of paths(list)) {
      const file = symbolFile(s);
      if (!out.has(file)) out.set(file, []);
      out.get(file).push(symbolName(s));
    }
    return out;
  };
  const pair = (k) => (isObj(r[k]) ? r[k] : {});
  const fileEdges = (list) => (Array.isArray(list) ? list.filter((e) => isObj(e) && typeof e.src === "string" && typeof e.dst === "string").map((e) => [clampStr(e.src, MAX_STR), clampStr(e.dst, MAX_STR)]) : []);
  const callsByFile = new Map();
  for (const c of Array.isArray(pair("call_edges").added) ? pair("call_edges").added : []) {
    if (isObj(c) && typeof c.caller === "string") callsByFile.set(symbolFile(c.caller), (callsByFile.get(symbolFile(c.caller)) || 0) + 1);
  }
  const outside = new Map();
  for (const x of Array.isArray(pair("impact").symbols) ? pair("impact").symbols : []) {
    if (isObj(x) && typeof x.symbol === "string") outside.set(symbolFile(x.symbol), (outside.get(symbolFile(x.symbol)) || 0) + int(x.callers_total, 0));
  }
  const s = r.summary;
  const n = (a, b) => int(isObj(s[a]) ? s[a][b] : 0, 0);
  return {
    added: new Set(paths(f.added)),
    removed: new Set(paths(f.removed)),
    changed: new Set(paths(f.changed)),
    moved,
    symbolsAdded: by(pair("symbols").added),
    symbolsRemoved: by(pair("symbols").removed),
    callsAdded: callsByFile,
    callersOutside: outside,
    edgesAdded: fileEdges(pair("file_edges").added),
    edgesRemoved: fileEdges(pair("file_edges").removed),
    counts: { filesAdded: n("files", "added"), filesRemoved: n("files", "removed"), filesChanged: n("files", "changed"), filesMoved: n("files", "moved"), symbolsAdded: n("symbols", "added"), symbolsRemoved: n("symbols", "removed"), callsAdded: n("call_edges", "added"), callsRemoved: n("call_edges", "removed"), linksAdded: n("file_edges", "added"), linksRemoved: n("file_edges", "removed"), cyclesNew: n("cycles", "new"), cyclesResolved: n("cycles", "resolved") },
    truncated: ["added", "removed", "changed"].some((k) => int(f[`${k}_total`], 0) > paths(f[k]).length),
    notes: (Array.isArray(r.notes) ? r.notes : []).filter((x) => typeof x === "string").map((x) => clampStr(x, 300)),
  };
}

function applyChanges(graph, ov) {
  const d = ov.data;
  const byPath = new Map(graph.nodes.map((n, i) => [n.id, i]));
  const nodes = graph.nodes.map((n) => ({ ...n }));
  const movedFrom = new Set(d.moved.map((m) => m.from));
  let matched = 0;
  let total = 0;

  const style = (i, kind, facts, notes = []) => {
    const st = CHANGE_STYLES[kind];
    nodes[i].ovl = { label: st.label, color: st.color };
    nodes[i].change = kind;
    nodes[i].overlayCard = { facts, notes };
  };
  const detail = (file) => {
    const sa = d.symbolsAdded.get(file) || [];
    const sr = d.symbolsRemoved.get(file) || [];
    const facts = [];
    if (sa.length) facts.push({ label: "Symbols added", value: `${sa.length}: ${sa.slice(0, 6).join(", ")}${sa.length > 6 ? ", …" : ""}` });
    if (sr.length) facts.push({ label: "Symbols removed", value: `${sr.length}: ${sr.slice(0, 6).join(", ")}${sr.length > 6 ? ", …" : ""}` });
    if (d.callsAdded.get(file)) facts.push({ label: "Calls added in this file", value: String(d.callsAdded.get(file)) });
    if (d.callersOutside.get(file)) facts.push({ label: "Callers of its symbols outside the change", value: String(d.callersOutside.get(file)) });
    return facts;
  };

  for (const file of [...d.added, ...d.changed]) {
    total++;
    const i = byPath.get(file);
    if (i === undefined) continue;
    matched++;
    const kind = d.added.has(file) ? "added" : "changed";
    style(i, kind, [{ label: "In this revision", value: kind === "added" ? "a new file" : "an existing file that was edited" }, ...detail(file)]);
  }
  for (const m of d.moved) {
    const i = byPath.get(m.to);
    if (i !== undefined) style(i, "moved", [{ label: "In this revision", value: "moved" }, { label: "Was at", value: m.from }]);
  }
  for (const n of nodes) if (!n.ovl) n.ovl = { label: CHANGE_STYLES.same.label, color: CHANGE_STYLES.same.color };

  // removed files have no place in the newer map: ghosts on the outer shell, in their own directories
  const ghostIndex = new Map();
  for (const file of d.removed) {
    if (movedFrom.has(file) || byPath.has(file)) continue;
    ghostIndex.set(file, nodes.length);
    nodes.push({
      id: file,
      label: file.split("/").pop() || file,
      file,
      dir: dirname(file),
      lang: languageOf(file),
      sloc: 0,
      loc: 0,
      weight: 1,
      scc: "",
      sccSize: 1,
      depth: 3,
      side: null,
      twoWay: false,
      ghost: true,
      change: "removed",
      isTest: isTestPath(file),
      summary: "removed in this revision",
      ovl: { label: CHANGE_STYLES.removed.label, color: CHANGE_STYLES.removed.color },
      overlayCard: { facts: [{ label: "In this revision", value: "removed" }, ...detail(file)], notes: ["This file is not in the newer revision, so it is drawn as a ghost."] },
    });
  }

  // links: the added ones are accented, the removed ones are ghosts between files that exist (or are ghosts)
  const idx = (p) => byPath.get(p) ?? ghostIndex.get(p);
  const edges = graph.edges.map((e) => ({ ...e }));
  const pairAt = new Map();
  edges.forEach((e, k) => pairAt.set(`${e.s}>${e.t}`, [...(pairAt.get(`${e.s}>${e.t}`) || []), k]));
  for (const [a, b] of d.edgesAdded) for (const k of pairAt.get(`${byPath.get(a)}>${byPath.get(b)}`) || []) edges[k].accent = true;
  for (const [a, b] of d.edgesRemoved) {
    const s = idx(a);
    const t = idx(b);
    if (s === undefined || t === undefined || pairAt.has(`${s}>${t}`)) continue;
    edges.push({ s, t, reason: "removed link", depth: 1, soft: true, ghost: true });
  }
  const c = d.counts;
  return { nodes, edges, matched, total, summary: `${c.filesAdded} files added, ${c.filesChanged} changed, ${c.filesRemoved} removed; ${c.symbolsAdded} symbols added, ${c.symbolsRemoved} removed` };
}

// ---- the registry -------------------------------------------------------------------------------------------------------

export const OVERLAYS = Object.freeze([
  { id: "dead-code", name: "unused code", label: "Unused code", schemas: ["pviz.slice.dead_code.v1"], parse: deadCode, apply: applyDeadCode },
  { id: "changes", name: "changes between two revisions", label: "Changes", schemas: ["pviz.slice.symbol_diff.v1"], parse: changes, apply: applyChanges },
]);

export function overlayFor(doc) {
  const schema = isObj(doc) && isObj(doc.result) ? doc.result.schema : undefined;
  return typeof schema === "string" ? OVERLAYS.find((o) => o.schemas.includes(schema)) : undefined;
}

/** Read an overlay slice (already parsed JSON) into an Overlay. */
export function parseOverlay(doc) {
  const def = overlayFor(doc);
  must(def, "This slice is not an overlay.");
  const repo = isObj(doc.bundle) ? clampStr(doc.bundle.repo, 120) : "";
  return { id: def.id, label: def.label, name: def.name, repo, data: def.parse(doc) };
}

/**
 * Put an overlay on a repository map. `mismatch` is true when the overlay names files the map almost does not have (under
 * a fifth): it is probably for another repository or another revision, and the picture would mislead.
 */
export function applyOverlay(graph, overlay) {
  must(graph && graph.kind === "map", "An overlay goes on a repository map: open the map of the same repository first.");
  const def = OVERLAYS.find((o) => o.id === overlay.id);
  const out = def.apply(graph, overlay);
  // a map holds only files that have links, so a real overlay can name many files the map lacks (Lobsters: half of them);
  // an overlay of another repository or revision names almost none that the map has
  const mismatch = out.total > 0 && out.matched / out.total < 0.2;
  return {
    graph: {
      ...graph,
      title: `Repository map: ${overlay.label.toLowerCase()}`,
      subtitle: out.summary,
      nodes: out.nodes,
      edges: out.edges,
      meta: { ...graph.meta, hasOverlay: overlay.id, overlay: { id: overlay.id, label: overlay.label, summary: out.summary, notes: overlay.data.notes || [], truncated: overlay.data.truncated === true }, defaults: { ...graph.meta.defaults, colorBy: "overlay" } },
    },
    matched: out.matched,
    total: out.total,
    mismatch,
  };
}
