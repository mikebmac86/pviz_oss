# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, List, Set, Tuple
from collections import Counter

from diagnostics.logging import log_event

from core.degradation import DegradationCollector, read_degradations_artifact, read_language_coverage
from core.language_engine_status import (
    apply_language_degradations,
    apply_runtime_status,
    build_language_engine_status,
    present_languages_from_discovery,
)

from analyzer.language_registry import (
    CANONICAL_LANGUAGES,
    CANONICAL_TO_PARSER_FAMILY,
    REGISTRY,
    canonicalize,
    classify_extension_canonical,
)

from .artifacts import find_artifact, find_optional_artifact, load_json, load_json_optional
from .builders_discovery import build_discovery
from .builders_folders import build_folders, compute_import_summary, merge_folder_indexes
from .builders_node_order import build_node_order
from .builders_nodes_edges import build_edges, build_nodes
from .builders_zones import build_zones
from .builders_architecture import build_architecture
from .builders_code_quality import build_code_quality
from .builders_call_graph import (
    build_call_graph,
    diagnostic_population_reference,
    encode_diagnostic_population,
)
from .builders_method_symbols import attach_extended_method_symbols, attach_framework_roles, attach_method_symbols
from .edge_evidence_keys import edge_evidence_reference
from .builders_framework import (
    ARTIFACT_PATHS as FRAMEWORK_ARTIFACT_PATHS,
    build_framework_section,
    collect_artifacts as collect_framework_artifacts,
    encode_population as encode_framework_population,
    framework_analysis_meta,
    framework_entry_rows,
    population_payload as framework_population_payload,
    population_reference as framework_population_reference,
)
from .summary import build_summary, node_is_test
from .utils import edge_counts_from_edges


def _infer_language_from_node(n: Mapping[str, Any], nid: str) -> Optional[str]:
    """Canonical language from the node's file suffix (or its id when it has
    no file field), per analyzer/language_registry. PVIZ-162 (PASS-54):
    replaces six per-language suffix tables; TS/JS are now inferred too."""
    f = n.get("file")
    path = f if isinstance(f, str) and f else nid
    return classify_extension_canonical(Path(str(path)).suffix)


def _norm_lang(s: str) -> str:
    """
    Normalize language aliases to stable canonical names via the language
    registry; unknown names pass through lowercased.
    """
    v = (s or "").strip().lower()
    if not v:
        return v
    return canonicalize(v) or v


def _code_extensions_for_language(lang: str) -> Set[str]:
    """Registry extensions of every language sharing `lang`'s parser family
    (a TypeScript bundle also counts .js/.jsx/.mjs/.cjs)."""
    canonical = canonicalize(lang)
    if canonical is None:
        return set()
    parser_family = CANONICAL_TO_PARSER_FAMILY[canonical]
    return {
        ext
        for spec in REGISTRY
        if spec.parser_family == parser_family
        for ext in spec.extensions
    }


def _strip_folder_file_language_facts(
    folders: Any,
) -> Tuple[Any, int]:
    """
    Return a navigation-only folder payload for the default bundle.

    Folder records duplicate canonical node language_facts in the final export.
    Keep folder/file hierarchy and all non-language-facts navigation, metric, and
    import fields, but omit that second per-file semantic payload by default.

    The raw merged FolderIndex remains available through the existing
    include_folder_index_payload path for internal/debug enrichment use.
    """
    if not isinstance(folders, Mapping):
        return folders, 0

    files = folders.get("files")
    if not isinstance(files, Mapping):
        return dict(folders), 0

    sanitized: Dict[str, Any] = dict(folders)
    sanitized_files: Dict[str, Any] = {}
    stripped_count = 0

    for file_id, record in files.items():
        if not isinstance(record, Mapping):
            sanitized_files[str(file_id)] = record
            continue

        clean_record = dict(record)
        if "language_facts" in clean_record:
            clean_record.pop("language_facts", None)
            stripped_count += 1

        sanitized_files[str(file_id)] = clean_record

    sanitized["files"] = sanitized_files
    return sanitized, stripped_count


# Top-level bundle sections an export/pipeline degradation record can name in
# affected_outputs (first dotted segment, e.g. "meta.language_analysis").
_BUNDLE_SECTION_NAMES = frozenset({
    "schema_version", "guide", "meta", "nodes", "edges", "zones", "zones_artifact",
    "folders", "folder_index", "node_order", "summary", "architecture",
    "code_quality", "call_graph", "indexes", "discovery", "discovery_manifest",
    "import_summary", "shared_configuration", "dependency_map",
})


# PVIZ-196 (PASS-79): file-graph edge kinds whose dst is an external, non-node
# target (never a key of `nodes`), with the dst spelling each one emits.
# Published as guide.schema_reference.external_edge_targets next to the
# per-bundle observed counts; an observed non-node kind missing here is
# listed there with an "undocumented" description rather than hidden.
EXTERNAL_TARGET_EDGE_KINDS: Dict[str, str] = {
    "java:annotation": (
        "annotation type name: fully qualified when the Java parser resolved it "
        "(java.lang.Override, sentinel.Scheduled), else as written; no label/reason."
    ),
    "java:extends:external": (
        "unresolved superclass name (qualified when known, else as written); "
        "label = the same name; reason java_extends_unresolved."
    ),
    "java:implements:external": (
        "unresolved interface name (qualified when known, else as written); "
        "label = the same name; reason java_implements_unresolved."
    ),
    "java:module:requires": "module-info `requires` target module name.",
    "java:module:exports": "module-info `exports` package name.",
    "java:module:opens": "module-info `opens` package name.",
    "java:module:uses": "module-info `uses` service type name.",
    "java:module:provides": "module-info `provides` service type name.",
    "kotlin:supertype:external": (
        "unresolved supertype spelling as written (StoreA, Base); label = the same "
        "spelling; reason kotlin_supertype_unresolved."
    ),
    "rust:impl:trait:external": (
        "'ext::<trait path>' for an implemented trait not resolved to an internal "
        "declaration (std/prelude, extern crate, macro-provided or otherwise "
        "unresolved path; an ambiguous internal match gets no edge at all); "
        "label = the trait path; reason rust_impl_trait_unresolved."
    ),
    "rust:trait:supertrait:external": (
        "'ext::<bound path>' for a supertrait bound not proven internal; label = "
        "the bound path; reason rust_supertrait_unresolved."
    ),
    "rust:derive": "'derive::<macro name>' (e.g. derive::Clone).",
    "rust:use:external_raw": "'ext::<use spec>'; only when external Rust use edges are enabled (off by default).",
    "rust:mod:declares": "'sym::mod::<name>'; only with the opt-in rust_edges_mod_decls setting.",
    "rust:attribute": "'attr::<attribute text>'; only with the opt-in rust_edges_attributes setting.",
    "ruby:require:external": "'ext::<require spec>'; only with the opt-in ruby_include_external_edges setting.",
}
EXTERNAL_TARGET_EDGE_KIND_PREFIXES: Dict[str, str] = {
    "rust:use:": (
        "'ext::<resolved spec>' (rust:use:<external|std|...>); only when external "
        "Rust use edges are enabled (off by default)."
    ),
    "java:import:": (
        "imported type/package spec as written (java:import:<external|...>, "
        "java:import:external_raw); only when external Java import edges are "
        "enabled (off by default). java:import:internal is a node-to-node edge."
    ),
    "go:import:": (
        "import path (go:import:<unresolved|...>); only when external Go import "
        "edges are enabled (off by default). go:import:internal is a "
        "node-to-node edge."
    ),
}


def external_target_kind_description(kind: str) -> Optional[str]:
    """PVIZ-196: documented dst spelling of an external-target edge kind,
    else None."""
    if kind in EXTERNAL_TARGET_EDGE_KINDS:
        return EXTERNAL_TARGET_EDGE_KINDS[kind]
    if kind.endswith(":internal"):
        return None
    for prefix, text in EXTERNAL_TARGET_EDGE_KIND_PREFIXES.items():
        if kind.startswith(prefix):
            return text
    return None


def _section_degradation(
    degradations: List[Dict[str, Any]], available_sections: List[str],
) -> Dict[str, List[str]]:
    """PVIZ-053: split the bundle sections named by degradation records into
    those still present (placeholder/partial payload) and those omitted."""
    named: Set[str] = set()
    for rec in degradations:
        for out in rec.get("affected_outputs") or ():
            head = str(out).split(".", 1)[0]
            if head in _BUNDLE_SECTION_NAMES:
                named.add(head)
    present = set(available_sections)
    return {
        "present_degraded": sorted(named & present),
        "omitted_degraded": sorted(named - present),
    }


def _build_bundle_guide(
    *,
    output_path: Path,
    schema_version: str,
    repo_name: Optional[str],
    mode: str,
    languages: List[str],
    nodes: Mapping[str, Any],
    edges: List[Dict[str, Any]],
    available_sections: List[str],
    section_degradation: Optional[Mapping[str, List[str]]] = None,
) -> Dict[str, Any]:
    """
    Build the front-of-bundle operating guide used by mounted-bundle agents.

    This is intentionally richer than a minimal schema hint. The guide is read
    before targeted retrieval so an agent does not need to rediscover node IDs,
    edge direction, query patterns, evidence semantics, or source-verification
    boundaries on every repository.
    """
    edge_kind_counts: Counter[str] = Counter()
    observed_edge_fields: Set[str] = set()
    # PVIZ-196: edges whose dst is not a node key, per kind
    external_target_counts: Counter[str] = Counter()

    for edge in edges:
        if not isinstance(edge, Mapping):
            continue
        kind = edge.get("kind")
        if isinstance(kind, str) and kind:
            edge_kind_counts[kind] += 1
            dst = edge.get("dst")
            if isinstance(dst, str) and dst not in nodes:
                external_target_counts[kind] += 1
        observed_edge_fields.update(str(key) for key in edge.keys())

    canonical_edge_fields = ["src", "dst", "kind"]
    observed_optional_edge_fields = sorted(
        field for field in observed_edge_fields if field not in canonical_edge_fields
    )

    section_reference: Dict[str, str] = {
        "schema_version": "Version identifier for this exported bundle schema.",
        "guide": "Agent operating guide: orientation, retrieval patterns, interpretation rules, and static-analysis limits.",
        "meta": "Bundle generation metadata, repository information, language coverage, compact metrics, the analysis_health/pipeline_degradations degradation contract, and meta.language_analysis (per-language analyzer engine/fidelity status) - check this before treating absence of a finding (zones/architecture/code_quality/etc.) as authoritative, especially for non-Python languages.",
        "nodes": "Canonical node map keyed by repo-relative node ID. Look up a node by using the exact key; node records may not repeat their own ID.",
        "edges": "Canonical structural relationship records. Read direction using src = consumer/importer and dst = provider/dependency.",
        "zones": "Optional package or architectural grouping data.",
        "zones_artifact": "Optional raw zones artifact retained for context or debugging.",
        "folders": "Optional navigation-oriented folder and file hierarchy.",
        "folder_index": "Optional raw merged folder-index payload for debugging or enrichment.",
        "node_order": "Optional deterministic node ordering or reachability-oriented ordering.",
        "summary": "Repository-level aggregate analysis and counts.",
        "architecture": "Precomputed architectural roles: hubs, categorized entry points (with evidence/confidence), cycles, cluster boundaries, nodes with no observed static edges, and static test-reference adjacency (NOT coverage) - ranked, bounded, and labeled with their evidentiary basis so they can be read directly instead of recomputed from edges. Also per-directory coupling (afferent / efferent files, instability) and, when the repository has a .pviz/rules.yml, its declared architecture rules and their violations.",
        "code_quality": "Dead/unused-code and duplicate-code candidates: ranked, bounded cleanup leads with confidence, reason, evidence_category, test/entry-point relationship, and architectural-role/zone correlation - candidates with evidence, not confirmed defects. A finding is never proof of deadness: it may be suppressed by call-graph/runtime-hook/polymorphic-use evidence (see code_quality.dead_code.counts.*_suppressed and .suppressions). See code_quality.dead_code.caveat and code_quality.duplicate_code.caveat before acting.",
        "call_graph": "Function/method-level call graph (SEPARATE from the file-level `edges` section). call_graph.edges are RESOLVED_INTERNAL-only, caller/callee function identity. call_graph.diagnostics carries small capped samples of UNRESOLVED/AMBIGUOUS/EXTERNAL calls so static-resolution limits stay visible. call_graph.metrics gives resolution rate, coverage and decided share for production code, test code and both, per language, plus what changes how to read them (test share, per-language confidence bands, candidate-only sites, per-language counting notes, degraded languages) -- read it before quoting any rate. See guide.call_graph_notes for interpretation and per-language coverage.",
        "framework": "Framework semantics (framework_facts@v1): detected frameworks per scope, framework registrations (route handlers, runtime entries, lifecycle hooks, providers, ...) bound to exact call-graph identities with EXACT/AMBIGUOUS/UNRESOLVED/EXTERNAL status, EXACT relations, and bounded diagnostics; the complete population is the <bundle stem>.framework_facts.json sidecar (framework.population). SEPARATE from `edges` and call_graph.edges: framework wiring is never a call or a file dependency. See guide.framework_notes.",
        "indexes": "Optional language-specific auxiliary indexes.",
        "discovery": "Optional discovery and eligibility summary.",
        "discovery_manifest": "Optional raw discovery manifest retained for context or debugging.",
        "import_summary": "Optional aggregate internal, external, standard-library, and third-party import information.",
        "shared_configuration": "Optional. Environment variables read by two or more files, with their readers (every language; reads with a literal name). A shared setting is not a dependency: these rows are not in `edges` and do not count in cycles, hubs or blast radius.",
        "dependency_map": "Optional. Third-party packages declared by the repository's manifests (per ecosystem and manifest scope), with the version its lock file pins. Read from files only; not an SBOM, not in `edges`, and no code is fetched or run.",
    }

    present_section_reference = {
        section: section_reference[section]
        for section in available_sections
        if section in section_reference
    }

    return {
        "orientation": {
            "bundle_path": str(output_path.resolve()),
            "schema_version": schema_version,
            "repository_name": repo_name,
            "analysis_mode": mode,
            "languages": languages,
            "node_count": len(nodes),
            "edge_count": len(edges),
            "node_container": (
                "nodes is a mapping keyed by canonical node ID. "
                "Use the exact mapping key for lookups; do not assume every node record has an id field."
            ),
            "node_id_format": "repo-relative POSIX file or module path",
            "edge_direction": {
                "src": "consumer/importer: the node that depends on another node",
                "dst": (
                    "provider/dependency: the node being depended on -- or, for the "
                    "external-target edge kinds in schema_reference.external_edge_targets, "
                    "an external symbol that is not a node"
                ),
            },
            "available_top_level_sections": available_sections,
            # PVIZ-053 (PASS-47): top-level sections named by a
            # meta.pipeline_degradations record - present ones may hold an
            # error/empty placeholder, omitted ones are absent from this bundle.
            "section_degradation": {
                "present_degraded": list((section_degradation or {}).get("present_degraded") or []),
                "omitted_degraded": list((section_degradation or {}).get("omitted_degraded") or []),
            },
            "observed_edge_kinds": dict(sorted(edge_kind_counts.items())),
            "observed_edge_fields": {
                "canonical": canonical_edge_fields,
                "optional_when_present": observed_optional_edge_fields,
            },
            "recommended_first_reads": [
                "meta.analysis_health and meta.pipeline_degradations - check BEFORE trusting any absence of findings elsewhere in this bundle",
                "meta.language_analysis - per-language engine/fidelity status; check BEFORE trusting an absence of symbols/relationships/findings in any non-Python language",
                "guide.orientation",
                "guide.retrieval_playbook",
                "guide.query_capabilities for the full slicer command catalog",
                "architecture",
                "code_quality.dead_code.counts and code_quality.duplicate_code.counts",
                "summary",
                "meta",
                "import_summary when present",
            ],
        },
        "purpose": (
            "This bundle is a static structural analysis of an analyzed repository. "
            "Use it to locate files/modules, inspect represented dependencies, summarize structure, "
            "prioritize impact candidates, and identify cases that require source verification."
        ),
        "retrieval_playbook": {
            "find_node": {
                "method": "Look up the exact repo-relative POSIX node ID as a key in nodes.",
                "note": "Do not substitute absolute paths, Windows separators, or guessed module names.",
            },
            "inspect_node": {
                "method": "Read the selected node record, especially language, parse status when present, dependencies_count, importers_count, and language_facts only when task-specific detail is needed.",
            },
            "direct_dependencies": {
                "query": "Select edges where src equals the target node ID.",
                "meaning": "Direct represented dependencies of the target node.",
            },
            "direct_consumers": {
                "query": "Select edges where dst equals the target node ID.",
                "meaning": "Direct represented consumers/importers of the target node.",
            },
            "folder_impact": {
                "query": "Filter edges where src or dst begins with the repo-relative folder prefix, then separate incoming and outgoing relationships.",
                "meaning": "Structural coupling within, into, and out of a folder.",
            },
            "edge_explanation": {
                "query": "Inspect kind plus evidence, scope, structural, heuristic, and metadata fields when present.",
                "meaning": "Use recorded provenance before claiming why a relationship exists or how certain it is.",
            },
            "test_scope": {
                "query": "Filter by scope metadata when present and distinguish test-only from production-relevant relationships.",
                "meaning": "Do not generalize test-only relationships to production behavior.",
            },
            "efficient_expansion": {
                "method": "Start from an exact target node or folder, retrieve direct edges, then expand one hop at a time only as the task requires.",
                "note": "Avoid broad full-graph scans unless the task is explicitly repository-wide or architectural.",
            },
            "change_surface_deep_dive": {
                "method": (
                    "For 'what should I inspect/modify/test/be careful about if I change "
                    "file X' questions that need more than one hop, do not hand-write a "
                    "graph-walking script against this JSON. Run the bundled slicer CLI: "
                    "python3 /workspace/pviz/tooling/backend/slicer/pviz_slice.py "
                    "<this bundle path> blast-radius --target <file-or-node-id> "
                    "--direction both --depth 2. Also check code_quality.duplicate_code.top_groups "
                    "for members referencing the target file - a near/exact duplicate "
                    "elsewhere is a change-surface lead the dependency graph alone misses."
                ),
                "meaning": (
                    "Returns a bounded, parameterized multi-hop BFS impact slice from "
                    "the target: reachable nodes/edges by depth layer, touched "
                    "directories/SCCs, and which edges connect them - the direct answer "
                    "to 'what is this file's change surface', precomputed instead of "
                    "re-derived. This is materially more than "
                    "summary.change_risk.high_risk_modules[].direct_fan_in, which is "
                    "only a 1-hop static import count; see guide.query_capabilities "
                    "entry 'blast-radius' for the full distinction."
                ),
                "see_also": "guide.query_capabilities for the full slicer command catalog.",
                "usage": "python3 /workspace/pviz/tooling/backend/slicer/pviz_slice.py <bundle.json> <command> --help",
            },
        },
        "query_capabilities": {
            "about": (
                "Full catalog of the bundled slicer CLI's query/slice commands. "
                "Every command listed here is real, implemented, and tested; this "
                "list is a superset check target - it must stay in sync with "
                "backend/slicer/pviz_slice.py's COMMAND_HANDLERS table. None of "
                "these commands are hidden or deprecated; all are agent-facing. "
                "Run: python3 /workspace/pviz/tooling/backend/slicer/pviz_slice.py "
                "<bundle.json> <command> --help for the exact CLI flags of each."
            ),
            # PVIZ-210 (PASS-80)
            "output_location": (
                "-o PATH writes exactly PATH (relative to the CWD). Without -o the slice "
                "is written independently of the CWD to $PVIZ_SLICE_DIR (default "
                "~/.cache/pviz/slices)/<bundle-dir-name>-<sha1(abs bundle dir)[:8]>/"
                "<bundle-stem>__<command>.json; the absolute path written is always "
                "printed as 'Wrote <path>'."
            ),
            # PVIZ-198 (PASS-80), PVIZ-232 (PASS-88)
            "truncation": (
                "Every bounded result surface in a slice carries <key>_total "
                "(items before the cut) and <key>_truncated beside it: top-N "
                "ranked count dicts, top-N row lists (largest_*, top_*, "
                "most_touched_*, exact_roots, ...), per-row reason dicts "
                "(reasons_total/reasons_truncated) and lists bounded by "
                "--max-rows/--max-edges (rows_total/rows_truncated, "
                "*_edges_total/_truncated in result.summary). Maps whose values "
                "are all rankings (hub-summary node_hubs/directory_hubs/"
                "language_hubs/reason_hubs, scc-graph previews) keep their "
                "markers in a sibling '<map>_bounds' dict."
            ),
            "commands": [
                {
                    "command": "directory-structure",
                    "purpose": "Lightweight repository directory hierarchy (tree of folders/files, bounded).",
                    "use_when": "You need a navigable folder/file tree overview rather than a flat list.",
                    "target_type": "none (whole repository; --min-nodes/--max-depth bound the output)",
                    "major_output": "Nested directory tree with per-node file/subtree counts.",
                    "related_commands": ["directory-metrics"],
                },
                {
                    "command": "directory-metrics",
                    "purpose": "Flat directory-level code mass/composition table (LOC/SLOC/file counts per directory).",
                    "use_when": "You want to rank directories by code mass instead of walking the tree.",
                    "target_type": "none (whole repository; --min-nodes/--max-depth bound the output)",
                    "major_output": "Flat list of directories with size/composition metrics.",
                    "related_commands": ["directory-structure"],
                },
                {
                    "command": "node-list",
                    "purpose": "Flat file/module inventory with shallow language/fact indicators.",
                    "use_when": "You need a searchable row-per-file table without full language_facts payloads.",
                    "target_type": "none (whole repository)",
                    "major_output": "One row per node: language, size, shallow fact indicators.",
                    "related_commands": ["node-summary", "symbol-list"],
                },
                {
                    "command": "node-summary",
                    "purpose": "Aggregate file/module composition summary (sizes, languages, semantic-payload coverage) without inspecting edges.",
                    "use_when": "You want repo-wide composition stats, not a per-file listing.",
                    "target_type": "none (whole repository)",
                    "major_output": "Aggregate counts/distributions over nodes only.",
                    "related_commands": ["node-list"],
                },
                {
                    "command": "edge-list",
                    "purpose": "Exhaustive edge slice - every edge in compact indexed form.",
                    "use_when": "You need the full edge set for custom downstream analysis the other slices don't cover.",
                    "target_type": "none (whole graph)",
                    "major_output": "Indexed src/dst/kind rows for every edge; --evidence adds edge_evidence rows (src, dst, kind, evidence, observation evidence) for every edge carrying evidence (PVIZ-253; keys in guide.schema_reference.edge_evidence_keys). Its `cycles` block gives the analyzer's own cycle membership and the links that do not count toward a cycle (test-only or non-structural), so cycles can be drawn without being recomputed.",
                    "related_commands": ["edge-summary", "blast-radius"],
                },
                {
                    "command": "edge-summary",
                    "purpose": "Lightweight aggregate summary of edge composition and structure (kind counts, self-edges, malformed-edge counts).",
                    "use_when": "You want an overview of relationship types before deciding whether a deeper slice is needed.",
                    "target_type": "none (whole graph)",
                    "major_output": "Counts by edge kind plus structural anomaly counts.",
                    "related_commands": ["edge-list"],
                },
                {
                    "command": "scc-summary",
                    "purpose": "Lightweight aggregate summary of strongly connected components (cycles).",
                    "use_when": "You want a quick cycle-health overview before pulling exact membership.",
                    "target_type": "none (whole graph)",
                    "major_output": "Counts/sizes of nontrivial SCCs.",
                    "related_commands": ["scc-list", "scc-graph"],
                },
                {
                    "command": "scc-list",
                    "purpose": "Exhaustive strongly-connected-component membership (nontrivial SCCs only).",
                    "use_when": "You need the exact node membership of every cycle, not just counts.",
                    "target_type": "none (whole graph)",
                    "major_output": "Every nontrivial SCC with its member node IDs.",
                    "related_commands": ["scc-summary", "scc-graph"],
                },
                {
                    "command": "hub-summary",
                    "purpose": "Objective incoming/outgoing dependency concentration aggregation (count-based only; no 'important'/'risky' labels).",
                    "use_when": "You want to find highly-connected nodes by raw in/out/total degree, broken down by directory, reason, language, and framework role.",
                    "target_type": "none (whole graph)",
                    "major_output": "Multi-axis hub rankings (by incoming/outgoing/total edges, by directory, by reason, by language).",
                    "important_distinctions": "architecture.hubs is a bounded top-N list with role labels (hub/foundational/aggregator) derived from the same raw degree; hub-summary is the unlabeled, multi-axis navigation layer behind it - use hub-summary when architecture.hubs' fixed top-N and role buckets aren't enough.",
                    "related_commands": ["entry-candidates", "blast-radius"],
                },
                {
                    "command": "scc-graph",
                    "purpose": "Consolidated SCC DAG: collapses nontrivial SCCs into components and reports edges between components plus their in/out/internal edges.",
                    "use_when": "You want to see how cycles relate to each other and to the rest of the graph structurally, not just which nodes are in which cycle.",
                    "target_type": "none (whole graph)",
                    "major_output": "Component graph of SCCs with cross-component and internal edges.",
                    "related_commands": ["scc-summary", "scc-list"],
                },
                {
                    "command": "blast-radius",
                    "purpose": "Parameterized multi-hop BFS impact slice from one target node: reachable nodes/edges by depth layer, touched directories/SCCs.",
                    "use_when": "You need 'what should I inspect/modify/test/be careful about if I change file X' and the answer requires more than one hop.",
                    "target_type": "single node/file, required (--target; accepts exact node ID, exact file path, or unique path suffix)",
                    "major_output": "Depth-layered reachable nodes, the edges connecting them, and touched-directory/SCC/language aggregates.",
                    "important_distinctions": "NOT the same concept as summary.change_risk.high_risk_modules[].direct_fan_in. That bundle field is a cheap 1-hop static-import fan-in count used only for a risk-score heuristic. This command is the real, parameterized, multi-hop (--depth, --direction, --max-nodes, --max-edges) BFS impact analysis. Relying on direct_fan_in alone will understate true blast radius beyond 1 hop.",
                    "related_commands": ["hub-summary", "entry-candidates", "symbol-detail", "framework-path"],
                    "framework_overlay": "--overlay framework (FW-29) adds a separate framework_overlay block: EXACT framework relations / cross-runtime joins whose endpoints lie in the reached files, registrations in the reach and framework endpoints outside it. The file-graph result (layers, edges, summary, aggregates) is identical to the plain command.",
                },
                {
                    "command": "entry-candidates",
                    "purpose": "Exact graph roots (zero incoming internal edges) plus low-incoming/high-outgoing structural candidates.",
                    "use_when": "You want topology-only entry-point candidates derived purely from degree, without discovery-manifest evidence.",
                    "target_type": "none (whole graph; --low-incoming-max/--high-outgoing-min tune the heuristic)",
                    "major_output": "Exact roots list plus a separate structural-candidate list.",
                    "important_distinctions": "architecture.entry_points is the richer, evidence-based version of this (uses discovery-manifest/config evidence with confidence_basis per entry); entry-candidates is the weaker but fully deterministic degree-only fallback - use it when you need topology-only roots independent of discovery evidence.",
                    "related_commands": ["hub-summary"],
                },
                {
                    "command": "test-summary",
                    "purpose": "Objective aggregate summary of test-to-production static dependency touchpoints. Does not infer coverage or test intent.",
                    "use_when": "You want an overview of which production files are/aren't statically referenced by tests.",
                    "target_type": "none (whole graph)",
                    "major_output": "Aggregate test-touchpoint counts, including an untouched-production-directory list.",
                    "related_commands": ["test-list"],
                    "important_distinctions": "Test files are classified by path markers anchored at a path-segment boundary (PVIZ-230): a repository-root tests/ or spec/ directory counts exactly like a nested app/tests/; lookalikes such as contests/ or latest/ do not.",
                },
                {
                    "command": "test-list",
                    "purpose": "Exhaustive indexed test-to-dependency edge list (which tests statically reference which modules). Does not infer coverage.",
                    "use_when": "You need the exact list of test-to-production static edges, not just aggregate counts.",
                    "target_type": "none (whole graph)",
                    "major_output": "Indexed rows: test file -> dependency file -> reason.",
                    "related_commands": ["test-summary"],
                },
                {
                    "command": "language-facts",
                    "purpose": "Full language_facts payload extraction from bundle nodes.",
                    "use_when": "A task needs the raw language-specific semantic payload (declarations, Rails roles, etc.) for nodes, not just a summary.",
                    "target_type": "none (whole repository; --include-empty controls nodes without language_facts)",
                    "major_output": "Per-node full language_facts payloads.",
                    "related_commands": ["language-facts-summary", "symbol-list"],
                },
                {
                    "command": "language-facts-summary",
                    "purpose": "Aggregate summary of language_facts coverage and semantic-payload composition, without embedding full payloads.",
                    "use_when": "You want a cheap overview of language-facts coverage before pulling full payloads via language-facts.",
                    "target_type": "none (whole repository)",
                    "major_output": "Coverage counts and semantic-payload-shape aggregates.",
                    "related_commands": ["language-facts"],
                },
                {
                    "command": "symbol-list",
                    "purpose": "Flat language-neutral symbol inventory: declarations, methods/functions, exports, constants, globals.",
                    "use_when": "You want a searchable symbol table, optionally filtered by language/kind/framework-role.",
                    "target_type": "none required; optional --language/--kind/--framework-role filters",
                    "major_output": "Flat rows of symbol name, kind, declaring node, language, framework role.",
                    "related_commands": ["symbol-detail", "language-facts"],
                },
                {
                    "command": "symbol-detail",
                    "purpose": "Given a symbol name, return matching symbol rows, declaring/containing nodes, immediate graph neighbors, and matching function-level call_graph edges.",
                    "use_when": "You need a deep-dive on one named function/class/symbol rather than a file-level target, including who calls it or what it calls (see guide.call_graph_notes).",
                    "target_type": "single symbol name, required (--symbol; --match exact/suffix/contains)",
                    "major_output": "Matched symbol rows, their declaring nodes' immediate incoming/outgoing edges, and call_graph_edges (RESOLVED_INTERNAL caller/callee function-level matches).",
                    "related_commands": ["symbol-list", "blast-radius", "call-diagnostics"],
                    "matching": (
                        "Rows and call_graph edges share one rule (PVIZ-202): full id, qualified "
                        "name after '<file>#', or -- unqualified queries only -- the trailing member "
                        "leaf ('Flush' finds '<file>#Base.Flush'). call_graph_edges[].match_basis and "
                        "result.match_resolution show whether the query reached one identity or a "
                        "name-level union; qualify the query ('Base.Flush') to isolate one."
                    ),
                },
                {
                    "command": "snapshot-diff",
                    "purpose": "Structural diff between a baseline bundle and the current bundle: nodes/edges added, removed, and common.",
                    "use_when": "You want to know what changed structurally between two analysis runs (e.g. before/after a refactor).",
                    "target_type": "a baseline bundle path, required (--baseline; e.g. /workspace/pviz/bundles/snapshots/*.json)",
                    "major_output": "Added/removed/common node and edge sets, keyed by (src, dst, kind) for edges.",
                    "related_commands": [],
                },
                {
                    "command": "call-diagnostics",
                    "purpose": "Query call-site diagnostics: why calls are UNRESOLVED/AMBIGUOUS, which external API an EXTERNAL call hits (external_symbol/external_source), interface dispatch owners (dispatch_owner) and POSSIBLE callees (possible_callee_symbols); RESOLVED_INTERNAL edges on request.",
                    "use_when": "You need to know why a call is not a resolved edge, what external symbol it reaches, or which targets a dynamic-dispatch site may reach, without parsing call_graph.diagnostics by hand.",
                    "target_type": "none (filters: --language, --status UNRESOLVED|AMBIGUOUS|EXTERNAL|RESOLVED_INTERNAL|all, --reason, --symbol with --match; --identity-only; --max-rows; --diagnostics-source auto|bundle|sidecar)",
                    "major_output": "Filtered rows with match_basis, by_status/by_language/by_reason counts, bundle_coverage (rows_source bundle, rows_complete, bundle rows vs call-site totals) and rows_total/rows_truncated.",
                    "related_commands": ["symbol-detail", "framework-diagnostics"],
                    "important_distinctions": (
                        "UNRESOLVED/AMBIGUOUS/EXTERNAL rows are EVERY call site: the bundle lists them all "
                        "(call_graph.diagnostics.rows_complete); "
                        "callee_name matches only as 'spelling' -- an unresolved call spelled 'Flush' is "
                        "not proven to call any symbol named Flush."
                    ),
                },
                {
                    "command": "framework-summary",
                    "purpose": "Framework detections per scope (EXACT: manifest dependency + import; AMBIGUOUS: one of them) and registration/relation/diagnostic counts per framework, kind and status.",
                    "use_when": "You need to know which frameworks a repository (or a sub-project scope) uses and how much framework wiring PViz resolved before reading inventories.",
                    "target_type": "none (filters: --framework, --language)",
                    "major_output": "detections, per-framework coverage, registrations_by_kind/status.",
                    "related_commands": ["framework-inventory", "framework-diagnostics"],
                },
                {
                    "command": "framework-inventory",
                    "purpose": "Inventory of framework registrations of one kind (routes, entries, lifecycle, providers, events, scheduled, commands, rpc, ...) with exact target ids, route method/path/join keys and status.",
                    "use_when": "You need the route table, the runtime entry points or the registered hooks of a framework, each bound to the exact symbol id call_graph/symbol-detail use.",
                    "target_type": "none (filters: --kind, --framework, --language, --status, --symbol; --max-rows)",
                    "major_output": "Ranked rows (EXACT first) with rows_total/rows_truncated; rows_source bundle.",
                    "related_commands": ["framework-summary", "symbol-detail"],
                    "important_distinctions": "Framework registrations are not calls: a route handler is reached by the router, so it has no call_graph caller. Only EXACT rows bind a target id; AMBIGUOUS rows list candidates, UNRESOLVED rows carry raw text + reason.",
                },
                {
                    "command": "framework-diagnostics",
                    "purpose": "Non-EXACT framework rows: AMBIGUOUS/UNRESOLVED/EXTERNAL registrations, registrar_unproven shapes (a decorator/DSL call whose registrar identity is not proven) and vendored framework copies.",
                    "use_when": "You need to know why a framework construct gives no liveness/inventory credit, or to audit look-alike registrations that were deliberately not trusted.",
                    "target_type": "none (filters: --framework, --language, --status, --reason; --max-rows)",
                    "major_output": "Filtered rows with by_reason/by_status counts; rows_source bundle.",
                    "related_commands": ["framework-inventory", "call-diagnostics"],
                },
                {
                    "command": "framework-detail",
                    "purpose": "One registration, route or symbol in detail (FW-29): registration row, registrar and site, scope chain, middleware chain in order, DI dependencies of the handler's owner with their resolution status, lifecycle hooks, framework relations in/out, declarations (entities, components), site diagnostics, incoming cross-runtime calls.",
                    "use_when": "You know a route ('GET /users/{id}'), registration id (fw:...) or handler symbol and need everything the framework wires around it.",
                    "target_type": "--target <registration id | 'METHOD /path' | '/path' | symbol> (--match exact/suffix/contains)",
                    "major_output": "registrations[] blocks (registration, handler, di_dependencies, lifecycle_hooks, relations, declarations, incoming_runtime_calls, site_diagnostics) and symbols[] for symbols without a registration; bounded with *_total/*_truncated.",
                    "related_commands": ["framework-path", "framework-inventory", "symbol-detail"],
                },
                {
                    "command": "framework-path",
                    "purpose": "Application path (FW-29): entry -> registration -> handler -> bounded reach over call_graph edges plus framework hops (CROSS_RUNTIME_CALL, EVENT_PUBLISHES, COMPONENT_USES; AMBIGUOUS possible_call hops labeled) -> dependencies (persistence entities by generated_binding / orm_access / entity_member, RPC methods served, outgoing runtime calls, events published, ECS access, external calls, incomplete call sites) -> affected tests.",
                    "use_when": "You need to know what a route / RPC / command / scheduled job runs, which entities and remote services it touches, and which tests exercise it.",
                    "target_type": "--target <registration id | 'METHOD /path' | '/path' | entry or handler symbol>; --depth, --test-depth, --max-nodes, --max-paths, --max-rows",
                    "major_output": "paths[]: entry (runtime_entry | framework_dispatch | registered_entry | language_entry PARTIAL | registering_body UNRESOLVED), registration, handler, path_status, reach.nodes (hop, status), dependencies, affected_tests (tests / test_import_bindings at handler scope, reach_tests for the downstream reach, file_level_test_importers, tests_with_unproven_call_sites); test_visibility per language.",
                    "related_commands": ["framework-detail", "affected-tests", "blast-radius"],
                    "important_distinctions": "Framework hops are never calls. AMBIGUOUS registrations give `possible` paths over their candidates; UNRESOLVED ones end at the handler with raw + reason. reach is a lower bound when call_graph.edges is truncated (warning).",
                },
                {
                    "command": "affected-tests",
                    "purpose": "Tests reaching a changed symbol, registration or file (FW-29): reverse call graph + reverse framework hops (REGISTERS, CROSS_RUNTIME_CALL from test clients, EVENT_PUBLISHES, GENERATED_BINDING / ORM_ACCESS, MIDDLEWARE_*) + exact import bindings of test files, each test with its hop chain and basis (call_graph | framework_relation | possible).",
                    "use_when": "You are about to change a handler, service, entity or middleware and need the tests to run or update.",
                    "target_type": "--symbol <symbol | registration id | route> and/or --file <repo-relative file>",
                    "major_output": "tests, test_import_bindings, test_files, file_level_test_importers (file import, symbol unproven), tests_with_unproven_call_sites, test_visibility per language.",
                    "related_commands": ["framework-path", "test-list"],
                    "important_distinctions": "A test is a symbol in a test path (shared slicer classifier: test directories, Go *_test.go, pytest test_*.py / *_test.py, __tests__/). Java test sources are analyzed by default (guide.framework_notes.test_sources), so Java tests appear and can be mapped.",
                },
                {
                    "command": "dead-code",
                    "purpose": "Unused-symbol candidates, dead-module candidates (with their basis: unreachable from every entry, or an island reached only by other dead files) and unused exports, each with the analyzer's confidence and reason.",
                    "use_when": "You are looking for code to remove, or need every candidate rather than the first rows of code_quality.dead_code.",
                    "target_type": "none (filters: --finding-type, --min-confidence, --path-prefix, --include-tests; --max-rows; --source auto|bundle|sidecar)",
                    "major_output": "rows (most confident first) with rows_matched/rows_truncated, counts by finding type, confidence band and evidence category, coverage (rows_source bundle_lists, rows_complete).",
                    "related_commands": ["duplicates", "symbol-detail", "call-diagnostics"],
                    "important_distinctions": "Candidates, not proof: a symbol reached only by reflection, a framework or an unresolved call can be listed. The rows are EVERY candidate: the bundle's code_quality lists are complete.",
                },
                {
                    "command": "duplicates",
                    "purpose": "Duplicate-code groups: exact after normalisation (exact_normalized) and near-miss (near_miss, with a similarity), each with its members' files and line ranges.",
                    "use_when": "You are looking for code to consolidate, or need every group rather than the first rows of code_quality.duplicate_code.",
                    "target_type": "none (filters: --match, --min-lines, --min-similarity, --path-prefix, --cross-zone-only; --max-rows; --source auto|bundle|sidecar)",
                    "major_output": "groups (most severe first) with groups_matched/groups_truncated, counts by match and category, duplicated lines beyond the first copy, coverage as for dead-code.",
                    "related_commands": ["dead-code", "directory-metrics"],
                },
                {
                    "command": "shortest-path",
                    "purpose": "The shortest dependency path(s) between two files over the bundle's file-level edges, each step with the edge's kind and reason.",
                    "use_when": "You need to know how (or whether) one file depends on another, e.g. why a module is in another's blast radius.",
                    "target_type": "--from <node id or unique path suffix> --to <node id or unique path suffix>; --direction forward|reverse|undirected; --max-paths",
                    "major_output": "paths[] (nodes, steps with evidence) of the minimal length; when there is none, no_path says whether the other direction or an undirected path exists.",
                    "related_commands": ["blast-radius", "scc-graph", "edge-list"],
                    "important_distinctions": "File-level dependency edges, not calls: a path says one file reaches the other through imports and similar relations, not that control flows along it at run time.",
                },
                {
                    "command": "external-deps",
                    "purpose": "External packages the repository imports, grouped by package name as its ecosystem names it, with the files that import each.",
                    "use_when": "You need the third-party (or standard-library) surface of a repository or directory, or every file that uses one package.",
                    "target_type": "none (filters: --kind third_party|stdlib|all, --language, --path-prefix, --package; --top-n, --sample-files)",
                    "major_output": "packages[] ranked by importing files, with import counts, languages, files and the imports as written.",
                    "related_commands": ["node-summary", "directory-metrics"],
                    "important_distinctions": "Imports as written in source, not a resolved dependency list or an SBOM; a language without a standard-library split reports every external import as third_party.",
                },
            ],
        },
        "framework_notes": {
            "about": (
                "framework (framework_facts@v1) records framework-created runtime wiring: "
                "which frameworks are present (detections), which declarations a framework or "
                "runtime invokes (registrations: ROUTE_HANDLER, RUNTIME_ENTRY, LIFECYCLE_HOOK, "
                "DI_PROVIDER, EVENT_SUBSCRIBER, SCHEDULED_ENTRY, ...), and EXACT relations "
                "(REGISTERS). It is SEPARATE from `edges` and call_graph.edges: a registration "
                "is not a call and not a file dependency, so it never changes SCCs, hubs or zones."
            ),
            "statuses": {
                "EXACT": "the target is exactly one internal symbol id (the call-graph identity); only EXACT rows create relations and liveness credit",
                "AMBIGUOUS": "a finite candidate set (target.candidates); possible credit only",
                "UNRESOLVED": "the target expression/string names no unique internal symbol (target.raw + target.reason); no credit",
                "EXTERNAL": "the target is outside the repository (or a vendored framework copy)",
            },
            "registrar_proof": "A registration exists only when its registrar is proven (import-resolved decorator/receiver, framework detection for DSL/file conventions, the language runtime for main entries). Look-alike shapes are framework.diagnostics rows with reason registrar_unproven.",
            "dead_code": "EXACT runtime-invoked registrations suppress dead-code candidates with suppression_class framework_registration (AMBIGUOUS: possible_framework_registration); Python decorator and Rails DSL reference adapters keep their pre-existing leaf-based suppression (liveness legacy_leaf).",
            "population": "framework.population IS the complete population (embedded: true): every registration, relation, declaration and diagnostic of every language as a full record (site, registrar, scope chain, attributes, liveness). The inventories above it list the same registrations as short rows; every list is complete (<key>_total equals its length, <key>_truncated is false). Nothing is stored beside the bundle.",
            "slicer": "framework-summary, framework-inventory (pass F09: --kind endpoints = routes + file routes + RPC implementations, --kind services = DI providers), framework-diagnostics, framework-detail, framework-path, affected-tests, blast-radius --overlay framework; symbol-detail shows framework_roles of a symbol.",
            "application_surfaces": (
                "Pass F09 (FW-29): framework-path follows entry -> registration -> handler -> reach -> dependencies -> "
                "tests. Hop statuses: call = RESOLVED_INTERNAL call edge; possible_call = an AMBIGUOUS call site's "
                "possible callee (status AMBIGUOUS); enclosing_scope_line = an anonymous handler (lambda / closure / "
                "arrow) without own call facts takes its enclosing symbol's calls on the registration line (status "
                "PARTIAL); CROSS_RUNTIME_CALL / EVENT_PUBLISHES / COMPONENT_USES = EXACT framework relations. Entry "
                "kinds: runtime_entry (RUNTIME_ENTRY / COMMAND_ENTRY / SCHEDULED_ENTRY), framework_dispatch "
                "(annotation / decorator / file-convention registrations the runtime discovers), registered_entry "
                "(the registering body is reached from another EXACT registration target), language_entry (main / "
                "module scope by language convention, PARTIAL), registering_body (UNRESOLVED: no entry above it)."
            ),
            "evidence_keys": {
                "id": "fw:<framework>:<KIND>:<site anchor>:<registrar leaf>#<ordinal>; stable across runs",
                "site.caller_symbol": "call-graph id of the registering body (absent for annotation / file-convention registrations)",
                "site.registrar / site.registrar_status": "proven registrar identity (external symbol, annotation fq, package specifier + export); always EXACT on a registration",
                "target.status / target.symbol / target.candidates / target.raw / target.reason / target.external_symbol": "the target identity with its status (guide.framework_notes.statuses)",
                "target.target_kind": "callable | type | file | module | member | scope",
                "scope_chain": "ROUTE_SCOPE registration ids, outermost first",
                "attributes.route": "method, path, path_status (EXACT | PARTIAL '{?}' segments | UNRESOLVED), join (http:<METHOD>:<path>, '~' when PARTIAL), local_path, scopes_exact",
                "attributes.middleware_chain / middleware_chain_status": "effective chain (position, phase, relation, target, status, order_status, applies_status)",
                "attributes.lifecycle / event / schedule / command / rpc / entry / ecs": "per-kind attributes (phase + owner; bus + key + key_status; schedule + schedule_status; command path; protocol + service + method + idl_method; entry_kind + runtime; ECS role + access)",
                "order / order_status": "1-based middleware / hook order within one body and its status",
                "liveness": "framework_registration | legacy_leaf | none: the dead-code projection of the record",
                "confidence": "rule table: EXACT 0.95, EXACT with a PARTIAL attribute 0.8, AMBIGUOUS 0.5, UNRESOLVED / EXTERNAL 0.0",
                "provenance.adapter / rule / inputs": "the adapter, its rule and the fact inputs it read",
                "relations[].via": "the registration id a relation derives from",
                "ORM_ACCESS attributes": "pass F09: delegate, operation, access read|write|unknown, client binding id, file, line, rule",
            },
            "orm_access": (
                "Pass F09 (F06-OBS-8): ORM_ACCESS relations bind a data-access call to an ORM entity: Prisma "
                "`client.<delegate>.<op>(..)` on a proven module-scope `new PrismaClient()` binding (imported from "
                "@prisma/client) -> the schema model whose lower-camel name is the delegate. Unknown delegates are "
                "diagnostics (UNRESOLVED string_target_unmatched); `$` client operations are not model access. "
                "framework-path lists them under dependencies.persistence (basis orm_access)."
            ),
            "test_sources": (
                "Which tests can be mapped (framework-path / affected-tests) depends on the analyzed test sources: "
                "Go *_test.go files are analyzed (package-local tests, test closures); Kotlin test source sets are "
                "analyzed and classified; Rust tests/ integration tests are analyzed, inline #[cfg(test)] module "
                "bodies contribute no call edges; Python and TS/JS test files are analyzed (JS test callbacks passed "
                "to test()/it() are not call-graph callers, so JS tests map through exact import bindings of the "
                "test file); Java test sources (src/test/java, *Test.java, ...) are analyzed by default "
                "(JavaAnalyzerCfg.include_tests=True), so Java tests appear in the graph and can be mapped. The slicer reports test files "
                "per language (test_visibility) and warns when a language has none."
            ),
            "ordering_events_commands": (
                "Pass F05: MIDDLEWARE registrations carry order (1-based within one registering body) and "
                "order_status (UNRESOLVED when a scope's middleware come from several bodies, an unproven "
                "receiver, or a missing/tied literal precedence); ROUTE_HANDLER rows carry "
                "middleware_chain (the effective chain, outermost first: phase, relation BEFORE/AFTER/WRAPS, "
                "member identity, applies_status) and middleware_chain_status; MIDDLEWARE_* relations go "
                "from an EXACT middleware target to the route registration id. EVENT_PUBLISHES relations "
                "join a publishing callable to an event key id (a type id or event:<bus>:<literal>) and list "
                "the EXACT EVENT_SUBSCRIBER registrations of that key; a publisher with no subscriber is a "
                "diagnostics row event_no_subscriber. LIFECYCLE_HOOK rows carry the phase; "
                "FRAMEWORK_LIFECYCLE relations order an owner's hooks. SCHEDULED_ENTRY rows carry the "
                "literal schedule; COMMAND_ENTRY rows carry the command path. None of these are calls."
            ),
            "schemas_idl_generated": (
                "Pass F06: declarations ORM_ENTITY (framework.inventories.entities: table + table_status "
                "EXACT literal / PARTIAL default naming rule / UNRESOLVED, entity_kind model|table|"
                "embeddable, table_shared_with), IDL_SERVICE (.proto services with their methods, "
                "go-zero .api services), GENERATED_FILE (generator header + link_status: EXACT when linked "
                "to its source declaration, UNRESOLVED generator_unlinked otherwise) and MAPPED_STATEMENT "
                "(MyBatis XML / annotation statements). Relations: ORM_RELATION entity -> entity "
                "(cardinality, owning_side, fk, mapped_by / inverse_field, join_table), RPC_IMPLEMENTS "
                "implementation method -> IDL method id (<proto file>#<package>.<Service>.<Method>), "
                "GENERATED_BINDING declaration -> generated / proxy-bound declaration (Spring Data "
                "repository and derived-query methods -> domain entity, MyBatis mapper method -> "
                "statement, IDL service -> generated interface, Dagger component -> Dagger<Name>, route "
                "file -> routeTree.gen.ts). RPC_IMPLEMENTATION registrations bind one implementation per "
                "IDL method (gRPC-Go, Kratos, tonic) or tRPC procedure path. A source declaration whose "
                "generated code is not in the tree is a diagnostics row generated_absent; derived-query "
                "methods naming an unknown property are derived_query_unknown_property rows. None of "
                "these are calls."
            ),
            "cross_runtime": (
                "Pass F07: framework.cross_runtime joins CLIENT SITES (fetch / axios / net/http / reqwest / "
                "requests / httpx calls with literal URLs, Tauri invoke('cmd'), Electron ipcRenderer.invoke / "
                "send, tRPC proxy calls trpc.a.b.useQuery(), generated gRPC / tonic client methods, calls of "
                "'use server' / #[server] functions from client components, wasm-pack imports of "
                "#[wasm_bindgen] exports) to SERVER REGISTRATIONS by join key (http:<METHOD>:<path>, "
                "tauri:<cmd>, ipc:<mode>:<channel>, trpc:<path>, grpc:<pkg.Service>/<Method>, fn:<symbol>, "
                "wasm:<crate>:<export>), across languages. EXACT only for an EXACT key with exactly one server "
                "registration (one CROSS_RUNTIME_CALL relation: caller symbol -> registration id, handler = "
                "the registration's target); AMBIGUOUS lists candidates; UNRESOLVED reasons "
                "dynamic_expression / partial_key (template URLs never join; pattern_candidates are hints) / "
                "no_server_registration / server_unregistered / mode_mismatch; EXTERNAL = absolute URL to a "
                "non-loopback host or a Tauri plugin command. Tauri / Electron joins stay inside the client's "
                "app scope. A cross-runtime call is not a call_graph edge and not a file edge. The older "
                "file-level `crosstalk` edges (a Python file and a TypeScript file naming the same route or the "
                "same environment variable) are no longer produced: routes are joined here, and shared "
                "environment variables are listed in `shared_configuration`. A client URL with an unknown base "
                "(`${API}/orders`, a path given to a client instance) is UNRESOLVED partial_key and lists the "
                "routes it could reach as pattern_candidates. framework.cross_runtime.file_edges is the "
                "file-level view of the EXACT joins (client file -> file of the handler, structural: false): "
                "not in `edges`, cycles or hubs; the blast-radius slice follows them. "
                "Complete rows: framework.population.cross_runtime; slicer "
                "framework-inventory --kind cross_runtime."
            ),
        },
        "degradation_policy": {
            "about": (
                "meta.analysis_health is 'complete' or 'degraded'. meta.pipeline_degradations "
                "is a bounded, deterministic list of records for every pipeline/export stage "
                "that caught an exception during this run and continued with a missing or "
                "empty result instead of aborting the whole analysis."
            ),
            "why_it_matters": (
                "An empty or missing section (e.g. zones, code_quality, parts of the graph) can "
                "mean either 'this repository genuinely has none of this' or 'the stage that "
                "would have produced it crashed this run'. Without checking analysis_health "
                "first, those two cases are indistinguishable from the section content alone."
            ),
            "how_to_use": (
                "Check meta.analysis_health before treating an absent/empty finding as "
                "authoritative. If 'degraded', read meta.pipeline_degradations: each record's "
                "affected_outputs names which bundle section(s) may be incomplete because of "
                "that specific failure - lower confidence only in those areas, not the whole bundle."
            ),
            "record_fields": {
                "stage": "Pipeline/export stage that degraded, e.g. build_zones, publish_canonical, buckets.",
                "component": "Finer-grained sub-component within the stage that raised.",
                "affected_outputs": "Bundle section names that may be incomplete as a result (e.g. ['zones']).",
                "exception_type": "Python exception class name, for triage.",
                "reason": "Concise, bounded diagnostic message (no stack trace).",
                "fallback": "What the analyzer did instead of the intended result.",
                "continued": "True if the overall analysis still completed and produced a bundle.",
                "severity": "Rough confidence-impact hint: low, medium, or high.",
            },
            "healthy_example": {"analysis_health": "complete", "pipeline_degradations": []},
        },
        "call_graph_notes": {
            "about": (
                "call_graph is the function/method-level call graph (PVIZ-005). It is a "
                "SEPARATE section from `edges`: canonical graph nodes stay file-level for "
                "backward compatibility, but call_graph.edges identify the specific "
                "caller function/method and callee function/method, not just the files "
                "they live in."
            ),
            "statuses": {
                "RESOLVED_INTERNAL": "Statically confirmed call from one known function/method to another known function/method in this repository. Only this status appears in call_graph.edges.",
                "UNRESOLVED": "A real call site whose target the analyzer could not determine although the source could (e.g. a receiver whose type is not inferred): an analysis gap. Every such call site is listed in call_graph.diagnostics.unresolved.",
                "DYNAMIC": "A call whose target is decided at run time and is not named by the source: a call of a function VALUE (a callback parameter, a function-typed field or stored callable, a container element, a call's result, or a local holding one of those) or of a name computed at run time (reflection, send, getattr, $obj->$m()). Not an analysis gap and never an edge; dynamic_kind says where the value comes from (parameter|field|container|call_result|local_value|computed_name). A call through an interface / virtual method is not DYNAMIC: its candidates are known (AMBIGUOUS). Every such call site is listed in call_graph.diagnostics.dynamic.",
                "MACRO": "An invocation of a function-like `#define` of the repository (C / C++): the preprocessor expands it in place, so there is no function to resolve it to. Not an analysis gap and never an edge; counted against coverage and left out of the resolution rate. macro_kind: plain (the macro's body calls no function) | hides_calls (the body calls functions, which are not seen from the invocation site). Every such call site is listed in call_graph.diagnostics.macro.",
                "AMBIGUOUS": "A call site with more than one statically plausible internal target, or a self/this-style method call whose method could not be confirmed in the resolvable scope. Every such call site is listed in call_graph.diagnostics.ambiguous.",
                "EXTERNAL": "A call resolved to a name/module outside this repository (standard library, third-party dependency, or a built-in). Every such call site is listed in call_graph.diagnostics.external. Go (PVIZ-079): when the offline external-symbol provider (installed GOROOT standard library, vendor/, local module cache; never the network) proves the callee declaration, the record carries external_symbol in go/types FullName spelling ('(*go/token.FileSet).Position', '(go/token.Pos).IsValid', 'strings.Split') and external_source ('goroot'|'vendor'|'module_cache'|'workspace'|'replace'; PVIZ-201: located in the importing file's module context -- nearest go.mod, or its go.work workspace -- following local and module replace directives); counts in call_graph.summary.external_symbols_by_language. A call through an external interface type is AMBIGUOUS with dispatch_owner 'ext:<import path>.<Interface>' ('ext:error' for the predeclared error interface).",
            },
            "symbol_id_format": "'<repo-relative-file-id>#<EnclosingType.>name' (e.g. 'pkg/mod.py#Foo.bar' or 'pkg/mod.py#free_function'). Never a bare line number -- line numbers are not durable identity and are only carried as auxiliary evidence (edges[].lines).",
            "edge_fields": {
                "caller_file / caller_symbol": "The function/method making the call.",
                "caller_enclosing_symbol": "Present only when caller_symbol is a synthetic closure identity (Go function literal, '<file>#[Recv.]Func.<closure#N>[.<closure#M>...]', N = 1-based source-order ordinal among the literals directly nested in the same body; PVIZ-045): the symbol id of the enclosing named function/method. symbol_detail matches a query against it too.",
                "callee_file / callee_symbol": "The function/method being called (RESOLVED_INTERNAL only).",
                "caller_legacy_symbol / callee_legacy_symbol": "Present only when caller_symbol / callee_symbol is a signature-qualified Java overload identity ('<file>#p.C.m(String)'; a method declared with >=2 distinct signatures in one owner, PVIZ-191): the per-(owner, name) id '<file>#p.C.m' that all overloads of that name shared before PASS-74 (also method_ownership legacy_symbol_id). PASS-82 (PVIZ-219): overloaded Java constructors are callers '<file>#p.C.<init>(int)' (alias '<file>#p.C.<init>'), and two declarations whose written signatures coincide ('m(T)' next to '<T> m(T)') are named by their solver-fq signatures ('m(g.W.T)' / 'm(T)'). A join alias only, never a separate callee; symbol_detail matches a query against it too.",
                "confidence": "0-1 static-resolution confidence; not a dynamic call-frequency metric.",
                "reason": "Short machine-readable tag for how resolution happened, e.g. 'python_self_method_call', 'ruby_constant_receiver_exact:...', 'rust_use_imported_function_call'.",
                "call_site_count": "Number of distinct call sites collapsed into this one edge (bundle-size control; see call_graph.summary for exact totals before collapsing).",
                "reasons": "Present only when >=2 distinct resolution reasons support this edge: the sorted list of all of them (reason is the primary one). PVIZ-088.",
            },
            "per_language_coverage_this_pass": {
                "python": "Participates: same-module, imported, module-qualified, class-qualified, and self/cls method calls.",
                "ruby": "Participates: promotes the call/method identity Ruby's own resolver already computed internally.",
                "rust": "Participates: rustparser_cli now walks function bodies (PVIZ-034); same-file, use-imported, and self/associated-function calls are resolved.",
                "go": "Participates (PASS-8 / PVIZ-036): goextract now walks each function/method body and records caller identity (function name, receiver type) per call site. Resolves same-package function calls (incl. recursion), self-receiver method calls, and imported-package-alias calls to an exported function. Arbitrary local-variable/parameter receiver method calls are left UNRESOLVED rather than guessed (no type checker).",
                "java": "Participates (PASS-9 / PVIZ-037): javaparser_cli now records enclosing method/constructor identity, receiver kind, and argument count per MethodCallExpr. Resolves same-class unqualified/this-qualified method calls (incl. recursion), inherited unqualified calls via the immediate superclass, super.method() against the immediate superclass, ClassName.staticMethod() for same-package/imported classes, and import-static unqualified calls. Overloads are disambiguated by argument count (vararg-aware); anything still ambiguous, a local-variable/parameter receiver, or an anonymous/local-class/lambda call site without a durable owner identity is left AMBIGUOUS or UNRESOLVED rather than guessed.",
                "kotlin": "Participates (PASS-8 / PVIZ-038): kotlinparser_cli now records the enclosing function/class and qualified-call receiver kind per call site. Resolves same-class self/this method calls, same-package and explicitly-imported top-level function calls (incl. recursion), and qualified calls to a known same-package/imported object or class. Overloads that cannot be distinguished, `super.` calls, and unknown/local-variable receivers are left AMBIGUOUS or UNRESOLVED rather than guessed.",
                "typescript_javascript": "Participates (PASS-9 / PVIZ-039): a general tree-sitter call_expression walk now runs for both TypeScript and JavaScript. Resolves same-file named function calls (incl. recursion), this.method() within the same class, same-file ClassName.staticMethod()-style calls, and imported named/aliased/namespace-qualified function and class-static calls one import-hop away. Since PASS-64 same-file names resolve to the innermost lexically visible declaration (nested declarations are scope-qualified, e.g. outer.helper; parameters and local values shadow), static members have their own identity (Class.<static>.m), default imports and re-export barrels are followed through parser-backed export evidence, and decorator-argument calls belong to the class-definition scope (<decorator>.Class at module level). Anonymous/nested callbacks without a durable assigned name are attributed to the nearest enclosing named function (not invented an identity of their own); anonymous default exports, dynamic/computed receivers, and unknown local-variable receivers are left UNRESOLVED/EXTERNAL rather than guessed. Since PASS-75 each such callback is its own qualification scope for the declarations nested in it ('<file>#<anonymous#N>.helper', 'outer.<anonymous#N>.helper'; N = source-order ordinal among the anonymous scopes of the same enclosing path, PVIZ-204), and calls inside a class's extends expression belong to the class-definition scope ('<extends>.Class' at module level, PVIZ-206); the expression itself is never an inheritance proof. Identity ordinals (PVIZ-221/241): a method of a module-scope object literal / anonymous class is '<file>#<object#N>.m' / '<file>#<class#N>.m' with N its source-order position among the module-scope object literals / anonymous classes, so inserting an earlier one renumbers later ids (like '<anonymous#N>'); compare such ids within one bundle, never across edits. Since PASS-92 the TS type namespace follows 'export default interface' and type aliases of type references ('type A = I', imported or chained) in implements / interface extends (parent_resolution 'type_alias'), and 'x.m()' on a parameter / local declared with an internal interface type is AMBIGUOUS 'ts_js_interface_receiver_dispatch' naming the nominal implementers' members as possible_callee_symbols (structural typing: never an edge).",
            },
            "limitation": "Static call resolution never covers dynamic dispatch, reflection, metaprogramming, or callback/higher-order patterns. A function with zero call_graph.edges may still be called at runtime -- treat UNRESOLVED/AMBIGUOUS/absence as 'not statically confirmed', not 'unused'.",
            "producer_fields": {
                "evidence_kind": "How the producer's returned class was proven: direct_return / local_constructed_return / branch_agreement (every return value is a construction of that class, PVIZ-067/070), or producer_chain (PVIZ-207, TS/JS, Ruby, Rust): every return value is such a construction or a call that resolves -- by the language's own exact call rules -- to an internal proven producer, and all of them agree on one class.",
                "chained_from / chain_depth": "producer_chain only: the exact producer_symbol(s) the chain relied on (each itself a producers entry, so the evidence is traceable to a direct construction) and the hop count (1 = every callee is a direct producer; at most 8). Unknown / unresolved / non-producer callees, conflicting producer evidence and cycles yield no entry.",
            },
            "completeness": "call_graph.edges, producers and fixtures are COMPLETE (PVIZ-087): every RESOLVED_INTERNAL caller->callee edge of the canonical call graph is serialized, for every language. call_graph.summary.resolved_internal_edges_total == resolved_internal_edges_included and truncated == false on a normal run; resolved_internal_edges_by_language gives per-language edge counts. Only diagnostics.*_sample lists are bounded samples (see summary.by_language for exact per-status call-site totals). The per-language call_graph_<language>.json artifacts on disk additionally keep every individual call site.",
            "edge_merge": "Each edge collapses all call sites with the same caller/callee identity (call_site_count). reason/container_key/confidence come from the strongest call site (highest confidence, then reason name), independent of record order; when several distinct resolution reasons support the same edge, all of them are listed (sorted) in reasons (PVIZ-088). lines are the distinct call-site lines of the edge, ascending, all of them.",
            "interface_satisfaction_counts": "summary.interface_satisfactions_total is the exact relation total (listed + counted-but-unlisted); interface_satisfactions_included is the number of relations listed in interface_satisfactions; interface_satisfactions_truncated is true when some relation is counted but not listed (reasons in interface_satisfactions_unlisted_by_reason: cross-package pairs not co-visible, per-interface cap, total cap); interface_satisfactions_structural_total is the exact structural method-set satisfier total (null when the language artifact does not report it). Per-interface counts are on interface_method_sets records (PVIZ-122).",
            "diagnostics_completeness": "call_graph.diagnostics lists EVERY UNRESOLVED / AMBIGUOUS / EXTERNAL call site (diagnostics.rows_complete: true), languages sorted, canonical call-site order; each list's length equals the summary.by_language total of its status. The lists are diagnostics.unresolved, diagnostics.ambiguous and diagnostics.external; an edge's call-site lines are edges[].lines. This bundle is the whole analysis: nothing is stored beside it. (Bundles of earlier engine versions called these keys unresolved_sample / ambiguous_sample / external_sample and sample_lines, held a sample of 150 rows per status and referenced a population file beside them; the slicer still reads those.)",
            "go_initializer_callers": "PVIZ-236 (PASS-91): calls made by a Go package-level var/const initializer have the synthetic caller_symbol '<file>#<pkgvar:NAME>' ('<pkgvar:a,b>' for one initializer of several names, one shared '<pkgvar:_>' for a file's blank '_' initializers such as 'var _ = register(...)'); a call inside a function literal of one is '<file>#<pkgvar:NAME>.<closure#N>' with caller_enclosing_symbol '<file>#<pkgvar:NAME>'. It is a caller identity only, never a node. Slicer: the synthetic leaf never leaf-matches a bare variable name -- query the exact qualified form '<pkgvar:NAME>' (or the full id); symbol-detail and call-diagnostics list it under query_suggestions for a bare name query.",
            "go_expression_receivers": "PVIZ-234 (PASS-91): a Go method call on a receiver that is not an identifier ('s.f.M()', 'xs[i].M()', 'F().M()', 'x.(T).M()') is a call record whose receiver is the expression text; typed through the receiver binder's static chains (fields, method/func results, elements, function-local types, func-typed fields/variables, generic declarations whose member types do not depend on a type parameter); otherwise UNRESOLVED with reason go_unresolved_expression_receiver.",
            "method_symbols": "PVIZ-233: Java and Go nodes carry language_facts.<lang>.method_symbols -- one record per declared method {id, name, owner, owner_kind, file, line? (Go), legacy_id? (Java overloads), owner_identity? (Go)} whose id is exactly the call_graph identity ('<file>#p.Svc.helperA', '<file>#p.Svc.m(String)', '<file>#Base.Flush'); slicer symbol-list/symbol-detail rows use it. Java constructors and local/anonymous-class methods are not listed (they have no method_ownership record).",
        },
        "language_engine_policy": {
            "about": (
                "meta.language_analysis lists, for every language actually present in the "
                "analyzed repository, which concrete analyzer engine ran on this host and "
                "whether its result is full-fidelity, reduced, or unavailable. A language "
                "whose required external helper (compiled binary or interpreter) is missing "
                "on this host still appears here even if it produced zero nodes/edges - that "
                "is exactly the case this contract exists to surface."
            ),
            "why_it_matters": (
                "Some non-Python languages depend on an external helper (a compiled CLI or a "
                "script requiring an interpreter). If that helper is unavailable, the language "
                "may silently produce few or no symbols. Without checking language_analysis, "
                "'this repo has little Go code' and 'the Go helper could not run on this host' "
                "are indistinguishable from the node/edge content alone."
            ),
            "how_to_use": (
                "Before trusting an absence of symbols, relationships, or findings in any "
                "non-Python language, find that language's entry in meta.language_analysis. "
                "If fidelity is 'reduced' or 'unavailable', lower confidence in that language's "
                "results accordingly: 'unavailable' means treat the language as effectively "
                "unanalyzed this run, not as 'this repo has none of this'. A degraded entry "
                "also produces a corresponding meta.pipeline_degradations record."
            ),
            "record_fields": {
                "language": "Canonical language name (python, typescript, javascript, java, go, kotlin, rust, ruby).",
                "configured_engine": "The engine this language is configured to use (may itself be an auto-selection policy).",
                "engine_used": "The engine that actually ran (or 'unavailable'/'regex_fallback' when the configured engine could not run).",
                "engine_kind": "native | in_process | external | fallback | unavailable.",
                "availability": "available | unavailable - whether the configured/full engine could run on this host.",
                "fidelity": "full | reduced | unavailable.",
                "degraded": "True if this language's result is weaker than the normal full-fidelity engine would produce.",
                "reason": "Concise, bounded diagnostic for why engine_used differs from the full-fidelity engine, when applicable.",
                "affected_capabilities": "Specific analysis capabilities reduced/missing for this language as a result (e.g. ['Go symbol extraction']).",
                "interpreter": "Only for engines that run under a JVM or ruby (java, kotlin, ruby): {key, path, source, executed} of the trusted-resolved interpreter (configuration, PVIZ_JAVA_BIN/PVIZ_RUBY_BIN, JAVA_HOME, then absolute PATH entries; never the analyzed repository). path is null when no interpreter resolved.",
            },
            "healthy_example": {
                "language": "python",
                "configured_engine": "python_ast",
                "engine_used": "python_ast",
                "engine_kind": "native",
                "availability": "available",
                "fidelity": "full",
                "degraded": False,
            },
        },
        "interpretation_rules": [
            "Check meta.analysis_health and meta.pipeline_degradations before treating an absent or empty section elsewhere in this bundle as a confirmed, authoritative finding rather than a run-time failure artifact.",
            "Check meta.language_analysis before treating an absence of symbols/relationships/findings in any non-Python language as a confirmed, authoritative finding rather than an engine-availability artifact.",
            "Canonical edge direction is always src = consumer/importer and dst = provider/dependency.",
            "An outgoing edge from a node identifies a direct represented dependency of that node.",
            "An incoming edge to a node identifies a direct represented consumer/importer of that node.",
            "Do not reverse edge direction based on historical evaluation material, older documentation, or language-specific intuition.",
            "dependencies_count is the count of outgoing represented edges (including edges to external, non-node targets); importers_count is the count of incoming represented edges.",
            "edges[].src is always a node key, but edges[].dst is not always one: external-target edge kinds (schema_reference.external_edge_targets) point at a bare external symbol (java.lang.Override, derive::Clone, ext::Visit, StoreA). Check `dst in nodes` before joining an edge to a node record.",
            "A direct edge is not a call-graph, control-flow, or runtime-reachability edge unless its kind and evidence explicitly establish that semantics.",
            "Re-export relationships identify direct module/barrel-to-provider relationships; do not flatten them into transitive consumer-to-provider relationships.",
            "The absence of an edge is not proof that no runtime, generated, reflective, or otherwise unsupported relationship exists.",
        ],
        "evidence_and_confidence": {
            "structural_edges": {
                "meaning": "When structural is true, the relationship belongs to the bundle's explicit structural graph contract.",
                "use": "Suitable for represented dependency and impact analysis within the static model.",
            },
            "heuristic_edges": {
                "meaning": "When heuristic is true, the relationship is a conservative inference rather than an explicit structural import-equivalent relationship.",
                "use": "Use as an investigation lead and qualify conclusions using its evidence.",
            },
            "evidence_fields": {
                "kind": "Extractor or resolver route that produced the relationship.",
                "reason": "Human-readable source or resolution rationale when available.",
                "confidence": "Optional extractor confidence. Compare it only within the same evidence model unless documentation says otherwise.",
            },
            "scope_fields": {
                "production": "Relationship is observed in production-relevant code when present and true.",
                "test": "Relationship is observed in test-relevant code when present and true.",
            },
            "missing_field_rule": "Optional metadata is analyzer-dependent. A missing field is unknown, not the inverse of that field.",
        },
        "source_verification_policy": {
            "bundle_is_sufficient_for": [
                "Locating candidate files and modules.",
                "Identifying direct represented dependencies and consumers.",
                "Comparing represented folder-level structural coupling.",
                "Finding recorded import, re-export, dynamic-import, require, or language-equivalent relationships.",
                "Prioritizing likely impact surfaces for targeted source inspection.",
            ],
            "verify_source_before_claiming": [
                "Runtime call order, execution flow, control flow, or data flow.",
                "The behavior of dynamically constructed imports or requires.",
                "Reflection, code generation, macros, annotation processing, eval, framework magic, or generated sources.",
                "Whether a represented static relationship is exercised at runtime.",
                "The semantic meaning of a relationship beyond its recorded evidence.",
                "Any conclusion that depends on exact language behavior not captured by static structural analysis.",
            ],
            "absence_rule": "The absence of an edge is not proof that no relationship exists.",
        },
        "schema_reference": {
            "top_level_sections": present_section_reference,
            "node_fields": {
                "mapping_key": "Canonical repo-relative POSIX node identifier used by edge endpoints.",
                "language": "Detected or inferred language when available.",
                "dependencies_count": "Count of outgoing represented edges from this node, including edges to external, non-node targets.",
                "importers_count": "Count of incoming represented edges to this node.",
                "parse_status": "Analyzer status for this node when available.",
                "language_facts": "Language-specific details. Inspect only when the task requires language-level evidence.",
            },
            "edge_fields": {
                "src": "Consumer/importer node ID.",
                "dst": "Provider/dependency node ID, except on external-target edge kinds (see external_edge_targets), where it is an external symbol string that is not a key of nodes.",
                "kind": "Relationship category; availability and detailed meaning may vary by language.",
                "evidence": "Optional provenance supporting extraction or resolution; its keys depend on the language producer and are documented in schema_reference.edge_evidence_keys (PVIZ-253).",
                "scope": "Optional production/test applicability metadata.",
                "structural": "Optional indicator that the relationship belongs to the explicit structural graph contract.",
                "heuristic": "Optional indicator that the relationship is inferred rather than an explicit structural relationship. On an edge merged from several observations it is true only when every observation is heuristic (PVIZ-088).",
                "observations": "Optional (PVIZ-088): present only when duplicate observations of the same src/dst/kind relation carried distinct evidence; lists every observation (evidence, confidence, heuristic, ...) sorted strongest first. Top-level evidence/confidence are the first observation's. When the observations came from differently scoped sources each scoped observation also carries its own scope; the top-level scope is their union (PVIZ-093).",
                "evidence_support": "Optional (PVIZ-088), present with observations: structural_only | heuristic_only | mixed.",
                "type_only": "Optional, true on a TypeScript import / reexport edge whose every statement imports types only (`import type`, `export type .. from`, or all specifiers written `type X`). The compiler erases such an import: it is a compile-time dependency, not a run-time one. A cycle made only of type_only edges is not a run-time import cycle. Still counted in SCCs and degree counts.",
            },
            # PVIZ-196 (PASS-79)
            "external_edge_targets": {
                "rule": (
                    "These edge kinds record a dependency on something outside the analyzed "
                    "files: their dst is the external symbol's spelling, never a node key, and "
                    "no node record exists for it. The src is a node. They are counted in the "
                    "src node's dependencies_count. Every other edge kind's dst is a node key."
                ),
                "kinds": dict(EXTERNAL_TARGET_EDGE_KINDS),
                "kind_prefixes": dict(EXTERNAL_TARGET_EDGE_KIND_PREFIXES),
                "observed_in_this_bundle": {
                    kind: {
                        "edges": count,
                        "dst": external_target_kind_description(kind)
                        or "undocumented external-target kind: dst is not a node key",
                    }
                    for kind, count in sorted(external_target_counts.items())
                },
            },
            # PVIZ-253 (campaign PVIZ-FRAMEWORK-20261020, pass F09)
            "edge_evidence_keys": edge_evidence_reference(edges),
        },
        "limits": [
            "This is static structural analysis, not a complete runtime execution, call-flow, control-flow, or data-flow model.",
            "Language-specific dynamic behavior such as reflection, generated code, macros, annotation processors, wildcard imports, package facades, dynamic imports, and test-only relationships can be incomplete or represented with reduced precision.",
            "Use edge kind, evidence, scope, and optional structural/heuristic metadata to calibrate conclusions before making a source-level claim.",
        ],
    }


@dataclass
class LLMExportConfig:
    artifact_dir: Path
    output_path: Path
    repo_root: Optional[Path] = None
    repo_name: Optional[str] = None
    mode: str = "zones"
    include_folder_index_payload: bool = False
    # PVIZ-231 (PASS-88): full call-diagnostics population sidecar. When set,
    # call_graph.diagnostics_population references this file (by name, sha256,
    # row counts); write_diagnostics_sidecar writes it.
    diagnostics_sidecar: Optional[Path] = None
    write_diagnostics_sidecar: bool = False
    # FW-01 (campaign PVIZ-FRAMEWORK-20261020, pass F01): complete framework
    # facts population sidecar (`<stem>.framework_facts.json`), referenced by
    # framework.population; written by the standard export only.
    framework_sidecar: Optional[Path] = None
    write_framework_sidecar: bool = False
    # REMEDIATION Phase 5: complete code-quality population sidecar (`<stem>.code_quality.json`),
    # referenced by `code_quality.population`; same contract as the two sidecars above.
    code_quality_sidecar: Optional[Path] = None
    write_code_quality_sidecar: bool = False


# Where each language's bucket writes its optional artifacts, relative to the artifact directory; the first candidate
# that exists wins (a bucket directory under analyzers/ or at the top level, and the flat legacy names). `ts` is the
# folder-index key and `typescript_javascript` the call-graph / method-ownership key of the same analyzer. Key order
# is the order the builders have always been given them in.
_FOLDER_INDEX_CANDIDATES: Dict[str, Tuple[str, ...]] = {
    "python": ("folder_index.json", "sets/classic/folder_index.json"),
    "ts": ("analyzers/ts/folder_index.json", "ts/folder_index.json"),
    "go": (
        "analyzers/go/folder_index_go.json", "analyzers/go/folder_index.json",
        "go/folder_index_go.json", "go/folder_index.json",
    ),
    "java": (
        "analyzers/java/folder_index_java.json", "analyzers/java/folder_index.json",
        "java/folder_index_java.json", "java/folder_index.json",
    ),
    "kotlin": (
        "analyzers/kotlin/folder_index_kotlin.json", "analyzers/kotlin/folder_index.json",
        "kotlin/folder_index_kotlin.json", "kotlin/folder_index.json",
    ),
    "rust": (
        "analyzers/rust/folder_index_rust.json", "analyzers/rust/folder_index.json",
        "rust/folder_index_rust.json", "rust/folder_index.json",
    ),
    "ruby": (
        "analyzers/ruby/folder_index_ruby.json", "analyzers/ruby/folder_index.json",
        "ruby/folder_index_ruby.json", "ruby/folder_index.json",
    ),
}

# Function-level call graph artifacts (PVIZ-005 PASS-7/8/9): optional, additive, per language; absent for languages
# without a resolver.
_CALL_GRAPH_CANDIDATES: Dict[str, Tuple[str, ...]] = {
    "python": ("call_graph_python.json", "sets/classic/call_graph_python.json"),
    "ruby": ("analyzers/ruby/call_graph_ruby.json", "ruby/call_graph_ruby.json", "call_graph_ruby.json"),
    "rust": ("analyzers/rust/call_graph_rust.json", "rust/call_graph_rust.json", "call_graph_rust.json"),
    "go": ("analyzers/go/call_graph_go.json", "go/call_graph_go.json", "call_graph_go.json"),
    "kotlin": ("analyzers/kotlin/call_graph_kotlin.json", "kotlin/call_graph_kotlin.json", "call_graph_kotlin.json"),
    "java": ("analyzers/java/call_graph_java.json", "java/call_graph_java.json", "call_graph_java.json"),
    "typescript_javascript": ("analyzers/ts/call_graph_ts_js.json", "ts/call_graph_ts_js.json", "call_graph_ts_js.json"),
}

# Cross-language method-owner identity artifacts (PVIZ-051 / PASS-16): the same lookup as the call graphs. Python is
# intentionally absent: its classes_detailed-driven ownership model in NodeFacts is untouched by that pass.
_METHOD_OWNERSHIP_CANDIDATES: Dict[str, Tuple[str, ...]] = {
    "ruby": ("analyzers/ruby/method_ownership_ruby.json", "ruby/method_ownership_ruby.json", "method_ownership_ruby.json"),
    "rust": ("analyzers/rust/method_ownership_rust.json", "rust/method_ownership_rust.json", "method_ownership_rust.json"),
    "go": ("analyzers/go/method_ownership_go.json", "go/method_ownership_go.json", "method_ownership_go.json"),
    "kotlin": (
        "analyzers/kotlin/method_ownership_kotlin.json", "kotlin/method_ownership_kotlin.json",
        "method_ownership_kotlin.json",
    ),
    "java": ("analyzers/java/method_ownership_java.json", "java/method_ownership_java.json", "method_ownership_java.json"),
    "typescript_javascript": (
        "analyzers/ts/method_ownership_ts_js.json", "ts/method_ownership_ts_js.json", "method_ownership_ts_js.json",
    ),
}


@dataclass
class ArtifactPaths:
    """Where the export's inputs are, found once. `folder_index`, `call_graph`, `method_ownership` are keyed by the
    language keys of the tables above (None where the language wrote no such artifact); `registered` holds the
    registered bucket languages (fork patch 0042) that wrote an artifact set this run."""

    nodefacts: Path
    edges: Path
    zones: Optional[Path]
    reachable: Optional[Path]
    discovery: Optional[Path]
    ruby_indexes: Optional[Path]
    folder_index: Dict[str, Optional[Path]]
    call_graph: Dict[str, Optional[Path]]
    method_ownership: Dict[str, Optional[Path]]
    framework_facts: Dict[str, Optional[Path]]
    registered: Dict[str, Dict[str, Optional[Path]]]


def _locate_artifacts(artifact_dir: Path) -> ArtifactPaths:
    nodefacts = find_artifact(artifact_dir, "nodefacts.json")
    edges = find_artifact(artifact_dir, "edges.json")

    zones = find_optional_artifact(artifact_dir, "zones_by_package@v1.json")
    folder_index = {lang: find_optional_artifact(artifact_dir, *names) for lang, names in _FOLDER_INDEX_CANDIDATES.items()}
    call_graph = {lang: find_optional_artifact(artifact_dir, *names) for lang, names in _CALL_GRAPH_CANDIDATES.items()}
    method_ownership = {
        lang: find_optional_artifact(artifact_dir, *names) for lang, names in _METHOD_OWNERSHIP_CANDIDATES.items()
    }

    # FW-01 (pass F01): per-language framework_facts_<lang>.json artifacts.
    framework_facts = {
        lang: find_optional_artifact(artifact_dir, *names) for lang, names in FRAMEWORK_ARTIFACT_PATHS
    }

    # Fork patch 0042: the registered bucket languages (analyzer/bucket_languages.py) whose
    # bucket wrote an artifact set this run. Keyed by canonical language; each joins the
    # folder-index merge, method symbols, code quality, the call graph and the framework
    # section through the same dict-shaped inputs as the original languages. Empty (and so
    # no change to any input) when no registered language ran.
    from analyzer.bucket_languages import registered as _registered_bucket_languages

    registered: Dict[str, Dict[str, Optional[Path]]] = {}
    for _b in _registered_bucket_languages():
        _fi_path = find_optional_artifact(artifact_dir, f"{_b.artifact_dir}/{_b.folder_index_name}")
        if _fi_path is None:
            continue
        registered[_b.canonical] = {
            "folder_index": _fi_path,
            "call_graph": find_optional_artifact(artifact_dir, f"{_b.artifact_dir}/{_b.call_graph_name}"),
            "method_ownership": find_optional_artifact(artifact_dir, f"{_b.artifact_dir}/{_b.method_ownership_name}"),
        }
        _ff_path = find_optional_artifact(artifact_dir, f"{_b.artifact_dir}/{_b.framework_facts_name}")
        if _ff_path is not None:
            framework_facts[_b.canonical] = _ff_path

    ruby_indexes = find_optional_artifact(artifact_dir, "ruby_analysis_indexes.json")
    reachable = find_optional_artifact(artifact_dir, "reachable.json")
    discovery = find_optional_artifact(
        artifact_dir,
        "discovery_manifest@v1.json",
        "discovery_manifest.json",
    )
    return ArtifactPaths(
        nodefacts=nodefacts, edges=edges, zones=zones, reachable=reachable, discovery=discovery, ruby_indexes=ruby_indexes,
        folder_index=folder_index, call_graph=call_graph, method_ownership=method_ownership,
        framework_facts=framework_facts, registered=registered,
    )


@dataclass
class LanguageArtifacts:
    """Every language's call graph and method-ownership artifact, loaded once and normalized once: a value is the
    artifact's mapping, or None when it is absent or not a mapping. The `*_map` methods give each consumer the subset
    (and key order) it has always received."""

    call_graphs: Dict[str, Optional[Mapping[str, Any]]]
    method_ownership: Dict[str, Optional[Mapping[str, Any]]]
    registered_call_graphs: Dict[str, Optional[Mapping[str, Any]]]
    registered_method_ownership: Dict[str, Optional[Mapping[str, Any]]]
    ruby_indexes: Optional[Mapping[str, Any]] = None

    def call_graph_map(self, languages=None, *, registered: bool = False) -> Dict[str, Optional[Mapping[str, Any]]]:
        out = {lang: self.call_graphs[lang] for lang in (self.call_graphs if languages is None else languages)}
        if registered:
            out.update(self.registered_call_graphs)
        return out

    def method_ownership_map(self, languages=None, *, registered: bool = False) -> Dict[str, Optional[Mapping[str, Any]]]:
        out = {lang: self.method_ownership[lang] for lang in (self.method_ownership if languages is None else languages)}
        if registered:
            out.update(self.registered_method_ownership)
        return out


def _load_language_artifacts(paths: ArtifactPaths) -> LanguageArtifacts:
    def mapping(path: Optional[Path]) -> Optional[Mapping[str, Any]]:
        data = load_json_optional(path) if path is not None else None
        return data if isinstance(data, Mapping) else None

    # Fork patch 0042: registered bucket languages' call graphs and method ownership.
    registered_call_graphs = {lang: mapping(p.get("call_graph")) for lang, p in paths.registered.items()}
    registered_method_ownership = {lang: mapping(p.get("method_ownership")) for lang, p in paths.registered.items()}
    return LanguageArtifacts(
        call_graphs={lang: mapping(p) for lang, p in paths.call_graph.items()},
        method_ownership={lang: mapping(p) for lang, p in paths.method_ownership.items()},
        registered_call_graphs=registered_call_graphs,
        registered_method_ownership=registered_method_ownership,
        ruby_indexes=mapping(paths.ruby_indexes),
    )


def _path_str(path: Optional[Path]) -> Optional[str]:
    return str(path) if path else None



def _compute_code_metrics_from_folder_index(
    fi: Any,
    *,
    allowed_exts: Optional[Set[str]],
) -> Optional[Dict[str, Any]]:
    if not isinstance(fi, Mapping):
        return None

    files_obj = fi.get("files")
    if not isinstance(files_obj, Mapping):
        return None

    loc_total = 0
    sloc_total = 0
    comment_total = 0
    blank_total = 0
    files_count = 0

    by_ext_sloc: Counter[str] = Counter()
    by_ext_loc: Counter[str] = Counter()
    by_ext_comments: Counter[str] = Counter()
    by_ext_blanks: Counter[str] = Counter()

    for f in files_obj.values():
        if not isinstance(f, Mapping):
            continue

        if f.get("eligible") is False:
            continue

        ps = f.get("parse_status")
        if isinstance(ps, str) and ps.strip().lower() == "skipped":
            continue

        p = f.get("file") or f.get("rel_posix") or f.get("path") or f.get("filename")
        if not isinstance(p, str) or not p:
            continue

        ext = Path(p).suffix.lower()
        if allowed_exts is not None and ext not in allowed_exts:
            continue

        try:
            loc_raw = f.get("loc")
            sloc_raw = f.get("sloc")

            if loc_raw is None or sloc_raw is None:
                continue  # skip invalid files

            loc = int(loc_raw)
            sloc = int(sloc_raw)
            comments = int(f.get("comment_lines") or 0)
            blanks = int(f.get("blank_lines") or 0)
 
        except Exception as _exc:
            swallowed("i_o/export_llm_json/export:_compute_code_metrics_from_folder_index", _exc)
            continue

        loc_total += loc
        sloc_total += sloc
        comment_total += comments
        blank_total += blanks
        files_count += 1

        by_ext_sloc[ext] += sloc
        by_ext_loc[ext] += loc
        by_ext_comments[ext] += comments
        by_ext_blanks[ext] += blanks

    return {
        "loc_code": loc_total,
        "sloc_code": sloc_total,
        "comment_lines_code": comment_total,
        "blank_lines_code": blank_total,
        "comment_pct_code": (comment_total / loc_total) if loc_total else None,
        "metrics_code_files": files_count,

        "sloc_by_ext_code": dict(by_ext_sloc),
        "loc_by_ext_code": dict(by_ext_loc),
        "comment_lines_by_ext_code": dict(by_ext_comments),
        "blank_lines_by_ext_code": dict(by_ext_blanks),
        "metrics_source": "merged_folder_index",
    }

def _allowed_code_exts_for_langs(langs: List[str]) -> Set[str]:
    out: Set[str] = set()
    for l in langs:
        out |= _code_extensions_for_language(l)
    return out

def _fi_count(fi: Any) -> int:
    if not isinstance(fi, Mapping):
        return 0
    files = fi.get("files")
    if isinstance(files, Mapping):
        return len(files)
    if isinstance(files, list):
        return len(files)
    return 0

def _load_graph_inputs(*, degradation_collector, paths):
    """Load the canonical nodes, edges and optional zones / reachability / discovery artifacts; build the nodes (with dependency counts and language backfill), the edges and the zones."""

    nodefacts_data = load_json(paths.nodefacts)
    log_event(
        "EXPORT:nodefacts_loaded",
        path=str(paths.nodefacts),
        is_mapping=isinstance(nodefacts_data, Mapping),
        has_nodes_key=("nodes" in nodefacts_data) if isinstance(nodefacts_data, Mapping) else False,
        nodes_count=len(nodefacts_data.get("nodes", {})) if isinstance(nodefacts_data, Mapping) else 0,
    )

    edges_data_raw = load_json(paths.edges)

    zones_data = load_json_optional(paths.zones) if paths.zones is not None else None
    reachable_data = load_json_optional(paths.reachable) if paths.reachable is not None else None
    discovery_data = load_json_optional(paths.discovery) if paths.discovery is not None else None

    # ---- Keep all relevant edge artifact context ----
    # edges builder expects a Mapping with {"edges": [...]}; however the artifact may be
    # either a Mapping payload (seed/final_stats/etc) or a bare list in legacy cases.
    if isinstance(edges_data_raw, Mapping):
        edges_data: Mapping[str, Any] = edges_data_raw  # type: ignore[assignment]
        edges_meta: Optional[Dict[str, Any]] = {
            k: v for k, v in dict(edges_data_raw).items() if k != "edges"
        } or None
    else:
        edges_data = {"edges": edges_data_raw}  # legacy: list-form artifact
        edges_meta = None

    nodes = build_nodes(nodefacts_data)
    edges = build_edges(edges_data)
    # Fork patch 0020 (A7): the raw canonical nodefacts and edges are not read again (nodefacts only for its meta,
    # kept here); releasing them lets their containers go before the rest of the export instead of at its end.
    nodefacts_meta_raw = nodefacts_data.get("meta") if isinstance(nodefacts_data, Mapping) else None
    nodefacts_data = edges_data = edges_data_raw = None

    out_by_src, in_by_dst = edge_counts_from_edges(edges)

    # Avoid mutating while iterating
    nodes2: Dict[str, Any] = {}
    for nid, n in nodes.items():
        if not isinstance(n, Mapping):
            nodes2[nid] = n
            continue
        nn = dict(n)
        nn["dependencies_count"] = int(out_by_src.get(nid, 0))
        nn["importers_count"] = int(in_by_dst.get(nid, 0))

        # Backfill language if not explicitly set
        if not (nn.get("lang") or nn.get("language")):
            inferred_lang = _infer_language_from_node(nn, nid)
            if inferred_lang:
                nn["language"] = inferred_lang

        nodes2[nid] = nn
    nodes = nodes2

    try:
        zones = build_zones(zones_data) if zones_data is not None else []
    except Exception as e:
        log_event("EXPORT:zones_failed", error=str(e))
        zones = []
        degradation_collector.record(
            stage="export",
            component="build_zones",
            affected_outputs=["zones", "zones_artifact"],
            exc=e,
            fallback="zones section omitted from bundle",
            severity="medium",
        )
    return discovery_data, edges, edges_meta, nodefacts_meta_raw, nodes, reachable_data, zones, zones_data

def _build_folder_section(*, degradation_collector, paths):
    """Merge the per-language folder indexes and build the bundle's folders; the merged index, the folders and the Ruby index (read again for the Rails meta) come back."""

    log_event(
        "EXPORT:folder_index_paths",
        **{lang: _path_str(path) for lang, path in paths.folder_index.items()},
    )

    # Folder index is expected to be canonical (folder_index.json), but keep
    # per-analyzer fallbacks for resilience during rollout / partial builds.
    folder_indexes = {
        lang: load_json_optional(path) if path is not None else None for lang, path in paths.folder_index.items()
    }
    
    try:
        merged_folder_index = merge_folder_indexes(
            folder_indexes["python"],
            folder_indexes["ts"],
            folder_indexes["go"],
            folder_indexes["java"],
            folder_indexes["kotlin"],
            folder_indexes["rust"],
            folder_indexes["ruby"],
            **({"extra_fis": [load_json_optional(v["folder_index"]) for v in paths.registered.values()]}
               if paths.registered else {}),
        )

        log_event(
            "EXPORT:folder_index_loaded_counts",
            **{lang: _fi_count(fi) for lang, fi in folder_indexes.items()},
            merged=_fi_count(merged_folder_index),
        )

        folders_raw = build_folders(merged_folder_index) if merged_folder_index is not None else None
        folders, folder_language_facts_stripped = _strip_folder_file_language_facts(
            folders_raw
        )
        if folder_language_facts_stripped:
            log_event(
                "EXPORT:folder_language_facts_omitted",
                files=folder_language_facts_stripped,
                mode="default_navigation_payload",
            )
    except Exception as e:
        log_event("EXPORT:folders_failed", error=str(e))
        merged_folder_index = None
        folders = None
        degradation_collector.record(
            stage="export",
            component="build_folders",
            affected_outputs=["folders", "folder_index", "import_summary"],
            exc=e,
            fallback="folders/folder_index/import_summary omitted from bundle",
            severity="medium",
        )
    # Fork patch 0020 (A7): the per-language folder indexes have been merged and counted; only the Ruby one is
    # read again below. folders_raw has been replaced by its stripped copy.
    ruby_folder_index = folder_indexes["ruby"]
    folder_indexes = folders_raw = None
    return folders, merged_folder_index, ruby_folder_index

def _build_node_order(*, degradation_collector, nodes, reachable_data):
    """The bundle's node order, from the reachability artifact when there is one."""

    try:
        node_order = build_node_order(reachable_data) if reachable_data is not None else sorted(nodes.keys())
    except Exception as e:
        log_event("EXPORT:node_order_failed", error=str(e))
        node_order = []
        degradation_collector.record(
            stage="export",
            component="build_node_order",
            affected_outputs=["node_order"],
            exc=e,
            fallback="node_order omitted from bundle",
            severity="low",
        )
    return node_order

def _compute_import_summary(*, degradation_collector, folders):
    """The bundle's import summary, from the folders' file records."""

    import_summary = None
    if folders is not None and isinstance(folders, Mapping) and isinstance(folders.get("files"), Mapping):
        try:
            import_summary = compute_import_summary(folders["files"])  # type: ignore[arg-type]
        except Exception as e:
            log_event("EXPORT:import_summary_failed", error=str(e))
            import_summary = None
            degradation_collector.record(
                stage="export",
                component="compute_import_summary",
                affected_outputs=["import_summary"],
                exc=e,
                fallback="import_summary omitted from bundle",
                severity="low",
            )
    return import_summary

def _load_framework_artifacts(*, artifact_dir, degradation_collector, paths):
    """Per-language framework facts, and the cross-runtime join (its store artifact is written or removed here)."""

    framework_facts_artifacts: Dict[str, Any] = {}
    framework_crossruntime: Optional[Dict[str, Any]] = None
    try:
        framework_facts_artifacts = collect_framework_artifacts({
            lang: load_json_optional(path) for lang, path in paths.framework_facts.items() if path is not None
        })
        # FW-27 (pass F07): the cross-runtime join needs every language's
        # facts, so it runs here; `framework_crossruntime.json` is its store
        # artifact (absent when no language published client sites).
        from analyzer.framework.crossruntime import ARTIFACT_NAME as _XR_NAME
        from analyzer.framework.crossruntime import build_crossruntime
        from analyzer.framework.crossruntime import canonical_bytes as _xr_bytes

        try:
            framework_crossruntime = build_crossruntime(framework_facts_artifacts) if framework_facts_artifacts else None
        except Exception as e:  # the join never drops the per-language facts
            framework_crossruntime = None
            log_event("EXPORT:framework_crossruntime_failed", error=f"{type(e).__name__}:{str(e)[:200]}")
        _xr_path = Path(artifact_dir) / _XR_NAME
        try:
            if framework_crossruntime is not None:
                _xr_tmp = _xr_path.with_name(_xr_path.name + ".tmp")
                _xr_tmp.write_bytes(_xr_bytes(framework_crossruntime))
                _xr_tmp.replace(_xr_path)
            elif _xr_path.exists():
                _xr_path.unlink()
        except OSError as e:
            log_event("EXPORT:framework_crossruntime_write_failed", error=str(e))
    except Exception as e:
        log_event("EXPORT:framework_facts_load_failed", error=str(e))
        degradation_collector.record(
            stage="export",
            component="load_framework_facts",
            affected_outputs=["framework", "code_quality", "architecture.entry_points"],
            exc=e,
            fallback="framework facts not loaded; framework section omitted",
            severity="low",
        )
    return framework_crossruntime, framework_facts_artifacts

def _attach_java_go_method_symbols(*, artifacts, degradation_collector, nodes):
    """Owner-qualified Java / Go method declarations on the nodes' language facts (PVIZ-233)."""

    # PVIZ-233 (PASS-88): owner-qualified Java / Go method declarations
    # (language_facts.<lang>.method_symbols), ids == call-graph identities.
    try:
        method_symbol_stats = attach_method_symbols(
            nodes,
            artifacts.method_ownership_map(("java", "go")),
            # PVIZ-251 (pass F03): Java constructor / local-class rows
            call_graph_artifacts=artifacts.call_graph_map(("java",)),
        )
        if method_symbol_stats:
            log_event("EXPORT:method_symbols_attached", **{
                f"{lang}_{k}": v for lang, counts in method_symbol_stats.items() for k, v in counts.items()
            })
    except Exception as e:
        log_event("EXPORT:method_symbols_failed", error=str(e))
        degradation_collector.record(
            stage="export",
            component="attach_method_symbols",
            affected_outputs=["nodes.language_facts.method_symbols"],
            exc=e,
            fallback="Java/Go method_symbols omitted from node language_facts",
            severity="low",
        )

def _derive_bundled_languages(*, nodes):
    """The languages the nodes are in (explicit field, kind, or inferred from the file), polyglot-safe."""

    # --- Derive bundled language(s) from nodes (polyglot-safe) ---
    bundled_langs: Counter[str] = Counter()
    missing_explicit_lang = 0
    inferred_by_lang: Counter[str] = Counter()

    for nid, n in (nodes or {}).items():
        if not isinstance(n, Mapping):
            continue

        # Prefer explicit language fields (from TS/JS or any future analyzers)
        raw_lang = n.get("lang") or n.get("language")
        if isinstance(raw_lang, str) and raw_lang.strip():
            bundled_langs[_norm_lang(raw_lang)] += 1
            continue

        # Avoid treating generic "kind" as a language (it tends to be "file", etc.)
        # but if you intentionally store language in "kind" in some analyzer, keep it.
        raw_kind = n.get("kind")
        if isinstance(raw_kind, str) and raw_kind.strip():
            k = _norm_lang(raw_kind)
            if k in CANONICAL_LANGUAGES:
                bundled_langs[k] += 1
                continue

        # Fallback inference from file / nid suffixes
        inferred_lang = _infer_language_from_node(n, nid)
        if inferred_lang:
            bundled_langs[inferred_lang] += 1
            inferred_by_lang[inferred_lang] += 1
        else:
            missing_explicit_lang += 1

    bundled_languages = sorted(bundled_langs.keys())
    derived_language = (
        "polyglot"
        if len(bundled_languages) > 1
        else (bundled_languages[0] if bundled_languages else "unknown")
    )

    log_event(
        "EXPORT:bundled_languages_derived",
        derived_language=derived_language,
        languages=bundled_languages,
        bundled_by_lang=dict(bundled_langs),
        **{f"inferred_{lang}": inferred_by_lang.get(lang, 0) for lang in sorted(CANONICAL_LANGUAGES)},
        missing_explicit_lang=missing_explicit_lang,
    )
    return bundled_langs, bundled_languages, derived_language

def _summarize_code_metrics(*, bundled_languages, degradation_collector, merged_folder_index):
    """Compact SLOC summary from the merged folder index (no persistence required)."""

    allowed_exts = _allowed_code_exts_for_langs(bundled_languages) if bundled_languages else None
    try:
        metrics_summary = _compute_code_metrics_from_folder_index(
            merged_folder_index,
            allowed_exts=allowed_exts,
        )
    except Exception as e:
        log_event("EXPORT:metrics_summary_failed", error=str(e))
        metrics_summary = None
        degradation_collector.record(
            stage="export",
            component="compute_code_metrics",
            affected_outputs=[
                "meta.loc_code",
                "meta.sloc_code",
                "meta.comment_lines_code",
                "meta.blank_lines_code",
                "meta.metrics_code_files",
            ],
            exc=e,
            fallback="code-metrics meta fields omitted from bundle",
            severity="low",
        )

    if metrics_summary is not None:
        log_event(
            "EXPORT:metrics_summary_computed",
            loc_code=int(metrics_summary.get("loc_code", 0) or 0),
            sloc_code=int(metrics_summary.get("sloc_code", 0) or 0),
            comment_lines_code=int(metrics_summary.get("comment_lines_code", 0) or 0),
            blank_lines_code=int(metrics_summary.get("blank_lines_code", 0) or 0),
            metrics_code_files=int(metrics_summary.get("metrics_code_files", 0) or 0),
            metrics_source=str(metrics_summary.get("metrics_source", "")),
            langs=bundled_languages,
        )
    return metrics_summary

def _build_meta(*, bundled_langs, bundled_languages, config, derived_language, edges_meta, generated_at, metrics_summary, ruby_folder_index):
    """The bundle's meta section."""

    # ---- Pipeline-degradation visibility (PVIZ-003) ----
    #
    # pipeline_degradations.json is a sidecar artifact written by
    # run_analyzer_build_pipeline() (core/build_pipeline/pipeline.py) and the
    # headless hooks it calls (core/json_export.py) whenever a stage caught
    # an exception and continued with a missing/empty result rather than
    # aborting the whole analysis. Surface it here so a consuming agent can
    # distinguish "this analysis genuinely found nothing" from "a stage
    # crashed and the result is incomplete" without having to read internal
    # diagnostics logs. (degradation_collector itself was instantiated at the
    # top of this function so export-time builders below could record into
    # it too; this is where its contents - pipeline-stage records loaded
    # above plus any export-time records added below - get finalized.)

    meta: Dict[str, Any] = {
        "generated_at": generated_at,
        "mode": config.mode,
        "language": derived_language,
        "languages": bundled_languages,
        "bundled_by_lang": dict(bundled_langs),
    }

    if config.repo_root is not None:
        meta["repo_root"] = str(config.repo_root)
    if config.repo_name is not None:
        meta["repo_name"] = config.repo_name

    # Preserve edge artifact metadata (seed/final_stats/policy/etc) for context generation.
    if edges_meta is not None:
        meta["edges_meta"] = edges_meta

    # stamp compact code metrics into meta (from merged folder index)
    if metrics_summary is not None:
        meta["loc_code"] = int(metrics_summary.get("loc_code", 0) or 0)
        meta["sloc_code"] = int(metrics_summary.get("sloc_code", 0) or 0)
        meta["comment_lines_code"] = int(metrics_summary.get("comment_lines_code", 0) or 0)
        meta["blank_lines_code"] = int(metrics_summary.get("blank_lines_code", 0) or 0)
        meta["comment_pct_code"] = metrics_summary.get("comment_pct_code")

        meta["metrics_code_files"] = int(metrics_summary.get("metrics_code_files", 0) or 0)

        # Optional debug / breakdown signals
        meta["sloc_by_ext_code"] = metrics_summary.get("sloc_by_ext_code") or {}
        meta["loc_by_ext_code"] = metrics_summary.get("loc_by_ext_code") or {}

        meta["metrics_source"] = metrics_summary.get("metrics_source") or "merged_folder_index"

    # Rails detection — read from Ruby folder index meta if present
    if ruby_folder_index is not None and isinstance(ruby_folder_index, Mapping):
        ruby_fi_meta = ruby_folder_index.get("meta")
        if isinstance(ruby_fi_meta, Mapping):
            rails_raw = ruby_fi_meta.get("rails_detected")
            if rails_raw is not None:
                if isinstance(rails_raw, bool):
                    meta["rails_detected"] = rails_raw
                elif isinstance(rails_raw, str):
                    meta["rails_detected"] = rails_raw.lower() == "true"
    return meta


def _add_summary_section(*, bundle, degradation_collector, edges, folders, import_summary, meta, node_order, nodefacts_meta_raw, nodes, zones):
    """bundle["summary"]: repository-level aggregates (an error summary when the builder fails)."""

    try:
        bundle["summary"] = build_summary(
            meta=meta,
            nodes=nodes,
            edges=edges,
            zones=zones,
            folders=folders,
            node_order=node_order,
            import_summary=import_summary,
            nodefacts_meta=nodefacts_meta_raw,
        )
    except Exception as e:
        log_event("EXPORT:summary_failed", error=str(e))
        bundle["summary"] = {
            "summary": "Repository-level summary generation failed for this run; see analyzer logs.",
            "error": f"{type(e).__name__}: {e}",
        }
        degradation_collector.record(
            stage="export",
            component="build_summary",
            affected_outputs=["summary"],
            exc=e,
            fallback="summary section replaced with an error summary instead of aggregate repository stats",
            severity="medium",
        )

_MAX_HASHED_FILE_BYTES = 16 * 1024 * 1024


def _fill_content_hashes(*, nodes: Any, repo_root: Optional[Path]) -> None:
    """`facts.hash` for every file node that has none (2026-12-03, review). Only the Python and Go analyzers recorded
    a content hash, so a diff of two bundles (slicer `diff`, the site's explorer) could not tell that a file of any
    other language had changed. Same form as theirs: `b2s:` and 8 hex digits of BLAKE2s over the file's bytes."""
    if repo_root is None or not isinstance(nodes, Mapping):
        return
    from analyzer_store.io_utils import blake2s_short

    root = Path(repo_root)
    for key in sorted(nodes):
        node = nodes[key]
        if not isinstance(node, dict):
            continue
        facts = node.get("facts")
        if not isinstance(facts, dict) or facts.get("hash"):
            continue
        rel = str(node.get("file") or key)
        try:
            path = root / rel
            if path.is_symlink() or not path.is_file() or path.stat().st_size > _MAX_HASHED_FILE_BYTES:
                continue
            facts["hash"] = blake2s_short(path.read_bytes())
        except (OSError, ValueError) as _exc:
            swallowed("i_o/export_llm_json/export:_fill_content_hashes", _exc)
            continue


def _add_architecture_section(*, bundle, degradation_collector, discovery_data, edges, framework_facts_artifacts, nodes, zones,
                              repo_root=None):
    """bundle["architecture"]: hubs, entry points, cycles and clusters (an empty/error payload when the builder fails),
    and (2026-12-02) per-directory coupling and the repository's architecture rules (builders_rules.py)."""

    try:
        bundle["architecture"] = build_architecture(
            nodes=nodes,
            edges=edges,
            zones=zones if isinstance(zones, list) else [],
            discovery_data=discovery_data if isinstance(discovery_data, Mapping) else None,
            framework_entries=framework_entry_rows(framework_facts_artifacts) if framework_facts_artifacts else None,
        )
        try:
            from .builders_rules import build_rules_and_coupling

            bundle["architecture"].update(build_rules_and_coupling(nodes=nodes, edges=edges, repo_root=repo_root))
        except Exception as e:   # never takes the section down
            log_event("EXPORT:architecture_rules_failed", error=str(e))
            bundle["architecture"]["rules"] = {"errors": [f"{type(e).__name__}: {str(e)[:200]}"]}
    except Exception as e:
        log_event("EXPORT:architecture_failed", error=str(e))
        bundle["architecture"] = {
            "summary": "Architectural-role analysis failed for this run; see analyzer logs.",
            "hubs": [],
            "entry_points": [],
            "cycles": [],
            "clusters": [],
            "isolated_nodes": [],
            "test_association": {},
            "error": f"{type(e).__name__}: {e}",
        }
        degradation_collector.record(
            stage="export",
            component="build_architecture",
            affected_outputs=["architecture"],
            exc=e,
            fallback="architecture section replaced with an empty/error payload instead of hubs/entry_points/cycles/clusters",
            severity="medium",
        )

def _add_code_quality_section(*, artifacts, bundle, config, degradation_collector, discovery_data, edges, framework_facts_artifacts, nodes, zones):
    """bundle["code_quality"]: dead-code and duplicate-code findings (an error summary when the builder fails)."""

    cq_population: Dict[str, List[Dict[str, Any]]] = {}
    try:
        bundle["code_quality"] = build_code_quality(
            population_out=cq_population,
            nodes=nodes,
            edges=edges,
            zones=zones if isinstance(zones, list) else [],
            discovery_data=discovery_data if isinstance(discovery_data, Mapping) else None,
            scan_root=config.repo_root,
            call_graph_artifacts=artifacts.call_graph_map(registered=True),
            # PVIZ-051 / PASS-16: cross-language method-owner identity.
            # Python is intentionally absent -- its ownership model stays
            # classes_detailed-driven in NodeFacts, unchanged by this pass.
            method_ownership_artifacts=artifacts.method_ownership_map(registered=True),
            framework_facts_artifacts=framework_facts_artifacts or None,
        )
    except Exception as e:
        log_event("EXPORT:code_quality_failed", error=str(e))
        bundle["code_quality"] = {
            "summary": "Dead-code/duplicate-code analysis failed for this run; see analyzer logs.",
            "error": f"{type(e).__name__}: {e}",
        }
        degradation_collector.record(
            stage="export",
            component="build_code_quality",
            affected_outputs=["code_quality"],
            exc=e,
            fallback="code_quality section replaced with an error summary instead of dead/duplicate-code findings",
            severity="high",
        )

    # ---- REMEDIATION Phase 5: complete code-quality population sidecar ----
    if config.code_quality_sidecar is not None and isinstance(bundle.get("code_quality"), dict) \
            and "error" not in bundle["code_quality"]:
        cq_sidecar = Path(config.code_quality_sidecar)
        try:
            from .builders_code_quality import code_quality_population_reference, encode_code_quality_population

            cq_bytes = encode_code_quality_population(cq_population)
            bundle["code_quality"]["population"] = code_quality_population_reference(
                cq_population, cq_bytes, cq_sidecar.name)
            if config.write_code_quality_sidecar:
                cq_sidecar.parent.mkdir(parents=True, exist_ok=True)
                tmp_cq = cq_sidecar.with_name(cq_sidecar.name + ".tmp")
                tmp_cq.write_bytes(cq_bytes)
                tmp_cq.replace(cq_sidecar)
        except Exception as e:
            log_event("EXPORT:code_quality_population_failed", error=str(e))
            bundle["code_quality"].pop("population", None)
            degradation_collector.record(
                stage="export",
                component="code_quality_population_sidecar",
                affected_outputs=["code_quality.population"],
                exc=e,
                fallback="complete code-quality population not published; bundle lists only",
                severity="low",
            )


def _attach_extended_method_symbols(*, artifacts, degradation_collector, framework_facts_artifacts, nodes):
    """FW-06: TS/JS, Kotlin, Rust, Ruby method_symbols rows on the nodes' language facts. Runs AFTER code_quality: navigation rows are never dead-code use evidence."""

    # FW-06 (pass F01): TS/JS, Kotlin, Rust, Ruby method_symbols rows (+ free
    # functions from call-graph declaration ids, + framework_roles). Attached
    # AFTER code_quality: navigation rows are never dead-code use evidence.
    try:
        from analyzer_store.framework_facts import framework_roles_index

        ext_stats = attach_extended_method_symbols(
            nodes,
            artifacts.method_ownership_map(("kotlin", "rust", "ruby", "typescript_javascript"), registered=True),
            artifacts.call_graph_map(("kotlin", "rust", "ruby", "typescript_javascript"), registered=True),
            framework_roles=framework_roles_index(framework_facts_artifacts),
        )
        if ext_stats:
            log_event("EXPORT:extended_method_symbols_attached", **{
                f"{lang}_{k}": v for lang, counts in ext_stats.items() for k, v in counts.items()
            })
    except Exception as e:
        log_event("EXPORT:extended_method_symbols_failed", error=str(e))
        degradation_collector.record(
            stage="export",
            component="attach_extended_method_symbols",
            affected_outputs=["nodes.language_facts.method_symbols"],
            exc=e,
            fallback="TS/JS, Kotlin, Rust and Ruby method_symbols omitted from node language_facts",
            severity="low",
        )

def _attach_framework_roles(*, degradation_collector, framework_facts_artifacts, nodes):
    """FW-29: framework_roles on the Java / Go method_symbols rows; after code_quality."""

    # FW-29 (pass F09): framework_roles on the Java / Go method_symbols rows
    # (+ rows for registration targets without one); after code_quality.
    try:
        from analyzer_store.framework_facts import framework_roles_index

        fr_stats = attach_framework_roles(nodes, framework_roles_index(framework_facts_artifacts))
        if fr_stats:
            log_event("EXPORT:framework_roles_attached", **{
                f"{lang}_{k}": v for lang, counts in fr_stats.items() for k, v in counts.items()
            })
    except Exception as e:
        log_event("EXPORT:framework_roles_failed", error=str(e))
        degradation_collector.record(
            stage="export",
            component="attach_framework_roles",
            affected_outputs=["nodes.language_facts.method_symbols"],
            exc=e,
            fallback="Java/Go method_symbols rows without framework_roles",
            severity="low",
        )

_VENDOR_DIRS = {"vendor", "vendors", "third_party", "thirdparty", "third-party", "bower_components", "jspm_packages"}
_PRESERVED_COMMENT_EXTS = (".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".css", ".scss", ".less")
_LIBRARY_VERSION = re.compile(rb"[A-Za-z][\w.\-]*\s+v?\d+\.\d+\.\d+")  # `jQuery v3.7.1`, `typeahead.js 1.3.3`


def _vendored_file_classifier(repo_root: Optional[Path]):
    """2026-12-11: call_graph.metrics' `vendored` scope -- code the repository carries but did not write: a file under a
    vendor directory or a `.docset` bundle, a distributed library (a leading `/*!` preserved-license comment), a generated
    file (`Code generated .. DO NOT EDIT`, `@generated`, `auto-generated` in its first lines), or a minified one (a line
    over 1,000 characters among its first three). Reads at most 4 KB of a file; unreadable -> not vendored."""
    cache: Dict[str, bool] = {}

    def is_vendored(fid: str) -> bool:
        if fid in cache:
            return cache[fid]
        parts = fid.replace("\\", "/").split("/")
        hit = any(p.lower() in _VENDOR_DIRS or p.lower().endswith(".docset") for p in parts[:-1])
        if not hit and repo_root is not None:
            try:
                with open(Path(repo_root) / fid, "rb") as f:
                    head = f.read(4096)
            except OSError:  # trace: ignore an unreadable file is classified by its path only
                head = b""
            stripped = head.lstrip()
            lines = head.split(b"\n")
            first = b"\n".join(lines[:6]).lower()
            generated = ((b"code generated" in first and b"do not edit" in first) or b"@generated" in first
                         or ((b"auto-generated" in first or b"autogenerated" in first)
                             and (b"do not edit" in first or b"this file" in first)))
            # a leading `/*!` marks a distributed library only in JS / CSS (Rust's `/*!` and Doxygen's are plain documentation)
            # AND only when it names a library with a version (`typeahead.js 1.3.3`, `jQuery v3.7.1`): a project may open its
            # own files with a `/*!` license header (express's lib/*.js) -- that is not a bundled copy
            library = (stripped.startswith(b"/*!") and fid.lower().endswith(_PRESERVED_COMMENT_EXTS)
                       and _LIBRARY_VERSION.search(stripped[:600]) is not None)
            hit = library or generated or any(len(ln) > 1000 for ln in lines[:3])
        cache[fid] = hit
        return hit

    return is_vendored


def _add_call_graph_section(*, artifacts, bundle, config, degradation_collector, nodes=None):
    """bundle["call_graph"], and the full call-diagnostics population sidecar (PVIZ-231)."""

    diagnostic_population: Dict[str, List[Dict[str, Any]]] = {}
    # 2026-12-11: call_graph.metrics splits its rates by production / test code with the nodes' own test classification
    # Per caller FILE: its node when the file is one (nodes are packages, not files, for Go), else the bundle's file-name
    # conventions (node_is_test of a bare {"file": ..}); plus a test-directory convention (JS/TS nodes under `test/` carry no
    # test flag, so express's tests read as production)
    _test_dirs = {"test", "tests", "spec", "specs", "__tests__"}
    _node_map = nodes if isinstance(nodes, Mapping) else {}

    def test_files(fid: str) -> bool:
        n = _node_map.get(fid)
        if bool(_test_dirs & set(fid.replace("\\", "/").lower().split("/")[:-1])):
            return True
        return bool(node_is_test(n) if isinstance(n, Mapping) else node_is_test({"file": fid}))
    try:
        bundle["call_graph"] = build_call_graph(
            diagnostic_population=diagnostic_population,
            test_files=test_files,
            vendored_files=_vendored_file_classifier(getattr(config, "repo_root", None)),
            **{f"{lang}_call_graph": graph for lang, graph in artifacts.call_graphs.items()},
            **({"extra_call_graphs": artifacts.registered_call_graphs}
               if artifacts.registered_call_graphs else {}),  # fork patch 0042
        )
    except Exception as e:
        log_event("EXPORT:call_graph_failed", error=str(e))
        bundle["call_graph"] = {
            "schema_version": "call_graph@v1",
            "languages_present": [],
            "summary": {"by_language": {}, "resolved_internal_edges_total": 0, "resolved_internal_edges_included": 0, "resolved_internal_edges_by_language": {}, "truncated": False},
            "edges": [],
            "diagnostics": {"unresolved": [], "ambiguous": [], "external": [], "dynamic": [], "macro": []},
            "error": f"{type(e).__name__}: {e}",
        }
        degradation_collector.record(
            stage="export",
            component="build_call_graph",
            affected_outputs=["call_graph"],
            exc=e,
            fallback="call_graph section replaced with an empty/error payload",
            severity="low",
        )
        diagnostic_population = {}

    # ---- PVIZ-231 (PASS-88): full call-diagnostics population sidecar ----
    if config.diagnostics_sidecar is not None:
        sidecar_path = Path(config.diagnostics_sidecar)
        try:
            if diagnostic_population and isinstance(bundle.get("call_graph"), dict):
                payload = encode_diagnostic_population(diagnostic_population)
                bundle["call_graph"]["diagnostics_population"] = diagnostic_population_reference(
                    diagnostic_population, payload, sidecar_path.name
                )
                if config.write_diagnostics_sidecar:
                    sidecar_path.parent.mkdir(parents=True, exist_ok=True)
                    tmp_path = sidecar_path.with_name(sidecar_path.name + ".tmp")
                    tmp_path.write_bytes(payload)
                    tmp_path.replace(sidecar_path)
            elif config.write_diagnostics_sidecar and sidecar_path.exists():
                # No population this run: never leave an earlier run's file.
                sidecar_path.unlink()
        except Exception as e:
            log_event("EXPORT:diagnostics_population_failed", error=str(e))
            if isinstance(bundle.get("call_graph"), dict):
                bundle["call_graph"].pop("diagnostics_population", None)
            degradation_collector.record(
                stage="export",
                component="diagnostics_population_sidecar",
                affected_outputs=["call_graph.diagnostics_population"],
                exc=e,
                fallback="full call-diagnostics population not published; bundle samples only",
                severity="low",
            )

def _add_framework_section(*, bundle, config, degradation_collector, framework_crossruntime, framework_facts_artifacts, meta):
    """bundle["framework"] and meta.framework_analysis, and the complete-population sidecar (FW-01)."""

    # ---- FW-01 (pass F01): framework section + complete-population sidecar ----
    if framework_facts_artifacts:
        try:
            from analyzer.framework.support_contract import load_contract

            section = build_framework_section(framework_facts_artifacts, framework_crossruntime)
            if config.framework_sidecar is None:
                # Self-contained bundle: the complete framework population is part of the bundle.
                from .builders_framework import embedded_population

                section["population"] = embedded_population(
                    framework_population_payload(framework_facts_artifacts, framework_crossruntime))
            else:
                fw_sidecar = Path(config.framework_sidecar)
                fw_payload = framework_population_payload(framework_facts_artifacts, framework_crossruntime)
                fw_bytes = encode_framework_population(fw_payload)
                section["population"] = framework_population_reference(fw_payload, fw_bytes, fw_sidecar.name)
                if config.write_framework_sidecar:
                    fw_sidecar.parent.mkdir(parents=True, exist_ok=True)
                    tmp_fw = fw_sidecar.with_name(fw_sidecar.name + ".tmp")
                    tmp_fw.write_bytes(fw_bytes)
                    tmp_fw.replace(fw_sidecar)
            bundle["framework"] = section
            try:
                contract = load_contract()
            except Exception:
                contract = None
            meta["framework_analysis"] = framework_analysis_meta(framework_facts_artifacts, contract)
        except Exception as e:
            log_event("EXPORT:framework_section_failed", error=str(e))
            bundle.pop("framework", None)
            degradation_collector.record(
                stage="export",
                component="build_framework_section",
                affected_outputs=["framework", "meta.framework_analysis"],
                exc=e,
                fallback="framework section omitted from bundle",
                severity="low",
            )
    elif config.write_framework_sidecar and config.framework_sidecar is not None and Path(config.framework_sidecar).exists():
        # No framework facts this run: never leave an earlier run's file.
        Path(config.framework_sidecar).unlink()

def _add_language_analysis(*, artifact_dir, bundled_languages, degradation_collector, discovery_data, meta):
    """meta.language_analysis: per-language analyzer engine status (PVIZ-015 / PVIZ-029), for the languages present in the repo."""

    # ---- Per-language analyzer engine observability (PVIZ-015 / PVIZ-029) ----
    #
    # Language presence is derived from the discovery manifest (file-level
    # lang classification), NOT from bundled_languages (node-derived). This
    # matters when a language's required engine is entirely unavailable: no
    # nodes get produced for it, so bundled_languages would silently omit it
    # even though the repo genuinely contains that language. Using discovery
    # presence means an unavailable/degraded engine is still surfaced for any
    # language actually present in the repo, and languages absent from the
    # repo are never reported as degraded.
    try:
        present_languages = present_languages_from_discovery(
            discovery_data if isinstance(discovery_data, Mapping) else None,
            bundled_languages,
        )
        language_analysis = build_language_engine_status(present_languages)
        meta["language_analysis"] = language_analysis
        apply_language_degradations(degradation_collector, language_analysis)
        # PVIZ-RELAUNCH-013 (engine patch 0009): run-time bucket outcome, not only the probe.
        apply_runtime_status(language_analysis, degradation_collector.to_list(), read_language_coverage(artifact_dir))
    except Exception as e:
        log_event("EXPORT:language_analysis_failed", error=str(e))
        meta["language_analysis"] = []
        degradation_collector.record(
            stage="export",
            component="build_language_engine_status",
            affected_outputs=["meta.language_analysis"],
            exc=e,
            fallback="meta.language_analysis omitted (set to an empty list)",
            severity="medium",
        )

def _add_shared_configuration(*, bundle, degradation_collector, framework_facts_artifacts, nodes):
    """bundle["shared_configuration"] (Phase 7): files that read the same environment variable. A shared setting,
    never a dependency. Built while the framework facts (the readers of most languages) are still loaded."""
    try:
        from .builders_shared_config import build_shared_configuration

        shared = build_shared_configuration(nodes, framework_facts_artifacts)
        if shared is not None:
            bundle["shared_configuration"] = shared
    except Exception as e:
        log_event("EXPORT:shared_configuration_failed", error=str(e))
        degradation_collector.record(
            stage="export",
            component="build_shared_configuration",
            affected_outputs=["shared_configuration"],
            exc=e,
            fallback="shared_configuration section omitted from bundle",
            severity="low",
        )


def _add_dependency_map(*, bundle, degradation_collector, repo_root):
    """bundle["dependency_map"] (accuracy overhaul L1): the third-party packages each manifest scope declares and the
    version a lock file pins, read from the repository's own manifests and locks. Nothing is fetched or executed."""
    try:
        if repo_root is None:
            return
        from analyzer.dependency_map import build_dependency_map

        dep_map = build_dependency_map(Path(repo_root))
        if dep_map and dep_map.get("ecosystems"):
            bundle["dependency_map"] = dep_map
    except Exception as e:
        log_event("EXPORT:dependency_map_failed", error=str(e))
        degradation_collector.record(
            stage="export",
            component="build_dependency_map",
            affected_outputs=["dependency_map"],
            exc=e,
            fallback="dependency_map section omitted from bundle",
            severity="low",
        )


def _add_indexes_discovery_and_imports(*, bundle, degradation_collector, discovery_data, import_summary, nodes, ruby_indexes):
    """bundle["indexes"], ["discovery"], ["discovery_manifest"] and ["import_summary"], when their inputs exist."""

    if ruby_indexes is not None and isinstance(ruby_indexes, Mapping):
        bundle["indexes"] = {"ruby": ruby_indexes}

    if discovery_data is not None and isinstance(discovery_data, Mapping):
        try:
            bundle["discovery"] = build_discovery(discovery_data, nodes=nodes)
            # REMEDIATION Phase 5 item 3: files the analysis did not look at, per language, where a reader
            # of `meta` sees it: left out by the ignore policy (reason) or discovered and not in the graph.
            _na = bundle["discovery"].get("not_analysed")
            _meta = bundle.get("meta")
            if isinstance(_meta, dict):
                _counts = bundle["discovery"].get("counts") or {}
                _disc, _bund = _counts.get("discovered_by_lang") or {}, _counts.get("bundled_by_lang") or {}
                _meta["files_not_analysed"] = {
                    "left_out_by_ignore_policy": dict((_na or {}).get("by_language") or {}),
                    "left_out_total": int((_na or {}).get("total") or 0),
                    # code files no node covers, by path (builders_discovery); the language-count difference this used to be
                    # reported .tsx / .mjs files and every file of a Go package as missing
                    "discovered_without_a_node": dict(_counts.get("code_files_without_a_node_by_lang") or {}),
                }
        except Exception as e:
            log_event("EXPORT:discovery_failed", error=str(e))
            degradation_collector.record(
                stage="export",
                component="build_discovery",
                affected_outputs=["discovery"],
                exc=e,
                fallback="discovery section omitted from bundle (raw discovery_manifest passthrough still included)",
                severity="low",
            )
        # Keep raw discovery manifest too (context/debug) - unaffected by a
        # build_discovery failure since it is a direct passthrough, not derived.
        bundle["discovery_manifest"] = discovery_data

    if import_summary is not None:
        bundle["import_summary"] = import_summary

def _add_bundle_guide(*, bundle, bundled_languages, config, degradation_collector, edges, nodes, schema_version):
    """bundle["guide"] (PVIZ-053): built after every section above has recorded its degradation, so it describes the bundle actually returned."""

    # ---- Bundle guide (PVIZ-053): every section builder above has finished
    # and recorded into degradation_collector, so the guide describes the
    # bundle actually returned. A guide failure is itself recorded before the
    # degradation list is finalized below.
    available_sections = list(bundle.keys())
    section_degradation = _section_degradation(degradation_collector.to_list(), available_sections)
    try:
        bundle["guide"] = _build_bundle_guide(
            output_path=config.output_path,
            schema_version=schema_version,
            repo_name=config.repo_name,
            mode=config.mode,
            languages=bundled_languages,
            nodes=nodes,
            edges=edges,
            available_sections=available_sections,
            section_degradation=section_degradation,
        )
    except Exception as e:
        log_event("EXPORT:guide_failed", error=str(e))
        bundle["guide"] = {
            "orientation": {
                "schema_version": schema_version,
                "available_top_level_sections": available_sections,
                "section_degradation": section_degradation,
            },
            "error": f"{type(e).__name__}: {e}",
        }
        degradation_collector.record(
            stage="export",
            component="build_bundle_guide",
            affected_outputs=["guide"],
            exc=e,
            fallback="guide section replaced with a minimal orientation payload instead of the full agent operating guide",
            severity="medium",
        )

def _write_bundle(*, bundle, config):
    """Write the bundle as pretty-printed JSON."""

    config.output_path.parent.mkdir(parents=True, exist_ok=True)

    import json

    with config.output_path.open("w", encoding="utf-8") as f:
        json.dump(bundle, f, indent=2, sort_keys=False)


def export_llm_bundle(config: LLMExportConfig) -> Path:
    artifact_dir = config.artifact_dir

    # Instantiated up front (rather than just before `meta` is built) so
    # every optional export-time builder below - not only code_quality /
    # call_graph - can record into the same collector as it runs. See
    # EXPORT_FAILURE_CONTRACT.md (PVIZ-025) for the mandatory/optional
    # classification that decides which builders get a try/except here.
    degradation_collector = DegradationCollector()
    degradation_collector.extend_dicts(read_degradations_artifact(artifact_dir))

    paths = _locate_artifacts(artifact_dir)
    discovery_data, edges, edges_meta, nodefacts_meta_raw, nodes, reachable_data, zones, zones_data = _load_graph_inputs(degradation_collector=degradation_collector, paths=paths)
    folders, merged_folder_index, ruby_folder_index = _build_folder_section(degradation_collector=degradation_collector, paths=paths)
    node_order = _build_node_order(degradation_collector=degradation_collector, nodes=nodes, reachable_data=reachable_data)
    import_summary = _compute_import_summary(degradation_collector=degradation_collector, folders=folders)

    artifacts = _load_language_artifacts(paths)
    ruby_indexes = artifacts.ruby_indexes
    framework_crossruntime, framework_facts_artifacts = _load_framework_artifacts(artifact_dir=artifact_dir, degradation_collector=degradation_collector, paths=paths)
    _attach_java_go_method_symbols(artifacts=artifacts, degradation_collector=degradation_collector, nodes=nodes)

    generated_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    bundled_langs, bundled_languages, derived_language = _derive_bundled_languages(nodes=nodes)
    metrics_summary = _summarize_code_metrics(bundled_languages=bundled_languages, degradation_collector=degradation_collector, merged_folder_index=merged_folder_index)
    meta = _build_meta(bundled_langs=bundled_langs, bundled_languages=bundled_languages, config=config, derived_language=derived_language, edges_meta=edges_meta, generated_at=generated_at, metrics_summary=metrics_summary, ruby_folder_index=ruby_folder_index)

    schema_version = "pviz-llm-bundle@v1.3"

    # PVIZ-053 (PASS-47): the guide slot is reserved here so it stays at the
    # front of the emitted standard JSON, but the guide itself is built only
    # after every optional section builder has run and recorded its
    # degradation (see "Bundle guide (PVIZ-053)" below), so
    # available_top_level_sections lists exactly the sections returned.
    bundle: Dict[str, Any] = {
        "schema_version": schema_version,
        "guide": None,
        "meta": meta,
        "nodes": nodes,
        "edges": edges,
    }

    if zones:
        bundle["zones"] = zones
        # Also keep the raw zones artifact payload if present (context/debug)
        if zones_data is not None and isinstance(zones_data, Mapping):
            bundle["zones_artifact"] = zones_data

    if folders:
        bundle["folders"] = folders

        # IMPORTANT CHANGE (storage-safe default):
        # Previously you embedded the entire merged_folder_index payload into the bundle for context/debug.
        # That can be very large. Default to NOT embedding it, but allow opt-in if config provides a flag.
        include_fi_payload = bool(getattr(config, "include_folder_index_payload", False))
        if include_fi_payload and merged_folder_index is not None and isinstance(merged_folder_index, Mapping):
            bundle["folder_index"] = merged_folder_index

    if node_order:
        bundle["node_order"] = node_order
    _fill_content_hashes(nodes=nodes, repo_root=config.repo_root)
    _add_summary_section(bundle=bundle, degradation_collector=degradation_collector, edges=edges, folders=folders, import_summary=import_summary, meta=meta, node_order=node_order, nodefacts_meta_raw=nodefacts_meta_raw, nodes=nodes, zones=zones)
    _add_architecture_section(bundle=bundle, degradation_collector=degradation_collector, discovery_data=discovery_data, edges=edges, framework_facts_artifacts=framework_facts_artifacts, nodes=nodes, zones=zones, repo_root=config.repo_root)
    _add_code_quality_section(artifacts=artifacts, bundle=bundle, config=config, degradation_collector=degradation_collector, discovery_data=discovery_data, edges=edges, framework_facts_artifacts=framework_facts_artifacts, nodes=nodes, zones=zones)
    _attach_extended_method_symbols(artifacts=artifacts, degradation_collector=degradation_collector, framework_facts_artifacts=framework_facts_artifacts, nodes=nodes)
    _attach_framework_roles(degradation_collector=degradation_collector, framework_facts_artifacts=framework_facts_artifacts, nodes=nodes)
    _add_call_graph_section(artifacts=artifacts, bundle=bundle, config=config, degradation_collector=degradation_collector, nodes=nodes)

    # Fork patch 0020 (A7): the per-language call graphs and method ownership, and the diagnostics population (and
    # its encoded bytes), are not read after build_call_graph and the sidecar write; release them before the final
    # assembly/write.
    artifacts = None
    diagnostic_population = payload = None
    _add_framework_section(bundle=bundle, config=config, degradation_collector=degradation_collector, framework_crossruntime=framework_crossruntime, framework_facts_artifacts=framework_facts_artifacts, meta=meta)
    # Fork patch 0020 (A7): the framework inputs and the sidecar payload are not read after this point.
    _add_shared_configuration(bundle=bundle, degradation_collector=degradation_collector, framework_facts_artifacts=framework_facts_artifacts, nodes=nodes)
    framework_facts_artifacts = framework_crossruntime = fw_payload = fw_bytes = None
    _add_dependency_map(bundle=bundle, degradation_collector=degradation_collector, repo_root=config.repo_root)
    _add_language_analysis(artifact_dir=artifact_dir, bundled_languages=bundled_languages, degradation_collector=degradation_collector, discovery_data=discovery_data, meta=meta)
    _add_indexes_discovery_and_imports(bundle=bundle, degradation_collector=degradation_collector, discovery_data=discovery_data, import_summary=import_summary, nodes=nodes, ruby_indexes=ruby_indexes)
    _add_bundle_guide(bundle=bundle, bundled_languages=bundled_languages, config=config, degradation_collector=degradation_collector, edges=edges, nodes=nodes, schema_version=schema_version)

    # ---- Finalize degradation visibility now that every stage (pipeline +
    # export-time builders + language engine probes + discovery) has had a
    # chance to record into the collector. This must stay the LAST thing
    # written into meta before the bundle is serialized: finalizing earlier
    # silently drops any builder failure recorded after that point (PVIZ-025
    # regression class - see build_discovery, which runs after indexes).
    pipeline_degradations = degradation_collector.to_list()
    meta["pipeline_degradations"] = pipeline_degradations
    meta["analysis_health"] = "degraded" if pipeline_degradations else "complete"
    # 2026-12-11: a degraded language's calls may be missing from call_graph.metrics -- say which, so "few open calls" is not
    # read as "well resolved"
    _cg_metrics = (bundle.get("call_graph") or {}).get("metrics") if isinstance(bundle.get("call_graph"), dict) else None
    if isinstance(_cg_metrics, dict):
        _cg_metrics["degraded_languages"] = sorted({
            str(d.get("language")) for d in pipeline_degradations if isinstance(d, Mapping) and d.get("language")})
    _write_bundle(bundle=bundle, config=config)

    return config.output_path