# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.test_list
===========================

Exhaustive indexed test dependency list.

This slice does NOT infer test intent, coverage, or targets.

It emits compact indexed rows:

  test_index -> dependency_index -> reason

By default, test-to-test edges are excluded.

Compression strategy:
- Store every unique file/node path once in files[]
- tests[] and dependencies[] reference files[] by file_idx
- rows[] reference tests[], dependencies[], and reasons[] by index
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Set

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
    return str(_edge_get(edge, "reason") or _edge_get(edge, "kind") or "edge")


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


def _directory_of(path: str) -> str:
    clean = _norm_path(path)
    if "/" not in clean:
        return ""
    return clean.rsplit("/", 1)[0]


def _name_of(path: str) -> Optional[str]:
    clean = _norm_path(path)
    if not clean:
        return None
    return clean.rsplit("/", 1)[-1]


def _is_test_path(path: str) -> bool:
    return is_test_path(path)


def _is_fixture_path(path: str) -> bool:
    return is_fixture_path(path)


def build_test_list_slice(
    graph: Any,
    *,
    include_fixtures_as_tests: bool = True,
    include_test_to_test_edges: bool = False,
    max_edges: int = 0,
) -> Dict[str, Any]:
    raw_nodes = getattr(graph, "nodes", None)
    raw_edges = getattr(graph, "edges", None)

    if raw_nodes is None and isinstance(graph, Mapping):
        raw_nodes = graph.get("nodes")
    if raw_edges is None and isinstance(graph, Mapping):
        raw_edges = graph.get("edges")

    nodes = _as_nodes_map(raw_nodes)
    edges = list(raw_edges or [])
    max_edges = max(int(max_edges or 0), 0)

    test_nodes: Set[str] = set()
    fixture_nodes: Set[str] = set()

    node_paths: Dict[str, str] = {}

    for node_id, node in nodes.items():
        path = _path_for_node(node_id, node)
        node_paths[node_id] = path

        is_test = _is_test_path(path)
        is_fixture = _is_fixture_path(path)

        if is_fixture:
            fixture_nodes.add(node_id)

        if is_test or (include_fixtures_as_tests and is_fixture):
            test_nodes.add(node_id)

    file_index: Dict[str, int] = {}
    files: List[str] = []

    test_ids: List[str] = []
    dependency_ids: List[str] = []

    test_index: Dict[str, int] = {}
    dependency_index: Dict[str, int] = {}

    reason_index: Dict[str, int] = {}
    reasons: List[str] = []

    rows: List[List[int]] = []

    skipped_missing_node_edges = 0
    skipped_non_test_source_edges = 0
    skipped_test_to_test_edges = 0
    truncated = False

    def get_file_idx(path: str) -> int:
        existing = file_index.get(path)
        if existing is not None:
            return existing

        idx = len(files)
        file_index[path] = idx
        files.append(path)
        return idx

    def get_test_idx(node_id: str) -> int:
        existing = test_index.get(node_id)
        if existing is not None:
            return existing

        idx = len(test_ids)
        test_index[node_id] = idx
        test_ids.append(node_id)

        get_file_idx(node_paths.get(node_id) or node_id)
        return idx

    def get_dependency_idx(node_id: str) -> int:
        existing = dependency_index.get(node_id)
        if existing is not None:
            return existing

        idx = len(dependency_ids)
        dependency_index[node_id] = idx
        dependency_ids.append(node_id)

        get_file_idx(node_paths.get(node_id) or node_id)
        return idx

    def get_reason_idx(reason: str) -> int:
        existing = reason_index.get(reason)
        if existing is not None:
            return existing

        idx = len(reasons)
        reason_index[reason] = idx
        reasons.append(reason)
        return idx

    # PVIZ-232 (PASS-88): count every qualifying row; only the emitted rows
    # (and the tables they reference) are bounded by max_edges.
    rows_total = 0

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
            skipped_non_test_source_edges += 1
            continue

        dst_is_test = dst in test_nodes

        if dst_is_test and not include_test_to_test_edges:
            skipped_test_to_test_edges += 1
            continue

        rows_total += 1
        if max_edges and len(rows) >= max_edges:
            truncated = True
            continue

        rows.append(
            [
                get_test_idx(src),
                get_dependency_idx(dst),
                get_reason_idx(_edge_reason(edge)),
                1 if dst_is_test else 0,
            ]
        )

    def compact_node_record(node_id: str) -> Dict[str, Any]:
        node = nodes.get(node_id, {})
        path = node_paths.get(node_id) or node_id
        file_idx = get_file_idx(path)

        name = node.get("name")
        if name is None:
            name = _name_of(path)

        return {
            "file_idx": file_idx,
            "name": name,
            "is_test": _is_test_path(path),
            "is_fixture": _is_fixture_path(path),
        }

    tests = [compact_node_record(node_id) for node_id in test_ids]
    dependencies = [compact_node_record(node_id) for node_id in dependency_ids]

    return {
        "schema": "pviz.slice.test_list.v2",
        "format": {
            "encoding": "indexed-test-dependency-list-with-file-table",
            "file_schema": "path",
            "row_schema": [
                "test_idx",
                "dependency_idx",
                "reason_idx",
                "dependency_is_test",
            ],
            "test_schema": [
                "file_idx",
                "name",
                "is_test",
                "is_fixture",
            ],
            "dependency_schema": [
                "file_idx",
                "name",
                "is_test",
                "is_fixture",
            ],
        },
        "params": {
            "include_fixtures_as_tests": include_fixtures_as_tests,
            "include_test_to_test_edges": include_test_to_test_edges,
            "max_edges": max_edges,
        },
        "summary": {
            "total_nodes": len(nodes),
            "total_edges": len(edges),
            "test_nodes_total": len(test_nodes),
            "fixture_nodes_total": len(fixture_nodes),
            "tests_listed": len(tests),
            "dependencies_listed": len(dependencies),
            "files_listed": len(files),
            "dependency_rows": len(rows),
            "reasons": len(reasons),
            "skipped_missing_node_edges": skipped_missing_node_edges,
            "skipped_non_test_source_edges": skipped_non_test_source_edges,
            "skipped_test_to_test_edges": skipped_test_to_test_edges,
            "truncated": truncated,
            "rows_total": rows_total,
            "rows_truncated": len(rows) < rows_total,
        },
        "files": files,
        "tests": tests,
        "dependencies": dependencies,
        "reasons": reasons,
        "rows": rows,
        "notes": [
            "Rows represent static dependency edges from test files.",
            "tests[].file_idx and dependencies[].file_idx reference files[].",
            "dependency_is_test indicates whether the dependency row points to another test file.",
            "This slice does not infer test intent, target, or coverage.",
        ],
    }


def build_slice(
    graph: Any,
    *,
    include_fixtures_as_tests: bool = True,
    include_test_to_test_edges: bool = False,
    max_edges: int = 0,
) -> Dict[str, Any]:
    return build_test_list_slice(
        graph,
        include_fixtures_as_tests=include_fixtures_as_tests,
        include_test_to_test_edges=include_test_to_test_edges,
        max_edges=max_edges,
    )