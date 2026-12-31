# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.blast_radius
==============================

Targeted impact slice.

This slice answers:

    "What can this file reach?"
    "What depends on this file?"
    "What changes if I touch this node?"

Unlike global slices, this one requires parameters:
    - target node/file
    - direction
    - depth
    - max node/edge caps
"""

from __future__ import annotations

from collections import Counter, defaultdict, deque
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from ._ranking import bounded_markers, ranked_section


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _edge_src(edge: Any) -> Optional[str]:
    return (
        _edge_get(edge, "src")
        or _edge_get(edge, "source")
        or _edge_get(edge, "from")
    )


def _edge_dst(edge: Any) -> Optional[str]:
    return (
        _edge_get(edge, "dst")
        or _edge_get(edge, "target")
        or _edge_get(edge, "to")
    )


def _edge_reason(edge: Any) -> str:
    reason = _edge_get(edge, "reason")
    if isinstance(reason, str) and reason:
        return reason

    kind = _edge_get(edge, "kind")
    if isinstance(kind, str) and kind:
        return kind

    return "edge"


def _node_id(node: Any) -> Optional[str]:
    nid = _node_get(node, "id")
    if isinstance(nid, str) and nid:
        return nid
    node_id = _node_get(node, "node_id")
    if isinstance(node_id, str) and node_id:
        return node_id
    return None


def _node_file(node: Any) -> Optional[str]:
    file = _node_get(node, "file")
    if isinstance(file, str) and file:
        return file
    return None


def _node_directory(node_id: str) -> str:
    clean = node_id.replace("\\", "/")
    if "/" not in clean:
        return ""
    return clean.rsplit("/", 1)[0]

def _node_to_dict(node_id: str, node: Any) -> Dict[str, Any]:
    if isinstance(node, Mapping):
        data = dict(node)
    elif hasattr(node, "__dict__"):
        data = dict(vars(node))
    else:
        data = {}

    data.setdefault("id", node_id)
    data.setdefault("node_id", node_id)

    if "file" not in data:
        data["file"] = node_id

    return data


def _as_nodes_map(nodes: Any) -> Dict[str, Dict[str, Any]]:
    if isinstance(nodes, Mapping):
        return {
            str(k): _node_to_dict(str(k), v)
            for k, v in nodes.items()
        }

    if isinstance(nodes, list):
        out: Dict[str, Dict[str, Any]] = {}
        for item in nodes:
            if not isinstance(item, Mapping) and not hasattr(item, "__dict__"):
                continue

            item_dict = dict(item) if isinstance(item, Mapping) else dict(vars(item))
            nid = _node_id(item_dict)
            if nid:
                out[nid] = _node_to_dict(nid, item_dict)

        return out

    return {}

def _resolve_target(
    target: str,
    nodes: Mapping[str, Mapping[str, Any]],
) -> Optional[str]:
    target = (target or "").replace("\\", "/").strip()
    if not target:
        return None

    if target in nodes:
        return target

    # Exact file match.
    for node_id, node in nodes.items():
        file = _node_file(node)
        if file and file.replace("\\", "/") == target:
            return node_id

    # Suffix match for friendlier UI input.
    matches = [
        node_id
        for node_id, node in nodes.items()
        if node_id.replace("\\", "/").endswith(target)
        or ((_node_file(node) or "").replace("\\", "/").endswith(target))
    ]

    if len(matches) == 1:
        return matches[0]

    return None


def _cross_runtime_file_edges(graph: Any, nodes: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The file-level view of the proven cross-runtime joins (`framework.cross_runtime.file_edges`: client file
    -> file of the server handler), complete from the framework population when it is available, else the
    bundle's bounded list. Only edges between files of the graph are followed."""
    fw = getattr(graph, "framework", None)
    if fw is None and isinstance(graph, Mapping):
        fw = graph.get("framework")
    if not isinstance(fw, Mapping):
        return []
    rows: Any = None
    try:
        from .framework import load_framework_population

        population, _info = load_framework_population(graph)
        if isinstance(population, Mapping):
            rows = (population.get("cross_runtime") or {}).get("file_edges")
    except Exception:
        rows = None
    if rows is None:
        rows = ((fw.get("population") or {}).get("cross_runtime") or {}).get("file_edges")             if isinstance(fw.get("population"), Mapping) else None
    if rows is None:
        rows = (fw.get("cross_runtime") or {}).get("file_edges") if isinstance(fw.get("cross_runtime"), Mapping) else None
    out: List[Dict[str, Any]] = []
    for r in rows or ():
        if not isinstance(r, Mapping):
            continue
        src, dst = str(r.get("src") or ""), str(r.get("dst") or "")
        if src in nodes and dst in nodes and src != dst:
            out.append({"src": src, "dst": dst, "kind": "cross_runtime", "reason": "cross_runtime",
                        "structural": False, "channels": list(r.get("channels") or ()), "calls": r.get("calls")})
    return out


def _build_adjacency(
    edges: Iterable[Any],
) -> Tuple[
    Dict[str, List[Tuple[str, Dict[str, Any]]]],
    Dict[str, List[Tuple[str, Dict[str, Any]]]],
    List[Dict[str, Any]],
]:
    outgoing: Dict[str, List[Tuple[str, Dict[str, Any]]]] = defaultdict(list)
    incoming: Dict[str, List[Tuple[str, Dict[str, Any]]]] = defaultdict(list)
    normalized_edges: List[Dict[str, Any]] = []

    for edge in edges or []:
        src = _edge_src(edge)
        dst = _edge_dst(edge)

        if not src or not dst:
            continue

        rec = dict(edge) if isinstance(edge, Mapping) else {}
        rec["src"] = str(src)
        rec["dst"] = str(dst)
        rec["reason"] = _edge_reason(edge)

        outgoing[str(src)].append((str(dst), rec))
        incoming[str(dst)].append((str(src), rec))
        normalized_edges.append(rec)

    return outgoing, incoming, normalized_edges


def _neighbors_for_direction(
    node_id: str,
    *,
    direction: str,
    outgoing: Mapping[str, List[Tuple[str, Dict[str, Any]]]],
    incoming: Mapping[str, List[Tuple[str, Dict[str, Any]]]],
) -> Iterable[Tuple[str, Dict[str, Any], str]]:
    if direction in ("out", "outgoing", "dependencies", "both"):
        for dst, edge in outgoing.get(node_id, []):
            yield dst, edge, "outgoing"

    if direction in ("in", "incoming", "dependents", "both"):
        for src, edge in incoming.get(node_id, []):
            yield src, edge, "incoming"


def _edge_key(edge: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (
        str(edge.get("src", "")),
        str(edge.get("dst", "")),
        str(edge.get("reason", "edge")),
    )


def _reach_totals(
    target_id: str,
    *,
    depth: int,
    direction: str,
    outgoing: Mapping[str, List[Tuple[str, Dict[str, Any]]]],
    incoming: Mapping[str, List[Tuple[str, Dict[str, Any]]]],
) -> Tuple[int, int]:
    """PVIZ-232 (PASS-88): exact (nodes, edges) reachable within `depth`,
    without the max_nodes/max_edges caps -- the totals behind the bounded
    traversal's _truncated markers."""
    seen: Set[str] = {target_id}
    keys: Set[Tuple[str, str, str]] = set()
    q = deque([(target_id, 0)])
    while q:
        current, current_depth = q.popleft()
        if current_depth >= depth:
            continue
        for neighbor, edge, _ in _neighbors_for_direction(
            current, direction=direction, outgoing=outgoing, incoming=incoming
        ):
            keys.add(_edge_key(edge))
            if neighbor not in seen:
                seen.add(neighbor)
                q.append((neighbor, current_depth + 1))
    return len(seen), len(keys)


def _small_node_record(node_id: str, node: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    node = node or {}

    rec: Dict[str, Any] = {
        "id": node_id,
        "directory": _node_directory(node_id),
    }

    for key in (
        "file",
        "name",
        "language",
        "lang",
        "loc",
        "sloc",
        "scc_id",
        "scc_size",
        "scc_id_runtime",
        "scc_size_runtime",
    ):
        value = node.get(key)
        if value is not None:
            rec[key] = value

    return rec


def build_blast_radius_slice(
    graph: Any,
    *,
    target: str,
    direction: str = "both",
    depth: int = 2,
    max_nodes: int = 500,
    max_edges: int = 2000,
) -> Dict[str, Any]:
    """
    Build a bounded blast-radius slice around one target node.

    Parameters
    ----------
    graph:
        BundleGraph-like object with .nodes and .edges, or mapping with nodes/edges.

    target:
        Node id, file path, or unique path suffix.

    direction:
        One of:
          - "outgoing" / "dependencies" / "out"
          - "incoming" / "dependents" / "in"
          - "both"

    depth:
        BFS depth. depth=1 means direct neighbors only.

    max_nodes:
        Hard cap on reached nodes.

    max_edges:
        Hard cap on included edges.
    """
    raw_nodes = getattr(graph, "nodes", None)
    raw_edges = getattr(graph, "edges", None)

    if raw_nodes is None and isinstance(graph, Mapping):
        raw_nodes = graph.get("nodes")
    if raw_edges is None and isinstance(graph, Mapping):
        raw_edges = graph.get("edges")

    nodes = _as_nodes_map(raw_nodes)
    edges = list(raw_edges or [])
    # A proven cross-runtime call (a client and the route / command / procedure that serves it) is not an edge
    # of the module graph, but a change on one side reaches the other: impact follows it.
    cross_runtime_edges = _cross_runtime_file_edges(graph, nodes)
    edges.extend(cross_runtime_edges)

    direction = (direction or "both").lower().strip()
    if direction not in {
        "out",
        "outgoing",
        "dependencies",
        "in",
        "incoming",
        "dependents",
        "both",
    }:
        direction = "both"

    depth = max(int(depth or 0), 0)
    max_nodes = max(int(max_nodes or 0), 1)
    max_edges = max(int(max_edges or 0), 1)

    target_id = _resolve_target(target, nodes)

    if not target_id:
        return {
            "schema": "pviz.slice.blast_radius.v1",
            "target": {
                "input": target,
                "resolved": None,
                "found": False,
            },
            "summary": {
                "reachable_nodes": 0,
                "reachable_edges": 0,
                "max_depth_reached": 0,
                "truncated": False,
            },
            "warnings": [
                "target_not_found_or_ambiguous",
            ],
        }

    outgoing, incoming, _normalized_edges = _build_adjacency(edges)

    visited: Set[str] = {target_id}
    layers: Dict[int, List[str]] = {0: [target_id]}

    reached_edges: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    edge_depth: Dict[Tuple[str, str, str], int] = {}

    q = deque([(target_id, 0)])
    truncated = False
    max_depth_reached = 0

    while q:
        current, current_depth = q.popleft()
        max_depth_reached = max(max_depth_reached, current_depth)

        if current_depth >= depth:
            continue

        for neighbor, edge, traversal_direction in _neighbors_for_direction(
            current,
            direction=direction,
            outgoing=outgoing,
            incoming=incoming,
        ):
            key = _edge_key(edge)

            if len(reached_edges) < max_edges:
                edge_rec = dict(edge)
                edge_rec["traversal_direction"] = traversal_direction
                edge_rec["depth"] = current_depth + 1
                reached_edges[key] = edge_rec
                edge_depth[key] = current_depth + 1
            else:
                truncated = True

            if neighbor not in visited:
                if len(visited) >= max_nodes:
                    truncated = True
                    continue

                visited.add(neighbor)
                layers.setdefault(current_depth + 1, []).append(neighbor)
                q.append((neighbor, current_depth + 1))

    reached_node_ids = sorted(visited)
    reached_edge_list = list(reached_edges.values())

    nodes_total, edges_total = _reach_totals(
        target_id, depth=depth, direction=direction, outgoing=outgoing, incoming=incoming
    )
    # Exact: the caps dropped something iff the uncapped reach is larger.
    truncated = nodes_total > len(reached_node_ids) or edges_total > len(reached_edge_list)

    directory_counts = Counter(_node_directory(nid) for nid in reached_node_ids)

    scc_counts: Counter[str] = Counter()
    scc_sizes: Dict[str, int] = {}

    runtime_scc_counts: Counter[str] = Counter()
    runtime_scc_sizes: Dict[str, int] = {}

    lang_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()

    for node_id in reached_node_ids:
        node = nodes.get(node_id, {})

        lang = node.get("language") or node.get("lang")
        if isinstance(lang, str) and lang:
            lang_counts[lang] += 1

        scc_id = node.get("scc_id")
        scc_size = node.get("scc_size")
        if isinstance(scc_id, str) and scc_id:
            scc_counts[scc_id] += 1
            if isinstance(scc_size, int):
                scc_sizes[scc_id] = scc_size

        scc_id_rt = node.get("scc_id_runtime")
        scc_size_rt = node.get("scc_size_runtime")
        if isinstance(scc_id_rt, str) and scc_id_rt:
            runtime_scc_counts[scc_id_rt] += 1
            if isinstance(scc_size_rt, int):
                runtime_scc_sizes[scc_id_rt] = scc_size_rt

    for edge in reached_edge_list:
        reason_counts[str(edge.get("reason", "edge"))] += 1

    nontrivial_sccs_touched = {
        sid: count
        for sid, count in scc_counts.items()
        if scc_sizes.get(sid, 1) > 1
    }

    nontrivial_runtime_sccs_touched = {
        sid: count
        for sid, count in runtime_scc_counts.items()
        if runtime_scc_sizes.get(sid, 1) > 1
    }

    layer_records = {
        str(layer): [
            _small_node_record(node_id, nodes.get(node_id))
            for node_id in sorted(node_ids)
        ]
        for layer, node_ids in sorted(layers.items())
    }

    return {
        "schema": "pviz.slice.blast_radius.v1",
        "target": {
            "input": target,
            "resolved": target_id,
            "found": True,
            "node": _small_node_record(target_id, nodes.get(target_id)),
        },
        "params": {
            "direction": direction,
            "depth": depth,
            "max_nodes": max_nodes,
            "max_edges": max_edges,
        },
        "summary": {
            "reachable_nodes": len(reached_node_ids),
            "reachable_edges": len(reached_edge_list),
            "max_depth_reached": max_depth_reached,
            "touched_directories": len(directory_counts),
            "touched_sccs": len(scc_counts),
            "touched_nontrivial_sccs": len(nontrivial_sccs_touched),
            "touched_runtime_sccs": len(runtime_scc_counts),
            "touched_nontrivial_runtime_sccs": len(nontrivial_runtime_sccs_touched),
            "truncated": truncated,
            # Phase 7: edges of this slice that are proven cross-runtime calls, not module dependencies
            "cross_runtime_edges": sum(1 for e in reached_edge_list if e.get("kind") == "cross_runtime"),
            # PVIZ-232 (PASS-88): totals of the uncapped reach within depth.
            **bounded_markers("reachable_nodes", nodes_total, len(reached_node_ids)),
            **bounded_markers("reachable_edges", edges_total, len(reached_edge_list)),
        },
        "layers": layer_records,
        "edges": reached_edge_list,
        "aggregates": {
            # PVIZ-198 (PASS-80): every ranked aggregate carries
            # <key>_total / <key>_truncated next to it.
            **ranked_section("directories", directory_counts, 50),
            **ranked_section("languages", lang_counts),
            **ranked_section("reasons", reason_counts),
            "nontrivial_sccs_touched": dict(
                sorted(
                    nontrivial_sccs_touched.items(),
                    key=lambda kv: (-kv[1], kv[0]),
                )
            ),
            "nontrivial_runtime_sccs_touched": dict(
                sorted(
                    nontrivial_runtime_sccs_touched.items(),
                    key=lambda kv: (-kv[1], kv[0]),
                )
            ),
        },
    }


# Backward-friendly alias if your tool registry expects `build_slice`.
def build_slice(
    graph: Any,
    *,
    target: str,
    direction: str = "both",
    depth: int = 2,
    max_nodes: int = 500,
    max_edges: int = 2000,
) -> Dict[str, Any]:
    return build_blast_radius_slice(
        graph,
        target=target,
        direction=direction,
        depth=depth,
        max_nodes=max_nodes,
        max_edges=max_edges,
    )