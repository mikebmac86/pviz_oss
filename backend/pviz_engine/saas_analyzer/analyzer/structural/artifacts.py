# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/structural/artifacts.py
"""The bucket artifact set of a structural language (fork patch 0043): folder index, nodefacts,
file edges, call graph, method ownership and the framework-facts artifact, in the shapes the
other languages' buckets write (core/artifact_sets_merge, i_o/export_llm_json)."""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import os
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .metrics import line_metrics
from .model import StructuralModel

EDGE_CONFIDENCE = {"import:internal": 0.8, "extends": 0.9, "implements": 0.9, "uses": 0.9,
                   "type_ref": 0.4, "call": 0.6}


def _write_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=1, sort_keys=True, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _sym(file: str, qualified: str) -> str:
    return f"{file}#{qualified}"


def _attach_php_candidates(model: StructuralModel, rows: List[Dict[str, Any]]) -> int:
    """Finding M18 (2026-12-02, PHP; analyzer_store/candidate_edges.py): `$handler->handle($record)` on a variable
    or expression of unknown type stays UNRESOLVED; when exactly ONE method of the repository carries the called
    name it is offered as a candidate. None while any class answers arbitrary names (`__call`): the receiver may
    be that class."""
    from analyzer_store.candidate_edges import attach_unique_name_candidates, unique_name_index

    from .model import MAGIC_CALL_NAMES
    if any(m in model.method_names for m in MAGIC_CALL_NAMES):
        return 0

    def _decls():
        for owner in sorted(model.methods_by_owner):
            for name, ids in sorted(model.methods_by_owner[owner].items()):
                for mid in ids:
                    if mid in model.method_file:
                        yield name, model.method_file[mid], _sym(model.method_file[mid], mid)

    return attach_unique_name_candidates(
        rows, unique_name_index(_decls()), language="php",
        reasons=frozenset({"php_unknown_receiver_variable", "php_unknown_receiver_expression"}),
    )


def build_artifacts(
    model: StructuralModel,
    *,
    scan_root: Path,
    artifact_dir: Path,
    bucket: str,
    sources: Mapping[str, Path],
    comment_syntax: Tuple[Sequence[str], Optional[Tuple[str, str]]],
    framework_adapters: Sequence[Callable[[StructuralModel, Dict[str, Any]], Mapping[str, Any]]] = (),
) -> Dict[str, Any]:
    """Write the artifact set; returns counts for the bucket fragment meta."""
    lang = model.language
    line_comments, block_comment = comment_syntax
    created = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    # ---------------------------------------------------------------- calls
    calls_out: List[Dict[str, Any]] = []
    status_counts: Dict[str, int] = {}
    file_call_deps: Dict[str, Dict[str, int]] = {}
    for rel in sorted(model.files):
        ff = model.files[rel]
        for c in ff.calls:
            caller_owner = model.method_owner.get(c["caller"]) if c["caller"] else None
            res = model.resolve(c, caller_owner)
            row: Dict[str, Any] = {
                "caller_file": rel,
                "caller_symbol": _sym(rel, c["caller"]) if c["caller"] and c["caller"] in model.method_file
                else _sym(rel, "<file>"),
                "callee_name": c["name"],
                "confidence": res["confidence"],
                "language": lang,
                "line": c["line"],
                "reason": res["reason"],
                "status": res["status"],
            }
            if c["receiver"]:
                row["receiver"] = c["receiver"][:120]
            if res["status"] == "RESOLVED_INTERNAL":
                callee_file = res.get("callee_file") or model.method_file[res["callee"]]
                row["callee_file"] = callee_file
                row["callee_symbol"] = res.get("callee_symbol") or _sym(callee_file, res["callee"])
                if callee_file != rel:
                    file_call_deps.setdefault(rel, {})
                    file_call_deps[rel][callee_file] = file_call_deps[rel].get(callee_file, 0) + 1
            elif res["status"] == "EXTERNAL":
                row["external_symbol"] = str(res.get("external") or "")[:240]
            elif res["status"] == "DYNAMIC":
                row["dynamic_kind"] = res.get("dynamic_kind") or "value"
            elif res["status"] == "MACRO":
                row["macro_kind"] = res.get("macro_kind") or "plain"
            elif res["status"] == "AMBIGUOUS":
                # CR01-E: the shared ResolvedCall field (call_graph_types.possible_callee_symbols), so the
                # candidates reach the diagnostics sidecar, the slicer's possible_call hops and dead-code
                # liveness like every other language's (a private `candidates` key was dropped there).
                row["possible_callee_symbols"] = [_sym(model.method_file[x], x) for x in res.get("candidates", [])][:16]
            status_counts[row["status"]] = status_counts.get(row["status"], 0) + 1
            calls_out.append(row)
    if lang == "php":
        _attach_php_candidates(model, calls_out)
    _write_json(artifact_dir / f"call_graph_{bucket}.json", {
        "schema_version": "call_graph@v1",
        "language": lang,
        "calls": calls_out,
        "producers": [],
        "meta": {"call_sites_total": len(calls_out), "status_counts": dict(sorted(status_counts.items())),
                 "analysis_mode": model.mode, "producers_total": 0},
    })

    # ---------------------------------------------------------------- per-file dependencies and edges
    edges: List[Dict[str, Any]] = []
    deps_internal: Dict[str, set] = {rel: set() for rel in model.files}
    imports_external: Dict[str, List[str]] = {rel: [] for rel in model.files}

    def edge(src: str, dst: str, kind: str, reason: str) -> None:
        if src == dst:
            return
        conf = EDGE_CONFIDENCE[kind]
        edges.append({"src": src, "dst": dst, "kind": f"{lang}:{kind}", "reason": f"{lang}_{reason}",
                      "confidence": conf, "weight": conf})

    # Namespaces that repository files declare (C# `using Acme.Core.Models;`, PHP `use App\Models;`).
    # An import naming one is internal but names no single file: the file-level dependencies come
    # from the resolved type references, so it adds no edge. Parents of declared namespaces are not
    # included: `using System;` stays external in a repository that declares `System.Runtime...`.
    repo_namespaces = {(ff_.namespace or "").strip("\\") for ff_ in model.files.values()} - {""}

    for rel in sorted(model.files):
        ff = model.files[rel]
        for imp in ff.imports:
            tgt = imp["target"]
            files = model.type_files.get(tgt) or ([model.method_file[tgt]] if tgt in model.method_file else []) \
                if tgt else []
            if not files and imp.get("file") in model.files:
                files = [imp["file"]]   # 2026-12-02: an include of a repository file (C / C++)
            if files:
                for f in files:
                    if f != rel:
                        deps_internal[rel].add(f)
                        edge(rel, f, "import:internal", "import_internal")
            elif (tgt or imp["name"]).strip("\\") not in repo_namespaces:
                imports_external[rel].append(imp["name"])
        for t in ff.types:
            for b in t["bases"]:
                if b["status"] == "RESOLVED" and b["id"] in model.type_files:
                    for f in model.type_files[b["id"]]:
                        if f != rel:
                            deps_internal[rel].add(f)
                            edge(rel, f, b["relation"], f"{b['relation']}_resolved")
        for r in ff.references:
            for f in model.type_files.get(r["id"], ()):
                if f != rel:
                    deps_internal[rel].add(f)
        for f in sorted({f for r in ff.references for f in model.type_files.get(r["id"], ()) if f != rel}):
            edge(rel, f, "type_ref", "type_ref_resolved")
        for f in sorted(file_call_deps.get(rel, {})):
            deps_internal[rel].add(f)
            edge(rel, f, "call", "call_resolved")
    # deterministic order, one edge per (src, dst, kind)
    seen, uniq = set(), []
    for e in sorted(edges, key=lambda e: (e["src"], e["dst"], e["kind"])):
        k = (e["src"], e["dst"], e["kind"])
        if k not in seen:
            seen.add(k)
            uniq.append(e)
    edges = uniq
    kind_counts: Dict[str, int] = {}
    for e in edges:
        kind_counts[e["kind"]] = kind_counts.get(e["kind"], 0) + 1
    _write_json(artifact_dir / "edges.json", {
        "schema_version": "edges@v1", "language": lang, "edges": edges,
        "meta": {"total": len(edges), "by_kind": dict(sorted(kind_counts.items())), "external_included": False},
    })

    # ---------------------------------------------------------------- folder index + nodefacts
    fi_files: Dict[str, Any] = {}
    nodes: Dict[str, Any] = {}
    totals = {"loc": 0, "sloc": 0, "comment_lines": 0, "blank_lines": 0, "size_bytes": 0}
    parse_counts = {"ok": 0, "recovered": 0, "error": 0}
    for rel in sorted(model.files):
        ff = model.files[rel]
        path = sources.get(rel)
        try:
            data = path.read_bytes() if path is not None else b""
        except OSError as _exc:
            swallowed("analyzer/structural/artifacts:build_artifacts", _exc)
            data = b""
        loc, sloc, com, blank, pct = line_metrics(data.decode("utf-8", "replace"),
                                                  line_comments=line_comments, block_comment=block_comment)
        try:
            mtime = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(path.stat().st_mtime)) if path else None
        except OSError as _exc:
            swallowed("analyzer/structural/artifacts:build_artifacts", _exc)
            mtime = None
        for k, v in (("loc", loc), ("sloc", sloc), ("comment_lines", com), ("blank_lines", blank),
                     ("size_bytes", len(data))):
            totals[k] += v
        parse_counts[ff.parse_status] += 1
        type_ids = [t["id"] for t in ff.types]
        type_names = [t["name"] for t in ff.types]
        bases = {rel_: sorted({b["id"] or b["name"] for t in ff.types for b in t["bases"] if b["relation"] == rel_})
                 for rel_ in ("extends", "implements", "uses")}
        methods = [m["name"] for m in ff.methods if m["owner"]]
        functions = [m["name"] for m in ff.methods if not m["owner"]]
        imports_all = [i["name"] for i in ff.imports]
        internal = sorted(deps_internal[rel])
        facts = {
            "namespace": ff.namespace,
            "classes": type_names,
            "classes_fq": type_ids,
            "type_kinds": {t["id"]: t["kind"] for t in ff.types},
            "partial_types": sorted(t["id"] for t in ff.types if t["partial"]),
            "methods": methods,
            "functions": functions,
            "imports": imports_all,
            "extends_fq": bases["extends"],
            "implements_fq": bases["implements"],
            "uses_fq": bases["uses"],
            "attributes": sorted({a["name"] for t in ff.types for a in t["attributes"]}
                                 | {a["name"] for m in ff.methods for a in m["attributes"]}),
            "parse_status": ff.parse_status,
        }
        common = {
            "file": rel, "name": Path(rel).name, "loc": loc, "sloc": sloc, "comment_lines": com,
            "blank_lines": blank, "comment_pct": pct, "size_bytes": len(data), "mtime": mtime, "hash": None,
            "parse_status": ff.parse_status,
        }
        fi_files[rel] = {
            **common,
            "folder_id": rel,
            "eligible": True,
            "error_snippet": (ff.error or "")[:300] or None,
            "imports_all": imports_all,
            "imports_internal": internal,
            "imports_external": imports_external[rel],
            "imports_runtime": internal,
            "imports_runtime_internal": internal,
            "import_style_counts": {"internal": len(internal), "external": len(imports_external[rel])},
            "language_facts": {lang: facts},
        }
        nodes[rel] = {
            **common,
            "id": rel,
            "lang": lang,
            "language": lang,
            "file_count": 1,
            "gen_seq": 0,
            "package": ff.namespace,
            "imports": internal,
            "imports_all_raw": imports_all,
            "imports_external": imports_external[rel],
            "classes": type_ids,
            "declared_types": type_names,
            "declared_types_fq": type_ids,
            "functions": functions,
            "exports": type_ids,
            "public_exports": type_ids,
            "language_facts": {lang: facts},
        }
    _write_json(artifact_dir / f"folder_index_{bucket}.json", {
        "schema": "folder-index-1.2.0",
        "files": fi_files,
        "meta": {"language": lang, "created": created, "root": str(scan_root),
                 "eligible_count": str(len(fi_files)), "parsed_count": str(parse_counts["ok"] + parse_counts["recovered"]),
                 "parse_issues_count": str(parse_counts["error"]),
                 "total_loc": str(totals["loc"]), "total_sloc": str(totals["sloc"]),
                 "total_comment_lines": str(totals["comment_lines"]), "total_blank_lines": str(totals["blank_lines"]),
                 "total_size_bytes": str(totals["size_bytes"]), "type_index_count": str(len(model.type_files))},
    })
    _write_json(artifact_dir / "nodefacts.json", {
        "schema_version": "nodefacts@v1.9", "language": lang, "nodes": nodes,
        "meta": {"files_indexed": len(nodes), "nodes": len(nodes), "parse_ok": parse_counts["ok"],
                 "parse_warn": parse_counts["recovered"], "parse_err": parse_counts["error"],
                 "loc_total": totals["loc"], "sloc_total": totals["sloc"],
                 "comment_lines_total": totals["comment_lines"], "blank_lines_total": totals["blank_lines"],
                 "analysis_mode": model.mode},
    })

    # ---------------------------------------------------------------- method ownership
    records, decl_rows, supertypes = [], [], []
    for rel in sorted(model.files):
        ff = model.files[rel]
        for m in ff.methods:
            if not m["owner"]:
                continue
            row = {"file": rel, "language": lang, "method_name": m["name"],
                   "method_symbol_id": _sym(rel, m["id"]), "owner_id": m["owner"],
                   "owner_kind": model.type_kind.get(m["owner"], "class")}
            if m["kind"] == "constructor":
                decl_rows.append({k: v for k, v in row.items() if k != "language"} | {"owner_kind": "constructor"})
            else:
                records.append(row)
        for t in ff.types:
            for b in t["bases"]:
                supertypes.append({"file": rel, "language": lang, "owner_id": t["id"],
                                   "parent_owner_id": b["id"] or b["name"], "relation_kind": b["relation"],
                                   "parent_resolution": "repository" if b["status"] == "RESOLVED"
                                   else b["status"].lower()})
    _write_json(artifact_dir / f"method_ownership_{bucket}.json", {
        "schema_version": "method_ownership@v1", "language": lang, "records": records,
        "declaration_rows": decl_rows, "supertypes": supertypes,
        "meta": {"methods": len(records) + len(decl_rows), "owners": len(model.type_files)},
    })

    # ---------------------------------------------------------------- framework facts (fork patch 0045)
    from analyzer_store import framework_facts as ff

    parts: Dict[str, List[Any]] = {"detections": [], "registrations": [], "declarations": [], "diagnostics": [],
                                   "extra_relations": [], "client_sites": [], "config_reads": []}
    adapter_errors: List[str] = []
    for adapter in framework_adapters:
        name = getattr(adapter, "__name__", "adapter")
        try:
            part = adapter(model, {"scan_root": scan_root, "sources": sources}) or {}
            staged = {k: list(part.get(k) or []) for k in parts}
        except Exception as e:  # an adapter never takes the language down; disclosed below
            swallowed("analyzer/structural/artifacts:build_artifacts", e)
            adapter_errors.append(f"{name}: {type(e).__name__}: {str(e)[:160]}")
            continue
        for k in parts:
            parts[k].extend(staged[k])
    for err in adapter_errors:
        parts["diagnostics"].append({"framework": err.split(":", 1)[0], "language": lang, "kind": "ADAPTER_FAILED",
                                     "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": err, "site": {}})
    try:
        fw = ff.build_artifact(language=lang, **parts)
    except Exception as e:
        adapter_errors.append(f"build_artifact: {type(e).__name__}: {str(e)[:160]}")
        fw = ff.build_artifact(language=lang, diagnostics=[
            {"framework": "build_artifact", "language": lang, "kind": "ADAPTER_FAILED", "status": ff.UNRESOLVED,
             "reason": "unsupported_form", "raw": adapter_errors[-1], "site": {}}])
    artifact_dir.mkdir(parents=True, exist_ok=True)
    (artifact_dir / f"framework_facts_{bucket}.json").write_bytes(ff.canonical_bytes(fw))

    return {
        "files": len(model.files),
        "parse": parse_counts,
        "types": len(model.type_files),
        "methods": len(model.method_file),
        "call_sites": len(calls_out),
        "call_status": dict(sorted(status_counts.items())),
        "edges": len(edges),
        "edge_kinds": dict(sorted(kind_counts.items())),
        "framework_registrations": len(fw.get("registrations") or []),
        "framework_detections": len(fw.get("detections") or []),
        "framework_adapter_errors": adapter_errors,
        "dropped_fact_rows": model.dropped_rows,
        "sloc": totals["sloc"],
        "loc": totals["loc"],
    }
