// SPDX-License-Identifier: AGPL-3.0-only
// core/adapters/externalDeps.js - the "external-deps" slice as a Graph: which files import which third-party packages.
//
// Two kinds of node: packages (shell 1) and the files that import them (shell 2), joined by "imports" edges. A package
// is placed in the zone of the directory that imports it most, so a zone reads as a cone with its packages inside and
// the files that use them outside. Only a sample of the importing files of each package is in the slice (the slicer's
// --sample-files), which the card says.

import { SliceError, basename, clampStr, dirname, int, isObj } from "../util.js";
import { languageOf } from "./edgeList.js";
import { relation } from "./blastRadius.js";

const MAX_STR = 400;
export const SHELL_LABELS = { 1: "packages (external libraries)", 2: "files that import them" };
// the layouts this slice can be seen in (the first is the default); see core/layout.js
export const VIEWS = [
  { id: "field", label: "Minefield" },
  { id: "bipartite", label: "Facing discs" },
];

function must(cond, message) {
  if (!cond) throw new SliceError(message);
}

const fileName = (f) => (typeof f === "string" ? f : isObj(f) && typeof f.file === "string" ? f.file : isObj(f) && typeof f.path === "string" ? f.path : null);

export function mostCommon(values) {
  const counts = new Map();
  for (const v of values) counts.set(v, (counts.get(v) || 0) + 1);
  let best = null;
  let bestN = 0;
  for (const [v, n] of [...counts.entries()].sort((a, b) => (a[0] < b[0] ? -1 : 1))) {
    if (n > bestN) {
      best = v;
      bestN = n;
    }
  }
  return best;
}

export function externalDeps(doc, limits) {
  const r = doc.result;
  must(isObj(r) && Array.isArray(r.packages), "The slice has no package list.");
  must(r.packages.length > 0, "The slice lists no external packages.");
  const nodes = [];
  const edges = [];
  const fileIndex = new Map();
  const sum = isObj(r.summary) ? r.summary : {};
  let anyTruncated = sum.packages_truncated === true;
  const base = (id, over) => ({ id, label: id, file: id, dir: "", lang: "unknown", sloc: 0, loc: 0, weight: 0, scc: "", sccSize: 1, depth: 2, side: null, twoWay: false, ...over });

  const pkgs = [];
  for (const p of r.packages) {
    if (!isObj(p) || typeof p.package !== "string") continue;
    const files = (Array.isArray(p.files) ? p.files : []).map(fileName).filter(Boolean);
    const total = Math.max(int(p.file_count), files.length);
    if (p.files_truncated === true || total > files.length) anyTruncated = true;
    pkgs.push({ p, files, total });
  }
  for (const { p, files, total } of pkgs) {
    must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes.`);
    const name = clampStr(p.package, 120);
    const languages = (Array.isArray(p.languages) ? p.languages : []).filter((x) => typeof x === "string").map((x) => clampStr(x, 40));
    const kinds = (Array.isArray(p.kind) ? p.kind : [p.kind]).filter((x) => typeof x === "string").map((x) => clampStr(x, 40));
    const written = (Array.isArray(p.imports_as_written) ? p.imports_as_written : []).filter((x) => typeof x === "string").slice(0, 8).map((x) => clampStr(x, 200));
    const imports = int(p.import_count);
    const pi = nodes.length;
    nodes.push(
      base(`package:${name}`, {
        label: name,
        file: name,
        dir: mostCommon(files.map((f) => dirname(clampStr(f, MAX_STR)))) ?? "(packages)",
        lang: languages[0] || "package",
        weight: total,
        depth: 1,
        isPackage: true,
        role: "package",
        info: { kinds, languages, imports, total, shown: files.length, written },
        summary: `${kinds.join("/") || "package"} · imported by ${total} file${total === 1 ? "" : "s"}${imports ? ` (${imports} import${imports === 1 ? "" : "s"})` : ""}`,
      }),
    );
    for (const f of files) {
      const id = clampStr(f, MAX_STR);
      if (!fileIndex.has(id)) {
        must(nodes.length < limits.maxNodes, `The slice has more than ${limits.maxNodes} nodes.`);
        fileIndex.set(id, nodes.length);
        nodes.push(base(id, { label: basename(id) || id, dir: dirname(id), lang: languageOf(id), weight: 0, role: "file importing packages" }));
      }
      const fi = fileIndex.get(id);
      must(edges.length < limits.maxEdges, `The slice has more than ${limits.maxEdges} edges.`);
      edges.push({ s: fi, t: pi, reason: "imports", depth: 1 });
      nodes[fi].weight++;
    }
  }
  nodes.forEach((n) => {
    if (!n.isPackage) {
      n.shared = n.weight > 1; // imports several listed packages: its other edges cross the field in the minefield view
      n.summary = `${n.lang} · imports ${n.weight} of the listed package${n.weight === 1 ? "" : "s"}`;
    }
  });
  const fileCount = nodes.filter((n) => !n.isPackage).length;
  return {
    kind: "external-deps",
    title: "External dependencies",
    subtitle: `${pkgs.length} packages and ${fileCount} of the files that import them${anyTruncated ? " (a sample of the importers of each package)" : ""}`,
    target: -1,
    nodes,
    edges,
    meta: { stepsUsed: false, truncationNote: "Only a sample of the files that import each package is in this slice (and only the most-used packages), so a package may have more importers than shown.", layout: "field", views: VIEWS, hasRoles: true, defaults: { edges: edges.length > 1500 ? "focus" : "all" }, direction: "map", depth: 2, truncated: anyTruncated, totalNodes: nodes.length, totalEdges: edges.length, skippedEdges: 0, twoSided: false, shellLabels: SHELL_LABELS, hasCycles: false },
  };
}

export function depsCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  const out = relation(graph, i, true);
  const inn = relation(graph, i, false);
  const common = [{ label: "Language", value: n.lang }, ...(ctx.group ? [{ label: "Zone", value: ctx.group }] : []), { label: "Directory", value: n.dir || "(root)" }];
  if (n.isPackage) {
    const x = n.info;
    return {
      title: n.label,
      subtitle: "external package",
      path: n.label,
      badges: [{ text: "package", tone: "target" }],
      facts: [
        ...common.slice(0, ctx.group ? 2 : 1),
        ...(x.kinds.length ? [{ label: "Kind", value: x.kinds.join(", ") }] : []),
        { label: "Imported by", value: `${x.total} file${x.total === 1 ? "" : "s"}${x.imports ? `, ${x.imports} import statement${x.imports === 1 ? "" : "s"}` : ""}` },
        ...(x.written.length ? [{ label: "Written as", value: x.written.join("; ") }] : []),
      ],
      relations: inn.length ? [{ title: "Imported by (the listed files)", tone: "in", items: inn }] : [],
      notes: x.total > x.shown ? [`Only ${x.shown} of the ${x.total} importing files are listed in this slice.`] : [],
    };
  }
  return {
    title: n.label,
    subtitle: n.id,
    path: n.file,
    badges: [],
    facts: common.concat([{ label: "Listed packages it imports", value: String(n.weight) }]),
    relations: out.length ? [{ title: "Imports", tone: "out", items: out }] : [],
    notes: graph.meta.truncated ? ["Only a sample of each package's importers is in the slice, so this file may import more."] : [],
  };
}
