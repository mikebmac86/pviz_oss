# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

"""
Code-quality synthesis layer: dead/unused-code and duplicate-code candidates.

Both detectors (analyzer/dead_code.py, analyzer/duplicate_code.py) are fully
implemented, language-neutral analyzers that already run correctly - they
were simply never called from the normal pviz-analyze bundle path, so their
output never reached the agent. This module is the connective layer: it runs
both detectors against the same canonical node/edge graph the architecture
section already uses, correlates their output with that same architecture
data (zones, hub degree, discovery-manifest entry/test evidence), and emits a
ranked, bounded summary instead of a raw detector dump.
"""

import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Set

try:
    from analyzer.dead_code import analyze_dead_code, SymbolUse, stratified_sample
    from analyzer.duplicate_code import analyze_duplicate_code, CloneGroup
except ImportError:  # pragma: no cover - alternate source-layout fallback
    from saas_analyzer.analyzer.dead_code import analyze_dead_code, SymbolUse, stratified_sample
    from saas_analyzer.analyzer.duplicate_code import analyze_duplicate_code, CloneGroup

from .summary import node_is_test
from .utils import edge_counts_from_edges

# Self-contained bundle (owner decision 2026-11-12): the lists are complete (None = no cut). The
# `*_truncated` fields stay and are now always false.
_MAX_DEAD_CANDIDATES = None
_MAX_UNUSED_EXPORTS = None

# REMEDIATION Phase 5 items 1, 2, 4: the bundle lists the first few findings of each kind; the COMPLETE lists
# are a sidecar file beside the bundle (`<bundle stem>.code_quality.json`), referenced from
# `code_quality.population` by sha256, like the call-diagnostics and framework populations. The slicer's
# dead-code and duplicate tools read it.
CODE_QUALITY_POPULATION_SUFFIX = ".code_quality.json"
CODE_QUALITY_POPULATION_SCHEMA = "pviz.code_quality_population.v1"
_POPULATION_LISTS = ("dead_code_candidates", "dead_modules", "unused_exports", "duplicate_groups")


def code_quality_sidecar_name(bundle_name: str) -> str:
    """`current.json` -> `current.code_quality.json`."""
    stem = bundle_name[:-5] if bundle_name.endswith(".json") else bundle_name
    return f"{stem}{CODE_QUALITY_POPULATION_SUFFIX}"


def encode_code_quality_population(population: Mapping[str, List[Dict[str, Any]]]) -> bytes:
    """Canonical, deterministic sidecar bytes (no timestamps or paths)."""
    payload = {
        "schema": CODE_QUALITY_POPULATION_SCHEMA,
        "rows_by_list": {k: len(population.get(k) or []) for k in _POPULATION_LISTS},
        **{k: list(population.get(k) or []) for k in _POPULATION_LISTS},
    }
    return (json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")) + "\n").encode("utf-8")


def code_quality_population_reference(
    population: Mapping[str, List[Dict[str, Any]]], payload: bytes, sidecar_name: str,
) -> Dict[str, Any]:
    """The bundle-side pointer (`code_quality.population`)."""
    rows = {k: len(population.get(k) or []) for k in _POPULATION_LISTS}
    return {
        "schema": CODE_QUALITY_POPULATION_SCHEMA,
        "sidecar": sidecar_name,
        "location": "same directory as this bundle file",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "rows_total": sum(rows.values()),
        "rows_by_list": rows,
        "complete": True,
    }
_MAX_DEAD_MODULES = None
_MAX_DUP_GROUPS = None
_MIN_HUB_DEGREE = 3
_MAX_SUPPRESSION_SAMPLES = 30

# PVIZ-069: fixed, deterministic category priority used only to break ties
# when two categories would otherwise alternate arbitrarily in the
# round-robin below (e.g. two never-before-seen classes) -- NOT a ranking
# of "importance". Any class not listed here still participates in the
# round-robin, ordered alphabetically after the known ones, so a future
# evidence class is never silently dropped.
_SUPPRESSION_CLASS_PRIORITY = [
    "test_framework_convention",
    "runtime_hook",
    "polymorphic",
    "direct_qualified_call",
    "python_factory_receiver",
    "pytest_fixture_receiver",
    "python_parameter_receiver",
    "python_container_receiver",
    "python_interprocedural_receiver",
    "non_python_factory_receiver",
]


def _stratified_suppression_samples(
    samples: List[Dict[str, Any]], limit: int,
) -> List[Dict[str, Any]]:
    """Deterministically select up to `limit` samples that represent every
    distinct `evidence_class` present (PVIZ-069) AND every declaration
    `kind` present (PVIZ-058, PASS-47: methods were systematically starved
    by insertion order), instead of truncating one alphabetically/insertion-
    ordered list.

    Coverage first -- one sample per evidence class (fixed priority order
    below, unknown classes alphabetically after), then one per still-missing
    kind -- and the rest of the budget is a round-robin across classes, each
    class itself interleaved across kinds, each (class, kind) group sorted
    by (file, symbol). No randomness, no repository-scan-order dependency
    (dead_code.stratified_sample).
    """
    def class_rank(s: Dict[str, Any]) -> Any:
        cls = str(s.get("evidence_class") or "")
        if cls in _SUPPRESSION_CLASS_PRIORITY:
            return (0, _SUPPRESSION_CLASS_PRIORITY.index(cls), "")
        return (1, 0, cls)

    return stratified_sample(
        samples, limit,
        strata=(class_rank, lambda s: str(s.get("kind") or "")),
        order_key=lambda s: (
            str(s.get("file") or ""), str(s.get("symbol") or ""), str(s.get("owner_class") or ""),
            str(s.get("reason") or ""),
        ),
    )


def _discovery_root_file_ids(discovery_data: Any) -> Set[str]:
    """Flatten every discovery-manifest seed's `file` field into a root set.

    discovery_manifest.py already scans for console scripts, main guards,
    framework bootstraps, and (critically for dead-code false positives)
    `pytest_test_file` seeds. Feeding all of them as dead-code roots is what
    stops the analyzer from flagging ~95% of a test suite as "dead modules"
    simply because tests are run by a collector rather than imported.
    """
    out: Set[str] = set()
    if not isinstance(discovery_data, Mapping):
        return out
    for lang_key in ("python", "go", "java", "kotlin", "rust", "ruby"):
        block = discovery_data.get(lang_key)
        if not isinstance(block, Mapping):
            continue
        for seed in block.get("seeds") or ():
            if isinstance(seed, Mapping):
                f = seed.get("file")
                if isinstance(f, str) and f:
                    out.add(f)
    return out


def _node_to_zone_map(zones: Any) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for z in zones or ():
        if not isinstance(z, Mapping):
            continue
        zid = z.get("zone_id")
        members = z.get("member_files") or ()
        if not (isinstance(zid, str) and zid):
            continue
        for m in members:
            if isinstance(m, str):
                out.setdefault(m, zid)
    return out


def _architectural_role(
    node: Mapping[str, Any],
    nid: str,
    in_by_dst: Mapping[str, int],
    out_by_src: Mapping[str, int],
) -> str:
    in_deg = int(in_by_dst.get(nid, 0))
    out_deg = int(out_by_src.get(nid, 0))
    if in_deg >= _MIN_HUB_DEGREE and out_deg >= _MIN_HUB_DEGREE:
        return "integration_hub"
    if in_deg >= _MIN_HUB_DEGREE:
        return "foundational_dependency"
    if out_deg >= _MIN_HUB_DEGREE:
        return "aggregator"
    return "leaf"


def _symbol_entry(
    mid: str,
    s: SymbolUse,
    finding_type: str,
    *,
    nodes: Mapping[str, Any],
    in_by_dst: Mapping[str, int],
    out_by_src: Mapping[str, int],
    zone_map: Mapping[str, str],
    discovery_roots: Set[str],
) -> Dict[str, Any]:
    node = nodes.get(mid) if isinstance(nodes, Mapping) else None
    node = node if isinstance(node, Mapping) else {}
    is_test = bool(node_is_test(node))
    # PVIZ-128/130 (PASS-44): a finding on a multi-file node (Go package)
    # reports the member file it is declared in, and that file's own
    # test-likeness; `node` keeps the graph node id for joins.
    source_test_like = getattr(s, "source_test_like", None)
    if isinstance(source_test_like, bool):
        is_test = source_test_like
    source_file = getattr(s, "source_file", None)
    location: Dict[str, Any] = {"file": source_file or mid}
    if source_file and source_file != mid:
        location["node"] = mid
    return {
        "finding_type": finding_type,
        **location,
        "symbol": s.name,
        "owner_class": s.owner_class,
        "kind": s.kind,
        "line": s.lineno,
        "confidence": s.confidence,
        "reason": s.reason,
        "evidence_category": s.evidence_category,
        "test_relationship": "test-file" if is_test else "non-test-file",
        "entry_point_relationship": (
            "discovery-manifest-root" if mid in discovery_roots else "none-observed"
        ),
        "architectural_role": _architectural_role(node, mid, in_by_dst, out_by_src),
        "zone": zone_map.get(mid),
    }


def _dead_code_section(
    *,
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
    zones: Any,
    discovery_data: Any,
    scan_root: Optional[Path],
    in_by_dst: Mapping[str, int],
    out_by_src: Mapping[str, int],
    zone_map: Mapping[str, str],
    discovery_roots: Set[str],
    call_graph_artifacts: Optional[Mapping[str, Any]],
    method_ownership_artifacts: Optional[Mapping[str, Any]],
    framework_facts_artifacts: Optional[Mapping[str, Any]] = None,
    population_out: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    report = analyze_dead_code(
        graph={"nodes": nodes, "edges": edges},
        extra_roots=discovery_roots,
        scan_root=scan_root,
        call_graph_artifacts=call_graph_artifacts,
        method_ownership_artifacts=method_ownership_artifacts,
        framework_facts_artifacts=framework_facts_artifacts,
    )

    candidates: List[Dict[str, Any]] = []
    for mid, rep in report.modules.items():
        for finding_type, items in (
            ("unused_function", rep.unused_functions),
            ("unused_class", rep.unused_classes),
            ("unused_method", rep.unused_methods),
            ("unused_variable", rep.unused_vars),
            ("unused_import", rep.unused_imports),
        ):
            for s in items:
                candidates.append(
                    _symbol_entry(
                        mid, s, finding_type,
                        nodes=nodes, in_by_dst=in_by_dst, out_by_src=out_by_src,
                        zone_map=zone_map, discovery_roots=discovery_roots,
                    )
                )

    # Rank: non-test code first (test-convention noise is already suppressed,
    # but any remainder is lower-value), then by detector confidence, then
    # deterministically by location.
    candidates.sort(
        key=lambda c: (
            c["test_relationship"] == "test-file",
            -c["confidence"],
            c["file"],
            c["symbol"],
        )
    )
    bounded_candidates = candidates[:_MAX_DEAD_CANDIDATES]

    # REMEDIATION Phase 5 item 1: exported symbols nothing in the repository uses. A list of their own.
    unused_exports: List[Dict[str, Any]] = []
    for mid, rep in report.modules.items():
        for s in getattr(rep, "unused_exports", ()) or ():
            unused_exports.append(_symbol_entry(
                mid, s, "unused_export",
                nodes=nodes, in_by_dst=in_by_dst, out_by_src=out_by_src,
                zone_map=zone_map, discovery_roots=discovery_roots,
            ))
    unused_exports.sort(key=lambda c: (c["test_relationship"] == "test-file", -c["confidence"], c["file"], c["symbol"]))
    bounded_unused_exports = unused_exports[:_MAX_UNUSED_EXPORTS]

    dead_modules: List[Dict[str, Any]] = []
    for mid in report.dead_modules:
        node = nodes.get(mid) if isinstance(nodes, Mapping) else None
        node = node if isinstance(node, Mapping) else {}
        is_test = bool(node_is_test(node))
        island = getattr(report.modules.get(mid), "dead_basis", "") == "unreachable_from_roots"
        dead_modules.append({
            "file": mid,
            "test_relationship": "test-file" if is_test else "non-test-file",
            "entry_point_relationship": (
                "discovery-manifest-root" if mid in discovery_roots else "none-observed"
            ),
            "architectural_role": _architectural_role(node, mid, in_by_dst, out_by_src),
            "zone": zone_map.get(mid),
            # Phase 5 item 1: two grades. A file nobody imports, and a file that is imported only by files
            # that no entry point or test reaches (a dead island; weaker: one missed root revives all of it).
            "basis": ("imported-only-by-files-unreachable-from-every-entry-point-and-test-root" if island
                      else "zero-incoming-static-edges-and-not-a-discovered-entry-or-test-root"),
            "confidence": (0.2 if is_test else 0.35) if island else (0.3 if is_test else 0.5),
            "caveat": (
                "The file has importers, but no discovery-manifest entry point or test reaches any of "
                "them through import edges. One entry point the discovery did not recognise makes the "
                "whole group reachable."
            ) if island else (
                "No incoming import/inherit edge was observed and the file did "
                "not match any discovery-manifest entry-point or test seed. "
                "Package __init__.py files, plugin-discovered modules, and "
                "dynamically imported modules can still appear here even when "
                "genuinely reachable."
            ),
        })
    dead_modules.sort(key=lambda d: (d["test_relationship"] == "test-file", -d["confidence"], d["file"]))
    bounded_dead_modules = dead_modules[:_MAX_DEAD_MODULES]
    if population_out is not None:
        population_out["dead_code_candidates"] = candidates
        population_out["dead_modules"] = dead_modules
        population_out["unused_exports"] = unused_exports

    totals = {
        "modules_analyzed": len(report.modules),
        "dead_module_candidates": len(report.dead_modules),
        "unused_functions": sum(len(r.unused_functions) for r in report.modules.values()),
        "unused_classes": sum(len(r.unused_classes) for r in report.modules.values()),
        "unused_methods": sum(len(r.unused_methods) for r in report.modules.values()),
        "unused_vars": sum(len(r.unused_vars) for r in report.modules.values()),
        "unused_imports": sum(len(r.unused_imports) for r in report.modules.values()),
        "framework_convention_suppressed": sum(
            r.framework_suppressed_count for r in report.modules.values()
        ),
        "call_graph_suppressed": sum(
            r.call_graph_suppressed_count for r in report.modules.values()
        ),
        "runtime_hook_suppressed": sum(
            r.runtime_hook_suppressed_count for r in report.modules.values()
        ),
        "polymorphic_suppressed": sum(
            r.polymorphic_suppressed_count for r in report.modules.values()
        ),
    }
    totals["unused_symbol_candidates"] = (
        totals["unused_functions"] + totals["unused_classes"] + totals["unused_methods"]
        + totals["unused_vars"] + totals["unused_imports"]
    )
    # Phase 5 item 1 (not part of unused_symbol_candidates)
    totals["unused_exports"] = len(unused_exports)
    totals["dead_module_candidates_unreachable_from_roots"] = sum(
        1 for d in dead_modules if d["basis"].startswith("imported-only-by-files"))

    suppression_samples: List[Dict[str, Any]] = []
    for rep in report.modules.values():
        for s in rep.suppressed_samples:
            suppression_samples.append({
                "file": s.module,
                "symbol": s.name,
                "owner_class": s.owner_class,
                "kind": s.kind,
                "evidence_category": s.evidence_category,
                "evidence_class": s.suppression_class,
                "reason": s.reason,
            })
    bounded_suppression_samples = _stratified_suppression_samples(
        suppression_samples, max(len(suppression_samples), 1),
    )

    return {
        "basis": "canonical_language_neutral_v1 (analyzer/dead_code.py:analyze_dead_code)",
        "caveat": (
            "Dead-code findings are candidates, never proof a symbol is "
            "unreachable at runtime. Static reachability only: reflection, "
            "plugin discovery, dynamic imports, string-based dispatch, and "
            "external/out-of-repo consumers are not modeled - absence of a "
            "static reference is NO_USE_EVIDENCE, not confirmed deadness. "
            "Module-level roots include discovery-manifest entry-point and "
            "test evidence. counts.framework_convention_suppressed covers "
            "pytest/unittest collection or fixture-injection conventions "
            "inside test-like files. counts.call_graph_suppressed covers "
            "declarations with a RESOLVED_INTERNAL caller in the full "
            "per-language call-graph artifacts (not the bundle's truncated "
            "call_graph section). counts.runtime_hook_suppressed covers "
            "web-route/background-task/signal-receiver/property decorator "
            "conventions and Python dunder/protocol methods that a "
            "framework or the interpreter may invoke without any ordinary "
            "call edge. counts.polymorphic_suppressed covers declarations "
            "whose name is also declared in a file linked by a statically "
            "observed inherit/extends/implements edge (possible override or "
            "interface implementation; file-level ownership evidence only - "
            "see suppressions for the itemized reasons). "
            "Each finding carries its own confidence, reason, and "
            "evidence_category. suppressions is deterministically "
            "stratified by evidence_class (PVIZ-069) - a finer-grained, "
            "stable machine-readable tag such as test_framework_convention, "
            "runtime_hook, polymorphic, direct_qualified_call, "
            "python_factory_receiver, non_python_factory_receiver, "
            "pytest_fixture_receiver, python_parameter_receiver, "
            "python_container_receiver, or python_interprocedural_receiver - "
            "so a minority evidence category with only one or two real "
            "examples in this repo is never hidden behind alphabetically- "
            "earlier files of a common category; see "
            "suppressions_truncated for whether more examples exist "
            "beyond this bounded, diverse sample. Every observed "
            "declaration kind (func/class/method/var) is also represented "
            "whenever the bound allows (PVIZ-058), both in each module's "
            "own bounded sample (at most 5) and in this one. "
            "finding_type=unused_method "
            "(PVIZ-052) covers "
            "Python class methods (instance/static/class methods, "
            "properties, dunders) - a candidate class previously invisible "
            "to this detector; each carries owner_class so agents never "
            "need to infer class ownership from a bare method name, and "
            "identity is always the qualified 'Class.method' form so "
            "same-named methods on different classes in the same file are "
            "never conflated. Known limitation: methods on classes nested "
            "inside a function are not represented (classes_detailed is "
            "itself module-scope-only); cross-file instance-binding use (an "
            "imported class constructed and called in a different file than "
            "this one) is not resolved, only same-file bound-instance and "
            "call-graph-qualified use. Go findings are evaluated per package "
            "node but report the declaring member file and line in "
            "file/line, with the package node id in node; their "
            "test_relationship is that member file's own."
        ),
        "counts": totals,
        "top_candidates": bounded_candidates,
        "top_candidates_truncated": len(candidates) > len(bounded_candidates),
        "dead_module_candidates": bounded_dead_modules,
        "dead_module_candidates_truncated": len(dead_modules) > len(bounded_dead_modules),
        "unused_exports": bounded_unused_exports,
        "unused_exports_truncated": len(unused_exports) > len(bounded_unused_exports),
        "unused_exports_caveat": (
            "Exported functions and classes that nothing in the repository imports, calls or references. "
            "Not dead-code candidates and not in counts.unused_symbol_candidates: for an application "
            "they are usually removable, for a library they are its public API."
        ),
        "suppressions": bounded_suppression_samples,
        "suppressions_truncated": len(suppression_samples) > len(bounded_suppression_samples),
    }


def _duplicate_code_section(
    *,
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
    scan_root: Optional[Path],
    in_by_dst: Mapping[str, int],
    out_by_src: Mapping[str, int],
    zone_map: Mapping[str, str],
    population_out: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    report = analyze_duplicate_code(
        graph={"nodes": nodes, "edges": edges},
        scan_root=scan_root,
    )

    def _group_entry(g: CloneGroup) -> Dict[str, Any]:
        member_files = sorted({m.file_id for m in g.members})
        zones_touched = sorted({zone_map[f] for f in member_files if f in zone_map})
        hub_members = [
            f for f in member_files
            if _architectural_role(nodes.get(f) or {}, f, in_by_dst, out_by_src)
            in ("integration_hub", "foundational_dependency")
        ]
        return {
            "id": g.id,
            "category": g.category,
            "match": g.match,
            # Phase 5 item 2: 1.0 for an exact clone; for a near-miss, matching lines / lines of the larger region
            "similarity": g.score,
            "window_lines": g.window_lines,
            "severity": g.severity,
            "files": g.files,
            "preview": g.preview,
            "members": [
                {"file": m.file_id, "start_line": m.start_line, "end_line": m.end_line}
                for m in g.members
            ],
            "zones_touched": zones_touched,
            "crosses_subsystem_boundary": len(zones_touched) > 1,
            "touches_architectural_hub": bool(hub_members),
            "change_surface_hint": (
                f"{g.files} location(s) match this normalized snippet; if you "
                "change one, the others are a similarity-based lead worth "
                "inspecting - not a confirmed requirement to change them too."
            ),
        }

    dup_groups = [_group_entry(g) for g in report.groups]
    bounded_groups = dup_groups[:_MAX_DUP_GROUPS]
    if population_out is not None:
        population_out["duplicate_groups"] = dup_groups

    return {
        "basis": "normalized_window_clone_detection_v4_exact_and_near_miss (analyzer/duplicate_code.py:analyze_duplicate_code)",
        "caveat": (
            "Detects exact-after-normalization line windows (comments "
            "stripped, identifiers optionally normalized to a placeholder "
            "token) and near-miss clones (match=near_miss: two regions that "
            "agree except for a few changed, added or removed lines; "
            "similarity is the matching share of the larger region), not "
            "semantic equivalence. Two flagged regions may "
            "already have diverged in behavior or be intentionally parallel "
            "implementations (e.g. per-language adapters); treat each group "
            "as an investigation lead, not proof that a coordinated edit is "
            "required."
        ),
        "counts": report.summary,
        "files_with_clones": report.files_with_clones,
        "top_groups": bounded_groups,
        "top_groups_truncated": len(dup_groups) > len(bounded_groups),
    }


def build_code_quality(
    *,
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
    zones: Any,
    discovery_data: Any,
    scan_root: Optional[Path],
    call_graph_artifacts: Optional[Mapping[str, Any]] = None,
    method_ownership_artifacts: Optional[Mapping[str, Any]] = None,
    framework_facts_artifacts: Optional[Mapping[str, Any]] = None,
    population_out: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    """Ranked, bounded dead-code and duplicate-code findings for the bundle.

    `population_out` (Phase 5): when a dict is passed it is filled with the COMPLETE lists
    (`dead_code_candidates`, `dead_modules`, `unused_exports`, `duplicate_groups`); the returned section
    is unchanged by it.

    Both detectors run against the exact same nodes/edges the architecture
    section already computed from, so results stay consistent with hubs,
    zones, and entry points reported elsewhere in the bundle.
    """
    out_by_src, in_by_dst = edge_counts_from_edges(edges)
    discovery_roots = _discovery_root_file_ids(discovery_data)
    zone_map = _node_to_zone_map(zones)

    dead_code = _dead_code_section(
        nodes=nodes, edges=edges, zones=zones, discovery_data=discovery_data,
        scan_root=scan_root, in_by_dst=in_by_dst, out_by_src=out_by_src,
        zone_map=zone_map, discovery_roots=discovery_roots,
        call_graph_artifacts=call_graph_artifacts,
        method_ownership_artifacts=method_ownership_artifacts,
        framework_facts_artifacts=framework_facts_artifacts,
        population_out=population_out,
    )
    duplicate_code = _duplicate_code_section(
        nodes=nodes, edges=edges, scan_root=scan_root,
        in_by_dst=in_by_dst, out_by_src=out_by_src, zone_map=zone_map,
        population_out=population_out,
    )

    return {
        "summary": (
            "Dead/unused-code and duplicate-code candidates computed from the "
            "same canonical node/edge graph and discovery-manifest evidence as "
            "the architecture section. These are candidates with confidence "
            "and evidence, not confirmed defects - see each section's basis "
            "and caveat before acting on a finding."
        ),
        "dead_code": dead_code,
        "duplicate_code": duplicate_code,
    }
