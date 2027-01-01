// SPDX-License-Identifier: AGPL-3.0-only
// core/cards.js - the info card of one node. Which facts a card can hold depends on the slice type, so each adapter
// supplies its own builder; a slice type without one gets the generic card (what every node carries).

import { blastRadiusCard } from "./adapters/blastRadius.js";
import { testsCard } from "./adapters/affectedTests.js";
import { duplicatesCard } from "./adapters/duplicates.js";
import { mapCard } from "./adapters/edgeList.js";
import { depsCard } from "./adapters/externalDeps.js";
import { pathCard } from "./adapters/shortestPath.js";

const BUILDERS = { "blast-radius": blastRadiusCard, map: mapCard, "shortest-path": pathCard, "affected-tests": testsCard, duplicates: duplicatesCard, "external-deps": depsCard };

function genericCard(graph, i, ctx = {}) {
  const n = graph.nodes[i];
  return {
    title: n.label,
    subtitle: n.id,
    path: n.file,
    badges: [],
    facts: [
      { label: "Language", value: n.lang },
      ...(ctx.group ? [{ label: "Zone", value: ctx.group }] : []),
      { label: "Lines of code", value: String(n.sloc) },
      { label: "Directory", value: n.dir || "(root)" },
    ],
    relations: [],
    notes: [],
  };
}

/** ctx (optional): what only the viewer knows, e.g. { group: "the name of the node's zone" }. */
export function buildCard(graph, i, ctx = {}) {
  if (!graph.nodes[i]) return null;
  return (BUILDERS[graph.kind] || genericCard)(graph, i, ctx);
}
