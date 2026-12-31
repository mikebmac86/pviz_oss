# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.test_summary
==============================

Objective test dependency summary slice.

This slice does NOT infer test intent, coverage, or targets.

It summarizes factual static dependencies:

  test file -> production file
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, List, Mapping, Optional, Set

from ._ranking import bounded_markers, bounded_section, ranked_section
from ._test_paths import FIXTURE_MARKERS, TEST_MARKERS, is_fixture_path, is_test_path


# PVIZ-230 (PASS-88): one shared classifier; directory markers are anchored at
# a path-segment boundary so a repo-root tests/ is test content too.
_TEST_MARKERS = TEST_MARKERS
_FIXTURE_MARKERS = FIXTURE_MARKERS


def _node_get(node: Any, key: str, default: Any = None) -> Any:
    if isinstance(node, Mapping):
        return node.get(key, default)
    return getattr(node, key, default)


def _edge_get(edge: Any, key: str, default: Any = None) -> Any:
    if isinstance(edge, Mapping):
        return edge.get(key, default)
    return getattr(edge, key, default)


def _edge_src(edge: Any) -> Optional[str]:
    return _edge_get(edge, "src") or _edge_get(edge, "source") or _edge_get(edge, "from")


def _edge_dst(edge: Any) -> Optional[str]:
    return _edge_get(edge, "dst") or _edge_get(edge, "target") or _edge_get(edge, "to")


def _edge_reason(edge: Any) -> str:
    return _edge_get(edge, "reason") or _edge_get(edge, "kind") or "edge"


def _node_id(node: Any) -> Optional[str]:
    nid = _node_get(node, "id")
    if isinstance(nid, str) and nid:
        return nid

    node_id = _node_get(node, "node_id")
    if isinstance(node_id, str) and node_id:
        return node_id

    return None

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

def _norm_path(value: Any) -> str:
    return str(value or "").replace("\\", "/")


def _path_for_node(node_id: str, node: Mapping[str, Any]) -> str:
    return _norm_path(node.get("file") or node_id)


def _directory_of(node_id: str) -> str:
    clean = _norm_path(node_id)
    if "/" not in clean:
        return ""
    return clean.rsplit("/", 1)[0]


def _is_test_path(path: str) -> bool:
    return is_test_path(path)


def _is_fixture_path(path: str) -> bool:
    return is_fixture_path(path)


def _safe_ratio(num: int, den: int) -> float:
    if den <= 0:
        return 0.0
    return round(num / den, 6)


def _dependency_bucket(unique_deps: int) -> str:
    if unique_deps <= 0:
        return "0"
    if unique_deps <= 5:
        return "1-5"
    if unique_deps <= 20:
        return "6-20"
    if unique_deps <= 50:
        return "21-50"
    if unique_deps <= 100:
        return "51-100"
    return "101+"


def _small_node_record(
    node_id: str,
    node: Mapping[str, Any],
    *,
    test_incoming_edges: int = 0,
    test_file_count: int = 0,
    total_test_nodes: int = 0,
    outgoing_edges_to_production: int = 0,
    unique_production_dependencies: int = 0,
) -> Dict[str, Any]:
    path = _path_for_node(node_id, node)

    rec: Dict[str, Any] = {
        "id": node_id,
        "file": node.get("file", node_id),
        "name": node.get("name"),
        "directory": _directory_of(node_id),
        "is_test": _is_test_path(path),
        "is_fixture": _is_fixture_path(path),
    }

    if test_incoming_edges:
        rec["test_incoming_edges"] = test_incoming_edges

    if test_file_count:
        rec["test_file_count"] = test_file_count
        rec["test_touch_ratio"] = _safe_ratio(test_file_count, total_test_nodes)

    if outgoing_edges_to_production:
        rec["outgoing_edges_to_production"] = outgoing_edges_to_production

    if unique_production_dependencies:
        rec["unique_production_dependencies"] = unique_production_dependencies
        rec["dependency_bucket"] = _dependency_bucket(unique_production_dependencies)

    return rec


def build_test_summary_slice(
    graph: Any,
    *,
    top_n: int = 100,
    include_fixtures_as_tests: bool = True,
    include_test_to_test_edges: bool = False,
    untouched_directory_top_n: int = 50,
) -> Dict[str, Any]:
    raw_nodes = getattr(graph, "nodes", None)
    raw_edges = getattr(graph, "edges", None)

    if raw_nodes is None and isinstance(graph, Mapping):
        raw_nodes = graph.get("nodes")
    if raw_edges is None and isinstance(graph, Mapping):
        raw_edges = graph.get("edges")

    nodes = _as_nodes_map(raw_nodes)
    edges = list(raw_edges or [])

    top_n = max(int(top_n or 0), 1)
    untouched_directory_top_n = max(int(untouched_directory_top_n or 0), 1)

    test_nodes: Set[str] = set()
    fixture_nodes: Set[str] = set()
    production_nodes: Set[str] = set()

    production_dir_total: Counter[str] = Counter()

    for node_id, node in nodes.items():
        path = _path_for_node(node_id, node)
        is_test = _is_test_path(path)
        is_fixture = _is_fixture_path(path)

        if is_fixture:
            fixture_nodes.add(node_id)

        if is_test or (include_fixtures_as_tests and is_fixture):
            test_nodes.add(node_id)
        else:
            production_nodes.add(node_id)
            production_dir_total[_directory_of(node_id)] += 1

    test_to_prod_edges = 0
    test_to_test_edges_seen = 0
    skipped_missing_node_edges = 0

    prod_test_incoming_edges: Counter[str] = Counter()
    prod_test_file_sources: Dict[str, Set[str]] = defaultdict(set)

    test_outgoing_to_prod_edges: Counter[str] = Counter()
    test_prod_targets: Dict[str, Set[str]] = defaultdict(set)

    test_dir_counts: Counter[str] = Counter()
    production_dir_counts: Counter[str] = Counter()
    reason_counts: Counter[str] = Counter()

    touched_production_nodes: Set[str] = set()

    for edge in edges:
        src = _edge_src(edge)
        dst = _edge_dst(edge)

        if not src or not dst:
            continue

        src = str(src)
        dst = str(dst)

        if src not in nodes or dst not in nodes:
            skipped_missing_node_edges += 1
            continue

        if src not in test_nodes:
            continue

        dst_is_test = dst in test_nodes
        if dst_is_test:
            test_to_test_edges_seen += 1
            if not include_test_to_test_edges:
                continue

        reason = str(_edge_reason(edge))
        reason_counts[reason] += 1
        test_dir_counts[_directory_of(src)] += 1

        if not dst_is_test:
            test_to_prod_edges += 1
            touched_production_nodes.add(dst)
            prod_test_incoming_edges[dst] += 1
            prod_test_file_sources[dst].add(src)
            test_outgoing_to_prod_edges[src] += 1
            test_prod_targets[src].add(dst)
            production_dir_counts[_directory_of(dst)] += 1

    total_test_nodes = len(test_nodes)
    total_production_nodes = len(production_nodes)

    most_touched_production_nodes: List[Dict[str, Any]] = []
    for node_id, edge_count in prod_test_incoming_edges.items():
        most_touched_production_nodes.append(
            _small_node_record(
                node_id,
                nodes.get(node_id, {}),
                test_incoming_edges=edge_count,
                test_file_count=len(prod_test_file_sources.get(node_id, set())),
                total_test_nodes=total_test_nodes,
            )
        )

    most_touched_production_nodes.sort(
        key=lambda r: (
            -int(r.get("test_file_count", 0)),
            -int(r.get("test_incoming_edges", 0)),
            str(r["id"]),
        )
    )

    broadest_test_files: List[Dict[str, Any]] = []
    test_dependency_buckets: Counter[str] = Counter()

    for node_id, edge_count in test_outgoing_to_prod_edges.items():
        unique_deps = len(test_prod_targets.get(node_id, set()))
        test_dependency_buckets[_dependency_bucket(unique_deps)] += 1

        broadest_test_files.append(
            _small_node_record(
                node_id,
                nodes.get(node_id, {}),
                outgoing_edges_to_production=edge_count,
                unique_production_dependencies=unique_deps,
            )
        )

    # Count tests with no production dependency edges.
    for node_id in test_nodes - set(test_outgoing_to_prod_edges):
        test_dependency_buckets["0"] += 1

    broadest_test_files.sort(
        key=lambda r: (
            -int(r.get("unique_production_dependencies", 0)),
            -int(r.get("outgoing_edges_to_production", 0)),
            str(r["id"]),
        )
    )

    untouched_production_nodes = production_nodes - touched_production_nodes
    untouched_dir_counts = Counter(
        _directory_of(node_id) for node_id in untouched_production_nodes
    )

    touched_dir_node_counts = Counter(
        _directory_of(node_id) for node_id in touched_production_nodes
    )

    directory_touch_summary: Dict[str, Dict[str, Any]] = {}
    for directory, total_count in production_dir_total.items():
        touched_count = touched_dir_node_counts.get(directory, 0)
        untouched_count = max(total_count - touched_count, 0)
        directory_touch_summary[directory] = {
            "production_nodes": total_count,
            "touched_nodes": touched_count,
            "untouched_nodes": untouched_count,
            "touch_ratio": _safe_ratio(touched_count, total_count),
            "untouched_ratio": _safe_ratio(untouched_count, total_count),
        }

    directory_touch_ranked = sorted(
        directory_touch_summary.items(),
        key=lambda kv: (
            -int(kv[1]["untouched_nodes"]),
            str(kv[0]),
        ),
    )
    directory_touch_summary_top = dict(directory_touch_ranked[:untouched_directory_top_n])

    total_test_edges_seen = test_to_prod_edges + test_to_test_edges_seen

    top_node = most_touched_production_nodes[0] if most_touched_production_nodes else {}
    top_node_test_file_count = int(top_node.get("test_file_count", 0) or 0)

    return {
        "schema": "pviz.slice.test_summary.v2",
        "format": {
            "encoding": "test-summary",
            "node_schema": [
                "id",
                "file",
                "name",
                "directory",
                "is_test",
                "is_fixture",
                "test_incoming_edges",
                "test_file_count",
                "test_touch_ratio",
                "outgoing_edges_to_production",
                "unique_production_dependencies",
                "dependency_bucket",
            ],
        },
        "params": {
            "top_n": top_n,
            "include_fixtures_as_tests": include_fixtures_as_tests,
            "include_test_to_test_edges": include_test_to_test_edges,
            "untouched_directory_top_n": untouched_directory_top_n,
        },
        "summary": {
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "test_nodes": total_test_nodes,
            "fixture_nodes": len(fixture_nodes),
            "production_nodes": total_production_nodes,
            "test_to_production_edges": test_to_prod_edges,
            "test_to_test_edges_seen": test_to_test_edges_seen,
            "test_to_production_edge_ratio": _safe_ratio(test_to_prod_edges, total_test_edges_seen),
            "test_to_test_edge_ratio": _safe_ratio(test_to_test_edges_seen, total_test_edges_seen),
            "production_nodes_touched_by_tests": len(touched_production_nodes),
            "production_nodes_not_touched_by_tests": len(untouched_production_nodes),
            "production_touch_ratio": _safe_ratio(len(touched_production_nodes), total_production_nodes),
            "production_untouched_ratio": _safe_ratio(len(untouched_production_nodes), total_production_nodes),
            "top_production_node_test_file_count": top_node_test_file_count,
            "top_production_node_test_touch_ratio": _safe_ratio(top_node_test_file_count, total_test_nodes),
            "skipped_missing_node_edges": skipped_missing_node_edges,
        },
        # PVIZ-232 (PASS-88): bounded lists carry <key>_total / <key>_truncated.
        **bounded_section("most_touched_production_nodes", most_touched_production_nodes, top_n),
        **bounded_section("broadest_test_files", broadest_test_files, top_n),
        # PVIZ-198 (PASS-80): ranked dicts carry <key>_total / <key>_truncated.
        **ranked_section(
            "untouched_directory_hotspots", untouched_dir_counts, untouched_directory_top_n
        ),
        "directory_touch_summary": directory_touch_summary_top,
        **bounded_markers(
            "directory_touch_summary", len(directory_touch_ranked), len(directory_touch_summary_top)
        ),
        "aggregates": {
            **ranked_section("test_directories", test_dir_counts, 50),
            **ranked_section("production_directories_touched", production_dir_counts, 50),
            **ranked_section("reasons", reason_counts, 50),
            "test_dependency_buckets": dict(test_dependency_buckets),
        },
        "notes": [
            "This slice summarizes static dependency edges from test files.",
            "It does not infer which production file a test is intended to validate.",
            "production_nodes_touched_by_tests means directly depended on by test files, not semantically covered.",
            "production_touch_ratio is a structural dependency-touch ratio, not runtime or assertion coverage.",
        ],
    }


def build_slice(
    graph: Any,
    *,
    top_n: int = 100,
    include_fixtures_as_tests: bool = True,
    include_test_to_test_edges: bool = False,
    untouched_directory_top_n: int = 50,
) -> Dict[str, Any]:
    return build_test_summary_slice(
        graph,
        top_n=top_n,
        include_fixtures_as_tests=include_fixtures_as_tests,
        include_test_to_test_edges=include_test_to_test_edges,
        untouched_directory_top_n=untouched_directory_top_n,
    )