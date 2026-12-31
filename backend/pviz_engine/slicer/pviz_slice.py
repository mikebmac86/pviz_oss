#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slice.py
=============
PViz Bundle Slicing Suite — Command Line Interface

Usage
-----
  python pviz_slice.py <bundle> <command> [options]

Commands
--------
  directory-structure   Lightweight repository hierarchy
  directory-metrics     Flat directory-level code mass/composition table
  node-list             Flat file/module inventory
  node-summary          Aggregate file/module composition summary
  edge-list             Exhaustive edge slice — every edge in compact indexed form
  edge-summary          Lightweight aggregate summary of edge composition/structure
  scc-summary           Lightweight aggregate summary of strongly connected components
  scc-list              Exhaustive SCC membership (nontrivial SCCs)
  hub-summary           Objective incoming/outgoing dependency hub aggregation
  scc-graph             Consolidated SCC DAG
  entry-candidates      Exact graph roots plus low-in/high-out structural candidates
  test-summary          Objective summary of test-to-production dependency touchpoints
  test-list             Exhaustive indexed test-to-dependency edge list
  language-facts        Full language_facts extraction from bundle nodes
  language-facts-summary Aggregate summary of language_facts coverage and semantic payloads
  symbol-list            Flat language-neutral symbol inventory
  symbol-detail          Symbol-specific semantic detail and immediate graph neighbors
  snapshot-diff          Structural diff between a baseline bundle and the current bundle
  call-diagnostics       Call-site diagnostics (unresolved/ambiguous/external reasons, dispatch owners,
                         possible callees, external symbols) filtered by language/status/reason/symbol
  framework-summary      Framework detections per scope and registration coverage per framework
  framework-inventory    Framework registrations of one kind (routes, entries, lifecycle, providers, ...)
  framework-diagnostics  Non-EXACT framework registrations, registrar_unproven and vendored-copy rows
  framework-detail       One registration / route / symbol: route, scope + middleware chain, DI deps, lifecycle,
                         framework relations, declarations, diagnostics
  framework-path         entry -> registration -> handler -> bounded reach -> persistence/RPC/events/external
                         -> affected tests
  affected-tests         Tests reaching a changed symbol / file (calls + framework relations + import bindings)
  dead-code              Unused-symbol candidates, dead modules and unused exports (complete lists from the
                         code-quality sidecar), filtered by finding type / confidence / path
  duplicates             Duplicate-code groups, exact and near-miss, filtered by match / size / similarity / path
  shortest-path          Shortest dependency path(s) between two files
  external-deps          External packages the repository imports, grouped by package, with the importing files

The bundle is the standard bundle file (the compressed form was retired on 2026-12-12).

Output location
---------------
  -o/--output PATH writes exactly PATH (a relative PATH is relative to the CWD).
  Without -o the slice is written to a location independent of the CWD:
    $PVIZ_SLICE_DIR (default ~/.cache/pviz/slices)
      /<bundle-dir-name>-<sha1(abs bundle dir)[:8]>/<bundle-stem>__<command>.json
  The absolute path written is always printed ("Wrote <path>").
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from pviz_slicer.loader import load_bundle
from pviz_slicer.output import make_envelope, print_summary, write_output
from pviz_slicer.tools.directory_metrics import compute_directory_metrics
from pviz_slicer.tools.directory_tree import compute_directory_structure
from pviz_slicer.tools.edge_list import compute_edge_list
from pviz_slicer.tools.edge_summary import compute_edge_summary
from pviz_slicer.tools.node_list import compute_node_list
from pviz_slicer.tools.node_summary import compute_node_summary
from pviz_slicer.tools.scc_list import compute_scc_list
from pviz_slicer.tools.scc_summary import compute_scc_summary
from pviz_slicer.tools.hub_summary import build_hub_summary
from pviz_slicer.tools.scc_graph import compute_scc_graph
from pviz_slicer.tools.blast_radius import build_blast_radius_slice
from pviz_slicer.tools.entrypoint_candidates import build_entry_candidates_slice
from pviz_slicer.tools.test_summary import build_test_summary_slice
from pviz_slicer.tools.test_list import build_test_list_slice
from pviz_slicer.tools.language_facts import build_language_facts_slice
from pviz_slicer.tools.language_facts_summary import build_language_facts_summary
from pviz_slicer.tools.symbol_list import build_symbol_list_slice
from pviz_slicer.tools.symbol_detail import build_symbol_detail_slice
from pviz_slicer.tools.snapshot_diff import build_snapshot_diff_slice
from pviz_slicer.tools.call_diagnostics import DIAGNOSTICS_SOURCES, STATUSES, build_call_diagnostics_slice
from pviz_slicer.tools.code_quality import (
    FINDING_TYPES as DEAD_CODE_FINDING_TYPES,
    MATCH_KINDS as DUPLICATE_MATCH_KINDS,
    SOURCES as CODE_QUALITY_SOURCES,
    build_dead_code_slice,
    build_duplicates_slice,
)
from pviz_slicer.tools.external_deps import KINDS as EXTERNAL_DEP_KINDS, build_external_deps_slice
from pviz_slicer.tools.shortest_path import DIRECTIONS as PATH_DIRECTIONS, build_shortest_path_slice
from pviz_slicer.tools.framework import (
    INVENTORY_KINDS as FRAMEWORK_INVENTORY_KINDS,
    build_framework_diagnostics_slice,
    build_framework_inventory_slice,
    build_framework_summary_slice,
)
from pviz_slicer.tools.framework_app import (
    build_affected_tests_slice,
    build_framework_detail_slice,
    build_framework_overlay,
    build_framework_path_slice,
)

def _add_common_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("-o", "--output", default=None)
    p.add_argument("--no-pretty", action="store_true")
    p.add_argument("--quiet", action="store_true")


def _default_output_name(bundle_path: str, tool: str) -> str:
    stem = Path(bundle_path).stem.replace("_bundle", "")
    normalized_tool = {
        "directory-structure": "directory_structure",
        "directory-metrics": "directory_metrics",
        "node-list": "node_list",
        "node-summary": "node_summary",
        "edge-list": "edge_list",
        "edge-summary": "edge_summary",
        "scc-summary": "scc_summary",
        "scc-list": "scc_list",
        "hub-summary": "hub_summary",
        "scc-graph": "scc_graph",
        "blast-radius": "blast_radius",
        "entry-candidates": "entry_candidates",
        "test-summary": "test_summary",
        "test-list": "test_list",
        "language-facts": "language_facts",
        "language-facts-summary": "language_facts_summary",
        "symbol-list": "symbol_list",
        "symbol-detail": "symbol_detail",
        "snapshot-diff": "snapshot_diff",
        "export": "export",
        "diff": "symbol_diff",
        "call-diagnostics": "call_diagnostics",
        "framework-summary": "framework_summary",
        "framework-inventory": "framework_inventory",
        "framework-diagnostics": "framework_diagnostics",
        "framework-detail": "framework_detail",
        "framework-path": "framework_path",
        "affected-tests": "affected_tests",
        "dead-code": "dead_code",
        "duplicates": "duplicates",
        "shortest-path": "shortest_path",
        "external-deps": "external_deps",
    }.get(tool, tool.replace("-", "_"))
    return f"{stem}__{normalized_tool}.json"


SLICE_DIR_ENV = "PVIZ_SLICE_DIR"


def default_slice_root() -> Path:
    configured = os.environ.get(SLICE_DIR_ENV)
    root = Path(configured).expanduser() if configured else Path.home() / ".cache" / "pviz" / "slices"
    return root.resolve()


def _default_output_path(bundle_path: str, tool: str) -> Path:
    """PVIZ-210 (PASS-80): the default output never depends on the CWD.

    Slices go under default_slice_root() in a per-bundle-directory folder
    named "<dir name>-<sha1 of the absolute bundle dir>[:8]", so bundles
    with the same stem in different directories (runs/a/bundle.json,
    runs/b/bundle.json) never overwrite each other, and the same bundle
    always maps to the same path whatever directory the slicer runs from.
    """
    bundle_dir = Path(bundle_path).expanduser().resolve().parent
    digest = hashlib.sha1(str(bundle_dir).encode("utf-8")).hexdigest()[:8]
    folder = f"{bundle_dir.name or 'root'}-{digest}"
    return default_slice_root() / folder / _default_output_name(bundle_path, tool)


def cmd_directory_structure(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="directory_structure",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_directory_structure(
            graph,
            min_nodes=args.min_nodes,
            max_depth=args.max_depth,
        ),
        params={
            "command": "directory-structure",
            "min_subtree_files": args.min_nodes,
            "max_depth": args.max_depth,
        },
    )

def cmd_language_facts_summary(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="language_facts_summary",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_language_facts_summary(
            graph,
            top_n=args.top_n,
        ),
        params={
            "command": "language-facts-summary",
            "top_n": args.top_n,
        },
    )


def cmd_symbol_list(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="symbol_list",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_symbol_list_slice(
            graph,
            language=args.language,
            kind=args.kind,
            framework_role=args.framework_role,
            max_rows=args.max_rows,
        ),
        params={
            "command": "symbol-list",
            "language": args.language,
            "kind": args.kind,
            "framework_role": args.framework_role,
            "max_rows": args.max_rows,
        },
    )


def cmd_symbol_detail(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="symbol_detail",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_symbol_detail_slice(
            graph,
            symbol=args.symbol,
            match=args.match,
            include_neighbors=args.include_neighbors,
            max_edges=args.max_edges,
        ),
        params={
            "command": "symbol-detail",
            "symbol": args.symbol,
            "match": args.match,
            "include_neighbors": args.include_neighbors,
            "max_edges": args.max_edges,
        },
    )

def cmd_test_summary(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="test_summary",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_test_summary_slice(
            graph,
            top_n=args.top_n,
            include_fixtures_as_tests=args.include_fixtures_as_tests,
            include_test_to_test_edges=args.include_test_to_test_edges,
            untouched_directory_top_n=args.untouched_directory_top_n,
        ),
        params={
            "command": "test-summary",
            "top_n": args.top_n,
            "include_fixtures_as_tests": args.include_fixtures_as_tests,
            "include_test_to_test_edges": args.include_test_to_test_edges,
            "untouched_directory_top_n": args.untouched_directory_top_n,
        },
    )


def cmd_test_list(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="test_list",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_test_list_slice(
            graph,
            include_fixtures_as_tests=args.include_fixtures_as_tests,
            include_test_to_test_edges=args.include_test_to_test_edges,
            max_edges=args.max_edges,
        ),
        params={
            "command": "test-list",
            "include_fixtures_as_tests": args.include_fixtures_as_tests,
            "include_test_to_test_edges": args.include_test_to_test_edges,
            "max_edges": args.max_edges,
        },
    )


def cmd_language_facts(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="language_facts",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_language_facts_slice(
            graph,
            include_empty=args.include_empty,
        ),
        params={
            "command": "language-facts",
            "include_empty": args.include_empty,
            "mode": "full",
        },
    )


def cmd_blast_radius(args, graph, bundle_path: str) -> dict:
    result = build_blast_radius_slice(
        graph,
        target=args.target,
        direction=args.direction,
        depth=args.depth,
        max_nodes=args.max_nodes,
        max_edges=args.max_edges,
    )
    params = {
        "command": "blast-radius",
        "target": args.target,
        "direction": args.direction,
        "depth": args.depth,
        "max_nodes": args.max_nodes,
        "max_edges": args.max_edges,
    }
    # FW-29 (pass F09): opt-in framework overlay; the base result is unchanged.
    if getattr(args, "overlay", None) == "framework":
        result = dict(result, framework_overlay=build_framework_overlay(graph, result))
        params["overlay"] = "framework"
    return make_envelope(
        tool="blast_radius",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=result,
        params=params,
    )


def cmd_entry_candidates(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="entry_candidates",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_entry_candidates_slice(
            graph,
            top_n=args.top_n,
            low_incoming_max=args.low_incoming_max,
            high_outgoing_min=args.high_outgoing_min,
        ),
        params={
            "command": "entry-candidates",
            "top_n": args.top_n,
            "low_incoming_max": args.low_incoming_max,
            "high_outgoing_min": args.high_outgoing_min,
        },
    )


def cmd_hub_summary(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="hub_summary",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_hub_summary(
            graph,
            top_n=args.top_n,
            top_reason_n=args.top_reason_n,
        ),
        params={
            "command": "hub-summary",
            "top_n": args.top_n,
            "top_reason_n": args.top_reason_n,
        },
    )


def cmd_scc_graph(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="scc_graph",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_scc_graph(
            graph,
            top_n=args.top_n,
            top_reason_n=args.top_reason_n,
            top_directory_n=args.top_directory_n,
        ),
        params={
            "command": "scc-graph",
            "top_n": args.top_n,
            "top_reason_n": args.top_reason_n,
            "top_directory_n": args.top_directory_n,
        },
    )


def cmd_directory_metrics(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="directory_metrics",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_directory_metrics(
            graph,
            min_nodes=args.min_nodes,
            max_depth=args.max_depth,
        ),
        params={
            "command": "directory-metrics",
            "min_subtree_files": args.min_nodes,
            "max_depth": args.max_depth,
        },
    )


def cmd_node_list(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="node_list",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_node_list(graph),
        params={"command": "node-list"},
    )


def cmd_node_summary(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="node_summary",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_node_summary(graph),
        params={"command": "node-summary"},
    )


def cmd_edge_list(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="edge_list",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_edge_list(graph, include_evidence=getattr(args, "evidence", False)),
        params={"command": "edge-list", "evidence": getattr(args, "evidence", False)},
    )


def cmd_edge_summary(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="edge_summary",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_edge_summary(graph),
        params={"command": "edge-summary"},
    )


def cmd_scc_summary(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="scc_summary",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_scc_summary(graph),
        params={"command": "scc-summary"},
    )


def cmd_scc_list(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="scc_list",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=compute_scc_list(graph),
        params={"command": "scc-list"},
    )


def cmd_export(args, graph, bundle_path: str) -> dict:
    """2026-12-02: DOT / GraphML / Mermaid module graph or SARIF findings, written to --to (pviz_slicer/tools/exports.py)."""
    from pathlib import Path as _P

    from pviz_slicer.tools.exports import build_export

    text, summary = build_export(graph, fmt=args.format, path_prefix=args.path_prefix,
                                 max_nodes=args.max_nodes if args.max_nodes else None,
                                 min_confidence=args.min_confidence)
    to = _P(args.to)
    to.parent.mkdir(parents=True, exist_ok=True)
    to.write_text(text, encoding="utf-8", newline="\n")
    summary["path"] = str(to)
    summary["bytes"] = len(text.encode("utf-8"))
    return make_envelope(
        tool="export", bundle_path=bundle_path, repo_name=graph.repo_name, node_count=graph.node_count,
        edge_count=graph.edge_count, result=summary,
        params={"command": "export", "format": args.format, "to": str(to), "path_prefix": args.path_prefix,
                "max_nodes": args.max_nodes, "min_confidence": args.min_confidence},
    )


def cmd_diff(args, graph, bundle_path: str) -> dict:
    """2026-12-02: symbol-level diff of the bundle against --baseline (pviz_slicer/tools/symbol_diff.py)."""
    from pviz_slicer.tools.symbol_diff import build_symbol_diff

    try:
        baseline_graph = load_bundle(args.baseline)
    except FileNotFoundError as e:
        raise SystemExit(f"ERROR: {e}")
    except ValueError as e:
        raise SystemExit(f"ERROR loading baseline bundle: {e}")
    return make_envelope(
        tool="symbol_diff", bundle_path=bundle_path, repo_name=graph.repo_name, node_count=graph.node_count,
        edge_count=graph.edge_count, result=build_symbol_diff(baseline_graph, graph, max_rows=args.max_rows),
        params={"command": "diff", "baseline": str(args.baseline), "current": bundle_path, "max_rows": args.max_rows},
    )


def cmd_snapshot_diff(args, graph, bundle_path: str) -> dict:
    try:
        baseline_graph = load_bundle(args.baseline)
    except FileNotFoundError as e:
        raise SystemExit(f"ERROR: {e}")
    except ValueError as e:
        raise SystemExit(f"ERROR loading baseline bundle: {e}")

    return make_envelope(
        tool="snapshot_diff",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_snapshot_diff_slice(
            baseline_graph,
            graph,
            max_edges=args.max_edges,
        ),
        params={
            "command": "snapshot-diff",
            "baseline": str(args.baseline),
            "current": bundle_path,
            "max_edges": args.max_edges,
        },
    )


def _framework_envelope(tool: str, graph, bundle_path: str, result: dict, params: dict) -> dict:
    return make_envelope(
        tool=tool,
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=result,
        params=params,
    )


def cmd_framework_summary(args, graph, bundle_path: str) -> dict:
    return _framework_envelope(
        "framework_summary", graph, bundle_path,
        build_framework_summary_slice(
            graph, framework=args.framework, language=args.language, max_rows=args.max_rows,
        ),
        {"command": "framework-summary", "framework": args.framework, "language": args.language,
         "max_rows": args.max_rows},
    )


def cmd_framework_inventory(args, graph, bundle_path: str) -> dict:
    return _framework_envelope(
        "framework_inventory", graph, bundle_path,
        build_framework_inventory_slice(
            graph, kind=args.kind, framework=args.framework, language=args.language, status=args.status,
            symbol=args.symbol, match=args.match, max_rows=args.max_rows,
        ),
        {"command": "framework-inventory", "kind": args.kind, "framework": args.framework,
         "language": args.language, "status": args.status, "symbol": args.symbol, "match": args.match,
         "max_rows": args.max_rows},
    )


def cmd_framework_diagnostics(args, graph, bundle_path: str) -> dict:
    return _framework_envelope(
        "framework_diagnostics", graph, bundle_path,
        build_framework_diagnostics_slice(
            graph, framework=args.framework, language=args.language, status=args.status,
            reason=args.reason, max_rows=args.max_rows,
        ),
        {"command": "framework-diagnostics", "framework": args.framework, "language": args.language,
         "status": args.status, "reason": args.reason, "max_rows": args.max_rows},
    )


def cmd_framework_detail(args, graph, bundle_path: str) -> dict:
    return _framework_envelope(
        "framework_detail", graph, bundle_path,
        build_framework_detail_slice(graph, target=args.target, match=args.match, max_rows=args.max_rows),
        {"command": "framework-detail", "target": args.target, "match": args.match, "max_rows": args.max_rows},
    )


def cmd_framework_path(args, graph, bundle_path: str) -> dict:
    return _framework_envelope(
        "framework_path", graph, bundle_path,
        build_framework_path_slice(
            graph, target=args.target, match=args.match, depth=args.depth, max_nodes=args.max_nodes,
            max_paths=args.max_paths, max_rows=args.max_rows, test_depth=args.test_depth,
        ),
        {"command": "framework-path", "target": args.target, "match": args.match, "depth": args.depth,
         "max_nodes": args.max_nodes, "max_paths": args.max_paths, "max_rows": args.max_rows,
         "test_depth": args.test_depth},
    )


def cmd_affected_tests(args, graph, bundle_path: str) -> dict:
    return _framework_envelope(
        "affected_tests", graph, bundle_path,
        build_affected_tests_slice(
            graph, symbol=args.symbol, file=args.file, match=args.match, depth=args.depth,
            max_nodes=args.max_nodes, max_rows=args.max_rows, include_candidates=args.include_candidates,
        ),
        {"command": "affected-tests", "symbol": args.symbol, "file": args.file, "match": args.match,
         "depth": args.depth, "max_nodes": args.max_nodes, "max_rows": args.max_rows,
         "include_candidates": args.include_candidates},
    )


def cmd_call_diagnostics(args, graph, bundle_path: str) -> dict:
    return make_envelope(
        tool="call_diagnostics",
        bundle_path=bundle_path,
        repo_name=graph.repo_name,
        node_count=graph.node_count,
        edge_count=graph.edge_count,
        result=build_call_diagnostics_slice(
            graph,
            language=args.language,
            status=args.status,
            reason=args.reason,
            symbol=args.symbol,
            match=args.match,
            identity_only=args.identity_only,
            max_rows=args.max_rows,
            diagnostics_source=args.diagnostics_source,
        ),
        params={
            "command": "call-diagnostics",
            "language": args.language,
            "status": args.status,
            "reason": args.reason,
            "symbol": args.symbol,
            "match": args.match,
            "identity_only": args.identity_only,
            "max_rows": args.max_rows,
            "diagnostics_source": args.diagnostics_source,
        },
    )


def _split_multi(values) -> list:
    out = []
    for v in values or ():
        out.extend(x.strip() for x in str(v).split(",") if x.strip())
    return out


def cmd_dead_code(args, graph, bundle_path: str) -> dict:
    params = {
        "finding_type": _split_multi(args.finding_type), "min_confidence": args.min_confidence,
        "path_prefix": args.path_prefix, "include_tests": args.include_tests, "max_rows": args.max_rows,
        "source": args.source,
    }
    return make_envelope(
        tool="dead_code", bundle_path=bundle_path, repo_name=graph.repo_name,
        node_count=graph.node_count, edge_count=graph.edge_count,
        result=build_dead_code_slice(graph, **params),
        params={"command": "dead-code", **params},
    )


def cmd_duplicates(args, graph, bundle_path: str) -> dict:
    params = {
        "match": _split_multi(args.match), "min_lines": args.min_lines, "min_similarity": args.min_similarity,
        "path_prefix": args.path_prefix, "cross_zone_only": args.cross_zone_only, "max_rows": args.max_rows,
        "source": args.source,
    }
    return make_envelope(
        tool="duplicates", bundle_path=bundle_path, repo_name=graph.repo_name,
        node_count=graph.node_count, edge_count=graph.edge_count,
        result=build_duplicates_slice(graph, **params),
        params={"command": "duplicates", **params},
    )


def cmd_shortest_path(args, graph, bundle_path: str) -> dict:
    params = {"source": args.source_node, "target": args.target_node, "direction": args.direction,
              "max_paths": args.max_paths}
    return make_envelope(
        tool="shortest_path", bundle_path=bundle_path, repo_name=graph.repo_name,
        node_count=graph.node_count, edge_count=graph.edge_count,
        result=build_shortest_path_slice(graph, **params),
        params={"command": "shortest-path", **params},
    )


def cmd_external_deps(args, graph, bundle_path: str) -> dict:
    params = {"kind": args.kind, "language": _split_multi(args.language), "path_prefix": args.path_prefix,
              "package": args.package, "top_n": args.top_n, "sample_files": args.sample_files}
    return make_envelope(
        tool="external_deps", bundle_path=bundle_path, repo_name=graph.repo_name,
        node_count=graph.node_count, edge_count=graph.edge_count,
        result=build_external_deps_slice(graph, **params),
        params={"command": "external-deps", **params},
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pviz_slice",
        description="PViz Bundle Slicing Suite",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("bundle", help="Path to standard PViz bundle JSON file")

    sub = parser.add_subparsers(dest="command", required=True)

    p_dir_structure = sub.add_parser("directory-structure")
    p_dir_structure.add_argument("--min-nodes", type=int, default=1)
    p_dir_structure.add_argument("--max-depth", type=int, default=None)
    _add_common_args(p_dir_structure)

    p_dir_metrics = sub.add_parser("directory-metrics")
    p_dir_metrics.add_argument("--min-nodes", type=int, default=1)
    p_dir_metrics.add_argument("--max-depth", type=int, default=None)
    _add_common_args(p_dir_metrics)

    p_node_list = sub.add_parser("node-list")
    _add_common_args(p_node_list)

    p_node_summary = sub.add_parser("node-summary")
    _add_common_args(p_node_summary)

    p_edges = sub.add_parser("edge-list")
    p_edges.add_argument(
        "--evidence", action="store_true",
        help="PVIZ-253: add edge_evidence rows (per-edge evidence + observation evidence) and evidence key counts",
    )
    _add_common_args(p_edges)

    p_edge_summary = sub.add_parser("edge-summary")
    _add_common_args(p_edge_summary)

    p_scc_summary = sub.add_parser("scc-summary")
    _add_common_args(p_scc_summary)

    p_scc_list = sub.add_parser("scc-list")
    _add_common_args(p_scc_list)

    p_hub_summary = sub.add_parser("hub-summary")
    p_hub_summary.add_argument("--top-n", type=int, default=25)
    p_hub_summary.add_argument("--top-reason-n", type=int, default=8)
    _add_common_args(p_hub_summary)

    p_scc_graph = sub.add_parser("scc-graph")
    p_scc_graph.add_argument("--top-n", type=int, default=25)
    p_scc_graph.add_argument("--top-reason-n", type=int, default=8)
    p_scc_graph.add_argument("--top-directory-n", type=int, default=8)
    _add_common_args(p_scc_graph)

    p_blast = sub.add_parser("blast-radius")
    p_blast.add_argument("--target", required=True, help="Target node/file (id or path)")
    p_blast.add_argument(
        "--direction",
        choices=["outgoing", "incoming", "both"],
        default="both",
    )
    p_blast.add_argument("--depth", type=int, default=2)
    p_blast.add_argument("--max-nodes", type=int, default=500)
    p_blast.add_argument("--max-edges", type=int, default=2000)
    p_blast.add_argument(
        "--overlay", choices=["framework"], default=None,
        help="framework: add a separate framework_overlay block (framework relations touching the reach); "
        "the file-graph result is unchanged",
    )
    _add_common_args(p_blast)

    p_entry = sub.add_parser("entry-candidates")
    p_entry.add_argument("--top-n", type=int, default=100)
    p_entry.add_argument("--low-incoming-max", type=int, default=1)
    p_entry.add_argument("--high-outgoing-min", type=int, default=10)
    _add_common_args(p_entry)

    p_test_summary = sub.add_parser("test-summary")
    p_test_summary.add_argument("--top-n", type=int, default=100)
    p_test_summary.add_argument(
        "--include-fixtures-as-tests",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    p_test_summary.add_argument("--include-test-to-test-edges", action="store_true")
    p_test_summary.add_argument("--untouched-directory-top-n", type=int, default=50)
    _add_common_args(p_test_summary)

    p_test_list = sub.add_parser("test-list")
    p_test_list.add_argument(
        "--include-fixtures-as-tests",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    p_test_list.add_argument("--include-test-to-test-edges", action="store_true")
    p_test_list.add_argument(
        "--max-edges",
        type=int,
        default=0,
        help="Maximum dependency rows to emit; 0 means no cap",
    )
    _add_common_args(p_test_list)

    p_language_facts = sub.add_parser(
        "language-facts",
        help="Extract full language_facts payloads from bundle nodes",
    )
    p_language_facts.add_argument(
        "--include-empty",
        action="store_true",
        help="Include nodes that do not have language_facts",
    )
    _add_common_args(p_language_facts)

    p_language_facts_summary = sub.add_parser(
        "language-facts-summary",
        help="Aggregate summary of language_facts coverage and semantic payloads",
    )
    p_language_facts_summary.add_argument("--top-n", type=int, default=25)
    _add_common_args(p_language_facts_summary)

    p_symbol_list = sub.add_parser(
        "symbol-list",
        help="Flatten declarations, methods, exports, and other symbols from language_facts",
    )
    p_symbol_list.add_argument("--language", default=None)
    p_symbol_list.add_argument("--kind", default=None)
    p_symbol_list.add_argument("--framework-role", default=None)
    p_symbol_list.add_argument(
        "--max-rows",
        type=int,
        default=0,
        help="Maximum rows to emit; 0 means no cap",
    )
    _add_common_args(p_symbol_list)

    p_symbol_detail = sub.add_parser(
        "symbol-detail",
        help="Show detail for a symbol and its matched nodes",
    )
    p_symbol_detail.add_argument("--symbol", required=True)
    p_symbol_detail.add_argument(
        "--match",
        choices=["exact", "suffix", "contains"],
        default="exact",
    )
    p_symbol_detail.add_argument(
        "--include-neighbors",
        action=argparse.BooleanOptionalAction,
        default=True,
    )
    p_symbol_detail.add_argument(
        "--max-edges",
        type=int,
        default=500,
        help="Maximum incoming/outgoing edges to emit per direction; 0 means no cap",
    )
    _add_common_args(p_symbol_detail)

    p_diff = sub.add_parser("diff", help="Symbol-level diff against a baseline bundle (files, symbols, calls, cycles, "
                                         "cross-runtime joins, dead code, rule violations, impact)")
    p_diff.add_argument("--baseline", required=True, help="The earlier bundle")
    p_diff.add_argument("--max-rows", type=int, default=200, help="Maximum rows per list; 0 means no cap")
    _add_common_args(p_diff)

    p_export = sub.add_parser("export", help="Module graph as DOT / GraphML / Mermaid, or findings as SARIF 2.1.0")
    p_export.add_argument("--format", required=True, choices=["dot", "graphml", "mermaid", "sarif"])
    p_export.add_argument("--to", required=True, help="File the export is written to")
    p_export.add_argument("--path-prefix", default=None, help="Graph formats: only files under this directory")
    p_export.add_argument("--max-nodes", type=int, default=0,
                          help="Graph formats: keep the N most connected files; 0 means all (Mermaid: 150)")
    p_export.add_argument("--min-confidence", type=float, default=0.7, help="SARIF: dead-code candidates at or above")
    _add_common_args(p_export)

    p_snapshot_diff = sub.add_parser(
        "snapshot-diff",
        help="Structural diff between a baseline bundle and the main (current) bundle",
    )
    p_snapshot_diff.add_argument(
        "--baseline",
        required=True,
        help="Path to the baseline/older standard PViz bundle JSON file",
    )
    p_snapshot_diff.add_argument(
        "--max-edges",
        type=int,
        default=0,
        help="Maximum added/removed edge rows to emit per side; 0 means no cap",
    )
    _add_common_args(p_snapshot_diff)

    p_call_diag = sub.add_parser(
        "call-diagnostics",
        help="Query call-graph diagnostics: unresolved/ambiguous/external call sites and their reasons",
    )
    p_call_diag.add_argument(
        "--language",
        action="append",
        default=None,
        help="Bundle language key (python, go, java, kotlin, rust, ruby, typescript_javascript); "
        "repeatable or comma-separated",
    )
    p_call_diag.add_argument(
        "--status",
        action="append",
        default=None,
        help=f"Any of {', '.join(STATUSES)} or 'all'; repeatable or comma-separated "
        "(default: UNRESOLVED,AMBIGUOUS,EXTERNAL,DYNAMIC,MACRO)",
    )
    p_call_diag.add_argument(
        "--reason",
        action="append",
        default=None,
        help="Exact call reason (e.g. go_interface_method_dispatch); repeatable or comma-separated",
    )
    p_call_diag.add_argument("--symbol", default=None, help="Caller/callee/possible/external symbol query")
    p_call_diag.add_argument(
        "--match",
        choices=["exact", "suffix", "contains"],
        default="exact",
    )
    p_call_diag.add_argument(
        "--identity-only",
        action="store_true",
        help="Drop rows that match --symbol only by the call's callee_name spelling",
    )
    p_call_diag.add_argument(
        "--max-rows",
        type=int,
        default=500,
        help="Maximum rows to emit; 0 means no cap",
    )
    p_call_diag.add_argument(
        "--diagnostics-source",
        choices=list(DIAGNOSTICS_SOURCES),
        default="auto",
        help="auto: every call site from the bundle's full-population sidecar "
        "(<bundle stem>.call_diagnostics.json) when present and verified, else the bundle samples; "
        "bundle: the bundle's bounded samples only; sidecar: require the full population",
    )
    _add_common_args(p_call_diag)

    # REMEDIATION Phase 5 item 4: code-quality, path and dependency views.
    p_dead = sub.add_parser("dead-code", help="Unused-symbol candidates, dead modules and unused exports")
    p_dead.add_argument("--finding-type", action="append", default=None,
                        help="One of: " + ", ".join(DEAD_CODE_FINDING_TYPES) + "; repeatable or comma-separated")
    p_dead.add_argument("--min-confidence", type=float, default=0.0, help="Keep findings at or above this confidence")
    p_dead.add_argument("--path-prefix", default=None, help="Only findings in files under this directory")
    p_dead.add_argument("--include-tests", action="store_true", help="Also list findings in test files")
    p_dead.add_argument("--max-rows", type=int, default=200, help="Maximum rows returned")
    p_dead.add_argument("--source", choices=list(CODE_QUALITY_SOURCES), default="auto",
                        help="auto: the complete sidecar when present and verified, else the bundle lists")
    _add_common_args(p_dead)

    p_dup = sub.add_parser("duplicates", help="Duplicate-code groups, exact and near-miss")
    p_dup.add_argument("--match", action="append", default=None,
                       help="One of: " + ", ".join(DUPLICATE_MATCH_KINDS) + "; repeatable or comma-separated")
    p_dup.add_argument("--min-lines", type=int, default=0, help="Keep groups of at least this many lines")
    p_dup.add_argument("--min-similarity", type=float, default=0.0, help="Keep groups at or above this similarity")
    p_dup.add_argument("--path-prefix", default=None, help="Only groups with a member under this directory")
    p_dup.add_argument("--cross-zone-only", action="store_true", help="Only groups that cross a subsystem boundary")
    p_dup.add_argument("--max-rows", type=int, default=100, help="Maximum groups returned")
    p_dup.add_argument("--source", choices=list(CODE_QUALITY_SOURCES), default="auto",
                       help="auto: the complete sidecar when present and verified, else the bundle lists")
    _add_common_args(p_dup)

    p_path = sub.add_parser("shortest-path", help="Shortest dependency path(s) between two files")
    p_path.add_argument("--from", dest="source_node", required=True, help="Node id (or a unique path suffix)")
    p_path.add_argument("--to", dest="target_node", required=True, help="Node id (or a unique path suffix)")
    p_path.add_argument("--direction", choices=list(PATH_DIRECTIONS), default="forward",
                        help="forward: --from depends on --to; reverse: the other way; undirected: either way")
    p_path.add_argument("--max-paths", type=int, default=5, help="Shortest paths returned (1-50)")
    _add_common_args(p_path)

    p_ext = sub.add_parser("external-deps", help="External packages the repository imports")
    p_ext.add_argument("--kind", choices=list(EXTERNAL_DEP_KINDS), default="third_party")
    p_ext.add_argument("--language", action="append", default=None, help="Language of the importing file; repeatable")
    p_ext.add_argument("--path-prefix", default=None, help="Only imports of files under this directory")
    p_ext.add_argument("--package", default=None, help="One package: list every file that imports it")
    p_ext.add_argument("--top-n", type=int, default=100, help="Packages returned")
    p_ext.add_argument("--sample-files", type=int, default=5, help="Importing files listed per package")
    _add_common_args(p_ext)

    # FW-07 (campaign PVIZ-FRAMEWORK-20261020, pass F01): framework views.
    fw_lang_help = "Fact language (go, java, kotlin, python, ruby, rust, typescript_javascript); repeatable or comma-separated"
    p_fw_summary = sub.add_parser("framework-summary", help="Framework detections and registration coverage")
    p_fw_summary.add_argument("--framework", action="append", default=None, help="Framework key; repeatable or comma-separated")
    p_fw_summary.add_argument("--language", action="append", default=None, help=fw_lang_help)
    p_fw_summary.add_argument("--max-rows", type=int, default=200, help="Maximum detection rows; 0 means no cap")
    _add_common_args(p_fw_summary)

    p_fw_inv = sub.add_parser("framework-inventory", help="Framework registrations of one kind")
    p_fw_inv.add_argument(
        "--kind", default=None,
        help=f"Inventory key ({', '.join(sorted(FRAMEWORK_INVENTORY_KINDS))}) or registration kind (ROUTE_HANDLER, ...)",
    )
    p_fw_inv.add_argument("--framework", action="append", default=None, help="Framework key; repeatable or comma-separated")
    p_fw_inv.add_argument("--language", action="append", default=None, help=fw_lang_help)
    p_fw_inv.add_argument("--status", action="append", default=None, help="EXACT/AMBIGUOUS/UNRESOLVED/EXTERNAL; repeatable or comma-separated")
    p_fw_inv.add_argument("--symbol", default=None, help="Target symbol query (same rule as symbol-detail)")
    p_fw_inv.add_argument("--match", choices=["exact", "suffix", "contains"], default="exact")
    p_fw_inv.add_argument("--max-rows", type=int, default=200, help="Maximum rows to emit; 0 means no cap")
    _add_common_args(p_fw_inv)

    p_fw_diag = sub.add_parser("framework-diagnostics", help="Non-EXACT framework rows and registrar_unproven shapes")
    p_fw_diag.add_argument("--framework", action="append", default=None, help="Framework key; repeatable or comma-separated")
    p_fw_diag.add_argument("--language", action="append", default=None, help=fw_lang_help)
    p_fw_diag.add_argument("--status", action="append", default=None, help="AMBIGUOUS/UNRESOLVED/EXTERNAL; repeatable or comma-separated")
    p_fw_diag.add_argument("--reason", action="append", default=None, help="Reason (registrar_unproven, string_target_unmatched, vendored_copy, ...)")
    p_fw_diag.add_argument("--max-rows", type=int, default=200, help="Maximum rows to emit; 0 means no cap")
    _add_common_args(p_fw_diag)

    # FW-29 (pass F09): application-level framework surfaces.
    p_fw_detail = sub.add_parser("framework-detail", help="One framework registration / route / symbol in detail")
    p_fw_detail.add_argument("--target", required=True,
                             help="Registration id (fw:...), route ('GET /users/{id}' or '/users'), or symbol")
    p_fw_detail.add_argument("--match", choices=["exact", "suffix", "contains"], default="exact")
    p_fw_detail.add_argument("--max-rows", type=int, default=50, help="Maximum rows per list; 0 means no cap")
    _add_common_args(p_fw_detail)

    p_fw_path = sub.add_parser("framework-path", help="entry -> registration -> handler -> reach -> deps -> tests")
    p_fw_path.add_argument("--target", required=True,
                           help="Registration id (fw:...), route ('GET /users/{id}' or '/users'), entry or handler symbol")
    p_fw_path.add_argument("--match", choices=["exact", "suffix", "contains"], default="exact")
    p_fw_path.add_argument("--depth", type=int, default=6, help="Forward reach depth from the handler")
    p_fw_path.add_argument("--test-depth", type=int, default=8, help="Backward depth when mapping affected tests")
    p_fw_path.add_argument("--max-nodes", type=int, default=500)
    p_fw_path.add_argument("--max-paths", type=int, default=20)
    p_fw_path.add_argument("--max-rows", type=int, default=50, help="Maximum rows per list; 0 means no cap")
    _add_common_args(p_fw_path)

    p_aff = sub.add_parser("affected-tests", help="Tests reaching a changed symbol or file")
    p_aff.add_argument("--symbol", default=None, help="Symbol, registration id or route")
    p_aff.add_argument("--file", default=None, help="Repo-relative file: every symbol of the file is a seed")
    p_aff.add_argument("--match", choices=["exact", "suffix", "contains"], default="exact")
    p_aff.add_argument("--depth", type=int, default=8)
    p_aff.add_argument("--max-nodes", type=int, default=5000)
    p_aff.add_argument("--max-rows", type=int, default=100, help="Maximum rows per list; 0 means no cap")
    p_aff.add_argument("--include-candidates", action="store_true",
                       help="Also follow candidate edges (call_graph.candidate_edges); such tests have basis candidate")
    _add_common_args(p_aff)

    return parser


COMMAND_HANDLERS = {
    "directory-structure": cmd_directory_structure,
    "directory-metrics": cmd_directory_metrics,
    "node-list": cmd_node_list,
    "node-summary": cmd_node_summary,
    "edge-list": cmd_edge_list,
    "edge-summary": cmd_edge_summary,
    "scc-summary": cmd_scc_summary,
    "scc-list": cmd_scc_list,
    "hub-summary": cmd_hub_summary,
    "scc-graph": cmd_scc_graph,
    "blast-radius": cmd_blast_radius,
    "entry-candidates": cmd_entry_candidates,
    "test-summary": cmd_test_summary,
    "test-list": cmd_test_list,
    "language-facts": cmd_language_facts,
    "language-facts-summary": cmd_language_facts_summary,
    "symbol-list": cmd_symbol_list,
    "symbol-detail": cmd_symbol_detail,
    "snapshot-diff": cmd_snapshot_diff,
    "export": cmd_export,
    "diff": cmd_diff,
    "call-diagnostics": cmd_call_diagnostics,
    "framework-summary": cmd_framework_summary,
    "framework-inventory": cmd_framework_inventory,
    "framework-diagnostics": cmd_framework_diagnostics,
    "framework-detail": cmd_framework_detail,
    "framework-path": cmd_framework_path,
    "affected-tests": cmd_affected_tests,
    "dead-code": cmd_dead_code,
    "duplicates": cmd_duplicates,
    "shortest-path": cmd_shortest_path,
    "external-deps": cmd_external_deps,
}


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    bundle_path = args.bundle
    command = args.command
    quiet = getattr(args, "quiet", False)

    if not quiet:
        print(f"\npviz_slice — {command}")
        print(f"  Bundle: {bundle_path}")

    t0 = time.perf_counter()

    try:
        graph = load_bundle(bundle_path)
    except FileNotFoundError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    except ValueError as e:
        print(f"ERROR loading bundle: {e}", file=sys.stderr)
        return 1

    load_ms = int((time.perf_counter() - t0) * 1000)

    if not quiet:
        print(
            f"  Loaded: {graph.node_count:,} nodes, "
            f"{graph.edge_count:,} edges ({load_ms}ms)"
        )

    t1 = time.perf_counter()
    handler = COMMAND_HANDLERS[command]

    try:
        envelope = handler(args, graph, bundle_path)
    except Exception as e:
        print(f"ERROR running {command}: {e}", file=sys.stderr)
        import traceback

        traceback.print_exc()
        return 1

    run_ms = int((time.perf_counter() - t1) * 1000)

    if not quiet:
        print(f"  Computed in {run_ms}ms")

    output_path = getattr(args, "output", None) or _default_output_path(
        bundle_path,
        command,
    )

    write_output(
        envelope,
        output_path,
        pretty=not getattr(args, "no_pretty", False),
    )

    if not quiet:
        print_summary(envelope)

    return 0


if __name__ == "__main__":
    sys.exit(main())