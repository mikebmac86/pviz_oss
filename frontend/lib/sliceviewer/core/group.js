// SPDX-License-Identifier: AGPL-3.0-only
// core/group.js - decide which files belong together. The layout places each group in its own patch of space, so
// what "together" means has to be explicit and chosen by the user. What a slice can offer depends on what its nodes
// carry; a blast-radius node has a directory, a language and a cycle, but no zone or module.

export const GROUP_MODES = ["directory", "file", "language", "cycle", "none"];

const segments = (dir) => (dir ? dir.split("/").filter(Boolean) : []);
const keyAt = (dir, levels) => {
  const s = segments(dir);
  return s.length ? s.slice(0, levels).join("/") : "(root)";
};

/**
 * "Auto" directory grouping: start with the top-level directories and keep splitting the largest group by one more
 * path level while it holds more than `maxShare` of the files, so no group takes most of the space. The result has
 * groups of different path depth (for example app/Access, app/Entities, tests) and about `maxGroups` at most.
 * Returns the group key of each node.
 */
export function adaptiveKeys(nodes, maxShare = 0.2, maxGroups = 16) {
  const segs = nodes.map((n) => segments(n.dir));
  let level = nodes.map(() => 1); // how many path levels each node's group currently uses
  const keyOf = (i) => (segs[i].length ? segs[i].slice(0, level[i]).join("/") : "(root)");
  for (let guard = 0; guard < 200; guard++) {
    const groups = new Map();
    nodes.forEach((n, i) => {
      const k = keyOf(i);
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(i);
    });
    if (groups.size >= maxGroups) break;
    // The largest group over the share that some deeper level would actually split. A chain of single-child
    // directories (src/main/scala/app/...) is walked down until the group divides.
    let chosen = null;
    let chosenLevel = 0;
    for (const m of [...groups.values()].filter((g) => g.length / nodes.length > maxShare).sort((x, y) => y.length - x.length)) {
      const from = level[m[0]];
      const deepest = Math.max(...m.map((i) => segs[i].length));
      for (let to = from + 1; to <= deepest; to++) {
        if (new Set(m.map((i) => segs[i].slice(0, to).join("/"))).size > 1) {
          chosen = m;
          chosenLevel = to;
          break;
        }
      }
      if (chosen) break;
    }
    if (!chosen) break;
    for (const i of chosen) level[i] = chosenLevel;
  }
  return nodes.map((n, i) => keyOf(i));
}

/**
 * Split the nodes into groups.
 * options: { groupBy: "directory" | "language" | "cycle" | "none", pathDepth: "auto" | number }
 * Returns { groups: [{ key, label, members: [node index], count }], groupOf: Int32Array, description, pathDepth }.
 */
export function groupNodes(graph, options = {}) {
  const { nodes } = graph;
  const mode = GROUP_MODES.includes(options.groupBy) ? options.groupBy : "directory";
  let keyOf;
  let labelOf = (k) => k;
  let description;
  let pathDepth = null;
  if (mode === "language") {
    keyOf = (n) => n.lang;
    description = "language";
  } else if (mode === "file") {
    keyOf = (n) => n.file || "(no file)";
    description = "file";
  } else if (mode === "cycle") {
    keyOf = (n) => (n.sccSize > 1 ? `scc:${n.scc}` : "no cycle");
    const size = new Map(nodes.filter((n) => n.sccSize > 1).map((n) => [`scc:${n.scc}`, n.sccSize]));
    labelOf = (k) => (k === "no cycle" ? "not in a cycle" : `import cycle of ${size.get(k)} files`);
    description = "import cycle";
  } else if (mode === "none") {
    keyOf = () => "all";
    labelOf = () => "all files";
    description = "none: files are spread evenly";
  } else {
    const auto = options.pathDepth === undefined || options.pathDepth === "auto";
    if (auto) {
      const keys = adaptiveKeys(nodes);
      const index = new Map(nodes.map((n, i) => [n, i]));
      keyOf = (n) => keys[index.get(n)];
      description = "directory (big directories split further)";
    } else {
      pathDepth = Math.max(1, Math.trunc(Number(options.pathDepth)) || 1);
      keyOf = (n) => keyAt(n.dir, pathDepth);
      description = `directory, first ${pathDepth} path level${pathDepth === 1 ? "" : "s"}`;
    }
  }

  // A both-directions slice: the files that depend on the target and the files it depends on are never grouped
  // together, so a directory on both sides gets a zone on each (the arrow says which).
  const twoSided = graph.meta?.twoSided === true;
  const baseKeyOf = keyOf;
  const baseLabelOf = labelOf;
  if (twoSided) {
    keyOf = (n) => `${n.side || "in"}|${baseKeyOf(n)}`;
    labelOf = (k) => `${k.startsWith("out|") ? "→" : "←"} ${baseLabelOf(k.slice(k.indexOf("|") + 1))}`;
  }

  const byKey = new Map();
  nodes.forEach((n, i) => {
    const k = keyOf(n);
    if (!byKey.has(k)) byKey.set(k, []);
    byKey.get(k).push(i);
  });
  const groups = [...byKey.keys()]
    .sort()
    .map((key) => ({ key, label: labelOf(key), members: byKey.get(key), count: byKey.get(key).length, side: twoSided ? (key.startsWith("out|") ? "out" : "in") : null }));
  const groupOf = new Int32Array(nodes.length);
  groups.forEach((g, gi) => g.members.forEach((i) => (groupOf[i] = gi)));
  return { groups, groupOf, description: twoSided ? `${description}, split by side` : description, pathDepth, mode, twoSided };
}
