# SPDX-License-Identifier: AGPL-3.0-only
# i_o/export_llm_json/edge_evidence_keys.py
"""
File-graph edge evidence keys (PVIZ-253, campaign PVIZ-FRAMEWORK-20261020,
pass F09).

`EDGE_EVIDENCE_KEYS` documents every key a producer can write into a bundle
edge's `evidence` mapping (top level and `observations[*].evidence`): the
producing module, the edge kinds that carry it, the value shape and its
meaning. It is published as guide.schema_reference.edge_evidence_keys next to
the per-bundle observed counts (`observed_in_this_bundle`, like
external_edge_targets); an observed key missing here is listed there as
"undocumented" instead of being hidden. tests/test_framework_f09_surfaces.py
scans the producers so a new key cannot ship undocumented.

Go and Java file edges carry no evidence mapping. Ruby keeps a LIST of
observations (never exported: build_edges copies mapping evidence only).
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, Iterable, Mapping

_TS = "analyzer/ts/build_artifacts.py"
_KT = "analyzer/kotlin/kotlin_build_artifacts.py"
_RS = "analyzer/rust/rust_build_artifacts.py"
_PY = "analyzer_store/edge_pass.py"
_KT_KINDS = "kotlin:symbol:internal, kotlin:constructs"

EDGE_EVIDENCE_KEYS: Dict[str, Dict[str, str]] = {
    # TS/JS import + semantic edges
    "kind": {"producer": _TS, "edge_kinds": "TS/JS import/require/reexport/dynamic_import, ts:extends, ts:implements, "
             "ts:constructs", "shape": "str", "semantics": "evidence family: 'ts_import' for imports, else the edge kind"},
    "token": {"producer": _TS, "edge_kinds": "TS/JS import/require/reexport/dynamic_import", "shape": "str",
              "semantics": "import statement form (import, require, reexport, dynamic_import)"},
    "confidence": {"producer": _TS, "edge_kinds": "TS/JS import and semantic edges", "shape": "float",
                   "semantics": "producer confidence of this observation (0.8 imports; 0.8/0.75/0.6 extends/implements/"
                   "constructs)"},
    "reason": {"producer": _TS, "edge_kinds": "TS/JS import and semantic edges", "shape": "str",
               "semantics": "readable resolution text, e.g. import './x' or a heritage resolution note"},
    "spec_clean": {"producer": _TS, "edge_kinds": "TS/JS import edges", "shape": "str",
                   "semantics": "the import specifier without query / hash"},
    "loc": {"producer": _TS, "edge_kinds": "TS/JS import edges (when the location is known)",
            "shape": "{line:int, col:int}", "semantics": "source position of the import statement"},
    # Kotlin symbol-evidence summary (one record per collapsed edge)
    "record_format": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "str",
                      "semantics": "schema tag of the compact summary ('symbol_evidence_summary_v1')"},
    "evidence_class": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "str",
                       "semantics": "mixed_old_new | new_route_only | old_route_only: which resolution routes back the edge"},
    "observation_count": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "int",
                          "semantics": "resolver records collapsed into this summary"},
    "resolution": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "list[str]",
                   "semantics": "distinct resolver routes used"},
    "matched_symbols": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "list[str]",
                        "semantics": "distinct referenced symbol names in the target file"},
    "source_kinds": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "list[str]",
                     "semantics": "syntactic source kinds of the references (type_reference, call, ...)"},
    "provider_declaration_kinds": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "list[str]",
                                   "semantics": "declaration kinds of the referenced target symbols"},
    "reference_roles": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "list[str]",
                        "semantics": "reference roles (primary_type, ...)"},
    "imported_packages": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "list[str]",
                          "semantics": "imported / wildcard packages that took part in resolution"},
    "qualified": {"producer": _KT, "edge_kinds": _KT_KINDS, "shape": "bool",
                  "semantics": "true when any reference was qualified"},
    "is_unqualified": {"producer": _KT, "edge_kinds": _KT_KINDS + " (when the records carry it)", "shape": "bool",
                       "semantics": "true when every reference was unqualified"},
    "is_eligible_for_symbol_resolution": {"producer": _KT, "edge_kinds": _KT_KINDS + " (when the records carry it)",
                                          "shape": "bool",
                                          "semantics": "true when every reference was eligible for symbol resolution"},
    "new_route_proof_count": {"producer": _KT, "edge_kinds": _KT_KINDS + " (evidence_class new_route_only)",
                              "shape": "int", "semantics": "distinct proof tuples from the new resolution routes"},
    "new_route_proofs": {"producer": _KT, "edge_kinds": _KT_KINDS + " (evidence_class new_route_only)",
                         "shape": "list[{resolution, matched_symbol, source_kind, provider_declaration_kind}]",
                         "semantics": "up to 8 sorted proof tuples"},
    "new_route_proofs_truncated": {"producer": _KT, "edge_kinds": _KT_KINDS + " (more than 8 proofs)", "shape": "bool",
                                   "semantics": "true when new_route_proofs was cut"},
    # Rust
    "implemented_traits": {"producer": _RS, "edge_kinds": "rust:impl:trait", "shape": "list[str]",
                           "semantics": "trait names the source file implements from the target file"},
    "referenced_types": {"producer": _RS, "edge_kinds": "rust:dep:internal (configurable kind), rust:type_ref",
                         "shape": "list[str]", "semantics": "type identifiers of the target the source refers to"},
    # Python (edge_pass)
    "class": {"producer": _PY, "edge_kinds": "Python inherit", "shape": "str",
              "semantics": "the subclass declared in the source file"},
    "base": {"producer": _PY, "edge_kinds": "Python inherit", "shape": "str",
             "semantics": "the base-class expression as written"},
    "declared_class": {"producer": _PY, "edge_kinds": "Python inherit, construct", "shape": "str",
                       "semantics": "the class's declared name in the target file (the credited identity, PVIZ-229)"},
    "class_used": {"producer": _PY, "edge_kinds": "Python construct", "shape": "str",
                   "semantics": "the constructed class name as used"},
    "local_names": {"producer": _PY, "edge_kinds": "Python construct (exact path, when aliases exist)",
                    "shape": "list[str]", "semantics": "local spellings / aliases binding the class in the consumer"},
    "python_import_bindings": {"producer": _PY + " (records from analyzer_store/call_graph_python.py)",
                               "edge_kinds": "Python import", "shape": "list[{local, imported, line, scope, status, "
                               "type_checking?}]", "semantics": "one record per import binding with its status (used, "
                               "unused, reexport_*, future, noqa_declared, side_effect_*, string_reference, "
                               "dynamic_scope, ...)"},
}


def observed_evidence_keys(edges: Iterable[Any]) -> Counter:
    """key -> number of bundle edges whose evidence (top level or any
    observation) carries it."""
    counts: Counter = Counter()
    for e in edges:
        if not isinstance(e, Mapping):
            continue
        keys = set()
        ev = e.get("evidence")
        if isinstance(ev, Mapping):
            keys.update(str(k) for k in ev)
        for o in e.get("observations") or ():
            if isinstance(o, Mapping) and isinstance(o.get("evidence"), Mapping):
                keys.update(str(k) for k in o["evidence"])
        counts.update(keys)
    return counts


def edge_evidence_reference(edges: Iterable[Any]) -> Dict[str, Any]:
    observed = observed_evidence_keys(edges)
    return {
        "rule": ("edges[].evidence (and observations[].evidence) is producer provenance. Keys depend on the "
                 "language producer; Go and Java file edges carry none. slicer `edge-list --evidence` prints "
                 "every edge's evidence."),
        "keys": {k: dict(v) for k, v in sorted(EDGE_EVIDENCE_KEYS.items())},
        "observed_in_this_bundle": {
            k: {"edges": n, "documented": k in EDGE_EVIDENCE_KEYS} for k, n in sorted(observed.items())
        },
    }
