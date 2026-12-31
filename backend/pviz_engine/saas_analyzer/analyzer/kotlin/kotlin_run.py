# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from analyzer.kotlin.kotlin_folder_index import build_folder_index, save_folder_index
from analyzer.kotlin.kotlin_build_artifacts import (
    build_nodefacts_from_folder_index,
    build_edges_from_folder_index,
)
from analyzer_store.types import FolderIndex

try:
    from diagnostics.logging import log_event as _log_event
except Exception:
    _log_event = None


def log_event(name: str, **k) -> None:
    if _log_event is not None:
        try:
            _log_event(name, **k)
            return
        except Exception:
            pass

    parts = " ".join(f"{kk}={k[kk]!r}" for kk in sorted(k.keys()))
    print(f"[KOTLIN] {name} {parts}".rstrip())


def _write_json(path: Path, obj: Any) -> None:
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


def analyze_files_kotlin(
    *,
    repo_root: Path,
    artifact_dir: Path,
    cfg: Any,
    files: Sequence[Path],
    folder_index_name: str = "folder_index_kotlin.json",
    build_edges: bool = True,
    write_nodefacts: bool = True,
) -> Dict[str, object]:
    """
    Kotlin bucket analyzer.

    Intentionally keeps diagnostics lightweight here. Detailed performance
    diagnosis for Kotlin belongs in kotlin_folder_index._parse_kotlin_files(),
    where parser strategy can be observed directly.
    """
    t0 = time.perf_counter()

    repo_root = Path(repo_root).resolve()
    artifact_dir = Path(artifact_dir).resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    nodefacts_name = getattr(cfg, "nodefacts_name", "nodefacts.json")
    edges_name = getattr(cfg, "edges_name", "edges.json")
    folder_index_name_eff = getattr(cfg, "folder_index_name", folder_index_name)

    nodefacts_path = artifact_dir / nodefacts_name
    edges_path = artifact_dir / edges_name
    folder_index_path = artifact_dir / folder_index_name_eff

    log_event(
        "KOTLIN:analyze_files_begin",
        repo_root=str(repo_root),
        artifact_dir=str(artifact_dir),
        files_in=len(files),
        build_edges=bool(build_edges),
        write_nodefacts=bool(write_nodefacts),
    )

    # -----------------------------------------------------------------------
    # STEP 0 (KOTLIN-SEMANTIC-01): compiler-assisted call evidence. Runs as a
    # separate, heap-bounded helper process BEFORE the Python-side fact tables
    # exist (so the two peaks never coincide); any failure leaves the call
    # graph on its PSI rules and is reported in the analyzer status.
    # -----------------------------------------------------------------------
    semantic_index = None
    semantic_status: Dict[str, Any] = {"enabled": False}
    try:
        from analyzer.kotlin import kotlin_semantic

        if kotlin_semantic.semantic_enabled():
            t_sem = time.perf_counter()
            sem_path, semantic_status = kotlin_semantic.run_semantic_helper(repo_root, list(files), cfg)
            semantic_index = kotlin_semantic.load_semantic(sem_path)
            if sem_path is not None:
                try:
                    sem_path.unlink(missing_ok=True)
                    for extra in ("kt.txt", "java.txt"):
                        (sem_path.parent / extra).unlink(missing_ok=True)
                    sem_path.parent.rmdir()
                except Exception as _exc:
                    swallowed("analyzer/kotlin/kotlin_run:analyze_files_kotlin", _exc)
                    pass
            log_event(
                "KOTLIN:semantic_done",
                ms=int((time.perf_counter() - t_sem) * 1000),
                ok=bool(semantic_status.get("ok")),
                reason=semantic_status.get("reason"),
                summary={k: v for k, v in (semantic_status.get("summary") or {}).items() if k != "failed_sample"},
            )
    except Exception as e:
        semantic_status = {"enabled": True, "ok": False, "reason": f"{type(e).__name__}: {str(e)[:200]}"}
        log_event("KOTLIN:semantic_failed", err=semantic_status["reason"])
    try:
        cfg.kotlin_semantic_status = semantic_status
    except Exception:
        pass

    # -----------------------------------------------------------------------
    # STEP 1: Build folder index and parse cache
    # -----------------------------------------------------------------------
    try:
        t_idx = time.perf_counter()

        idx, parse_cache = build_folder_index(
            root=repo_root,
            cfg=cfg,
            files=list(files),
        )

        save_folder_index(idx, folder_index_path)

        try:
            cfg.kotlin_parse_cache = parse_cache
        except Exception:
            pass

        log_event(
            "KOTLIN:folder_index_built",
            ms=int((time.perf_counter() - t_idx) * 1000),
            files=len(getattr(idx, "files", {}) or {}),
            cache_size=len(parse_cache) if isinstance(parse_cache, dict) else 0,
        )

        # Function-level call graph (PVIZ-005 PASS-8 / PVIZ-038) --
        # additive, best-effort, built from the already-parsed cache (no
        # re-parsing).
        try:
            from analyzer.kotlin.kotlin_call_graph import build_kotlin_call_graph, build_kotlin_producers
            from analyzer_store.call_graph_types import CALL_GRAPH_SCHEMA_VERSION

            kotlin_calls = build_kotlin_call_graph(
                parse_cache if isinstance(parse_cache, dict) else {}, semantic=semantic_index,
            )
            semantic_index = None  # the compact records are no longer needed
            kotlin_producers = build_kotlin_producers(parse_cache if isinstance(parse_cache, dict) else {})
            status_counts: Dict[str, int] = {}
            for c in kotlin_calls:
                status_counts[c.status] = status_counts.get(c.status, 0) + 1

            call_graph_path = artifact_dir / "call_graph_kotlin.json"
            _write_json(
                call_graph_path,
                {
                    "schema_version": CALL_GRAPH_SCHEMA_VERSION,
                    "language": "kotlin",
                    "calls": [c.to_dict() for c in kotlin_calls],
                    "producers": kotlin_producers,
                    "meta": {
                        "call_sites_total": len(kotlin_calls),
                        "status_counts": status_counts,
                        "producers_total": len(kotlin_producers),
                        "semantic_resolution": {
                            k: v for k, v in semantic_status.items() if k in ("enabled", "ok", "reason", "ms", "kt_files", "java_files")
                        } | {"failed_files": (semantic_status.get("summary") or {}).get("failed_files")},
                    },
                },
            )
            if getattr(cfg, "repo_has_java", False):
                # Java <-> Kotlin: what Java code can see of these declarations, for the Java run.
                try:
                    from analyzer.kotlin.kotlin_call_graph import _build_index as _kotlin_index
                    from analyzer.kotlin.kotlin_jvm_view import ARTIFACT_NAME, build_kotlin_jvm_view

                    _pc = parse_cache if isinstance(parse_cache, dict) else {}
                    _write_json(artifact_dir / ARTIFACT_NAME, build_kotlin_jvm_view(_pc, _kotlin_index(_pc)))
                except Exception as e:
                    log_event("KOTLIN:jvm_view_failed", err=f"{type(e).__name__}:{str(e)[:200]}")
            log_event(
                "KOTLIN:call_graph_built",
                call_sites=len(kotlin_calls),
                status_counts=status_counts,
                producers=len(kotlin_producers),
            )
        except Exception as e:
            log_event(
                "KOTLIN:call_graph_build_failed",
                err=f"{type(e).__name__}:{str(e)[:200]}",
            )

        # Method-owner identity join (PVIZ-051 / PASS-16) -- additive,
        # best-effort, built from the same already-parsed cache as the call
        # graph above (no re-parsing).
        try:
            from analyzer_store.method_ownership import build_kotlin_method_ownership

            kotlin_ownership = build_kotlin_method_ownership(
                parse_cache if isinstance(parse_cache, dict) else {}
            )
            ownership_path = artifact_dir / "method_ownership_kotlin.json"
            _write_json(ownership_path, kotlin_ownership.to_dict())
            log_event(
                "KOTLIN:method_ownership_built",
                owners=kotlin_ownership.meta.get("owners"),
                methods=kotlin_ownership.meta.get("methods"),
            )
        except Exception as e:
            log_event(
                "KOTLIN:method_ownership_build_failed",
                err=f"{type(e).__name__}:{str(e)[:200]}",
            )

        # FW-01 (campaign PVIZ-FRAMEWORK-20261020, pass F01): framework facts
        # (detection + Kotlin runtime entries, PVIZ-254).
        from analyzer.framework.stage import run_language_stage

        run_language_stage(
            language="kotlin", scan_root=repo_root, artifact_dir=artifact_dir, files=files,
            parse_cache=parse_cache if isinstance(parse_cache, dict) else {},
            ownership=locals().get("kotlin_ownership"),
            # FW-15 (pass F02): the imperative/DSL route adapter inputs
            language_inputs={"parse_cache": parse_cache if isinstance(parse_cache, dict) else {},
                             "calls": locals().get("kotlin_calls") or []},
        )

    except Exception as e:
        log_event(
            "KOTLIN:folder_index_failed",
            err=f"{type(e).__name__}:{str(e)[:200]}",
            files_in=len(files),
            repo_root=str(repo_root),
        )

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
                "analyzer": "kotlin",
                "files_in": len(files),
                "error": "folder_index_build_failed",
            },
        }

    meta = idx.meta if isinstance(getattr(idx, "meta", None), dict) else {}

    # -----------------------------------------------------------------------
    # STEP 2: Build nodefacts
    # -----------------------------------------------------------------------
    if write_nodefacts:
        t_nf = time.perf_counter()

        nodefacts_obj = build_nodefacts_from_folder_index(
            idx=idx,
            repo_root=repo_root,
            cfg=cfg,
        )

        log_event(
            "KOTLIN:nodefacts_built",
            ms=int((time.perf_counter() - t_nf) * 1000),
            nodes=len(nodefacts_obj.get("nodes", {}) or {}),
        )
    else:
        nodefacts_obj = {
            "schema_version": "nodefacts@v1.6",
            "language": "kotlin",
            "nodes": {},
        }

    nodefacts_nodes: Dict[str, Dict[str, Any]] = nodefacts_obj.get("nodes", {}) or {}

    # -----------------------------------------------------------------------
    # STEP 3: Optional edges
    # -----------------------------------------------------------------------
    edges_obj: Dict[str, Any] = {
        "schema_version": "edges@v1",
        "language": "kotlin",
        "edges": [],
    }
    edges_payload = []

    if build_edges:
        t_edges = time.perf_counter()

        edges_obj = build_edges_from_folder_index(
            idx=idx,
            cfg=cfg,
            internal_only=True,
        )

        edges_payload = edges_obj.get("edges", []) or []

        log_event(
            "KOTLIN:edges_built",
            edges_total=len(edges_payload),
            edges_ms=int((time.perf_counter() - t_edges) * 1000),
        )

    # -----------------------------------------------------------------------
    # STEP 4: Write artifacts
    # -----------------------------------------------------------------------
    try:
        _write_json(nodefacts_path, nodefacts_obj)
    except Exception as e:
        log_event(
            "KOTLIN:nodefacts_write_failed",
            err=f"{type(e).__name__}:{str(e)[:200]}",
            path=str(nodefacts_path),
        )

    if build_edges:
        try:
            _write_json(edges_path, edges_obj)
        except Exception as e:
            log_event(
                "KOTLIN:edges_write_failed",
                err=f"{type(e).__name__}:{str(e)[:200]}",
                path=str(edges_path),
            )

    total_ms = int((time.perf_counter() - t0) * 1000)

    log_event(
        "KOTLIN:set_dir_ready",
        nodefacts=str(nodefacts_path),
        edges=str(edges_path if build_edges else ""),
        folder_index=str(folder_index_path),
        nodes=len(nodefacts_nodes),
        edges_count=len(edges_payload),
        parsed_ok=int(meta.get("parsed_count", 0) or 0),
        parsed_err=int(meta.get("parse_issues_count", 0) or 0),
        total_ms=total_ms,
    )

    edges_summary = edges_obj.get("meta", {}) if isinstance(edges_obj, dict) else {}

    return {
        "nodes": nodefacts_nodes,
        "edges": edges_payload if build_edges else [],
        "meta": {
            "analyzer": "kotlin",
            "files_in": len(files),
            "files_used": int(meta.get("eligible_count", 0) or 0),
            "parsed_ok": int(meta.get("parsed_count", 0) or 0),
            "parsed_err": int(meta.get("parse_issues_count", 0) or 0),
            "artifact_dir": str(artifact_dir),
            "folder_index": str(folder_index_path),
            "edges_kotlin": str(edges_path) if build_edges else "",
            "edges_summary": edges_summary,
            "fq_decl_index_count": int(meta.get("fq_decl_index_count", 0) or 0),
            "package_index_count": int(meta.get("package_index_count", 0) or 0),
            "explicit_internal_edge_count": int(meta.get("explicit_internal_edge_count", 0) or 0),
            "symbol_internal_edge_count": int(meta.get("symbol_internal_edge_count", 0) or 0),
            "parse_cache_hits": len(getattr(cfg, "kotlin_parse_cache", {}) or {}),
            # KOTLIN-SEMANTIC-01: truthful coverage. A file whose extraction failed (parse status "error",
            # e.g. a helper failure) is NOT analyzed; files the compiler-assisted resolution could not
            # analyze (or all files when it did not run to completion) were analyzed without part of
            # their structure. Unresolved call targets alone (missing libraries) are neither.
            "coverage": _kotlin_coverage(idx_files=_index_files(locals().get("idx")), requested=len(files)),
            **_semantic_partial(semantic_status, len(files)),
        },
    }


def _index_files(idx: Any) -> Dict[str, Any]:
    files = getattr(idx, "files", None) if idx is not None else None
    return files if isinstance(files, dict) else {}


def _kotlin_coverage(*, idx_files: Dict[str, Any], requested: int) -> Dict[str, int]:
    failed = sum(1 for fe in idx_files.values() if str(getattr(fe, "parse_status", "ok") or "ok") == "error")
    warned = sum(1 for fe in idx_files.values() if str(getattr(fe, "parse_status", "ok") or "ok") == "warn")
    return {"files_requested": int(requested), "files_failed": int(failed), "files_with_warnings": int(warned)}


def _semantic_partial(status: Dict[str, Any], requested: int) -> Dict[str, Any]:
    """`partial_extraction` (pipeline PartialExtraction) for files without compiler-assisted resolution."""
    if not status or not status.get("enabled"):
        return {}
    summary = status.get("summary") or {}
    if status.get("ok"):
        n = int(summary.get("failed_files") or 0)
        examples = list(summary.get("failed_sample") or [])[:3]
        reason = "compiler-assisted resolution failed for these files"
    else:
        n = int(requested)
        examples = [str(status.get("reason") or "semantic resolution unavailable")[:160]]
        reason = "compiler-assisted resolution did not complete"
    if n <= 0:
        return {}
    return {"partial_extraction": {"files": n, "components": {"semantic_resolution": n}, "examples": examples,
                                   "reason": reason}}


def _write_empty_artifacts(
    *,
    nodefacts_path: Path,
    edges_path: Optional[Path],
    folder_index_path: Path,
    repo_root: Path,
) -> None:
    from analyzer_store.types import FOLDER_INDEX_SCHEMA

    idx = FolderIndex(
        schema=FOLDER_INDEX_SCHEMA,
        meta={
            "created": "",
            "root": str(repo_root),
            "language": "kotlin",
            "eligible_count": "0",
            "parsed_count": "0",
            "internal_edge_count": "0",
            "explicit_internal_edge_count": "0",
            "symbol_internal_edge_count": "0",
            "parse_issues_count": "0",
            "fq_decl_index_count": "0",
            "package_index_count": "0",
        },
        files={},
    )

    try:
        save_folder_index(idx, folder_index_path)
    except Exception:
        pass

    try:
        _write_json(
            nodefacts_path,
            {
                "schema_version": "nodefacts@v1.6",
                "language": "kotlin",
                "nodes": {},
            },
        )
    except Exception:
        pass

    if edges_path:
        try:
            _write_json(
                edges_path,
                {
                    "schema_version": "edges@v1",
                    "language": "kotlin",
                    "edges": [],
                },
            )
        except Exception:
            pass
