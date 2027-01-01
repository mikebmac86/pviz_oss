// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/duplicates.js - the "duplicates" slice as a Graph: groups of duplicated code and the files holding them.
//
// Each duplicate group is a node (shell 1) joined to the files that contain a copy (shell 2). A group is placed in the
// zone of the directory that holds most of its copies. The card of a group shows the code preview the slicer carried.

import { SliceError, basename, clampStr, dirname, int, isObj } from "../util.js";
import { languageOf } from "./edgeList.js";
import { relation } from "./blastRadius.js";
import { mostCommon } from "./externalDeps.js";

// what a duplicate group is (the slicer's `category`), not where it is: it is shown in the group's colour
const CATEGORY_ROLES = { block: "duplicate group: code block", body: "duplicate group: whole function or class", boilerplate: "duplicate group: boilerplate" };
const CATEGORY_TEXT = { block: "code block", body: "whole function or class", boilerplate: "boilerplate" };
const MATCH_TEXT = { exact_normalized: "exact copies (same after normalising)", near_miss: "near copies (similar, not identical)" };
const MAX_STR = 400;
export const SHELL_LABELS = { 1: "duplicate groups", 2: "files holding copies" };

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

const ranges = (spans) => {
  const shown = spans.slice(0, 3).map(([a, b]) => (a === b ? `${a}` : `${a}-${b}`));
  return `lines ${shown.join(", ")}${spans.length > 3 ? ` and ${spans.length - 3} more` : ""}`;
};

export function duplicates(doc, limits) {
  const r = doc.result;
  must(isObj(r) && Array.isArray(r.groups), "The slice has no duplicate groups.");
  must(r.groups.length > 0, "The slice holds no duplicate groups.");
  const sum = isObj(r.summary) ? r.summary : {};
  const nodes = [];
  const edges = [];
  const fileIndex = new Map();
  const base = (id, over) => ({ id, label: id, file: id, dir: "", lang: "unknown", sloc: 0, loc: 0, weight: 0, scc: "", sccSize: 1, depth: 2, side: null, twoWay: false, ...over });

  for (const g of r.groups) {
    if (!isObj(g) || typeof g.id !== "string" || !Array.isArray(g.members)) continue;
    const byFile = new Map();
    for (const m of g.members) {
      if (!isObj(m) || typeof m.file !== "string") continue;
      const f = clampStr(m.file, MAX_STR);
      if (!byFile.has(f)) byFile.set(f, []);
      byFile.get(f).push([int(m.start_line), int(m.end_line)]);
    }
    if (!byFile.size) continue;
    must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes.`);
    const gi = nodes.length;
    const severity = Math.max(0, int(g.severity));
    const copies = g.members.length;
    nodes.push(
      base(`duplicate group ${g.id}`, {
        label: `${g.id} (${byFile.size} file${byFile.size === 1 ? "" : "s"})`,
        file: g.id,
        dir: mostCommon([...byFile.entries()].flatMap(([f, spans]) => spans.map(() => dirname(f)))) ?? "(root)",
        lang: clampStr(g.category, 20, "duplicate"),
        weight: severity,
        depth: 1,
        isGroup: true,
        role: CATEGORY_ROLES[g.category] || `duplicate group: ${clampStr(g.category, 30, "other")}`,
        info: {
          match: clampStr(g.match, 40),
          similarity: Number.isFinite(g.similarity) ? g.similarity : null,
          lines: int(g.window_lines),
          files: byFile.size,
          copies,
          zones: (Array.isArray(g.zones_touched) ? g.zones_touched : []).filter((z) => typeof z === "string").slice(0, 6).map((z) => clampStr(z, 80)),
          preview: typeof g.preview === "string" ? clampStr(g.preview, 1200) : "",
        },
        summary: `${CATEGORY_TEXT[g.category] || clampStr(g.category, 20, "duplicate")} · ${MATCH_TEXT[g.match] || clampStr(g.match, 40).replace(/_/g, " ")} · ${copies} cop${copies === 1 ? "y" : "ies"} in ${byFile.size} file${byFile.size === 1 ? "" : "s"}`,
      }),
    );
    for (const [f, spans] of byFile) {
      if (!fileIndex.has(f)) {
        must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes.`);
        fileIndex.set(f, nodes.length);
        nodes.push(base(f, { label: basename(f) || f, dir: dirname(f), lang: languageOf(f), role: "file holding copies" }));
      }
      const fi = fileIndex.get(f);
      must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges.`);
      edges.push({ s: fi, t: gi, reason: `${spans.length} cop${spans.length === 1 ? "y" : "ies"}, ${ranges(spans)}`, depth: 1 });
      nodes[fi].weight++;
    }
  }
  must(edges.length > 0, "The duplicate groups list no members.");
  nodes.forEach((n) => {
    if (!n.isGroup) n.summary = `${n.lang} · in ${n.weight} duplicate group${n.weight === 1 ? "" : "s"}`;
  });
  const groupCount = nodes.filter((n) => n.isGroup).length;
  const truncated = sum.groups_truncated === true;
  return {
    kind: "duplicates",
    title: "Duplicated code",
    subtitle: `${groupCount} duplicate groups${truncated ? ` (the top ${groupCount} of ${int(sum.groups_matched, groupCount)})` : ""} across ${nodes.length - groupCount} files`,
    target: -1,
    nodes,
    edges,
    meta: { stepsUsed: false, truncationNote: `Only the ${groupCount} largest of ${int(sum.groups_matched, groupCount)} duplicate groups are in this slice, so files may hold more copies than shown.`, layout: "bipartite", hasRoles: true, defaults: { edges: edges.length > 1500 ? "focus" : "all" }, direction: "map", depth: 2, truncated, totalNodes: nodes.length, totalEdges: edges.length, skippedEdges: 0, twoSided: false, shellLabels: SHELL_LABELS, hasCycles: false },
  };
}

export function duplicatesCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const zone = ctx.group ? [{ label: "Zone", value: ctx.group }] : [];
  if (n.isGroup) {
    const x = n.info;
    return {
      title: n.file,
      subtitle: "duplicate group",
      path: `${x.files} file${x.files === 1 ? "" : "s"}, ${x.copies} cop${x.copies === 1 ? "y" : "ies"}`,
      badges: [{ text: CATEGORY_TEXT[n.lang] || n.lang, tone: "target" }],
      facts: [
        { label: "Kind of group", value: CATEGORY_TEXT[n.lang] || n.lang },
        { label: "Match", value: MATCH_TEXT[x.match] || x.match.replace(/_/g, " ") },
        ...(x.similarity !== null ? [{ label: "Similarity", value: `${Math.round(x.similarity * 100)}%` }] : []),
        ...(x.lines ? [{ label: "Lines per copy", value: String(x.lines) }] : []),
        { label: "Severity", value: String(n.weight) },
        ...zone,
        ...(x.zones.length ? [{ label: "Zones touched", value: x.zones.join(", ") }] : []),
      ],
      // the slice carries only the first line of the repeated block (identifiers shown as ID), not the block: say so, and
      // say that more lines follow, so one line such as "):" is not taken for the whole duplicate
      snippet: x.preview ? (x.lines > 1 ? `${x.preview}\n… ${x.lines - 1} more line${x.lines === 2 ? "" : "s"} in each copy` : x.preview) : "",
      snippetLabel: x.preview ? `Where each copy starts: its first line only, ${x.lines > 1 ? `of ${x.lines} lines, ` : ""}with names shown as ID. The code itself is not in the slice; the files and line numbers are listed above.` : "",
      relations: inn.length ? [{ title: "Files with a copy", tone: "in", items: inn }] : [],
      notes: [],
    };
  }
  return {
    title: n.label,
    subtitle: n.id,
    path: n.file,
    badges: [],
    facts: [{ label: "Language", value: n.lang }, ...zone, { label: "Directory", value: n.dir || "(root)" }, { label: "Duplicate groups", value: String(n.weight) }],
    relations: out.length ? [{ title: "Duplicate groups it is in", tone: "out", items: out }] : [],
    notes: graph.meta.truncated ? ["Only the largest duplicate groups are in this slice."] : [],
  };
}
