# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.shortest_path
===============================

How does file A depend on file B? (REMEDIATION Phase 5 item 4)

Breadth-first search over the bundle's file-level dependency edges, from `source` to `target`:

  direction "forward"     source -> ... -> target along the edges as recorded (source depends on target)
  direction "reverse"     target -> ... -> source (source is depended on by target)
  direction "undirected"  either way at every step (are the two connected at all, and how closely)

Returns up to `max_paths` shortest paths (all of the same, minimal length), each as the list of nodes and
the edges between them with their kind and reason. When there is no path it says so and reports what it
can: whether the other direction has one, and how many nodes each endpoint reaches.

`source` / `target` are node ids (repo-relative paths). An id that is not a node is matched as a unique
path suffix (`core.py` -> `src/click/core.py` when only one node ends with it); several matches are an
error that lists them.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Dict, List, Optional, Tuple

from ..loader import BundleGraph

SCHEMA = "pviz.slice.shortest_path.v1"
DIRECTIONS = ("forward", "reverse", "undirected")
MAX_VISITED = 2_000_000


def resolve_node(graph: BundleGraph, query: str) -> str:
    q = str(query or "").replace("\\", "/").strip()
    if not q:
        raise ValueError("a node id is required")
    if q in graph.nodes:
        return q
    hits = sorted(n for n in graph.nodes if n.endswith("/" + q.lstrip("/")))
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise ValueError(f"no node matches {query!r}")
    raise ValueError(f"{query!r} matches {len(hits)} nodes; use a longer path: {hits[:8]}")


def _edge_index(graph: BundleGraph) -> Dict[Tuple[str, str], List[Dict[str, Any]]]:
    out: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for e in graph.edges:
        out.setdefault((e.src, e.dst), []).append({"kind": e.kind, "reason": e.reason})
    return out


def _neighbours(graph: BundleGraph, node: str, direction: str) -> List[Tuple[str, str]]:
    """(neighbour, "out" | "in"): the step's orientation relative to the recorded edge."""
    out: List[Tuple[str, str]] = []
    if direction in ("forward", "undirected"):
        out.extend((n, "out") for n in graph.edges_out.get(node, ()))
    if direction in ("reverse", "undirected"):
        out.extend((n, "in") for n in graph.edges_in.get(node, ()))
    return out


def _bfs(graph: BundleGraph, start: str, goal: Optional[str], direction: str) -> Tuple[Dict[str, int], Dict[str, List[Tuple[str, str]]]]:
    """Distances from `start` and, per node, every predecessor on a shortest path (with the step's
    orientation). Stops expanding beyond the goal's distance."""
    dist: Dict[str, int] = {start: 0}
    preds: Dict[str, List[Tuple[str, str]]] = {}
    queue = deque([start])
    limit: Optional[int] = None
    while queue:
        cur = queue.popleft()
        d = dist[cur]
        if limit is not None and d >= limit:
            continue
        for nxt, orient in sorted(set(_neighbours(graph, cur, direction))):
            if nxt not in dist:
                if len(dist) >= MAX_VISITED:
                    return dist, preds
                dist[nxt] = d + 1
                preds[nxt] = [(cur, orient)]
                queue.append(nxt)
                if nxt == goal:
                    limit = d + 1
            elif dist[nxt] == d + 1 and (cur, orient) not in preds.get(nxt, ()):
                preds.setdefault(nxt, []).append((cur, orient))
    return dist, preds


def _paths(preds: Dict[str, List[Tuple[str, str]]], start: str, goal: str, max_paths: int) -> List[List[Tuple[str, str]]]:
    """Up to `max_paths` shortest paths as [(node, orientation of the step INTO it)], start first."""
    out: List[List[Tuple[str, str]]] = []
    stack: List[List[Tuple[str, str]]] = [[(goal, "")]]
    while stack and len(out) < max_paths:
        partial = stack.pop()
        head = partial[0][0]
        if head == start:
            out.append(partial)
            continue
        for prev, orient in sorted(preds.get(head, ()), reverse=True):
            stack.append([(prev, ""), (head, orient)] + partial[1:])
    return out


def build_shortest_path_slice(
    graph: BundleGraph,
    *,
    source: str,
    target: str,
    direction: str = "forward",
    max_paths: int = 5,
) -> Dict[str, Any]:
    if direction not in DIRECTIONS:
        raise ValueError(f"direction must be one of {DIRECTIONS}, got {direction!r}")
    src, dst = resolve_node(graph, source), resolve_node(graph, target)
    max_paths = max(1, min(int(max_paths), 50))
    edge_index = _edge_index(graph)

    dist, preds = _bfs(graph, src, dst, direction)
    found = dst in dist
    paths_out: List[Dict[str, Any]] = []
    if found and src != dst:
        for path in _paths(preds, src, dst, max_paths):
            steps = []
            for (a, _o), (b, orient) in zip(path, path[1:]):
                pair = (a, b) if orient == "out" else (b, a)
                steps.append({
                    "from": a, "to": b,
                    "edge": {"src": pair[0], "dst": pair[1]},
                    "follows_recorded_direction": orient == "out",
                    "evidence": edge_index.get(pair, []),
                })
            paths_out.append({"nodes": [n for n, _ in path], "steps": steps})

    other: Dict[str, Any] = {}
    if not found:
        if direction != "undirected":
            alt = "reverse" if direction == "forward" else "forward"
            alt_dist, _ = _bfs(graph, src, dst, alt)
            other["path_in_direction"] = {alt: (alt_dist.get(dst) if dst in alt_dist else None)}
            und_dist, _ = _bfs(graph, src, dst, "undirected")
            other["connected_ignoring_direction"] = dst in und_dist
            other["undirected_length"] = und_dist.get(dst)
        other["nodes_reachable_from_source"] = len(dist) - 1

    def _describe(n: str) -> Dict[str, Any]:
        node = graph.nodes[n]
        return {"node": n, "language": getattr(node, "language", None),
                "importers_count": getattr(node, "importers_count", None),
                "dependencies_count": getattr(node, "dependencies_count", None)}

    return {
        "schema": SCHEMA,
        "summary": {
            "source": src,
            "target": dst,
            "direction": direction,
            "path_found": found,
            "length": dist.get(dst) if found else None,
            "paths_returned": len(paths_out),
            "more_shortest_paths_may_exist": len(paths_out) >= max_paths,
        },
        "endpoints": {"source": _describe(src), "target": _describe(dst)},
        "paths": paths_out,
        "no_path": other or None,
        "notes": [
            "Edges are the bundle's file-level dependency edges (imports, inheritance, language-specific "
            "relations); a path says how one file reaches the other through them, not that data or control "
            "flows along it at run time.",
            "All returned paths have the minimal length; longer paths are not listed.",
        ],
    }
