# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/scc_labels.py
"""
Canonical strongly-connected-component labels (PVIZ-124, PASS-47).

The per-language nodefacts builders (Ruby, Java, Rust, Go) number SCCs with a
running counter in the order Tarjan's algorithm completes them, which depends
on graph/set iteration order, so identical graphs could get different
`scc_id` labels between runs. This relabels a finished SCC assignment from
its contents only: every component is labeled with its lexicographically
smallest member id, the same convention as the classic nodefacts builder
(analyzer_store/nodefacts.py) and the merged-artifact SCC injection
(core/artifact_sets_merge/scc.py). Membership is never changed.

PVIZ-163 (PASS-54): this module also owns the single shared iterative
Tarjan (`tarjan_scc`) used by every SCC producer -- the per-language
nodefacts builders (via `scc_from_deps`), the classic Python nodefacts
builder and the merged-artifact SCC injection. The former per-language
copies recursed once per DFS-tree edge and raised RecursionError on
import/require chains deeper than Python's ~1000-frame limit.

Dependency-free leaf (stdlib only).
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, Iterator, List, Mapping, Set, Tuple


def canonical_scc_labels(
    scc_id_by_node: Mapping[str, str],
) -> Tuple[Dict[str, str], Dict[str, int]]:
    """node -> arbitrary component label  =>  (node -> min-member label,
    min-member label -> component size). Both dicts are key-sorted."""
    members: Dict[str, List[str]] = {}
    for node, sid in scc_id_by_node.items():
        members.setdefault(str(sid), []).append(str(node))
    label_of: Dict[str, str] = {}
    size_of: Dict[str, int] = {}
    for comp in members.values():
        label = min(comp)
        size_of[label] = len(comp)
        for node in comp:
            label_of[node] = label
    return dict(sorted(label_of.items())), dict(sorted(size_of.items()))


def tarjan_scc(
    roots: Iterable[Any],
    adj: Mapping[str, Iterable[str]],
) -> Tuple[Dict[str, str], Dict[str, int]]:
    """Iterative Tarjan over `adj`, started from every root (sorted, unique,
    falsy roots dropped; neighbours reachable from a root are visited even if
    they are not roots themselves). Returns canonical labels exactly like
    `canonical_scc_labels`: (node -> smallest member id, label -> size).

    Uses an explicit work stack, so graph depth is bounded by memory only.
    """
    index = 0
    stack: List[str] = []
    on_stack: Set[str] = set()
    index_of: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    label_of: Dict[str, str] = {}

    for root in sorted(set(str(r) for r in roots if r)):
        if root in index_of:
            continue
        index_of[root] = lowlink[root] = index
        index += 1
        stack.append(root)
        on_stack.add(root)
        work: List[Tuple[str, Iterator[str]]] = [(root, iter(sorted(adj.get(root, ()))))]

        while work:
            v, neighbors = work[-1]
            descended = False
            for w in neighbors:
                if w not in index_of:
                    index_of[w] = lowlink[w] = index
                    index += 1
                    stack.append(w)
                    on_stack.add(w)
                    work.append((w, iter(sorted(adj.get(w, ())))))
                    descended = True
                    break
                if w in on_stack:
                    lowlink[v] = min(lowlink[v], index_of[w])
            if descended:
                continue

            work.pop()
            if work:
                parent = work[-1][0]
                lowlink[parent] = min(lowlink[parent], lowlink[v])

            if lowlink[v] == index_of[v]:
                comp: List[str] = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                for w in comp:
                    label_of[w] = v
    return canonical_scc_labels(label_of)


def scc_from_deps(
    node_ids: Iterable[Any],
    deps_by_node: Mapping[str, Iterable[str]],
) -> Tuple[Dict[str, str], Dict[str, int]]:
    """Per-language nodefacts SCCs (Ruby/Java/Rust/Go): every node id, every
    dependency source and every dependency target is a member of exactly one
    component (singletons included)."""
    all_nodes: Set[str] = set(str(n) for n in node_ids if str(n).strip())
    for src, deps in deps_by_node.items():
        if src:
            all_nodes.add(src)
        for dst in deps or ():
            if dst:
                all_nodes.add(dst)
    return tarjan_scc(all_nodes, deps_by_node)
