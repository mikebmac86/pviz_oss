# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.directory_structure
=====================================
Lightweight repository directory hierarchy.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional, Set

from ..loader import BundleGraph
from ._ranking import bounded_markers


def _dir_of(node_id: str) -> str:
    parts = node_id.replace("\\", "/").split("/")
    if len(parts) <= 1:
        return ""
    return "/".join(parts[:-1])


def _all_ancestor_dirs(directory: str) -> List[str]:
    if not directory:
        return [""]
    parts = directory.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts) + 1)]


def _parent_dir(directory: str) -> str:
    if not directory or "/" not in directory:
        return ""
    return directory.rsplit("/", 1)[0]


def _structural_role(*, direct_files: int, child_count: int) -> str:
    if direct_files == 0 and child_count > 0:
        return "container"
    if direct_files > 0 and child_count > 0:
        return "mixed"
    return "leaf"


def compute_directory_structure(
    graph: BundleGraph,
    *,
    min_nodes: int = 1,
    max_depth: Optional[int] = None,
) -> Dict[str, Any]:
    direct_files: Dict[str, int] = defaultdict(int)
    subtree_files: Dict[str, int] = defaultdict(int)
    all_dirs: Set[str] = set()

    for node_id in graph.nodes:
        directory = _dir_of(node_id)
        direct_files[directory] += 1

        for ancestor in _all_ancestor_dirs(directory):
            all_dirs.add(ancestor)
            subtree_files[ancestor] += 1

    max_observed_depth = max((d.count("/") + 1 for d in all_dirs if d), default=0)
    tree = _build_structure_tree(
        all_dirs=all_dirs,
        direct_files=direct_files,
        subtree_files=subtree_files,
        min_nodes=min_nodes,
        max_depth=max_depth,
    )
    total_directories = len([d for d in all_dirs if d])

    return {
        "summary": {
            "total_files": len(graph.nodes),
            "total_directories": total_directories,
            "max_observed_depth": max_observed_depth,
            "max_output_depth": max_depth,
            "min_subtree_files": min_nodes,
            # PVIZ-232 (PASS-88): max_depth / min_subtree_files bound the tree.
            "listed_directories": _count_tree(tree),
            **bounded_markers("directories", total_directories, _count_tree(tree)),
        },
        "tree": tree,
    }


def _count_tree(tree: Dict[str, Any]) -> int:
    return sum(1 + _count_tree(child.get("children") or {}) for child in tree.values())


def _build_structure_tree(
    *,
    all_dirs: Set[str],
    direct_files: Dict[str, int],
    subtree_files: Dict[str, int],
    min_nodes: int,
    max_depth: Optional[int],
) -> Dict[str, Any]:
    root: Dict[str, Any] = {}

    child_names_by_dir: Dict[str, List[str]] = defaultdict(list)
    for directory in all_dirs:
        if not directory:
            continue
        child_names_by_dir[_parent_dir(directory)].append(directory)

    for directory in sorted(all_dirs):
        if not directory:
            continue

        depth = directory.count("/") + 1
        if max_depth is not None and depth > max_depth:
            continue

        if subtree_files.get(directory, 0) < min_nodes:
            continue

        parts = directory.split("/")
        cursor = root

        for i, part in enumerate(parts):
            current_path = "/".join(parts[: i + 1])
            current_depth = i + 1

            if max_depth is not None and current_depth > max_depth:
                break

            if subtree_files.get(current_path, 0) < min_nodes:
                break

            if part not in cursor:
                child_count = len(
                    [
                        d
                        for d in child_names_by_dir.get(current_path, [])
                        if subtree_files.get(d, 0) >= min_nodes
                        and (max_depth is None or d.count("/") + 1 <= max_depth)
                    ]
                )

                dfiles = direct_files.get(current_path, 0)

                cursor[part] = {
                    "path": current_path,
                    "files": subtree_files.get(current_path, 0),
                    "direct_files": dfiles,
                    "role": _structural_role(
                        direct_files=dfiles,
                        child_count=child_count,
                    ),
                    "children": {},
                }

            cursor = cursor[part]["children"]

    return root