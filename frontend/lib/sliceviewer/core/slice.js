// SPDX-License-Identifier: AGPL-3.0-only
// core/slice.js - read a PViz slice (text or parsed JSON) and turn it into a Graph.
//
// The file is the user's own, but it is still untrusted input: the size is capped before parsing, the shape is
// checked, strings are clamped, and nothing in it is ever evaluated or turned into HTML.
// To support another slice type: write an adapter (core/adapters/*.js) returning a Graph and add it to ADAPTERS.

import { blastRadius } from "./adapters/blastRadius.js";
import { affectedTests } from "./adapters/affectedTests.js";
import { duplicates } from "./adapters/duplicates.js";
import { edgeList } from "./adapters/edgeList.js";
import { externalDeps } from "./adapters/externalDeps.js";
import { frameworkPath } from "./adapters/frameworkPath.js";
import { shortestPath } from "./adapters/shortestPath.js";
import { symbolDetail } from "./adapters/symbolDetail.js";
import { OVERLAYS, overlayFor, parseOverlay } from "./overlays.js";
import { isTestPath } from "./testpath.js";
import { SliceError, isObj } from "./util.js";

export { SliceError };

export const LIMITS = Object.freeze({
  maxBytes: 20 * 1024 * 1024, // a slice is a few hundred KB; a bundle is far larger and is not a slice
  maxNodes: 5000,
  maxEdges: 20000,
});

/**
 * The slice types this viewer reads. A type is recognised by the schema tag of its result, or, for a slice that has
 * none (the edge list), by its shape.
 */
export const ADAPTERS = Object.freeze([
  { id: "blast-radius", name: "blast radius / neighborhood", schemas: ["pviz.slice.blast_radius.v1"], parse: blastRadius },
  { id: "shortest-path", name: "shortest path", schemas: ["pviz.slice.shortest_path.v1"], parse: shortestPath },
  { id: "affected-tests", name: "affected tests", schemas: ["pviz.slice.affected_tests.v1"], parse: affectedTests },
  { id: "duplicates", name: "duplicated code", schemas: ["pviz.slice.duplicates.v1"], parse: duplicates },
  { id: "external-deps", name: "external dependencies", schemas: ["pviz.slice.external_deps.v1"], parse: externalDeps },
  { id: "framework-path", name: "framework path (one entry point, followed)", schemas: ["pviz.slice.framework_path.v1"], parse: frameworkPath },
  { id: "symbol-detail", name: "symbol detail (one function's calls)", schemas: ["pviz.slice.symbol_detail.v1"], parse: symbolDetail },
  { id: "edge-list", name: "edge list (repository map)", match: (doc) => doc.result?.format?.encoding === "indexed-source-reason-grouped-edge-list", parse: edgeList },
]);

export function supportedSchemas() {
  return [...ADAPTERS.map((a) => a.name), ...OVERLAYS.map((o) => `${o.name} (an overlay on a repository map)`)];
}

function adapterFor(doc) {
  const schema = isObj(doc.result) ? doc.result.schema : undefined;
  return ADAPTERS.find((a) => (typeof schema === "string" && a.schemas?.includes(schema)) || (isObj(doc.result) && a.match?.(doc)));
}

/**
 * Read a slice (text or parsed JSON). The result is `{ graph }` for a slice that is a picture of its own, or
 * `{ overlay }` for one that annotates a repository map (unused code, changes); see core/overlays.js.
 */
export function parseDocument(input, limits = LIMITS) {
  let doc = input;
  if (typeof input === "string") {
    if (input.length > limits.maxBytes) throw new SliceError("This file is too large to be a slice.");
    try {
      doc = JSON.parse(input);
    } catch {
      throw new SliceError("This file is not valid JSON.");
    }
  }
  if (!isObj(doc)) throw new SliceError("This is not a PViz slice.");
  if (doc.pviz_slice === undefined && !isObj(doc.result)) {
    throw new SliceError("This does not look like a PViz slice (a whole bundle is not supported here; use a slice).");
  }
  const def = overlayFor(doc);
  if (def) return { overlay: parseOverlay(doc) };
  const adapter = adapterFor(doc);
  if (!adapter) {
    const schema = isObj(doc.result) ? doc.result.schema : undefined;
    const shown = typeof schema === "string" ? schema.slice(0, 60) : "none";
    throw new SliceError(`This slice type is not supported yet (schema: ${shown}). Supported: ${supportedSchemas().join(", ")}.`);
  }
  const graph = adapter.parse(doc, limits);
  // which files are tests: an adapter that knows (affected tests) has said so; the rest go by the slicer's path rule.
  // Packages and duplicate groups are not files.
  for (const n of graph.nodes) if (typeof n.isTest !== "boolean") n.isTest = !n.isPackage && !n.isGroup && isTestPath(n.file);
  graph.meta.hasTests = graph.nodes.some((n) => n.isTest);
  return { graph };
}

/** Read a slice that is a picture of its own. An overlay is refused with a message that says where it goes. */
export function parseSlice(input, limits = LIMITS) {
  const out = parseDocument(input, limits);
  if (out.overlay) {
    throw new SliceError(`This is an overlay (${out.overlay.name}): it goes on a repository map. Open the map of the same repository first, then add this file as an overlay.`);
  }
  return out.graph;
}
