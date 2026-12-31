# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/degree_counts.py
"""
Shared nodefacts degree fields (PVIZ-074, PASS-54).

The per-language nodefacts builders (Java, Rust, Go, Ruby, Kotlin, TS/JS)
used to carry their own copies of the same two computations:

  importers_count   = how many accepted internal edges point at the node
  dependencies_count = how many distinct internal dependencies it has

Each builder still decides which edges it accepts and whether an edge stream
is already de-duplicated (Java/Rust/Kotlin count once per resolved import
occurrence, Go once per distinct package pair, Ruby once per semantic edge,
TS/JS once per emitted edge); this module only owns the counting and the
field assignment, so a formula change happens in one place.

Dependency-free leaf (stdlib only).
"""

from __future__ import annotations

from typing import Any, Collection, Dict, Iterable, Mapping, MutableMapping


def count_importers(targets: Iterable[Any]) -> Dict[str, int]:
    """Occurrence count per edge target; falsy targets are ignored."""
    counts: Dict[str, int] = {}
    for dst in targets:
        if dst:
            counts[dst] = counts.get(dst, 0) + 1
    return counts


def degree_fields(
    node_id: str,
    dependencies: Collection[Any],
    importers_count: Mapping[str, int],
) -> Dict[str, int]:
    """The two NodeFacts degree fields for one node (key order as in the
    Ruby node literal: importers first)."""
    return {
        "importers_count": importers_count.get(node_id, 0),
        "dependencies_count": len(dependencies),
    }


def apply_degree_fields(
    node: MutableMapping[str, Any],
    node_id: str,
    dependencies: Collection[Any],
    importers_count: Mapping[str, int],
) -> None:
    """Assign both fields in place (dependencies first, so nodes that do not
    pre-declare the keys keep their historical key order)."""
    fields = degree_fields(node_id, dependencies, importers_count)
    node["dependencies_count"] = fields["dependencies_count"]
    node["importers_count"] = fields["importers_count"]
