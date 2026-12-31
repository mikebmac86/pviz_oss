# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple
import time

from analyzer_store.types import FileEntry, FolderIndex, NODEFACTS_SCHEMA
from adapters.canonical import to_posix
from analyzer.kotlin.kotlin_nodefacts_symbols import NodeFactsSymbols, parse_symbols_for_nodefacts
from analyzer.kotlin.kotlin_canonical import resolve_kotlin_type_name
from analyzer.degree_counts import apply_degree_fields, count_importers
from analyzer.scc_labels import scc_from_deps

try:
    from diagnostics.logging import log_event
except Exception:
    def log_event(*_a, **_k):
        return


def _upgrade_status(cur: str, new: str) -> str:
    rank = {"ok": 0, "warn": 1, "error": 2}
    c = cur or "ok"
    n = new or "ok"
    return n if rank.get(n, 0) > rank.get(c, 0) else c


def _name_from_id(node_id: str) -> str:
    s = str(node_id or "").strip()
    if "/" in s:
        return s.rsplit("/", 1)[-1]
    if "." in s:
        return s.rsplit(".", 1)[-1]
    return s


def _stub_node(node_id: str) -> Dict[str, Any]:
    return {
        "id": node_id,
        "name": _name_from_id(node_id),
        "language": "kotlin",
        "lang": "kotlin",
        "imports": (),
        "exports": (),
        "classes": (),
        "interfaces": (),
        "objects": (),
        "enums": (),
        "type_aliases": (),
        "functions": (),
        "globals": (),
        "annotations": (),
        "annotation_classes": (),
        "imports_all_raw": (),
        "imports_external": (),
        "language_facts": {},
        "is_test": False,
        "gen_seq": 0,
        "importers_count": 0,
        "dependencies_count": 0,
        "scc_id": "",
        "scc_size": 1,
        "file": node_id,
        "hash": None,
        "loc": None,
        "sloc": None,
        "comment_lines": None,
        "blank_lines": None,
        "comment_pct": None,
        "file_count": 0,
        "size_bytes": None,
        "mtime": None,
        "du": None,
        "dd": None,
        "parse_status": "warn",
        "crosstalk_candidates_kotlin_v1": (),
        "package": None,
        "declared_types": (),
        "declared_types_fq": (),
        "public_exports": (),
    }


def _cache_get(parse_cache: Dict[str, Any], *, rel_file: str, fe_id: str, repo_root: Path) -> Optional[Any]:
    for key in (rel_file, to_posix(rel_file), fe_id, to_posix(fe_id)):
        if key and key in parse_cache:
            return parse_cache[key]
    try:
        abs_key = str((repo_root / rel_file).resolve(strict=False))
        if abs_key in parse_cache:
            return parse_cache[abs_key]
    except Exception:
        pass
    return None


def _file_entry_is_test(fe: FileEntry) -> bool:
    """
    Read Kotlin test provenance recorded by kotlin_folder_index.

    Missing or malformed legacy metadata remains non-test. The final summary
    layer may still apply path/name heuristics for legacy bundles.
    """
    language_facts = getattr(fe, "language_facts", None)
    if not isinstance(language_facts, Mapping):
        return False

    kotlin_facts = language_facts.get("kotlin")
    if not isinstance(kotlin_facts, Mapping):
        return False

    return kotlin_facts.get("is_test_file") is True



# ---------------------------------------------------------------------------
# Compact symbol-evidence representation
# ---------------------------------------------------------------------------

# These routes were introduced by Kotlin Level 2. They are the sole basis for
# a new graph edge when an edge has no older-route evidence attached.
_NEW_SYMBOL_RESOLUTIONS: Set[str] = {
    "same_package_type_reference",
    "same_package_annotation_reference",
    "wildcard_import_type_reference",
    "wildcard_import_annotation_reference",
}


def _record_text(record: Mapping[str, object], key: str) -> Optional[str]:
    value = record.get(key)
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _record_text_list(record: Mapping[str, object], key: str) -> List[str]:
    value = record.get(key)
    if not isinstance(value, (list, tuple, set, frozenset)):
        return []
    return sorted({str(item).strip() for item in value if str(item).strip()})


def _compact_symbol_candidate_records(
    records: Iterable[Mapping[str, object]],
    *,
    max_new_route_proofs: int = 8,
) -> Dict[str, object]:
    """
    Collapse occurrence-level resolver records into one bounded edge summary.

    FolderIndex owns raw resolver evidence while it is building candidates.
    NodeFacts and final edge artifacts should retain graph-level proof, not
    every source occurrence.  New-route-only edges retain representative proof
    tuples because those records are the basis for the emitted relationship;
    mixed and old-route-only edges retain only aggregate corroboration.
    """
    clean_records = [dict(record) for record in records if isinstance(record, Mapping)]

    resolutions = sorted(
        {
            value
            for record in clean_records
            for value in [_record_text(record, "resolution")]
            if value
        }
    )
    new_resolutions = sorted(
        resolution
        for resolution in resolutions
        if resolution in _NEW_SYMBOL_RESOLUTIONS
    )
    old_resolutions = sorted(
        resolution
        for resolution in resolutions
        if resolution not in _NEW_SYMBOL_RESOLUTIONS
    )

    if new_resolutions and old_resolutions:
        evidence_class = "mixed_old_new"
    elif new_resolutions:
        evidence_class = "new_route_only"
    else:
        evidence_class = "old_route_only"

    summary: Dict[str, object] = {
        "record_format": "symbol_evidence_summary_v1",
        "evidence_class": evidence_class,
        "observation_count": len(clean_records),
        "resolution": resolutions,
        "matched_symbols": sorted(
            {
                value
                for record in clean_records
                for value in [_record_text(record, "matched_symbol")]
                if value
            }
        ),
        "source_kinds": sorted(
            {
                value
                for record in clean_records
                for value in [_record_text(record, "source_kind")]
                if value
            }
        ),
        "provider_declaration_kinds": sorted(
            {
                value
                for record in clean_records
                for value in [_record_text(record, "provider_declaration_kind")]
                if value
            }
        ),
        "reference_roles": sorted(
            {
                value
                for record in clean_records
                for value in [_record_text(record, "reference_role")]
                if value
            }
        ),
        "imported_packages": sorted(
            {
                package
                for record in clean_records
                for package in _record_text_list(record, "imported_packages")
            }
        ),
        "qualified": any(record.get("qualified") is True for record in clean_records),
    }

    unqualified_values = [
        record.get("is_unqualified")
        for record in clean_records
        if "is_unqualified" in record
    ]
    if unqualified_values:
        summary["is_unqualified"] = all(value is True for value in unqualified_values)

    eligible_values = [
        record.get("is_eligible_for_symbol_resolution")
        for record in clean_records
        if "is_eligible_for_symbol_resolution" in record
    ]
    if eligible_values:
        summary["is_eligible_for_symbol_resolution"] = all(
            value is True for value in eligible_values
        )

    # Preserve compact, field-level proof only where a Level 2 route is the
    # entire basis for the graph edge. Deliberately exclude raw source text and
    # line/column locations from the default bundle payload.
    if evidence_class == "new_route_only":
        proofs: List[Dict[str, str]] = []
        seen: Set[Tuple[str, str, str, str]] = set()

        for record in clean_records:
            resolution = _record_text(record, "resolution")
            if resolution not in _NEW_SYMBOL_RESOLUTIONS:
                continue

            proof_key = (
                resolution or "",
                _record_text(record, "matched_symbol") or "",
                _record_text(record, "source_kind") or "",
                _record_text(record, "provider_declaration_kind") or "",
            )
            if proof_key in seen:
                continue
            seen.add(proof_key)

            proofs.append(
                {
                    "resolution": proof_key[0],
                    "matched_symbol": proof_key[1],
                    "source_kind": proof_key[2],
                    "provider_declaration_kind": proof_key[3],
                }
            )

        proofs.sort(
            key=lambda proof: (
                proof["resolution"],
                proof["matched_symbol"],
                proof["source_kind"],
                proof["provider_declaration_kind"],
            )
        )
        summary["new_route_proof_count"] = len(proofs)
        summary["new_route_proofs"] = proofs[:max_new_route_proofs]
        if len(proofs) > max_new_route_proofs:
            summary["new_route_proofs_truncated"] = True

    return summary


def build_nodefacts_from_folder_index(
    idx: FolderIndex,
    *,
    repo_root: Path,
    cfg: Any,
    module_name: Optional[str] = None,
) -> Dict[str, Any]:
    t0 = time.perf_counter()
    repo_root = Path(repo_root).resolve()
    files = getattr(idx, "files", {}) or {}

    node_id_space = str(getattr(cfg, "kotlin_node_id_space", "file") or "file").strip().lower()
    parse_cache = getattr(cfg, "kotlin_parse_cache", None)
    file_id_to_package: Dict[str, str] = dict(getattr(cfg, "kotlin_file_id_to_package", {}) or {})

    if node_id_space == "package" and not file_id_to_package:
        node_id_space = "file"

    fe_list: List[FileEntry] = [fe for fe in files.values() if isinstance(fe, FileEntry)]
    fe_list.sort(
        key=lambda fe: (
            to_posix(str(getattr(fe, "id", "") or "")),
            to_posix(str(getattr(fe, "file", "") or "")),
        )
    )

    by_node: Dict[str, Dict[str, Any]] = {}
    deps_by_node: Dict[str, Set[str]] = {}
    node_loc_total: Dict[str, int] = {}
    node_sloc_total: Dict[str, int] = {}
    node_comment_lines_total: Dict[str, int] = {}
    node_blank_lines_total: Dict[str, int] = {}
    node_file_count: Dict[str, int] = {}
    node_test_file_count: Dict[str, int] = {}
    node_source_file_count: Dict[str, int] = {}
    parsed_ok = parsed_warn = parsed_err = 0

    def _node_id_for_file(fe: FileEntry) -> str:
        fid = to_posix(str(getattr(fe, "id", "") or "").strip())
        return file_id_to_package.get(fid, "") if node_id_space == "package" else fid

    for fe in fe_list:
        rel_file = str(getattr(fe, "file", "") or "").strip()
        fe_id = to_posix(str(getattr(fe, "id", "") or "").strip())

        if not rel_file or not fe_id:
            continue

        cached = (
            _cache_get(parse_cache, rel_file=rel_file, fe_id=fe_id, repo_root=repo_root)
            if isinstance(parse_cache, dict)
            else None
        )

        syms = parse_symbols_for_nodefacts(
            cached if cached is not None else (repo_root / rel_file).resolve(strict=False),
            cfg,
        )

        node_id = _node_id_for_file(fe)
        if not node_id:
            continue

        is_test_file = _file_entry_is_test(fe)

        status = _upgrade_status(str(getattr(fe, "parse_status", "ok") or "ok"), syms.parse_status)

        if status == "ok":
            parsed_ok += 1
        elif status == "warn":
            parsed_warn += 1
        else:
            parsed_err += 1

        fe_loc = int(getattr(fe, "loc", 0) or 0)
        fe_sloc = int(getattr(fe, "sloc", 0) or 0)
        fe_comment_lines = int(getattr(fe, "comment_lines", 0) or 0)
        fe_blank_lines = int(getattr(fe, "blank_lines", 0) or 0)

        node_loc_total[node_id] = node_loc_total.get(node_id, 0) + max(fe_loc, 0)
        node_sloc_total[node_id] = node_sloc_total.get(node_id, 0) + max(fe_sloc, 0)
        node_comment_lines_total[node_id] = node_comment_lines_total.get(node_id, 0) + max(fe_comment_lines, 0)
        node_blank_lines_total[node_id] = node_blank_lines_total.get(node_id, 0) + max(fe_blank_lines, 0)
        node_file_count[node_id] = node_file_count.get(node_id, 0) + 1
        if is_test_file:
            node_test_file_count[node_id] = node_test_file_count.get(node_id, 0) + 1
        else:
            node_source_file_count[node_id] = node_source_file_count.get(node_id, 0) + 1

        if node_id not in by_node:
            by_node[node_id] = {
                "id": node_id,
                "name": _name_from_id(node_id),
                "language": "kotlin",
                "lang": "kotlin",
                "imports": (),
                "importers_count": 0,
                "dependencies_count": 0,
                "exports": (),
                "classes": (),
                "interfaces": (),
                "objects": (),
                "enums": (),
                "type_aliases": (),
                "functions": (),
                "globals": (),
                "annotations": (),
                "annotation_classes": (),
                "imports_all_raw": (),
                "imports_external": (),
                "language_facts": {},
                "is_test": False,
                "package": syms.package,
                "declared_types": (),
                "declared_types_fq": (),
                "public_exports": (),
                "gen_seq": 0,
                "scc_id": "",
                "scc_size": 1,
                "file": rel_file,
                "hash": getattr(fe, "hash", None),
                "loc": 0,
                "sloc": 0,
                "comment_lines": 0,
                "blank_lines": 0,
                "comment_pct": None,
                "file_count": 0,
                "size_bytes": getattr(fe, "size_bytes", None),
                "mtime": getattr(fe, "mtime", None),
                "du": None,
                "dd": None,
                "parse_status": status,
                "crosstalk_candidates_kotlin_v1": (),
                "__acc_exports": set(),
                "__acc_classes": set(),
                "__acc_interfaces": set(),
                "__acc_objects": set(),
                "__acc_enums": set(),
                "__acc_type_aliases": set(),
                "__acc_functions": set(),
                "__acc_globals": set(),
                "__acc_declared_types": set(),
                "__acc_declared_types_fq": set(),
                "__acc_public_exports": set(),
                "__acc_annotations": set(),
                "__acc_annotation_classes": set(),
                "__acc_imports_all_raw": set(),
                "__acc_imports_external": set(),
                "__acc_symbol_candidates": {},
                "__acc_function_symbols": {},
                "__acc_property_visibility": {},
                "__acc_local_members": set(),
                "__call_reference_count": 0,
                "__call_reference_unqualified_direct_count": 0,
                "__call_reference_eligible_count": 0,
                "__call_reference_shadowed_count": 0,
                "__type_reference_count": 0,
                "__type_reference_unqualified_count": 0,
                "__type_reference_eligible_count": 0,
                "__type_parameter_reference_count": 0,
                "__annotation_reference_count": 0,
                "__annotation_reference_eligible_count": 0,
            }
        else:
            by_node[node_id]["parse_status"] = _upgrade_status(
                by_node[node_id].get("parse_status", "ok"),
                status,
            )

        node = by_node[node_id]

        if syms.package:
            node["package"] = syms.package

        for k, vals in {
            "exports": syms.exports,
            "classes": syms.classes,
            "interfaces": syms.interfaces,
            "objects": syms.objects,
            "enums": syms.enums,
            "type_aliases": syms.type_aliases,
            "functions": syms.functions,
            "globals": syms.globals,
            "declared_types": syms.declared_types,
            "declared_types_fq": syms.declared_types_fq,
            "public_exports": syms.public_exports,
            "annotations": syms.annotations,
            "annotation_classes": getattr(syms, "annotation_classes", ()) or (),
            "imports_all_raw": syms.imports_all_raw,
            "imports_external": syms.imports_external,
        }.items():
            acc = node.get(f"__acc_{k}")
            if isinstance(acc, set):
                for v in vals or ():
                    if str(v).strip():
                        acc.add(str(v).strip())

        raw_acc = node.get("__acc_imports_all_raw")
        if isinstance(raw_acc, set):
            for raw in (getattr(fe, "imports_all", None) or ()):
                spec = str(raw or "").strip()
                if spec:
                    raw_acc.add(spec)

        ext_acc = node.get("__acc_imports_external")
        if isinstance(ext_acc, set):
            for raw in (getattr(fe, "imports_external", None) or ()):
                spec = str(raw or "").strip()
                if spec:
                    ext_acc.add(spec)

        # PVIZ-212 (PASS-74): local-classifier member declarations.
        lm_acc = node.get("__acc_local_members")
        if isinstance(lm_acc, set):
            lm_acc.update(str(x) for x in (getattr(syms, "local_member_functions", ()) or ()) if str(x).strip())

        # PASS-26: exact function -> canonical call-graph symbol(s) map.
        fsym_acc = node.get("__acc_function_symbols")
        if isinstance(fsym_acc, dict):
            for fname, symbols in getattr(syms, "function_symbols", ()) or ():
                bucket = fsym_acc.setdefault(str(fname), set())
                for sym in symbols or ():
                    if str(sym).strip():
                        bucket.add(str(sym).strip())

        # PVIZ-249 (PASS-89): property name -> declared visibilities.
        pvis_acc = node.get("__acc_property_visibility")
        if isinstance(pvis_acc, dict):
            for pname, visibilities in getattr(syms, "property_visibility", ()) or ():
                pvis_acc.setdefault(str(pname), set()).update(
                    str(v).strip() for v in (visibilities or ()) if str(v).strip()
                )

        candidate_acc = node.get("__acc_symbol_candidates")
        fe_facts = getattr(fe, "language_facts", None)
        fe_kotlin = fe_facts.get("kotlin") if isinstance(fe_facts, Mapping) else None
        candidates = fe_kotlin.get("symbol_reference_candidates") if isinstance(fe_kotlin, Mapping) else None
        if isinstance(candidate_acc, dict) and isinstance(candidates, Mapping):
            for target, records in candidates.items():
                bucket = candidate_acc.setdefault(str(target), [])
                for record in records if isinstance(records, list) else []:
                    if isinstance(record, Mapping) and dict(record) not in bucket:
                        bucket.append(dict(record))

        # Raw callable/type/annotation observations are intentionally not copied
        # into NodeFacts. The folder-index resolver consumes them; successful
        # resolutions remain in symbol_reference_candidates / edges, while the
        # parser-side counters below preserve compact auditability without
        # recreating raw evidence payload duplication.
        for attr in (
            "call_reference_count",
            "call_reference_unqualified_direct_count",
            "call_reference_eligible_count",
            "call_reference_shadowed_count",
            "type_reference_count",
            "type_reference_unqualified_count",
            "type_reference_eligible_count",
            "type_parameter_reference_count",
            "annotation_reference_count",
            "annotation_reference_eligible_count",
        ):
            try:
                value = max(0, int(getattr(syms, attr, 0) or 0))
            except (TypeError, ValueError):
                value = 0
            node[f"__{attr}"] = int(node.get(f"__{attr}", 0) or 0) + value

    import_targets: List[str] = []

    for fe in fe_list:
        src_file = to_posix(str(getattr(fe, "id", "") or "").strip())
        src = file_id_to_package.get(src_file, "") if node_id_space == "package" else src_file

        if not src:
            continue

        deps = deps_by_node.setdefault(src, set())

        # Structural SCCs are import-graph SCCs. ``symbol_internal`` is
        # heuristic/non-structural evidence and must not create conceptual
        # cycles merely because a resolver found a plausible symbol target.
        combined_deps: Set[str] = set()
        combined_deps.update(getattr(fe, "imports_internal", ()) or ())

        # Once per resolved import occurrence: each file counts a target
        # node once (its imports_internal set), as the pre-PASS-54 Kotlin
        # map did; in file mode this is exactly one per (src, dst) edge.
        file_targets: Set[str] = set()
        for dst0 in combined_deps:
            dst_file = to_posix(str(dst0 or "").strip())
            dst = file_id_to_package.get(dst_file, "") if node_id_space == "package" else dst_file

            if dst and dst != src:
                deps.add(dst)
                file_targets.add(dst)
        import_targets.extend(sorted(file_targets))

    importers_count = count_importers(import_targets)

    for src, deps in deps_by_node.items():
        by_node.setdefault(src, _stub_node(src))
        for dst in deps:
            by_node.setdefault(dst, _stub_node(dst))

    # PVIZ-175 (PASS-67): Kotlin store nodefacts publish the structural
    # import graph like every other language builder (Java/Rust/Go/Ruby):
    # `imports` = sorted resolved internal dependency nodes, degrees via the
    # shared analyzer/degree_counts helper, import-graph SCCs via the shared
    # iterative Tarjan (analyzer/scc_labels.scc_from_deps). Heuristic
    # symbol_internal evidence stays out of all three (see above).
    scc_id_by_node, scc_size_by_id = scc_from_deps(by_node.keys(), deps_by_node)

    for nid, node in by_node.items():
        deps = deps_by_node.get(nid, set())
        node["imports"] = tuple(sorted(deps))
        apply_degree_fields(node, nid, deps, importers_count)
        sid = scc_id_by_node.get(nid, nid)
        node["scc_id"] = sid
        node["scc_size"] = scc_size_by_id.get(sid, 1)

        loc_total = int(node_loc_total.get(nid, 0))
        comment_total = int(node_comment_lines_total.get(nid, 0))

        node["loc"] = loc_total
        node["sloc"] = int(node_sloc_total.get(nid, 0))
        node["comment_lines"] = comment_total
        node["blank_lines"] = int(node_blank_lines_total.get(nid, 0))
        node["comment_pct"] = (comment_total / loc_total) if loc_total else None
        node["file_count"] = int(node_file_count.get(nid, 0))

        test_file_count = int(node_test_file_count.get(nid, 0))
        source_file_count = int(node_source_file_count.get(nid, 0))
        node["is_test"] = bool(test_file_count > 0 and source_file_count == 0)
        node["contains_test_files"] = bool(test_file_count > 0)
        node["contains_source_files"] = bool(source_file_count > 0)

    for node in by_node.values():
        for k in (
            "exports",
            "classes",
            "interfaces",
            "objects",
            "enums",
            "type_aliases",
            "functions",
            "globals",
            "declared_types",
            "declared_types_fq",
            "public_exports",
            "annotations",
            "annotation_classes",
            "imports_all_raw",
            "imports_external",
        ):
            acc = node.pop(f"__acc_{k}", None)
            if isinstance(acc, set):
                node[k] = tuple(sorted(acc))

        kotlin_facts: Dict[str, Any] = {}

        if node.get("package"):
            kotlin_facts["package"] = node.get("package")

        # ``imports_all_raw`` and ``imports_external`` are canonical NodeFacts
        # fields. Do not mirror either list under ``language_facts.kotlin``:
        # both were byte-for-byte duplicates in file-mode Kotlin nodes and
        # add no language-specific semantics here.
        #
        # Successful symbol resolution remains in ``symbol_reference_candidates``;
        # raw parser call observations are intentionally not copied into
        # NodeFacts.

        if node.get("is_test") is True:
            kotlin_facts["is_test_file"] = True
        elif node.get("contains_test_files") is True:
            # Package-mode nodes can combine production and test source files.
            # Keep their provenance without mislabeling a mixed node as test-only.
            kotlin_facts["contains_test_files"] = True

        for old_key, fact_key in (
            ("classes", "classes"),
            ("interfaces", "interfaces"),
            ("objects", "objects"),
            ("enums", "enums"),
            ("type_aliases", "type_aliases"),
            ("functions", "functions"),
            ("globals", "globals"),
            ("annotations", "annotations"),
            ("annotation_classes", "annotation_classes"),
            ("declared_types", "declared_types"),
            ("declared_types_fq", "declared_types_fq"),
            ("public_exports", "public_exports"),
        ):
            if node.get(old_key):
                kotlin_facts[fact_key] = list(node.get(old_key) or ())

        # PASS-26 (PVIZ-043/PVIZ-044): consumed by dead_code.py so
        # call-graph evidence is credited to the exact declaration. The key
        # name deliberately avoids dead_code's usage-key vocabulary
        # (ref/call/usage/...) -- these are declarations, not uses.
        fsyms = node.pop("__acc_function_symbols", None)
        if isinstance(fsyms, dict) and fsyms:
            kotlin_facts["function_symbols"] = {
                k: sorted(v) for k, v in sorted(fsyms.items()) if v
            }
        # PVIZ-249 (PASS-89): declared visibility per `globals` name (consumed
        # by dead_code via kotlin_dead_code_api; declarations, not uses).
        pvis = node.pop("__acc_property_visibility", None)
        if isinstance(pvis, dict) and pvis:
            kotlin_facts["property_visibility"] = {
                k: sorted(v) for k, v in sorted(pvis.items()) if v
            }
        # PVIZ-212 (PASS-74): own member functions of object literals / local
        # classes, by canonical chain symbol name (`p.C.f.L.m`). Declarations
        # only -- kept out of `functions` (their dead-code candidates are the
        # owner-qualified method_ownership records).
        local_members = node.pop("__acc_local_members", None)
        if isinstance(local_members, set) and local_members:
            kotlin_facts["local_classifier_members"] = sorted(local_members)

        candidates = node.pop("__acc_symbol_candidates", None)
        if isinstance(candidates, dict) and candidates:
            # Preserve the established target -> list shape for downstream
            # compatibility, but replace raw occurrence records with one
            # compact summary per target edge.
            compact_candidates: Dict[str, List[Dict[str, object]]] = {}
            for target, records in sorted(candidates.items()):
                raw_records = (
                    records
                    if isinstance(records, list)
                    else []
                )
                summary = _compact_symbol_candidate_records(raw_records)
                if int(summary.get("observation_count", 0) or 0) > 0:
                    compact_candidates[str(target)] = [summary]

            if compact_candidates:
                kotlin_facts["symbol_reference_candidates"] = compact_candidates

        call_counts = {
            "call_reference_count": int(
                node.pop("__call_reference_count", 0) or 0
            ),
            "call_reference_unqualified_direct_count": int(
                node.pop("__call_reference_unqualified_direct_count", 0) or 0
            ),
            "call_reference_eligible_count": int(
                node.pop("__call_reference_eligible_count", 0) or 0
            ),
            "call_reference_shadowed_count": int(
                node.pop("__call_reference_shadowed_count", 0) or 0
            ),
        }

        if call_counts["call_reference_count"] > 0:
            kotlin_facts.update(call_counts)

        type_reference_counts = {
            "type_reference_count": int(
                node.pop("__type_reference_count", 0) or 0
            ),
            "type_reference_unqualified_count": int(
                node.pop("__type_reference_unqualified_count", 0) or 0
            ),
            "type_reference_eligible_count": int(
                node.pop("__type_reference_eligible_count", 0) or 0
            ),
            "type_parameter_reference_count": int(
                node.pop("__type_parameter_reference_count", 0) or 0
            ),
            "annotation_reference_count": int(
                node.pop("__annotation_reference_count", 0) or 0
            ),
            "annotation_reference_eligible_count": int(
                node.pop("__annotation_reference_eligible_count", 0) or 0
            ),
        }

        if (
            type_reference_counts["type_reference_count"] > 0
            or type_reference_counts["annotation_reference_count"] > 0
        ):
            kotlin_facts.update(type_reference_counts)

        if kotlin_facts:
            node["language_facts"] = {
                "kotlin": kotlin_facts,
            }

    nodes = {k: by_node[k] for k in sorted(by_node)}

    loc_total_all = int(sum(node_loc_total.values()))
    sloc_total_all = int(sum(node_sloc_total.values()))
    comment_lines_total_all = int(sum(node_comment_lines_total.values()))
    blank_lines_total_all = int(sum(node_blank_lines_total.values()))
    comment_pct_total = (comment_lines_total_all / loc_total_all) if loc_total_all else None

    nodes_with_raw_imports = sum(
        1 for node in by_node.values()
        if node.get("imports_all_raw")
    )
    raw_import_specs_total = sum(
        len(node.get("imports_all_raw") or ())
        for node in by_node.values()
    )
    nodes_with_external_imports = sum(
        1 for node in by_node.values()
        if node.get("imports_external")
    )
    external_import_specs_total = sum(
        len(node.get("imports_external") or ())
        for node in by_node.values()
    )
    nodes_with_language_facts = sum(
        1 for node in by_node.values()
        if node.get("language_facts")
    )
    def _kotlin_call_count(node: Mapping[str, Any], key: str) -> int:
        language_facts = node.get("language_facts")
        kotlin_facts = (
            language_facts.get("kotlin")
            if isinstance(language_facts, Mapping)
            else None
        )
        if not isinstance(kotlin_facts, Mapping):
            return 0
        try:
            return max(0, int(kotlin_facts.get(key, 0) or 0))
        except (TypeError, ValueError) as _exc:
            swallowed("analyzer/kotlin/kotlin_build_artifacts:_kotlin_call_count", _exc)
            return 0

    def _kotlin_reference_count(node: Mapping[str, Any], key: str) -> int:
        language_facts = node.get("language_facts")
        kotlin_facts = (
            language_facts.get("kotlin")
            if isinstance(language_facts, Mapping)
            else None
        )
        if not isinstance(kotlin_facts, Mapping):
            return 0
        try:
            return max(0, int(kotlin_facts.get(key, 0) or 0))
        except (TypeError, ValueError) as _exc:
            swallowed("analyzer/kotlin/kotlin_build_artifacts:_kotlin_reference_count", _exc)
            return 0

    nodes_with_call_references = sum(
        1
        for node in by_node.values()
        if _kotlin_call_count(node, "call_reference_count") > 0
    )
    call_references_total = sum(
        _kotlin_call_count(node, "call_reference_count")
        for node in by_node.values()
    )
    call_references_unqualified_direct_total = sum(
        _kotlin_call_count(node, "call_reference_unqualified_direct_count")
        for node in by_node.values()
    )
    call_references_eligible_total = sum(
        _kotlin_call_count(node, "call_reference_eligible_count")
        for node in by_node.values()
    )
    call_references_shadowed_total = sum(
        _kotlin_call_count(node, "call_reference_shadowed_count")
        for node in by_node.values()
    )
    nodes_with_type_references = sum(
        1
        for node in by_node.values()
        if _kotlin_reference_count(node, "type_reference_count") > 0
    )
    type_references_total = sum(
        _kotlin_reference_count(node, "type_reference_count")
        for node in by_node.values()
    )
    type_references_unqualified_total = sum(
        _kotlin_reference_count(node, "type_reference_unqualified_count")
        for node in by_node.values()
    )
    type_references_eligible_total = sum(
        _kotlin_reference_count(node, "type_reference_eligible_count")
        for node in by_node.values()
    )
    type_parameter_references_total = sum(
        _kotlin_reference_count(node, "type_parameter_reference_count")
        for node in by_node.values()
    )
    annotation_references_total = sum(
        _kotlin_reference_count(node, "annotation_reference_count")
        for node in by_node.values()
    )
    annotation_references_eligible_total = sum(
        _kotlin_reference_count(node, "annotation_reference_eligible_count")
        for node in by_node.values()
    )
    test_nodes = sum(
        1 for node in by_node.values()
        if node.get("is_test") is True
    )
    nodes_with_test_files = sum(
        1 for node in by_node.values()
        if node.get("contains_test_files") is True
    )

    out = {
        "schema_version": NODEFACTS_SCHEMA,
        "language": "kotlin",
        "nodes": nodes,
        "meta": {
            "module_name": module_name or "",
            "nodes": len(nodes),
            "files_indexed": len(files),
            "parse_ok": parsed_ok,
            "parse_warn": parsed_warn,
            "parse_err": parsed_err,
            "loc_total": loc_total_all,
            "sloc_total": sloc_total_all,
            "comment_lines_total": comment_lines_total_all,
            "blank_lines_total": blank_lines_total_all,
            "comment_pct": comment_pct_total,
            "nodes_with_imports_all_raw": int(nodes_with_raw_imports),
            "raw_import_specs_total": int(raw_import_specs_total),
            "nodes_with_imports_external": int(nodes_with_external_imports),
            "external_import_specs_total": int(external_import_specs_total),
            "nodes_with_language_facts": int(nodes_with_language_facts),
            "nodes_with_call_references": int(nodes_with_call_references),
            "call_references_total": int(call_references_total),
            "call_references_unqualified_direct_total": int(
                call_references_unqualified_direct_total
            ),
            "call_references_eligible_total": int(
                call_references_eligible_total
            ),
            "call_references_shadowed_total": int(
                call_references_shadowed_total
            ),
            "nodes_with_type_references": int(nodes_with_type_references),
            "type_references_total": int(type_references_total),
            "type_references_unqualified_total": int(
                type_references_unqualified_total
            ),
            "type_references_eligible_total": int(
                type_references_eligible_total
            ),
            "type_parameter_references_total": int(
                type_parameter_references_total
            ),
            "annotation_references_total": int(
                annotation_references_total
            ),
            "annotation_references_eligible_total": int(
                annotation_references_eligible_total
            ),
            "test_nodes": int(test_nodes),
            "nodes_with_test_files": int(nodes_with_test_files),
            "kotlin_node_id_space": node_id_space,
            "used_parse_cache": bool(isinstance(parse_cache, dict) and parse_cache),
            "kotlin_file_id_to_package": dict(file_id_to_package),
        },
    }

    log_event(
        "KOTLIN:nodefacts_built",
        nodes=len(nodes),
        nodes_with_imports_all_raw=int(nodes_with_raw_imports),
        raw_import_specs_total=int(raw_import_specs_total),
        external_import_specs_total=int(external_import_specs_total),
        nodes_with_language_facts=int(nodes_with_language_facts),
        nodes_with_call_references=int(nodes_with_call_references),
        call_references_total=int(call_references_total),
        call_references_unqualified_direct_total=int(
            call_references_unqualified_direct_total
        ),
        call_references_eligible_total=int(
            call_references_eligible_total
        ),
        call_references_shadowed_total=int(
            call_references_shadowed_total
        ),
        nodes_with_type_references=int(nodes_with_type_references),
        type_references_total=int(type_references_total),
        type_references_unqualified_total=int(
            type_references_unqualified_total
        ),
        type_references_eligible_total=int(
            type_references_eligible_total
        ),
        type_parameter_references_total=int(
            type_parameter_references_total
        ),
        annotation_references_total=int(annotation_references_total),
        annotation_references_eligible_total=int(
            annotation_references_eligible_total
        ),
        test_nodes=int(test_nodes),
        nodes_with_test_files=int(nodes_with_test_files),
        ms=int((time.perf_counter() - t0) * 1000),
    )
    return out


def build_edges_from_folder_index(
    idx: FolderIndex,
    *,
    internal_only: bool = True,
    include_external: bool = False,
    drop_self_edges: bool = True,
    cfg: Any = None,
) -> Dict[str, Any]:
    node_id_space = (
        str(getattr(cfg, "kotlin_node_id_space", "file") or "file").strip().lower()
        if cfg
        else "file"
    )
    file_id_to_package: Dict[str, str] = (
        dict(getattr(cfg, "kotlin_file_id_to_package", {}) or {})
        if cfg
        else {}
    )

    if node_id_space == "package" and not file_id_to_package:
        node_id_space = "file"

    # Project-wide declaration indexes built during folder-index construction
    # (see kotlin_folder_index._build_indexes). Reused here, not recomputed,
    # to resolve supertype/construction evidence to internal file ids with
    # the same ambiguity-safety policy as the rest of this module.
    #
    # Note: cfg stores package-scoped indexes as flat string keys
    # ("<package>.<symbol>") rather than (package, symbol) tuples, since cfg
    # attributes must stay plain-JSON-friendly.
    fq_decl_to_file: Dict[str, str] = dict(getattr(cfg, "kotlin_fq_decl_to_file", {}) or {}) if cfg else {}
    package_symbol_to_files: Dict[str, Set[str]] = (
        {k: set(v) for k, v in (getattr(cfg, "kotlin_package_symbol_to_files", {}) or {}).items()}
        if cfg
        else {}
    )
    simple_symbol_to_files: Dict[str, Set[str]] = (
        {k: set(v) for k, v in (getattr(cfg, "kotlin_simple_symbol_to_files", {}) or {}).items()}
        if cfg
        else {}
    )
    package_type_provider_kinds: Dict[str, Dict[str, str]] = (
        {k: dict(v) for k, v in (getattr(cfg, "kotlin_package_type_provider_kinds", {}) or {}).items()}
        if cfg
        else {}
    )

    def _map(fid: str) -> str:
        f = to_posix(str(fid or "").strip())
        return file_id_to_package.get(f, "") if node_id_space == "package" else f

    edges: List[Dict[str, object]] = []
    edges_by_key: Dict[Tuple[str, str, str], Dict[str, object]] = {}

    def _edge_scope_for_file_entry(fe: FileEntry) -> Dict[str, bool]:
        """
        Scope reflects the file that produced the relationship.

        Test-origin observations remain in the all-source graph but are marked
        so canonical SCC construction can exclude only explicitly test-only
        edges. Production-origin observations remain explicitly production
        scoped. Canonical dedupe unions both observations when they share an
        edge identity.
        """
        if _file_entry_is_test(fe):
            return {"production": False, "test": True}
        return {"production": True, "test": False}

    def _merge_scope(
        edge: Dict[str, object],
        incoming_scope: Mapping[str, object],
    ) -> None:
        existing_scope = edge.get("scope")
        existing = existing_scope if isinstance(existing_scope, Mapping) else {}

        production = (
            existing.get("production") is True
            or incoming_scope.get("production") is True
        )
        test = (
            existing.get("test") is True
            or incoming_scope.get("test") is True
        )

        edge["scope"] = {
            "production": bool(production),
            "test": bool(test),
        }

    def _add_edge(
        src: str,
        dst: str,
        kind: str,
        confidence: float,
        *,
        scope: Mapping[str, object],
        label: Optional[str] = None,
        spec: Optional[str] = None,
        reason: Optional[str] = None,
        structural: Optional[bool] = None,
        heuristic: Optional[bool] = None,
        evidence: Optional[Mapping[str, object]] = None,
    ) -> None:
        if not src or not dst or not kind:
            return
        if drop_self_edges and src == dst:
            return

        key = (src, dst, kind)
        existing = edges_by_key.get(key)
        if existing is not None:
            _merge_scope(existing, scope)
            if evidence:
                prior = existing.get("evidence")
                merged = dict(prior) if isinstance(prior, Mapping) else {}
                for key, value in evidence.items():
                    if isinstance(value, list):
                        current = merged.get(key)
                        values = list(current) if isinstance(current, list) else []
                        for item in value:
                            if item not in values:
                                values.append(item)
                        merged[key] = values
                    elif key not in merged:
                        merged[key] = value
                existing["evidence"] = merged
            return

        edge: Dict[str, object] = {
            "src": src,
            "dst": dst,
            "kind": kind,
            "confidence": float(confidence),
            "weight": float(confidence),
        }
        _merge_scope(edge, scope)
        if structural is not None:
            edge["structural"] = bool(structural)
        if heuristic is not None:
            edge["heuristic"] = bool(heuristic)
        if evidence:
            edge["evidence"] = dict(evidence)
        if label:
            edge["label"] = label
        if spec:
            edge["spec"] = spec
        if reason:
            edge["reason"] = reason

        edges_by_key[key] = edge
        edges.append(edge)

    for fe in (getattr(idx, "files", {}) or {}).values():
        if not isinstance(fe, FileEntry):
            continue

        src = _map(str(getattr(fe, "id", "") or ""))
        if not src:
            continue

        scope = _edge_scope_for_file_entry(fe)

        # -------------------------
        # IMPORT EDGES
        # -------------------------
        for dst0 in getattr(fe, "imports_internal", ()) or ():
            dst = _map(str(dst0 or ""))
            if not dst or (drop_self_edges and src == dst):
                continue

            _add_edge(
                src,
                dst,
                "kotlin:import:internal",
                0.5,
                scope=scope,
                reason="kotlin_import_internal",
                structural=True,
            )

        # -------------------------
        # SYMBOL EDGES
        # -------------------------
        kotlin_facts = getattr(fe, "language_facts", None)
        kotlin_facts = kotlin_facts.get("kotlin") if isinstance(kotlin_facts, Mapping) else None
        candidates_by_file = kotlin_facts.get("symbol_reference_candidates") if isinstance(kotlin_facts, Mapping) else {}

        for dst0 in getattr(fe, "symbol_internal", ()) or ():
            dst_file = to_posix(str(dst0 or ""))
            dst = _map(dst_file)
            if not dst or (drop_self_edges and src == dst):
                continue

            records = (
                candidates_by_file.get(dst_file, [])
                if isinstance(candidates_by_file, Mapping)
                else []
            )
            records = [r for r in records if isinstance(r, Mapping)]

            # Final edges carry one compact graph-level evidence summary.
            # Raw reference text and locations stay out of the default edge
            # payload; they are analyzer/debug concerns rather than necessary
            # information for bundle consumers.
            evidence = _compact_symbol_candidate_records(records)
            _add_edge(
                src,
                dst,
                "kotlin:symbol:internal",
                0.65,
                scope=scope,
                reason="kotlin_symbol_internal",
                structural=False,
                heuristic=True,
                evidence=evidence,
            )

        # -------------------------
        # SUPERTYPE EDGES (extends / implements)
        # -------------------------
        # Kotlin's real parser already separates supertype references from
        # plain type usage (language_facts.kotlin.references.supertype), but
        # those records are raw parser evidence, not yet resolved to an
        # internal file. Resolve them here with the same ambiguity-safe
        # policy as the rest of this module, then split extends vs implements
        # using the target's own declared-kind evidence
        # (package_type_provider_kinds), since Kotlin's `: Foo, Bar` syntax
        # does not itself distinguish a superclass from an interface.
        src_pkg = file_id_to_package.get(str(getattr(fe, "id", "") or "").strip())
        supertype_records = (
            kotlin_facts.get("references", {}).get("supertype", [])
            if isinstance(kotlin_facts, Mapping)
            else []
        )
        for rec in supertype_records:
            if not isinstance(rec, Mapping):
                continue
            if str(rec.get("symbol_role") or "type_reference") != "type_reference":
                continue
            name = str(rec.get("matched_symbol") or "").strip()
            if not name:
                continue
            qualified_name = rec.get("qualified_name")
            label = str(qualified_name or rec.get("raw_reference") or name).strip()

            target = resolve_kotlin_type_name(
                name,
                qualified_name=str(qualified_name).strip() if qualified_name else None,
                package=src_pkg,
                fq_decl_to_file=fq_decl_to_file,
                package_symbol_to_files=package_symbol_to_files,
                simple_symbol_to_files=simple_symbol_to_files,
                self_file_id=str(getattr(fe, "id", "") or "").strip(),
            )

            if target:
                dst = _map(target)
                if not dst or (drop_self_edges and src == dst):
                    continue

                target_pkg = file_id_to_package.get(target)
                provider_kind = None
                if target_pkg:
                    provider_kind = package_type_provider_kinds.get(
                        f"{target_pkg}.{name}", {}
                    ).get(target)

                if provider_kind == "interface":
                    kind = "kotlin:implements"
                elif provider_kind in ("class", "object", "enum", "annotation_class"):
                    kind = "kotlin:extends"
                else:
                    kind = "kotlin:supertype"

                _add_edge(
                    src,
                    dst,
                    kind,
                    0.85,
                    scope=scope,
                    reason="kotlin_supertype_resolved",
                    structural=False,
                    heuristic=True,
                )
            else:
                _add_edge(
                    src,
                    label,
                    "kotlin:supertype:external",
                    0.3,
                    scope=scope,
                    label=label,
                    reason="kotlin_supertype_unresolved",
                    structural=False,
                    heuristic=True,
                )

        # -------------------------
        # CONSTRUCTION EDGES
        # -------------------------
        construction_by_file = (
            kotlin_facts.get("construction_candidates")
            if isinstance(kotlin_facts, Mapping)
            else None
        )
        if isinstance(construction_by_file, Mapping):
            for dst_file, records in construction_by_file.items():
                dst = _map(to_posix(str(dst_file or "")))
                if not dst or (drop_self_edges and src == dst):
                    continue

                recs = [r for r in (records or []) if isinstance(r, Mapping)]
                evidence = _compact_symbol_candidate_records(recs)
                _add_edge(
                    src,
                    dst,
                    "kotlin:constructs",
                    0.55,
                    scope=scope,
                    reason="kotlin_constructs_heuristic_capitalized_call",
                    structural=False,
                    heuristic=True,
                    evidence=evidence,
                )

    edges.sort(
        key=lambda e: (
            str(e.get("kind", "")),
            str(e.get("src", "")),
            str(e.get("dst", "")),
        )
    )

    test_origin_edges = sum(
        1
        for edge in edges
        if isinstance(edge.get("scope"), Mapping)
        and edge["scope"].get("production") is False
        and edge["scope"].get("test") is True
    )
    production_origin_edges = sum(
        1
        for edge in edges
        if isinstance(edge.get("scope"), Mapping)
        and edge["scope"].get("production") is True
        and edge["scope"].get("test") is False
    )
    mixed_scope_edges = sum(
        1
        for edge in edges
        if isinstance(edge.get("scope"), Mapping)
        and edge["scope"].get("production") is True
        and edge["scope"].get("test") is True
    )

    return {
        "schema_version": "edges@v1",
        "language": "kotlin",
        "edges": edges,
        "meta": {
            "total": len(edges),
            "internal": sum(
                1
                for e in edges
                if str(e.get("kind", "")).startswith("kotlin:")
            ),
            "import_internal": sum(
                1
                for e in edges
                if e.get("kind") == "kotlin:import:internal"
            ),
            "symbol_internal": sum(
                1
                for e in edges
                if e.get("kind") == "kotlin:symbol:internal"
            ),
            "test_origin_edges": test_origin_edges,
            "production_origin_edges": production_origin_edges,
            "mixed_scope_edges": mixed_scope_edges,
            "kotlin_node_id_space": node_id_space,
            "external_included": False,
        },
    }