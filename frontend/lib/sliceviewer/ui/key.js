// SPDX-License-Identifier: AGPL-3.0-only
// ui/key.js - what to say in the key drawn over the view. The full legend stays in the side panel; the key holds only
// what is short and not already named on the view: the categories of hubs (duplicate groups), the few colours of a
// small colour mode (sides, cycles, distance, role) and the meaning of the rims and rings that are drawn. The zone,
// directory and language colours (dozens of entries, and the zones are named on the view) never go in it, and a key
// that would be long is not shown at all (an empty list).

const MAX_ROWS = 8;
const MAX_COLOR_ROWS = 6;
const LONG_LEGENDS = ["group", "directory", "language"];

/**
 * Rows for the key: { color (or null), ring ("light" | "amber" | "white" | "red" | "dashed" | null), line (a drawn link:
 * "amber" | "teal" | "dashed" | null), text }.
 * `legend` is the side legend as the renderer reports it ({ label, color, count, hub }).
 */
export function keyRows({ graph, colorBy, legend, kind }) {
  const rows = [];
  const hubs = legend.filter((e) => e.hub);
  if (hubs.length && hubs.length <= MAX_COLOR_ROWS) for (const e of hubs) rows.push({ color: e.color, ring: "light", text: e.label });
  if (!LONG_LEGENDS.includes(colorBy)) {
    const rest = legend.filter((e) => !e.hub);
    if (rest.length && rest.length <= MAX_COLOR_ROWS) for (const e of rest) rows.push({ color: e.color, ring: null, text: e.label });
  }
  if (graph.kind === "duplicates" && colorBy === "group") rows.push({ color: "#94a3b8", ring: null, text: "file holding copies (coloured by its directory zone)" });
  if (kind === "field") {
    rows.push({ color: null, ring: "amber", text: "package: a mine, with its importing files in the dome over it" });
    if (graph.nodes.some((n) => n.shared)) rows.push({ color: null, ring: "white", text: "file that imports other listed packages too" });
  }
  if (kind === "cycles") {
    rows.push({ color: null, ring: null, line: "amber", text: "link that counts toward the loop" });
    if (graph.edges.some((e) => e.soft)) rows.push({ color: null, ring: null, line: "dashed", text: "link that does not count (test-only code or a declaration)" });
    rows.push({ color: "#475569", ring: null, text: "faint: files outside the loop" });
  } else if (graph.edges.some((e) => e.soft && !e.ghost) && graph.kind === "symbol-calls") {
    rows.push({ color: null, ring: null, line: "dashed", text: "a guess: the engine is under 70% sure of the call" });
  }
  if (graph.edges.some((e) => e.accent)) rows.push({ color: null, ring: null, line: "teal", text: "link that is new in this revision" });
  if (graph.nodes.some((n) => n.ghost)) rows.push({ color: null, ring: "dashed", text: "dashed ring: removed in this revision" });
  if (colorBy !== "cycle" && kind !== "cycles" && graph.nodes.some((n) => n.sccSize > 1)) rows.push({ color: null, ring: "red", text: "in an import cycle" });
  if (graph.meta?.twoSided && graph.nodes.some((n) => n.twoWay)) rows.push({ color: null, ring: "white", text: "has the other role too (both ways)" });
  return rows.length > MAX_ROWS ? [] : rows;
}
