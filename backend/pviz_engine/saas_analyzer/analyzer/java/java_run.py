# SPDX-License-Identifier: AGPL-3.0-only
#saas_analyzer/analyzer/java/run.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

"""
Java artifact builders - OPTIMIZED to eliminate double-parsing.

Key changes:
  - build_folder_index() now returns (FolderIndex, parse_cache)
  - parse_cache is passed to build_nodefacts_from_folder_index()
  - Files are parsed ONCE and reused for both phases
  - Eliminates 50% of parsing work!

Performance:
  Before: 400s (parse twice, both serial)
  After parallelization: 50s (parse twice, both parallel)
  After cache optimization: 25s (parse once, parallel)
  = 16x speedup!
"""

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

# Canonical Java FolderIndex builders / types
from analyzer.java.java_folder_index import (
    build_folder_index,
    save_folder_index,
)

# Canonical-ish Java artifact builders
from analyzer.java.java_build_artifacts import (
    build_nodefacts_from_folder_index,
    build_edges_from_folder_index,
)

# Canonical store types
from analyzer_store.types import FolderIndex

# Diagnostics logging
try:
    from diagnostics.logging import log_event as _log_event  # type: ignore
except Exception:  # pragma: no cover
    _log_event = None  # type: ignore


def log_event(name: str, **k) -> None:
    if _log_event is not None:
        try:
            _log_event(name, **k)
            return
        except Exception:
            pass
    parts = " ".join(f"{kk}={k[kk]!r}" for kk in sorted(k.keys()))
    print(f"[JAVA] {name} {parts}".rstrip())


def _write_json(path: Path, obj: Any) -> None:
    """Lightweight JSON writer (avoids external deps)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    # Fork patch 0014: stream the encoder's chunks to a temporary file and replace the target, instead of
    # building the whole JSON text in memory first (same encoder and options: identical bytes). The target
    # is left untouched if encoding fails, as before.
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(obj, f, indent=2, sort_keys=True)
        tmp.replace(path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _diag_print(name: str, **k: Any) -> None:
    """
    DIAGNOSTIC ONLY prints.

    Intentionally does NOT go through log_event/structured logging so you can
    grep these easily and remove later.
    """
    parts = " ".join(f"{kk}={k[kk]!r}" for kk in sorted(k.keys()))
    print(f"[JAVA_DIAG] {name} {parts}".rstrip())


def _diag_cache_stats(parse_cache: Any) -> Dict[str, Any]:
    """
    Best-effort shape inspection for parse_cache (dict-like assumed).
    We do not assume JavaParsedFile exactly; we just inspect.
    """
    out: Dict[str, Any] = {
        "cache_type": type(parse_cache).__name__,
        "size": 0,
        "keys_sample": [],
        "value_type_sample": None,
        "ok": False,
    }
    try:
        if isinstance(parse_cache, dict):
            out["size"] = len(parse_cache)
            keys = list(parse_cache.keys())
            out["keys_sample"] = [str(k) for k in keys[:5]]
            if keys:
                v0 = parse_cache[keys[0]]
                out["value_type_sample"] = type(v0).__name__
            out["ok"] = True
    except Exception:
        pass
    return out


def analyze_files_java(
    *,
    repo_root: Path,
    artifact_dir: Path,
    cfg: Any,
    files: Sequence[Path],
    folder_index_name: str = "folder_index_java.json",
    build_edges: bool = True,
    write_nodefacts: bool = True,
) -> Dict[str, object]:
    """
    Java bucket analyzer (optimized to eliminate double-parsing).

    Orchestrates:
      1. Build folder index with parallel parsing (PARSE ONCE)
         - Returns (idx, parse_cache)
      2. Build nodefacts using parse_cache (NO RE-PARSING)
      3. Optionally build edges
      4. Write artifacts to set dir
      5. Return fragment {nodes, edges, meta}

    Writes into artifact_dir (set dir):
      - nodefacts.json
      - edges.json (if build_edges=True)
      - folder_index_java.json

    Performance improvement:
      - Before: Files parsed twice (once for folder_index, once for nodefacts)
      - After: Files parsed once, results cached and reused
      - Speedup: ~2x from eliminating redundant parsing
      - Plus: Both phases now parallelized for additional ~8x speedup
      - Total: ~16x faster!
    """
    t_all = time.perf_counter()
    try:  # fork patch 0120: this run's regex-fallback files only
        from analyzer.java.java_parse import engine as _java_parse_engine

        _java_parse_engine.reset_regex_fallback()
    except Exception:
        _java_parse_engine = None

    repo_root = repo_root.resolve()
    artifact_dir = artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    # Config-driven names
    nodefacts_name = getattr(cfg, "nodefacts_name", "nodefacts.json")
    edges_name = getattr(cfg, "edges_name", "edges.json")
    folder_index_name_eff = getattr(cfg, "folder_index_name", folder_index_name)

    nodefacts_path = artifact_dir / nodefacts_name
    edges_path = artifact_dir / edges_name
    folder_index_path = artifact_dir / folder_index_name_eff

    log_event(
        "JAVA:analyze_files_begin",
        repo_root=str(repo_root),
        artifact_dir=str(artifact_dir),
        files_in=len(files),
        build_edges=bool(build_edges),
        write_nodefacts=bool(write_nodefacts),
    )

    # DIAG: basic invocation snapshot
    try:
        _diag_print(
            "invoke",
            repo_root=str(repo_root),
            artifact_dir=str(artifact_dir),
            files_in=len(files),
            nodefacts_name=str(nodefacts_name),
            edges_name=str(edges_name),
            folder_index_name=str(folder_index_name_eff),
            cfg_type=type(cfg).__name__,
        )
        if files:
            _diag_print(
                "files_sample",
                first=str(files[0]),
                last=str(files[-1]),
            )
    except Exception:
        pass

    # -----------------------------------------------------------------------
    # STEP 1: Build folder index (PARSE ONCE - returns cache!)
    # -----------------------------------------------------------------------
    try:
        t_idx = time.perf_counter()
        try:
            from analyzer.java.java_parse.javaparser_engine import reset_type_solver_report

            reset_type_solver_report()
        except Exception:
            pass
        idx, parse_cache = build_folder_index(
            root=repo_root,
            cfg=cfg,
            files=list(files),
        )
        save_folder_index(idx, folder_index_path)

        log_event(
            "JAVA:folder_index_built",
            ms=int((time.perf_counter() - t_idx) * 1000),
            files=len(idx.files),
            cache_size=len(parse_cache),
        )

        # Function-level call graph (PVIZ-005 PASS-9 / PVIZ-037) --
        # additive, best-effort, built from the already-parsed cache (no
        # re-parsing).
        try:
            from analyzer.java.java_call_graph import build_java_call_graph, build_java_producers
            from analyzer_store.call_graph_types import CALL_GRAPH_SCHEMA_VERSION

            # Java <-> Kotlin: the Kotlin run's JVM view, when the repository has Kotlin sources.
            jvm_view = None
            kotlin_dir = getattr(cfg, "kotlin_artifact_dir", None)
            if kotlin_dir:
                try:
                    import json as _json

                    _view_path = Path(kotlin_dir) / "jvm_view_kotlin.json"
                    if _view_path.is_file():
                        jvm_view = _json.loads(_view_path.read_text(encoding="utf-8"))
                except Exception as e:
                    log_event("JAVA:jvm_view_unreadable", err=f"{type(e).__name__}:{str(e)[:200]}")
            java_calls = build_java_call_graph(parse_cache if isinstance(parse_cache, dict) else {}, jvm_view=jvm_view)
            if jvm_view:
                try:
                    from analyzer.java.java_call_graph import settle_kotlin_calls_into_java

                    _kcg_path = Path(kotlin_dir) / "call_graph_kotlin.json"
                    if _kcg_path.is_file():
                        _kcg = _json.loads(_kcg_path.read_text(encoding="utf-8"))
                        _settled = settle_kotlin_calls_into_java(
                            parse_cache if isinstance(parse_cache, dict) else {}, jvm_view, _kcg.get("calls") or [])
                        if _settled:
                            _counts: Dict[str, int] = {}
                            for _row in _kcg.get("calls") or []:
                                _counts[str(_row.get("status"))] = _counts.get(str(_row.get("status")), 0) + 1
                            if isinstance(_kcg.get("meta"), dict):
                                _kcg["meta"]["status_counts"] = _counts
                                _kcg["meta"]["settled_into_java"] = _settled
                            _write_json(_kcg_path, _kcg)
                        log_event("JAVA:kotlin_calls_settled", rows=_settled)
                except Exception as e:
                    log_event("JAVA:kotlin_calls_settle_failed", err=f"{type(e).__name__}:{str(e)[:200]}")
            java_producers = build_java_producers(parse_cache if isinstance(parse_cache, dict) else {})
            status_counts: Dict[str, int] = {}
            for c in java_calls:
                status_counts[c.status] = status_counts.get(c.status, 0) + 1

            # PVIZ-151 (PASS-51): what the type solver was built from.
            type_solver_meta: Dict[str, Any] = {}
            try:
                from analyzer.java.java_parse.javaparser_engine import last_type_solver_report
                from analyzer.java.java_type_solver_report import java_type_solver_summary

                type_solver_meta = java_type_solver_summary(
                    parse_cache if isinstance(parse_cache, dict) else {}, last_type_solver_report(),
                )
                log_event(
                    "JAVA:type_solver",
                    mode=type_solver_meta.get("mode"),
                    source_roots=type_solver_meta.get("source_roots_total"),
                    derived_roots=len(type_solver_meta.get("derived_source_roots") or ()),
                    rejected=type_solver_meta.get("import_contradictions_rejected"),
                )
            except Exception as e:
                swallowed("analyzer/java/java_run:analyze_files_java", e)
                type_solver_meta = {"mode": "error", "error": f"{type(e).__name__}:{str(e)[:200]}"}

            call_graph_path = artifact_dir / "call_graph_java.json"
            _write_json(
                call_graph_path,
                {
                    "schema_version": CALL_GRAPH_SCHEMA_VERSION,
                    "language": "java",
                    "calls": [c.to_dict() for c in java_calls],
                    "producers": java_producers,
                    "meta": {
                        "call_sites_total": len(java_calls),
                        "status_counts": status_counts,
                        "producers_total": len(java_producers),
                        "type_solver": type_solver_meta,
                    },
                },
            )
            log_event(
                "JAVA:call_graph_built",
                call_sites=len(java_calls),
                status_counts=status_counts,
                producers=len(java_producers),
            )
        except Exception as e:
            log_event(
                "JAVA:call_graph_build_failed",
                err=f"{type(e).__name__}:{str(e)[:200]}",
            )

        # Method-owner identity join (PVIZ-051 / PASS-16) -- additive,
        # best-effort, built from the same already-parsed cache as the call
        # graph above (no re-parsing).
        try:
            from analyzer_store.method_ownership import build_java_method_ownership

            java_ownership = build_java_method_ownership(
                parse_cache if isinstance(parse_cache, dict) else {}
            )
            ownership_path = artifact_dir / "method_ownership_java.json"
            _write_json(ownership_path, java_ownership.to_dict())
            log_event(
                "JAVA:method_ownership_built",
                owners=java_ownership.meta.get("owners"),
                methods=java_ownership.meta.get("methods"),
            )
        except Exception as e:
            log_event(
                "JAVA:method_ownership_build_failed",
                err=f"{type(e).__name__}:{str(e)[:200]}",
            )

        # FW-01 (campaign PVIZ-FRAMEWORK-20261020, pass F01): framework facts
        # (detection + Java static main entries).
        from analyzer.framework.stage import run_language_stage

        run_language_stage(
            language="java", scan_root=repo_root, artifact_dir=artifact_dir, files=files,
            parse_cache=parse_cache if isinstance(parse_cache, dict) else {},
            ownership=locals().get("java_ownership"),
            # FW-15 (pass F02): the imperative/DSL route adapter inputs
            language_inputs={"parse_cache": parse_cache if isinstance(parse_cache, dict) else {},
                             "calls": locals().get("java_calls") or []},
        )

        # DIAG: parse_cache shape + idx meta summary
        try:
            stats = _diag_cache_stats(parse_cache)
            _diag_print(
                "folder_index_done",
                ms=int((time.perf_counter() - t_idx) * 1000),
                idx_files=len(getattr(idx, "files", {}) or {}),
                idx_meta_keys=len(getattr(idx, "meta", {}) or {}) if isinstance(getattr(idx, "meta", None), dict) else 0,
                **stats,
            )

            # If cache values look like JavaParsedFile, sample a few fields
            if isinstance(parse_cache, dict) and parse_cache:
                k0 = next(iter(parse_cache.keys()))
                v0 = parse_cache.get(k0)
                sample_fields = {}
                for attr in ("ok", "parse_status", "package", "imports", "types", "types_fq"):
                    try:
                        if hasattr(v0, attr):
                            sample_fields[f"val0_{attr}"] = getattr(v0, attr)
                    except Exception:
                        pass
                if sample_fields:
                    _diag_print("parse_cache_value0_sample", key0=str(k0), **sample_fields)
        except Exception as _exc:
            swallowed("analyzer/java/java_run:analyze_files_java", _exc)
            pass

    except Exception as e:
        log_event("JAVA:folder_index_failed", err=f"{type(e).__name__}: {e}"[:200])

        # DIAG: exception surface
        try:
            _diag_print("folder_index_exception", exc_type=type(e).__name__, exc=str(e)[:300])
        except Exception:
            pass

        # Write empty artifacts on failure
        _write_empty_artifacts(
            nodefacts_path=nodefacts_path,
            edges_path=edges_path if build_edges else None,
            folder_index_path=folder_index_path,
            repo_root=repo_root,
        )

        return {
            "nodes": {},
            "edges": [],
            "meta": {
                "analyzer": "java",
                "files_in": len(files),
                "error": "folder_index_build_failed",
            },
        }

    meta = idx.meta if isinstance(getattr(idx, "meta", None), dict) else {}

    # DIAG: FolderIndex meta snapshot
    try:
        _diag_print(
            "folder_index_meta",
            eligible_count=meta.get("eligible_count"),
            parsed_count=meta.get("parsed_count"),
            parse_issues_count=meta.get("parse_issues_count"),
            internal_edge_count=meta.get("internal_edge_count"),
            type_index_count=meta.get("type_index_count"),
            package_index_count=meta.get("package_index_count"),
        )
    except Exception as _exc:
        swallowed("analyzer/java/java_run:analyze_files_java", _exc)
        pass

    # -----------------------------------------------------------------------
    # STEP 2: Build nodefacts (USE CACHE - no re-parsing!)
    # -----------------------------------------------------------------------
    nodefacts_obj: Dict[str, Any]
    if write_nodefacts:
        t_nf = time.perf_counter()

        # CRITICAL: Pass parse_cache to avoid re-parsing!
        # Update cfg to include the cache
        cfg.java_parse_cache = parse_cache

        # DIAG: confirm cfg got cache
        try:
            _diag_print(
                "nodefacts_begin",
                cache_attached=bool(getattr(cfg, "java_parse_cache", None) is not None),
                cache_len=(len(getattr(cfg, "java_parse_cache", {}) or {}) if isinstance(getattr(cfg, "java_parse_cache", None), dict) else None),
            )
        except Exception:
            pass

        nodefacts_obj = build_nodefacts_from_folder_index(
            idx=idx,
            repo_root=repo_root,
            cfg=cfg,
        )

        log_event(
            "JAVA:nodefacts_built",
            ms=int((time.perf_counter() - t_nf) * 1000),
            nodes=len(nodefacts_obj.get("nodes", {})),
        )

        # DIAG: quick nodefacts summary
        try:
            nodes_map = nodefacts_obj.get("nodes", {}) or {}
            _diag_print(
                "nodefacts_done",
                ms=int((time.perf_counter() - t_nf) * 1000),
                nodes=len(nodes_map),
                schema=str(nodefacts_obj.get("schema_version", "")),
            )
            if isinstance(nodes_map, dict) and nodes_map:
                nid0 = next(iter(nodes_map.keys()))
                n0 = nodes_map.get(nid0, {}) or {}
                _diag_print(
                    "nodefacts_node0_sample",
                    node0_id=str(nid0),
                    node0_file=str(n0.get("file", "")),
                    node0_package=n0.get("package"),
                    node0_imports_count=(len(n0.get("imports", ()) or ())),
                    node0_parse_status=str(n0.get("parse_status", "")),
                )
        except Exception as _exc:
            swallowed("analyzer/java/java_run:analyze_files_java", _exc)
            pass
    else:
        nodefacts_obj = {"schema_version": "nodefacts@v1.6", "language": "java", "nodes": {}}

    nodefacts_nodes: Dict[str, Dict[str, Any]] = nodefacts_obj.get("nodes", {}) or {}

    # -----------------------------------------------------------------------
    # STEP 3: Optional edges
    # -----------------------------------------------------------------------
    edges_obj: Dict[str, Any] = {"schema_version": "edges@v1", "language": "java", "edges": []}
    edges_payload: List[Dict[str, Any]] = []

    if build_edges:
        t_edges = time.perf_counter()
        edges_obj = build_edges_from_folder_index(idx=idx, cfg=cfg, internal_only=True)
        edges_payload = edges_obj.get("edges", []) or []
        log_event("JAVA:edges_built", edges_total=len(edges_payload), edges_ms=int((time.perf_counter() - t_edges) * 1000))

        # DIAG: edges summary + sample
        try:
            _diag_print(
                "edges_done",
                ms=int((time.perf_counter() - t_edges) * 1000),
                edges_total=len(edges_payload),
                schema=str(edges_obj.get("schema_version", "")) if isinstance(edges_obj, dict) else "",
            )
            if edges_payload:
                e0 = edges_payload[0] or {}
                _diag_print(
                    "edge0_sample",
                    kind=str(e0.get("kind", "")),
                    src=str(e0.get("src", "")),
                    dst=str(e0.get("dst", "")),
                    confidence=e0.get("confidence"),
                )
        except Exception as _exc:
            swallowed("analyzer/java/java_run:analyze_files_java", _exc)
            pass

    # -----------------------------------------------------------------------
    # STEP 4: Write artifacts
    # -----------------------------------------------------------------------
    try:
        _write_json(nodefacts_path, nodefacts_obj)
        # DIAG: confirm write sizes
        try:
            _diag_print(
                "write_nodefacts_ok",
                path=str(nodefacts_path),
                bytes=int(nodefacts_path.stat().st_size),
            )
        except Exception as _exc:
            swallowed("analyzer/java/java_run:analyze_files_java", _exc)
            pass
    except Exception as e:
        log_event("JAVA:nodefacts_write_failed", err=f"{type(e).__name__}: {e}"[:200])
        try:
            _diag_print("write_nodefacts_failed", exc_type=type(e).__name__, exc=str(e)[:300])
        except Exception:
            pass

    if build_edges:
        try:
            _write_json(edges_path, edges_obj)
            try:
                _diag_print(
                    "write_edges_ok",
                    path=str(edges_path),
                    bytes=int(edges_path.stat().st_size),
                )
            except Exception as _exc:
                swallowed("analyzer/java/java_run:analyze_files_java", _exc)
                pass
        except Exception as e:
            log_event("JAVA:edges_write_failed", err=f"{type(e).__name__}: {e}"[:200])
            try:
                _diag_print("write_edges_failed", exc_type=type(e).__name__, exc=str(e)[:300])
            except Exception:
                pass

    log_event(
        "JAVA:set_dir_ready",
        nodefacts=str(nodefacts_path),
        edges=str(edges_path if build_edges else ""),
        folder_index=str(folder_index_path),
        nodes=len(nodefacts_nodes),
        edges_count=len(edges_payload),
        parsed_ok=int(meta.get("parsed_count", 0) or 0),
        parsed_err=int(meta.get("parse_issues_count", 0) or 0),
        total_ms=int((time.perf_counter() - t_all) * 1000),
    )

    # DIAG: final summary
    try:
        _diag_print(
            "done",
            total_ms=int((time.perf_counter() - t_all) * 1000),
            nodes=len(nodefacts_nodes),
            edges=(len(edges_payload) if build_edges else 0),
            cache_size=(len(parse_cache) if isinstance(parse_cache, dict) else None),
        )
    except Exception:
        pass

    # -----------------------------------------------------------------------
    # Return fragment for in-process consumers
    # -----------------------------------------------------------------------
    edges_summary = edges_obj.get("meta", {}) if isinstance(edges_obj, dict) else {}

    # Fork patch 0120: files the regex engine analyzed in place of the JavaParser are a partial
    # extraction (the form of patch 0024): declarations and imports only.
    regex_fallback: List[str] = []
    try:
        if _java_parse_engine is not None:
            for _p in _java_parse_engine.regex_fallback_files():
                try:
                    regex_fallback.append(Path(_p).resolve().relative_to(Path(repo_root).resolve()).as_posix())
                except Exception:
                    regex_fallback.append(str(_p).replace("\\", "/"))
            regex_fallback = sorted(set(regex_fallback))
    except Exception as _exc:
        swallowed("analyzer/java/java_run:analyze_files_java", _exc)
        regex_fallback = []
    try:
        _eligible = int(meta.get("eligible_count", 0) or 0)
        _failed = max(0, _eligible - int(meta.get("parsed_count", 0) or 0))
        # parse issues = every file whose status is not "ok"; the failed ones are reported as files_failed
        java_files_with_warnings = max(0, int(meta.get("parse_issues_count", 0) or 0) - _failed, len(regex_fallback))
    except Exception as _exc:
        swallowed("analyzer/java/java_run:analyze_files_java", _exc)
        java_files_with_warnings = len(regex_fallback)

    return {
        "nodes": nodefacts_nodes,
        "edges": edges_payload if build_edges else [],
        "meta": {
            "analyzer": "java",
            "files_in": len(files),
            "files_used": int(meta.get("eligible_count", 0) or 0),
            "parsed_ok": int(meta.get("parsed_count", 0) or 0),
            "parsed_err": int(meta.get("parse_issues_count", 0) or 0),
            # PVIZ-RELAUNCH-013 (engine patch 0012): eligible files the parser could not
            # analyze (parse errors, chunk timeouts, the deadline) and the batch chunking.
            "coverage": {
                "files_requested": int(meta.get("eligible_count", 0) or 0),
                "files_failed": max(0, int(meta.get("eligible_count", 0) or 0) - int(meta.get("parsed_count", 0) or 0)),
                "batch": _last_batch_stats(),
                # Fork patch 0120: files read with the JavaParser's syntax-error recovery (status "warn":
                # analyzed, counted as parsed, never disclosed) or by the regex fallback.
                **({"files_with_warnings": java_files_with_warnings} if java_files_with_warnings else {}),
            },
            **({"partial_extraction": {
                "files": len(regex_fallback),
                "components": {"regex_fallback": len(regex_fallback)},
                "examples": regex_fallback[:10],
            }} if regex_fallback else {}),
            "artifact_dir": str(artifact_dir),
            "folder_index": str(folder_index_path),
            "edges_java": str(edges_path) if build_edges else "",
            "edges_summary": edges_summary,
            "type_index_count": int(meta.get("type_index_count", 0) or 0),
            "package_index_count": int(meta.get("package_index_count", 0) or 0),
            "parse_cache_hits": len(parse_cache) if parse_cache else 0,
        },
    }


def _last_batch_stats():
    try:
        from analyzer.java.java_parse.javaparser_engine import last_batch_stats
        return last_batch_stats()
    except Exception:
        return None


def _write_empty_artifacts(
    *,
    nodefacts_path: Path,
    edges_path: Optional[Path],
    folder_index_path: Path,
    repo_root: Path,
) -> None:
    """Write empty artifacts when analysis fails."""
    from analyzer.java import java_folder_index as fi
    from analyzer_store.types import FOLDER_INDEX_SCHEMA

    idx = FolderIndex(
        schema=FOLDER_INDEX_SCHEMA,
        meta={
            "created": str(fi.iso_utc()),
            "root": str(fi.to_posix(repo_root)),
            "language": "java",
            "eligible_count": "0",
            "parsed_count": "0",
            "internal_edge_count": "0",
            "parse_issues_count": "0",
            "type_index_count": "0",
            "package_index_count": "0",
        },
        files={},
    )

    try:
        save_folder_index(idx, folder_index_path)
    except Exception:
        pass

    try:
        _write_json(nodefacts_path, {"schema_version": "nodefacts@v1.6", "language": "java", "nodes": {}})
    except Exception:
        pass

    if edges_path:
        try:
            _write_json(edges_path, {"schema_version": "edges@v1", "language": "java", "edges": []})
        except Exception:
            pass
