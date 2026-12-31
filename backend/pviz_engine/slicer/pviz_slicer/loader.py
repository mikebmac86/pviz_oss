# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.loader
==================
Loads standard PViz bundles into a normalized in-memory graph representation
suitable for slicing.

Important
---------
The slicer intentionally uses the standard/full bundle as its source input.

The slicer reads the standard bundle only. The compressed (schema-encoded) bundle was retired on
2026-12-12: nothing produces it, and a file in that form is refused with a clear message.

The normalized graph exposes:
  - nodes: dict[node_id -> NodeRecord]
  - edges_out: dict[node_id -> list[node_id]]   (imports / dependencies)
  - edges_in:  dict[node_id -> list[node_id]]   (importers)
  - edges: list[EdgeRecord]
  - meta: bundle metadata
  - summary: bundle summary stats

Supported standard bundle shapes
--------------------------------
Nodes:
  - bundle["nodefacts"]["nodes"]
  - bundle["nodes"]
  - bundle["nodes"]["nodes"]
  - dict[node_id -> node dict]
  - list[node dict]

Edges:
  - bundle["edges"]
  - bundle["edges"]["edges"]
  - bundle["graph"]["edges"]

Compressed/schema-row bundles are intentionally rejected.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


# ---------------------------------------------------------------------------
# Data model
# ---------------------------------------------------------------------------

@dataclass
class NodeRecord:
    """Normalized node from a standard PViz bundle."""
    node_id: str
    file: str
    name: str
    language: str
    package: Optional[str]

    loc: Optional[int]
    sloc: Optional[int]
    parse_status: str

    importers_count: int
    dependencies_count: int

    scc_id: str
    scc_size: int
    scc_id_runtime: Optional[str] = None
    scc_size_runtime: Optional[int] = None

    comment_lines: Optional[int] = None
    blank_lines: Optional[int] = None
    comment_pct: Optional[float] = None

    imports: List[str] = field(default_factory=list)
    functions: List[str] = field(default_factory=list)
    classes: List[str] = field(default_factory=list)
    globals: List[str] = field(default_factory=list)

    # Generic/legacy facts.
    facts: Dict[str, Any] = field(default_factory=dict)

    # New v1.9+ language-specific facts, keyed by language name:
    #   {"ruby": {...}}, {"kotlin": {...}}, etc.
    language_facts: Dict[str, Any] = field(default_factory=dict)

    _raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class EdgeRecord:
    src: str
    dst: str
    kind: str
    reason: Optional[str] = None
    confidence: Optional[Any] = None
    evidence: Any = None
    _raw: Dict[str, Any] = field(default_factory=dict)


@dataclass
class BundleGraph:
    nodes: Dict[str, NodeRecord]
    edges_out: Dict[str, List[str]]
    edges_in: Dict[str, List[str]]
    edges: List[EdgeRecord]
    meta: Dict[str, Any]
    summary: Dict[str, Any]
    repo_name: str
    node_count: int
    edge_count: int
    call_graph: Dict[str, Any] = field(default_factory=dict)
    # PVIZ-231 (PASS-88): absolute path of the loaded bundle file, so sidecars
    # referenced "beside this bundle" (call_graph.diagnostics_population) can
    # be located; None for graphs not loaded from a file.
    bundle_path: Optional[str] = None
    # FW-07 (campaign PVIZ-FRAMEWORK-20261020, pass F01): the bundle's
    # `framework` section (empty for bundles without framework facts).
    framework: Dict[str, Any] = field(default_factory=dict)
    # REMEDIATION Phase 5 item 4: the bundle's `code_quality` and `folders` sections (dead-code, duplicates
    # and external-deps slices).
    code_quality: Dict[str, Any] = field(default_factory=dict)
    folders: Dict[str, Any] = field(default_factory=dict)
    # 2026-12-02: the bundle's `architecture` section (coupling, rules and their violations: the SARIF export)
    architecture: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Format detection
# ---------------------------------------------------------------------------

def _looks_compressed_bundle(data: Dict[str, Any]) -> bool:
    fmt = data.get("_format", {})
    if isinstance(fmt, dict) and "compression" in fmt:
        return True

    nodes = data.get("nodes")
    return (
        isinstance(nodes, dict)
        and isinstance(nodes.get("schema"), list)
        and isinstance(nodes.get("rows"), list)
        and isinstance(nodes.get("legend"), dict)
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _as_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def _as_optional_int(value: Any) -> Optional[int]:
    try:
        if value is None:
            return None
        return int(value)
    except Exception:
        return None


def _as_optional_float(value: Any) -> Optional[float]:
    try:
        if value is None:
            return None
        return float(value)
    except Exception:
        return None


def _as_list(value: Any) -> List[Any]:
    return value if isinstance(value, list) else []


def _as_dict(value: Any) -> Dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _first_str(*values: Any, default: str = "") -> str:
    for value in values:
        if isinstance(value, str) and value:
            return value
        if value is not None and not isinstance(value, (dict, list, tuple, set)):
            s = str(value)
            if s:
                return s
    return default


def _pick_node_id(raw: Dict[str, Any], fallback: Any = None) -> str:
    return _first_str(
        raw.get("node_id"),
        raw.get("id"),
        raw.get("file"),
        raw.get("path"),
        fallback,
    )


def _pick_file(raw: Dict[str, Any], node_id: str) -> str:
    return _first_str(
        raw.get("file"),
        raw.get("path"),
        raw.get("relpath"),
        raw.get("repo_path"),
        node_id,
    )


def _infer_language_from_language_facts(language_facts: Dict[str, Any]) -> str:
    if len(language_facts) == 1:
        key = next(iter(language_facts.keys()))
        return str(key) if key else ""
    return ""


def _extract_language_facts(raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    Extract language_facts while tolerating older or partially flattened shapes.

    Preferred:
      raw["language_facts"] = {"ruby": {...}}

    Tolerated:
      raw["language_facts"] = {...} with already-language-keyed content
    """
    lf = raw.get("language_facts")
    if isinstance(lf, dict):
        return lf

    return {}


def _pick_language(raw: Dict[str, Any], language_facts: Dict[str, Any]) -> str:
    return _first_str(
        raw.get("language"),
        raw.get("lang"),
        _infer_language_from_language_facts(language_facts),
    )


def _pick_package(raw: Dict[str, Any], language: str, language_facts: Dict[str, Any]) -> Optional[str]:
    direct = raw.get("package") or raw.get("pkg") or raw.get("module_guess")
    if isinstance(direct, str) and direct:
        return direct

    lang_facts = language_facts.get(language) if language else None
    if isinstance(lang_facts, dict):
        symbols = lang_facts.get("symbols")
        if isinstance(symbols, dict):
            pkg = symbols.get("package")
            if isinstance(pkg, str) and pkg:
                return pkg

            declared = symbols.get("declared_types_fq") or symbols.get("declared_types")
            if isinstance(declared, list) and declared:
                first = declared[0]
                if isinstance(first, str) and first:
                    return first

        declarations = lang_facts.get("declarations")
        if isinstance(declarations, list) and declarations:
            first_decl = declarations[0]
            if isinstance(first_decl, dict):
                fq_name = first_decl.get("fq_name") or first_decl.get("name")
                if isinstance(fq_name, str) and fq_name:
                    return fq_name

    return None


def _pick_imports(raw: Dict[str, Any], facts: Dict[str, Any], language_facts: Dict[str, Any]) -> List[Any]:
    imports = raw.get("imports")
    if isinstance(imports, list):
        return imports

    imports = facts.get("imports")
    if isinstance(imports, list):
        return imports

    # Newer Ruby language facts store require/gem specs under language_facts.
    # Keep this as a fallback for generic import-oriented slices.
    collected: List[Any] = []
    for lang_payload in language_facts.values():
        if not isinstance(lang_payload, dict):
            continue

        requires = lang_payload.get("requires")
        if isinstance(requires, list):
            collected.extend(requires)

        symbols = lang_payload.get("symbols")
        if isinstance(symbols, dict):
            raw_imports = symbols.get("imports_all_raw")
            if isinstance(raw_imports, list):
                collected.extend(raw_imports)

    return collected


def _pick_classes(raw: Dict[str, Any], language: str, language_facts: Dict[str, Any]) -> List[Any]:
    classes = raw.get("classes")
    if isinstance(classes, list) and classes:
        return classes

    lang_facts = language_facts.get(language) if language else None
    if isinstance(lang_facts, dict):
        symbols = lang_facts.get("symbols")
        if isinstance(symbols, dict):
            declared = symbols.get("declared_types_fq") or symbols.get("declared_types")
            if isinstance(declared, list):
                return declared

    return _as_list(classes)


def _pick_functions(raw: Dict[str, Any], language: str, language_facts: Dict[str, Any]) -> List[Any]:
    functions = raw.get("functions")
    if isinstance(functions, list) and functions:
        return functions

    lang_facts = language_facts.get(language) if language else None
    if isinstance(lang_facts, dict):
        symbols = lang_facts.get("symbols")
        if isinstance(symbols, dict):
            methods_fq = symbols.get("methods_fq")
            if isinstance(methods_fq, list):
                return methods_fq

        methods = lang_facts.get("methods")
        if isinstance(methods, list):
            out: List[Any] = []
            for m in methods:
                if isinstance(m, dict):
                    out.append(m.get("fq_name") or m.get("name") or m)
                else:
                    out.append(m)
            return out

    return _as_list(functions)


# ---------------------------------------------------------------------------
# Bundle block selection
# ---------------------------------------------------------------------------

def _select_nodes_block(data: Dict[str, Any]) -> Any:
    """
    Find the primary node block in old and new standard bundle shapes.
    """
    nodefacts = data.get("nodefacts")
    if isinstance(nodefacts, dict):
        if isinstance(nodefacts.get("nodes"), (list, dict)):
            return nodefacts.get("nodes")
        return nodefacts

    nodes = data.get("nodes")
    if isinstance(nodes, (list, dict)):
        return nodes

    # Tolerate a graph wrapper if a future export uses it.
    graph = data.get("graph")
    if isinstance(graph, dict) and isinstance(graph.get("nodes"), (list, dict)):
        return graph.get("nodes")

    return {}


def _select_edges_block(data: Dict[str, Any]) -> Any:
    """
    Find the primary edge block in old and new standard bundle shapes.
    """
    edges = data.get("edges")
    if isinstance(edges, (list, dict)):
        return edges

    graph = data.get("graph")
    if isinstance(graph, dict) and isinstance(graph.get("edges"), (list, dict)):
        return graph.get("edges")

    # Some nodefacts-style outputs may carry edges in a nested canonical block.
    canonical = data.get("canonical")
    if isinstance(canonical, dict) and isinstance(canonical.get("edges"), (list, dict)):
        return canonical.get("edges")

    return []


# ---------------------------------------------------------------------------
# Standard bundle decoding
# ---------------------------------------------------------------------------

def _iter_node_items(nodes_block: Any) -> Iterable[Tuple[str, Dict[str, Any]]]:
    """
    Yield (fallback_node_id, raw_node_dict) from common node block shapes.

    Supports:
      - {"nodes": [...]} nested nodefacts-style block
      - dict[node_id -> node dict]
      - list[node dict]
    """
    if isinstance(nodes_block, dict) and isinstance(nodes_block.get("nodes"), (list, dict)):
        nodes_block = nodes_block["nodes"]

    if isinstance(nodes_block, dict):
        for node_id, raw in nodes_block.items():
            if isinstance(raw, dict):
                yield str(node_id), raw
        return

    if isinstance(nodes_block, list):
        for i, raw in enumerate(nodes_block):
            if not isinstance(raw, dict):
                continue
            fallback = raw.get("node_id") or raw.get("id") or raw.get("file") or f"__unknown_{i}"
            yield str(fallback), raw


def _decode_standard_nodes(nodes_block: Any) -> Dict[str, NodeRecord]:
    """
    Decode standard uncompressed nodes.

    Supports:
      - dict[node_id -> node dict]
      - list[node dict]
      - {"nodes": [...]} nested nodefacts-style block
      - NodeFacts v1.9-style language_facts
    """
    nodes: Dict[str, NodeRecord] = {}

    for fallback_node_id, raw in _iter_node_items(nodes_block):
        resolved_node_id = _pick_node_id(raw, fallback_node_id)
        if not resolved_node_id:
            continue

        language_facts = _extract_language_facts(raw)
        facts = _as_dict(raw.get("facts"))

        language = _pick_language(raw, language_facts)
        file_path = _pick_file(raw, resolved_node_id)

        record = NodeRecord(
            node_id=resolved_node_id,
            file=file_path,
            name=_first_str(
                raw.get("name"),
                raw.get("module_guess"),
                Path(file_path).name,
                Path(resolved_node_id).name,
            ),
            language=language,
            package=_pick_package(raw, language, language_facts),

            loc=_as_optional_int(raw.get("loc")),
            sloc=_as_optional_int(raw.get("sloc")),
            comment_lines=_as_optional_int(raw.get("comment_lines")),
            blank_lines=_as_optional_int(raw.get("blank_lines")),
            comment_pct=_as_optional_float(raw.get("comment_pct")),

            parse_status=_first_str(raw.get("parse_status"), default="unknown"),

            importers_count=_as_int(raw.get("importers_count"), 0),
            dependencies_count=_as_int(raw.get("dependencies_count"), 0),

            scc_id=_first_str(raw.get("scc_id"), resolved_node_id),
            scc_size=_as_int(raw.get("scc_size"), 1),
            scc_id_runtime=raw.get("scc_id_runtime"),
            scc_size_runtime=_as_optional_int(raw.get("scc_size_runtime")),

            imports=_pick_imports(raw, facts, language_facts),
            functions=_pick_functions(raw, language, language_facts),
            classes=_pick_classes(raw, language, language_facts),
            globals=_as_list(raw.get("globals")),

            facts=facts,
            language_facts=language_facts,
            _raw=raw,
        )

        nodes[record.node_id] = record

    return nodes


def _iter_edge_dicts(edges_block: Any) -> Iterable[Dict[str, Any]]:
    """
    Yield edge dictionaries from common edge block shapes.

    Supports:
      - list[edge dict]
      - {"edges": [edge dict]}
      - dict[source -> list/dict] is intentionally not treated as standard
        here because grouped edge-list slices are not source bundles.
    """
    if isinstance(edges_block, dict) and isinstance(edges_block.get("edges"), list):
        edges_block = edges_block["edges"]

    if not isinstance(edges_block, list):
        return

    for edge in edges_block:
        if isinstance(edge, dict):
            yield edge


def _decode_standard_edges(edges_block: Any) -> List[EdgeRecord]:
    """
    Decode standard uncompressed edges.

    Supports:
      - list[{"src": ..., "dst": ..., "kind": ...}]
      - {"edges": [...]} nested block

    Preserves optional edge metadata for later evidence/detail slices.
    """
    edges: List[EdgeRecord] = []

    for e in _iter_edge_dicts(edges_block):
        src = _first_str(e.get("src"), e.get("source"), e.get("from"))
        dst = _first_str(e.get("dst"), e.get("target"), e.get("to"))
        kind = _first_str(e.get("kind"), e.get("type"), default="unknown")

        if not src or not dst:
            continue

        edges.append(
            EdgeRecord(
                src=src,
                dst=dst,
                kind=kind,
                reason=e.get("reason"),
                confidence=e.get("confidence"),
                evidence=e.get("evidence"),
                _raw=e,
            )
        )

    return edges


def _build_adjacency(
    nodes: Dict[str, NodeRecord],
    edges: List[EdgeRecord],
) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    edges_out: Dict[str, List[str]] = {nid: [] for nid in nodes}
    edges_in: Dict[str, List[str]] = {nid: [] for nid in nodes}

    for e in edges:
        if e.src in edges_out and e.dst in nodes:
            edges_out[e.src].append(e.dst)
        if e.dst in edges_in and e.src in nodes:
            edges_in[e.dst].append(e.src)

    return edges_out, edges_in


def _derive_repo_name(path: Path, meta: Dict[str, Any], data: Dict[str, Any]) -> str:
    for key in ("repo_name", "repo", "repository", "home_id"):
        value = meta.get(key)
        if isinstance(value, str) and value:
            return value

    bundle = data.get("bundle")
    if isinstance(bundle, dict):
        for key in ("repo_name", "repo", "repository"):
            value = bundle.get(key)
            if isinstance(value, str) and value:
                return value

    return path.stem.replace("_bundle", "")


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def load_bundle(path: str | Path) -> BundleGraph:
    """
    Load a PViz bundle (the standard form) and return a normalized BundleGraph. A compressed (schema-encoded)
    bundle, a format that is no longer produced, is refused.
    """
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(f"Bundle file not found: {path}")

    with path.open(encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict):
        raise ValueError(f"Bundle must be a JSON object, got {type(data)}")

    if _looks_compressed_bundle(data):
        raise ValueError(
            "This is a compressed (schema-encoded) bundle. That format is no longer produced or read; "
            "use the standard bundle (bundle.json) of the analysis."
        )

    meta = _as_dict(data.get("meta"))
    # 2026-12-03 (review): the engine record is a top-level key of the bundle; the tools read it from `meta` (the
    # SARIF tool version and the diff's engine check found none)
    if isinstance(data.get("pviz_engine"), dict) and "pviz_engine" not in meta:
        meta = {**meta, "pviz_engine": data["pviz_engine"]}
    summary = _as_dict(data.get("summary"))

    nodes_block = _select_nodes_block(data)
    edges_block = _select_edges_block(data)

    nodes = _decode_standard_nodes(nodes_block)
    edges = _decode_standard_edges(edges_block)

    if not nodes:
        top_keys = ", ".join(sorted(str(k) for k in data.keys())[:25])
        raise ValueError(
            "Bundle contains no decodable nodes. "
            "Expected nodefacts.nodes, nodes, nodes.nodes, or graph.nodes. "
            f"Top-level keys seen: {top_keys}"
        )

    edges_out, edges_in = _build_adjacency(nodes, edges)

    repo_name = _derive_repo_name(path, meta, data)
    call_graph = _as_dict(data.get("call_graph"))

    return BundleGraph(
        nodes=nodes,
        edges_out=edges_out,
        edges_in=edges_in,
        edges=edges,
        meta=meta,
        summary=summary,
        repo_name=str(repo_name),
        node_count=len(nodes),
        edge_count=len(edges),
        call_graph=call_graph,
        bundle_path=str(path.resolve()),
        framework=_as_dict(data.get("framework")),
        code_quality=_as_dict(data.get("code_quality")),
        architecture=_as_dict(data.get("architecture")),
        folders=_as_dict(data.get("folders")),
    )