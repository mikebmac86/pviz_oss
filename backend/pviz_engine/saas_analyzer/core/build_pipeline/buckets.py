# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple
import os

from .json_io import safe_load_json
from .normalize import ensure_nodes_dict, edges_list
from analyzer.language_registry import (
    classify_extension as _classify_code_extension,
    FAMILIES as _FAMILIES,
)

try:
    from diagnostics.logging import log_event
except Exception:  # pragma: no cover
    def log_event(*_a: Any, **_k: Any) -> None:
        return


def _load_discovery_manifest(manifest_path: Path) -> Optional[List[Dict[str, Any]]]:
    try:
        obj = safe_load_json(manifest_path)
    except Exception as e:
        log_event("BUCKETS:manifest_read_failed", path=str(manifest_path), err=repr(e))
        return None

    if isinstance(obj, dict):
        files = obj.get("files")
        if isinstance(files, list):
            return [x for x in files if isinstance(x, dict)]

        items = obj.get("items")
        if isinstance(items, list):
            return [x for x in items if isinstance(x, dict)]

    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]

    log_event("BUCKETS:manifest_unrecognized_shape", shape=str(type(obj)))
    return None


def _extract_rel_path(entry: Mapping[str, Any]) -> Optional[str]:
    for k in ("rel_posix", "rel", "path", "file", "filename", "name"):
        v = entry.get(k)
        if isinstance(v, str) and v.strip():
            return v.strip()
    return None


def _coerce_optional_path(value: Any) -> Optional[Path]:
    if value is None:
        return None
    if isinstance(value, Path):
        return value
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        return Path(s)
    try:
        return Path(value)
    except Exception:
        return None


def _first_path_value(*values: Any) -> Optional[Path]:
    for value in values:
        p = _coerce_optional_path(value)
        if p is not None:
            return p
    return None


def _bucket_manifest_files(
    *,
    scan_root: Path,
    manifest_files: Sequence[Mapping[str, Any]],
) -> Tuple[
    List[Path],
    List[Path],
    List[Path],
    List[Path],
    List[Path],
    List[Path],
    List[Path],
    Dict[str, Any],
]:
    scan_root_resolved = scan_root.resolve(strict=False)

    py_files: List[Path] = []
    ts_files: List[Path] = []
    go_files: List[Path] = []
    java_files: List[Path] = []
    rust_files: List[Path] = []
    kotlin_files: List[Path] = []
    ruby_files: List[Path] = []

    dropped_outside_root = 0
    dropped_missing_rel = 0
    skipped_non_code = 0

    for ent in manifest_files:
        rel = _extract_rel_path(ent)
        if not rel:
            dropped_missing_rel += 1
            continue

        p = (scan_root / rel).resolve(strict=False)
        try:
            p.relative_to(scan_root_resolved)
        except Exception:
            dropped_outside_root += 1
            continue

        suf = p.suffix.lower()
        lang = str(ent.get("lang") or "").lower()
        family = _classify_code_extension(suf) or (lang if lang in _FAMILIES else None)

        if family == "python":
            py_files.append(p)
        elif family in ("ts", "js"):
            ts_files.append(p)
        elif family == "go":
            go_files.append(p)
        elif family == "java":
            java_files.append(p)
        elif family == "rust":
            rust_files.append(p)
        elif family == "kotlin":
            kotlin_files.append(p)
        elif (
                    family == "ruby"
                    or p.name in {"Gemfile", "Rakefile", "Capfile", "Guardfile",
                                "Vagrantfile", "config.ru"}
                ):
                    ruby_files.append(p)
        else:
            skipped_non_code += 1

    summary = {
        "py_files": len(py_files),
        "ts_files": len(ts_files),
        "go_files": len(go_files),
        "java_files": len(java_files),
        "rust_files": len(rust_files),
        "kotlin_files": len(kotlin_files),
        "ruby_files": len(ruby_files),
        "dropped_outside_root": dropped_outside_root,
        "dropped_missing_rel": dropped_missing_rel,
        "skipped_non_code": skipped_non_code,
    }

    return py_files, ts_files, go_files, java_files, rust_files, kotlin_files, ruby_files, summary


def _bucket_registered_files(
    *,
    scan_root: Path,
    manifest_files: Sequence[Mapping[str, Any]],
) -> Dict[str, List[Path]]:
    """Fork patch 0042: manifest files of the registered bucket languages
    (analyzer/bucket_languages.py), keyed by bucket. Same routing rules as
    _bucket_manifest_files (registry extension first, else a registry-known `lang`;
    files outside scan_root are dropped); empty when no language is registered."""
    from analyzer.bucket_languages import by_family

    families = by_family()
    out: Dict[str, List[Path]] = {}
    if not families:
        return out
    root = scan_root.resolve(strict=False)
    for ent in manifest_files:
        rel = _extract_rel_path(ent)
        if not rel:
            continue
        p = (scan_root / rel).resolve(strict=False)
        try:
            p.relative_to(root)
        except Exception:
            continue
        lang = str(ent.get("lang") or "").lower() if isinstance(ent, Mapping) else ""
        family = _classify_code_extension(p.suffix.lower()) or (lang if lang in _FAMILIES else None)
        spec = families.get(family) if family else None
        if spec is not None:
            out.setdefault(spec.bucket, []).append(p)
    return out


def _read_lang_artifacts(
    lang_dir: Path,
) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, Any]], Optional[Dict[str, Any]]]:
    nodes: Dict[str, Dict[str, Any]] = {}
    edges: List[Dict[str, Any]] = []
    folder_index: Optional[Dict[str, Any]] = None

    nf_p = lang_dir / "nodefacts.json"
    e_p = lang_dir / "edges.json"

    folder_index_candidates = [
        lang_dir / "folder_index.json",
        lang_dir / f"folder_index_{lang_dir.name}.json",
    ]

    if nf_p.exists():
        try:
            nf_obj = safe_load_json(nf_p)
            nodes = ensure_nodes_dict(nf_obj.get("nodes") if isinstance(nf_obj, dict) else nf_obj)
        except Exception as e:
            log_event("BUCKETS:read_nodefacts_failed", path=str(nf_p), err=repr(e))

    if e_p.exists():
        try:
            edges = edges_list(safe_load_json(e_p))
        except Exception as e:
            log_event("BUCKETS:read_edges_failed", path=str(e_p), err=repr(e))

    for fi_p in folder_index_candidates:
        if not fi_p.exists():
            continue
        try:
            fi_obj = safe_load_json(fi_p)
            if isinstance(fi_obj, dict):
                folder_index = fi_obj
                break
        except Exception as e:
            log_event("BUCKETS:read_folder_index_failed", path=str(fi_p), err=repr(e))

    return nodes, edges, folder_index


def merge_folder_indexes(
    py_fi: Optional[Dict[str, Any]] = None,
    ts_fi: Optional[Dict[str, Any]] = None,
    go_fi: Optional[Dict[str, Any]] = None,
    java_fi: Optional[Dict[str, Any]] = None,
    kotlin_fi: Optional[Dict[str, Any]] = None,
    rust_fi: Optional[Dict[str, Any]] = None,
    ruby_fi: Optional[Dict[str, Any]] = None,
    extra_fis: Sequence[Optional[Dict[str, Any]]] = (),
) -> Optional[Dict[str, Any]]:
    # Fork patch 0042: `extra_fis` = the registered bucket languages' folder indexes.
    indexes = [
        fi
        for fi in [py_fi, ts_fi, go_fi, java_fi, kotlin_fi, rust_fi, ruby_fi, *extra_fis]
        if fi is not None
    ]

    if not indexes:
        return None

    if len(indexes) == 1:
        return indexes[0]

    out = dict(indexes[0])

    def _as_dict(x: Any) -> Dict[str, Any]:
        if isinstance(x, dict):
            return dict(x)

        if isinstance(x, list):
            d: Dict[str, Any] = {}
            for it in x:
                if not isinstance(it, dict):
                    continue

                rid = (
                    it.get("rel_posix")
                    or it.get("path")
                    or it.get("id")
                    or it.get("file")
                    or it.get("folder_id")
                )
                if rid:
                    d[str(rid)] = it

            return d

        return {}

    merged_files: Dict[str, Any] = {}

    for idx in indexes:
        files = idx.get("files")
        if files:
            merged_files.update(_as_dict(files))

    out["files"] = merged_files

    if "meta" in out:
        meta = dict(out["meta"])

        total_eligible = 0
        total_parsed = 0
        total_errors = 0
        languages = set()

        for idx in indexes:
            idx_meta = idx.get("meta", {})

            lang = idx_meta.get("language")
            if lang:
                languages.add(str(lang))

            try:
                total_eligible += int(idx_meta.get("eligible_count", 0) or 0)
            except (ValueError, TypeError) as _exc:
                swallowed("core/build_pipeline/buckets:merge_folder_indexes", _exc)
                pass

            try:
                total_parsed += int(idx_meta.get("parsed_count", 0) or 0)
            except (ValueError, TypeError) as _exc:
                swallowed("core/build_pipeline/buckets:merge_folder_indexes", _exc)
                pass

            try:
                total_errors += int(
                    idx_meta.get("parse_issues_count", 0)
                    or idx_meta.get("parse_err", 0)
                    or 0
                )
            except (ValueError, TypeError) as _exc:
                swallowed("core/build_pipeline/buckets:merge_folder_indexes", _exc)
                pass

        meta["languages"] = sorted(languages)
        meta["eligible_count"] = str(total_eligible)
        meta["parsed_count"] = str(total_parsed)
        meta["parse_issues_count"] = str(total_errors)

        out["meta"] = meta

    return out


def _helper_selection(key: str, explicit: Any) -> Dict[str, Any]:
    """PVIZ-106: the helper a bucket will execute, from the same trusted
    resolver the runner uses (logged only; never executed here)."""
    try:
        from analyzer.helper_resolution import HELPER_SPECS, resolve_helper

        res = resolve_helper(HELPER_SPECS[key], explicit)
        return {
            "path": str(res.path) if res.path is not None else None,
            "source": res.source,
            "available": bool(res.available),
            "reason": res.reason[:240],
        }
    except Exception as e:
        return {"path": None, "source": "error", "available": False, "reason": f"{type(e).__name__}: {str(e)[:200]}"}


def _interpreter_selection(language: str, key: str, explicit: Any) -> Dict[str, Any]:
    """PVIZ-214: the interpreter (JVM / ruby) a bucket's helper will run
    under, from the same trusted resolver and cfg pin the engine uses
    (never executed here). A set pin is also recorded per language so engine
    status reports the configured interpreter, usable or not."""
    pinned = bool(str(explicit or "").strip())
    try:
        from analyzer.helper_resolution import (
            INTERPRETER_SPECS, record_configured_interpreter, resolve_interpreter,
        )

        res = resolve_interpreter(INTERPRETER_SPECS[key], explicit)
        if pinned:
            record_configured_interpreter(language, res)
        return {
            "path": str(res.path) if res.path is not None else None,
            "source": res.source,
            "available": bool(res.available),
            "pinned": pinned,
            "reason": res.reason[:240],
        }
    except Exception as e:
        return {"path": None, "source": "error", "available": False, "pinned": pinned,
                "reason": f"{type(e).__name__}: {str(e)[:200]}"}


def _list_dir(p: Path, *, max_items: int = 50) -> dict:
    try:
        if not p.exists():
            return {"exists": False, "files": [], "count": 0}

        files = []
        for f in sorted(p.glob("*"))[:max_items]:
            try:
                files.append({"name": f.name, "size": int(f.stat().st_size)})
            except Exception as _exc:
                swallowed("core/build_pipeline/buckets:_list_dir", _exc)
                files.append({"name": f.name, "size": None})

        try:
            count = sum(1 for _ in p.glob("*"))
        except Exception as _exc:
            swallowed("core/build_pipeline/buckets:_list_dir", _exc)
            count = len(files)

        return {"exists": True, "files": files, "count": int(count)}
    except Exception as e:
        swallowed("core/build_pipeline/buckets:_list_dir", e)
        return {"exists": False, "err": repr(e), "files": [], "count": 0}

def _safe_stat(p: Path) -> dict:
    try:
        st = p.stat()
        return {"exists": True, "size": int(st.st_size), "mtime": float(st.st_mtime)}
    except Exception as _exc:
        swallowed("core/build_pipeline/buckets:_safe_stat", _exc)
        return {"exists": False, "size": 0, "mtime": 0.0}

def _frag_error(frag: Any) -> Optional[str]:
    if not isinstance(frag, dict):
        return None
    meta = frag.get("meta")
    if not isinstance(meta, dict):
        return None
    err = meta.get("error")
    return str(err) if err else None

def _reset_per_run_helper_records():
    """Per-run reset of the executed-helper records (see the comments below); runs before any early return."""

    # PVIZ-104 (PASS-36 repair): the executed-goextract record that engine
    # status reports is per analysis run. Clear any value left by an
    # earlier run in this process, so a run that executes no helper (no Go
    # files, or a failed helper) never reports a stale executed path.
    import sys as _sys
    _go_dispatch = _sys.modules.get("analyzer.go.go_parse_dispatch")
    _go_parser = getattr(_go_dispatch, "_singleton", None) if _go_dispatch is not None else None
    if _go_parser is not None:
        _go_parser.last_executed_helper = None
    # PVIZ-106 (PASS-45): the same per-run reset for the Kotlin/Ruby/Rust
    # executed-helper records (analyzer/helper_resolution.py). Both resets run
    # before any early return, so a run that skips every bucket (no/empty
    # manifest) never reports an earlier run's helper either.
    try:
        from analyzer.helper_resolution import reset_executed_helpers as _reset_executed_helpers

        _reset_executed_helpers()
    except Exception:
        pass

def _run_ts_bucket(*, bucket_errors, cfg_like, files, language_coverage, scan_root, ts_files, ts_out, ts_partial_extraction):
    """TypeScript/JavaScript bucket: extraction, call graph and fragment, with failure evidence."""
    import time

    ts_ok = False
    if ts_files:
        t_ts0 = time.time()
        try:
            from analyzer.ts.run import analyze_files_ts  # type: ignore
            from analyzer.ts.config import TSAnalyzerCfg  # type: ignore

            if isinstance(cfg_like, TSAnalyzerCfg):
                ts_cfg = cfg_like
            else:
                defaults = TSAnalyzerCfg()
                base = cfg_like
                ts_cfg = TSAnalyzerCfg(
                    max_bytes_per_file=getattr(
                        base,
                        "max_bytes_per_file",
                        getattr(base, "max_file_bytes", defaults.max_bytes_per_file),
                    ),
                    skip_d_ts=getattr(base, "skip_d_ts", defaults.skip_d_ts),
                    treat_slash_root_as_repo_root=getattr(
                        base,
                        "treat_slash_root_as_repo_root",
                        defaults.treat_slash_root_as_repo_root,
                    ),
                    emit_external_edges=getattr(base, "emit_external_edges", defaults.emit_external_edges),
                    nodefacts_name=getattr(base, "nodefacts_name", defaults.nodefacts_name),
                    edges_name=getattr(base, "edges_name", defaults.edges_name),
                    folder_index_name=getattr(base, "folder_index_name", defaults.folder_index_name),
                    language_bundle_path=getattr(base, "language_bundle_path", defaults.language_bundle_path),
                    include_globs=getattr(base, "include_globs", defaults.include_globs),
                    exclude_globs=getattr(base, "exclude_globs", defaults.exclude_globs),
                )

            log_event(
                "BUCKETS:ts_start",
                out=str(ts_out),
                files=int(len(ts_files)),
                cfg={
                    "max_bytes_per_file": getattr(ts_cfg, "max_bytes_per_file", None),
                    "skip_d_ts": getattr(ts_cfg, "skip_d_ts", None),
                    "emit_external_edges": getattr(ts_cfg, "emit_external_edges", None),
                    "nodefacts_name": getattr(ts_cfg, "nodefacts_name", None),
                    "edges_name": getattr(ts_cfg, "edges_name", None),
                    "folder_index_name": getattr(ts_cfg, "folder_index_name", None),
                },
            )

            # FW-20 (campaign PVIZ-FRAMEWORK-20261020, pass F04): the
            # discovery manifest's .vue/.svelte/.astro rows are SFC
            # candidates; the TS run ingests the framework-detected ones.
            sfc_candidates = [
                scan_root / rel
                for rel in (_extract_rel_path(f) if isinstance(f, Mapping) else None for f in files)
                if rel and Path(rel).suffix.lower() in (".vue", ".svelte", ".astro")
            ]
            ts_frag = analyze_files_ts(
                repo_root=scan_root,
                artifact_dir=ts_out,
                cfg=ts_cfg,
                files=ts_files,
                sfc_candidates=sfc_candidates,
            )
            ts_frag_err = _frag_error(ts_frag)
            # Fork patch 0024 (Gate B): TS/JS files that failed whole, were extracted partially or parsed only
            # with syntax-error recovery are the bucket's coverage (as for Ruby / Java); nothing is added when
            # every file was fully extracted from a clean parse.
            tmeta = ts_frag.get("meta") if isinstance(ts_frag, dict) else None
            if isinstance(tmeta, dict) and isinstance(tmeta.get("coverage"), dict):
                tpart = tmeta.get("partial_extraction") if isinstance(tmeta.get("partial_extraction"), dict) else {}
                if (int(tmeta["coverage"].get("files_failed") or 0) > 0 or int(tpart.get("files") or 0) > 0
                        or int(tpart.get("syntax_recovered") or 0) > 0):
                    language_coverage["ts"] = dict(tmeta["coverage"])
                    if int(tpart.get("files") or 0) > 0:
                        ts_partial_extraction = dict(tpart)
            if ts_frag_err:
                bucket_errors["ts"] = {"type": "RunnerReportedError", "message": ts_frag_err[:240]}
                log_event("BUCKETS:ts_runner_reported_error", error=ts_frag_err)
            else:
                ts_ok = True
            log_event(
                "BUCKETS:ts_done",
                out=str(ts_out),
                files=len(ts_files),
                ok=bool(ts_ok),
                elapsed_ms=int((time.time() - t_ts0) * 1000),
                out_listing=_list_dir(ts_out, max_items=30),
            )
        except Exception as e:
            bucket_errors["ts"] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(
                "BUCKETS:ts_failed",
                err=repr(e),
                files=len(ts_files),
                elapsed_ms=int((time.time() - t_ts0) * 1000),
                out_listing=_list_dir(ts_out, max_items=20),
            )
    else:
        log_event("BUCKETS:ts_skipped", reason="no_ts_files", out=str(ts_out))
    return ts_ok, ts_partial_extraction

def _run_go_bucket(*, bucket_errors, cfg_like, go_files, go_out, language_coverage, scan_root):
    """Go bucket: goextract, call graph and fragment, with failure evidence."""
    import time

    go_ok = False
    if go_files:
        t_go0 = time.time()
        try:
            from analyzer.go.go_run import analyze_files_go  # type: ignore
            from analyzer.go.go_config import GoAnalyzerCfg  # type: ignore

            from analyzer.go.go_helper_resolution import (  # type: ignore
                resolve_trusted_goextract_bin,
                unavailable_helper_path,
            )

            env_goextract_bin = os.environ.get("PVIZ_GOEXTRACT_BIN", "")
            env_goextract_path = os.environ.get("PVIZ_GOEXTRACT_PATH", "")

            # PVIZ-104: the helper is resolved ONLY from trusted sources
            # (explicit config -> env override -> analyzer-relative deployed
            # helper). scan_root is data and is never searched for
            # executables. When nothing trusted exists, pin the (missing)
            # analyzer-relative path so the Go runner fails safe with
            # FileNotFoundError rather than reusing a stale or implicit helper.
            if isinstance(cfg_like, GoAnalyzerCfg):
                go_cfg = cfg_like
                explicit_goextract_bin = getattr(go_cfg, "goextract_bin", None)
            else:
                defaults = GoAnalyzerCfg()
                base = cfg_like
                explicit_goextract_bin = _first_path_value(
                    getattr(base, "goextract_bin", None),
                    getattr(base, "goextract_path", None),
                    getattr(base, "go_extractor_bin", None),
                    defaults.goextract_bin,
                )

            resolved_goextract_bin, goextract_bin_source = resolve_trusted_goextract_bin(explicit_goextract_bin)
            goextract_bin = (
                resolved_goextract_bin if resolved_goextract_bin is not None else unavailable_helper_path()
            )

            if isinstance(cfg_like, GoAnalyzerCfg):
                try:
                    go_cfg.goextract_bin = goextract_bin
                except Exception:
                    pass
            else:
                go_cfg = GoAnalyzerCfg(
                    max_file_bytes=getattr(
                        base,
                        "max_file_bytes",
                        getattr(base, "max_bytes_per_file", defaults.max_file_bytes),
                    ),
                    max_bytes_per_file=getattr(
                        base,
                        "max_bytes_per_file",
                        getattr(base, "max_file_bytes", defaults.max_bytes_per_file),
                    ),
                    include_tests=getattr(base, "include_tests", defaults.include_tests),
                    include_generated=getattr(base, "include_generated", defaults.include_generated),
                    allow_oversize_files=getattr(base, "allow_oversize_files", defaults.allow_oversize_files),
                    respect_go_mod=getattr(base, "respect_go_mod", defaults.respect_go_mod),
                    package_level_graph=getattr(base, "package_level_graph", defaults.package_level_graph),
                    include_external_edges=getattr(
                        base,
                        "include_external_edges",
                        defaults.include_external_edges,
                    ),
                    enable_go_ast=getattr(base, "enable_go_ast", defaults.enable_go_ast),
                    goextract_bin=goextract_bin,
                    goextract_timeout_s=getattr(
                        base,
                        "goextract_timeout_s",
                        defaults.goextract_timeout_s,
                    ),
                    goextract_include_docs=getattr(
                        base,
                        "goextract_include_docs",
                        defaults.goextract_include_docs,
                    ),
                    goextract_include_imports=getattr(
                        base,
                        "goextract_include_imports",
                        defaults.goextract_include_imports,
                    ),
                    goextract_include_build=getattr(
                        base,
                        "goextract_include_build",
                        defaults.goextract_include_build,
                    ),
                    goextract_batch_size=getattr(
                        base,
                        "goextract_batch_size",
                        defaults.goextract_batch_size,
                    ),
                    nodefacts_name=getattr(base, "nodefacts_name", defaults.nodefacts_name),
                    edges_name=getattr(base, "edges_name", defaults.edges_name),
                    folder_index_name=getattr(base, "folder_index_name", defaults.folder_index_name),
                    emit_go_details=getattr(base, "emit_go_details", defaults.emit_go_details),
                    go_details_name=getattr(base, "go_details_name", defaults.go_details_name),
                    go_edge_reasons_name=getattr(
                        base,
                        "go_edge_reasons_name",
                        defaults.go_edge_reasons_name,
                    ),
                    go_details_include_symbols=getattr(
                        base,
                        "go_details_include_symbols",
                        defaults.go_details_include_symbols,
                    ),
                    go_details_include_import_resolution=getattr(
                        base,
                        "go_details_include_import_resolution",
                        defaults.go_details_include_import_resolution,
                    ),
                    go_details_include_build_flags=getattr(
                        base,
                        "go_details_include_build_flags",
                        defaults.go_details_include_build_flags,
                    ),
                    emit_edge_reasons=getattr(base, "emit_edge_reasons", defaults.emit_edge_reasons),
                    max_reasons_per_edge=getattr(base, "max_reasons_per_edge", defaults.max_reasons_per_edge),
                    enable_go_list=getattr(base, "enable_go_list", defaults.enable_go_list),
                    go_binary=_first_path_value(
                        getattr(base, "go_binary", None),
                        defaults.go_binary,
                    ),
                    include_globs=getattr(base, "include_globs", defaults.include_globs),
                    exclude_globs=getattr(base, "exclude_globs", defaults.exclude_globs),
                )

            cfg_goextract_bin = getattr(go_cfg, "goextract_bin", None)
            cfg_goextract_bin_path = _coerce_optional_path(cfg_goextract_bin)
            cfg_goextract_stat = (
                _safe_stat(cfg_goextract_bin_path)
                if cfg_goextract_bin_path is not None
                else {"exists": False, "size": 0, "mtime": 0.0}
            )

            log_event(
                "BUCKETS:go_start",
                out=str(go_out),
                files=int(len(go_files)),
                cfg={
                    "max_file_bytes": getattr(go_cfg, "max_file_bytes", None),
                    "max_bytes_per_file": getattr(go_cfg, "max_bytes_per_file", None),
                    "include_tests": getattr(go_cfg, "include_tests", None),
                    "include_generated": getattr(go_cfg, "include_generated", None),
                    "respect_go_mod": getattr(go_cfg, "respect_go_mod", None),
                    "package_level_graph": getattr(go_cfg, "package_level_graph", None),
                    "include_external_edges": getattr(go_cfg, "include_external_edges", None),
                    "enable_go_ast": getattr(go_cfg, "enable_go_ast", None),
                    "enable_go_list": getattr(go_cfg, "enable_go_list", None),
                    "goextract_bin": str(cfg_goextract_bin or ""),
                    "goextract_bin_source": goextract_bin_source,
                    "goextract_bin_stat": cfg_goextract_stat,
                    "goextract_env": env_goextract_bin,
                    "goextract_path_env": env_goextract_path,
                    "go_binary": str(getattr(go_cfg, "go_binary", "") or ""),
                    "folder_index_name": getattr(go_cfg, "folder_index_name", None),
                },
            )

            frag = analyze_files_go(
                repo_root=scan_root,
                artifact_dir=go_out,
                cfg=go_cfg,
                files=go_files,
                folder_index_name=getattr(go_cfg, "folder_index_name", "folder_index_go.json"),
            )
            go_frag_err = _frag_error(frag)
            gmeta = frag.get("meta") if isinstance(frag, dict) else None
            groot = gmeta.get("module_root") if isinstance(gmeta, dict) else None
            if isinstance(groot, dict) and int(groot.get("unresolved_internal_imports") or 0) > 0:
                language_coverage["go"] = {
                    "files_requested": len(go_files),
                    "files_failed": 0,
                    "unresolved_internal_imports": int(groot["unresolved_internal_imports"]),
                    "unresolved_examples": list(groot.get("examples") or []),
                }
            # Fork patch 0148: Go files that could not be read (go_run reports them only when there are any)
            gcov = gmeta.get("coverage") if isinstance(gmeta, dict) else None
            if isinstance(gcov, dict) and int(gcov.get("files_failed") or 0) > 0:
                language_coverage["go"] = {**language_coverage.get("go", {}), **gcov}
            if go_frag_err:
                bucket_errors["go"] = {"type": "RunnerReportedError", "message": go_frag_err[:240]}
                log_event("BUCKETS:go_runner_reported_error", error=go_frag_err)
            else:
                go_ok = True
            log_event(
                "BUCKETS:go_done",
                out=str(go_out),
                files=len(go_files),
                ok=bool(go_ok),
                elapsed_ms=int((time.time() - t_go0) * 1000),
                folder_index=str(Path(go_out) / getattr(go_cfg, "folder_index_name", "folder_index_go.json")),
                module_path=str((frag.get("meta") or {}).get("module_path") or "") if isinstance(frag, dict) else "",
                nodes=(len(frag.get("nodes") or {}) if isinstance(frag, dict) else 0),
                edges=(len(frag.get("edges") or []) if isinstance(frag, dict) else 0),
                out_listing=_list_dir(go_out, max_items=30),
            )
        except Exception as e:
            bucket_errors["go"] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(
                "BUCKETS:go_failed",
                err=repr(e),
                files=len(go_files),
                elapsed_ms=int((time.time() - t_go0) * 1000),
                out_listing=_list_dir(go_out, max_items=20),
            )
    else:
        log_event("BUCKETS:go_skipped", reason="no_go_files", out=str(go_out))
    return go_ok

def _run_java_bucket(*, bucket_errors, cfg_like, java_files, java_out, language_coverage, scan_root, kotlin_out=None):
    """Java bucket: parser helper, call graph and fragment, with failure evidence."""
    import time

    java_ok = False
    java_partial_extraction: Dict[str, Any] = {}  # fork patch 0120
    if java_files:
        t_java0 = time.time()
        try:
            from analyzer.java.java_run import analyze_files_java  # type: ignore
            from analyzer.java.java_config import JavaAnalyzerCfg  # type: ignore

            if isinstance(cfg_like, JavaAnalyzerCfg):
                java_cfg = cfg_like
            else:
                defaults = JavaAnalyzerCfg()
                base = cfg_like
                java_cfg = JavaAnalyzerCfg(
                    include_tests=getattr(base, "include_tests", defaults.include_tests),
                    include_generated=getattr(base, "include_generated", defaults.include_generated),
                    java_bin=getattr(base, "java_bin", defaults.java_bin),
                )
            try:  # Java <-> Kotlin: the Kotlin bucket ran first and left its JVM view there
                java_cfg.kotlin_artifact_dir = Path(kotlin_out) if kotlin_out else None
            except Exception:
                pass

            java_engine = str(getattr(cfg_like, "java_engine", "") or "").strip()
            env_engine = os.environ.get("PVIZ_JAVA_PARSER_ENGINE", "")
            env_jar = os.environ.get("PVIZ_JAVAPARSER_JAR", "")
            jar_stat = _safe_stat(Path(env_jar)) if env_jar else {"exists": False, "size": 0, "mtime": 0.0}

            log_event(
                "BUCKETS:java_start",
                out=str(java_out),
                files=int(len(java_files)),
                cfg={
                    "include_tests": getattr(java_cfg, "include_tests", None),
                    "include_generated": getattr(java_cfg, "include_generated", None),
                    "folder_index_name": getattr(java_cfg, "folder_index_name", None),
                    "java_engine_cfg": java_engine,
                    "java_engine_env": env_engine,
                    "javaparser_jar_env": env_jar,
                    "javaparser_jar_stat": jar_stat,
                    "java_runtime_selected": _interpreter_selection("java", "java_runtime", getattr(java_cfg, "java_bin", None)),
                },
                sample=str(java_files[0]) if java_files else "",
            )

            res = analyze_files_java(
                repo_root=scan_root,
                artifact_dir=java_out,
                cfg=java_cfg,
                files=java_files,
                folder_index_name=getattr(java_cfg, "folder_index_name", "folder_index_java.json"),
            )
            java_frag_err = _frag_error(res)
            jmeta = res.get("meta") if isinstance(res, dict) else None
            if isinstance(jmeta, dict) and isinstance(jmeta.get("coverage"), dict):
                language_coverage["java"] = dict(jmeta["coverage"])  # PVIZ-RELAUNCH-013 (patch 0012)
            if isinstance(jmeta, dict) and isinstance(jmeta.get("partial_extraction"), dict):
                java_partial_extraction = dict(jmeta["partial_extraction"])  # fork patch 0120
            if java_frag_err:
                bucket_errors["java"] = {"type": "RunnerReportedError", "message": java_frag_err[:240]}
                log_event("BUCKETS:java_runner_reported_error", error=java_frag_err)
            else:
                java_ok = True
            log_event(
                "BUCKETS:java_done",
                out=str(java_out),
                files=len(java_files),
                ok=bool(java_ok),
                elapsed_ms=int((time.time() - t_java0) * 1000),
                folder_index=str(getattr(res, "folder_index_path", "")),
                edges=str(getattr(res, "edges_path", "") or ""),
                out_listing=_list_dir(java_out, max_items=30),
            )
        except Exception as e:
            bucket_errors["java"] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(
                "BUCKETS:java_failed",
                err=repr(e),
                files=len(java_files),
                elapsed_ms=int((time.time() - t_java0) * 1000),
                out_listing=_list_dir(java_out, max_items=20),
            )
    else:
        log_event("BUCKETS:java_skipped", reason="no_java_files", out=str(java_out))
    return java_ok, java_partial_extraction

def _run_rust_bucket(*, bucket_errors, cfg_like, rust_files, rust_out, scan_root):
    """Rust bucket: parser helper, call graph and fragment, with failure evidence."""
    import time

    rust_ok = False
    if rust_files:
        t_rust0 = time.time()
        try:
            from analyzer.rust.rust_run import analyze_files_rust  # type: ignore
            from analyzer.rust.rust_config import RustAnalyzerCfg  # type: ignore

            if isinstance(cfg_like, RustAnalyzerCfg):
                rust_cfg = cfg_like
            else:
                defaults = RustAnalyzerCfg()
                base = cfg_like
                rust_cfg = RustAnalyzerCfg(
                    max_bytes_per_file=getattr(
                        base,
                        "max_bytes_per_file",
                        getattr(base, "max_file_bytes", defaults.max_bytes_per_file),
                    ),
                    include_tests=getattr(base, "include_tests", defaults.include_tests),
                    rustparser_cli_path=getattr(base, "rustparser_cli_path", defaults.rustparser_cli_path),
                    nodefacts_name=getattr(base, "nodefacts_name", defaults.nodefacts_name),
                    edges_name=getattr(base, "edges_name", defaults.edges_name),
                    folder_index_name=getattr(base, "folder_index_name", defaults.folder_index_name),
                )

            env_cli = os.environ.get("PVIZ_RUSTPARSER_BIN", "")
            cli_stat = _safe_stat(Path(env_cli)) if env_cli else {"exists": False, "size": 0, "mtime": 0.0}

            log_event(
                "BUCKETS:rust_start",
                out=str(rust_out),
                files=int(len(rust_files)),
                cfg={
                    "max_bytes_per_file": getattr(rust_cfg, "max_bytes_per_file", None),
                    "include_tests": getattr(rust_cfg, "include_tests", None),
                    "rustparser_cli_path": getattr(rust_cfg, "rustparser_cli_path", None),
                    "folder_index_name": getattr(rust_cfg, "folder_index_name", None),
                    "rustparser_cli_env": env_cli,
                    "rustparser_cli_stat": cli_stat,
                    "rustparser_cli_selected": _helper_selection("rustparser_cli", getattr(rust_cfg, "rustparser_cli_path", None)),
                },
                sample=str(rust_files[0]) if rust_files else "",
            )

            frag = analyze_files_rust(
                repo_root=scan_root,
                artifact_dir=rust_out,
                cfg=rust_cfg,
                files=rust_files,
                folder_index_name=getattr(rust_cfg, "folder_index_name", "folder_index_rust.json"),
                build_edges=True,
                write_nodefacts=True,
            )
            rust_frag_err = _frag_error(frag)
            if rust_frag_err:
                bucket_errors["rust"] = {"type": "RunnerReportedError", "message": rust_frag_err[:240]}
                log_event("BUCKETS:rust_runner_reported_error", error=rust_frag_err)
            else:
                rust_ok = True
            log_event(
                "BUCKETS:rust_done",
                out=str(rust_out),
                files=len(rust_files),
                ok=bool(rust_ok),
                elapsed_ms=int((time.time() - t_rust0) * 1000),
                nodes=(len(frag.get("nodes") or {}) if isinstance(frag, dict) else 0),
                edges=(len(frag.get("edges") or []) if isinstance(frag, dict) else 0),
                out_listing=_list_dir(rust_out, max_items=30),
            )
        except Exception as e:
            bucket_errors["rust"] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(
                "BUCKETS:rust_failed",
                err=repr(e),
                files=len(rust_files),
                elapsed_ms=int((time.time() - t_rust0) * 1000),
                out_listing=_list_dir(rust_out, max_items=20),
            )
    else:
        log_event("BUCKETS:rust_skipped", reason="no_rust_files", out=str(rust_out))
    return rust_ok

def _run_kotlin_bucket(*, bucket_errors, cfg_like, kotlin_files, kotlin_out, language_coverage, scan_root, repo_has_java=False):
    """Kotlin bucket: parser helper, call graph and fragment, with failure evidence."""
    import time

    kotlin_ok = False
    kotlin_partial_extraction: Dict[str, Any] = {}
    if kotlin_files:
        t_kotlin0 = time.time()
        try:
            from analyzer.kotlin.kotlin_run import analyze_files_kotlin  # type: ignore
            from analyzer.kotlin.kotlin_config import KotlinAnalyzerCfg  # type: ignore

            if isinstance(cfg_like, KotlinAnalyzerCfg):
                kotlin_cfg = cfg_like
            else:
                defaults = KotlinAnalyzerCfg()
                base = cfg_like
                kotlin_cfg = KotlinAnalyzerCfg(
                    max_file_bytes=getattr(
                        base,
                        "max_file_bytes",
                        getattr(base, "max_bytes_per_file", defaults.max_file_bytes),
                    ),
                    max_bytes_per_file=getattr(
                        base,
                        "max_bytes_per_file",
                        getattr(base, "max_file_bytes", defaults.max_bytes_per_file),
                    ),
                    include_tests=getattr(base, "include_tests", defaults.include_tests),
                    include_kts=getattr(base, "include_kts", defaults.include_kts),
                    include_generated=getattr(base, "include_generated", defaults.include_generated),
                    kotlinparser_cli_path=getattr(base, "kotlinparser_cli_path", defaults.kotlinparser_cli_path),
                    kotlin_node_id_space=getattr(base, "kotlin_node_id_space", defaults.kotlin_node_id_space),
                    nodefacts_name=getattr(base, "nodefacts_name", defaults.nodefacts_name),
                    edges_name=getattr(base, "edges_name", defaults.edges_name),
                    folder_index_name=getattr(base, "folder_index_name", defaults.folder_index_name),
                    kotlinparser_timeout_s=getattr(base, "kotlinparser_timeout_s", defaults.kotlinparser_timeout_s),
                    java_bin=getattr(base, "java_bin", defaults.java_bin),
                )

            try:
                kotlin_cfg.repo_has_java = bool(repo_has_java)
            except Exception:
                pass

            env_cli = os.environ.get("PVIZ_KOTLINPARSER_BIN", "")
            cli_stat = _safe_stat(Path(env_cli)) if env_cli else {"exists": False, "size": 0, "mtime": 0.0}

            log_event(
                "BUCKETS:kotlin_start",
                out=str(kotlin_out),
                files=int(len(kotlin_files)),
                cfg={
                    "max_file_bytes": getattr(kotlin_cfg, "max_file_bytes", None),
                    "max_bytes_per_file": getattr(kotlin_cfg, "max_bytes_per_file", None),
                    "include_tests": getattr(kotlin_cfg, "include_tests", None),
                    "include_kts": getattr(kotlin_cfg, "include_kts", None),
                    "include_generated": getattr(kotlin_cfg, "include_generated", None),
                    "kotlinparser_cli_path": getattr(kotlin_cfg, "kotlinparser_cli_path", None),
                    "kotlin_node_id_space": getattr(kotlin_cfg, "kotlin_node_id_space", None),
                    "folder_index_name": getattr(kotlin_cfg, "folder_index_name", None),
                    "kotlinparser_cli_env": env_cli,
                    "kotlinparser_cli_stat": cli_stat,
                    "kotlinparser_cli_selected": _helper_selection("kotlinparser_cli", getattr(kotlin_cfg, "kotlinparser_cli_path", None)),
                    "java_runtime_selected": _interpreter_selection("kotlin", "java_runtime", getattr(kotlin_cfg, "java_bin", None)),
                },
                sample=str(kotlin_files[0]) if kotlin_files else "",
            )

            frag = analyze_files_kotlin(
                repo_root=scan_root,
                artifact_dir=kotlin_out,
                cfg=kotlin_cfg,
                files=kotlin_files,
                folder_index_name=getattr(kotlin_cfg, "folder_index_name", "folder_index_kotlin.json"),
                build_edges=True,
                write_nodefacts=True,
            )
            kotlin_frag_err = _frag_error(frag)
            # KOTLIN-SEMANTIC-01: Kotlin reports coverage / partial extraction like Java / TS.
            kmeta = frag.get("meta") if isinstance(frag, dict) else None
            if isinstance(kmeta, dict) and isinstance(kmeta.get("coverage"), dict):
                language_coverage["kotlin"] = dict(kmeta["coverage"])
            if isinstance(kmeta, dict) and isinstance(kmeta.get("partial_extraction"), dict):
                kotlin_partial_extraction = dict(kmeta["partial_extraction"])
            if kotlin_frag_err:
                bucket_errors["kotlin"] = {"type": "RunnerReportedError", "message": kotlin_frag_err[:240]}
                log_event("BUCKETS:kotlin_runner_reported_error", error=kotlin_frag_err)
            else:
                kotlin_ok = True
            log_event(
                "BUCKETS:kotlin_done",
                out=str(kotlin_out),
                files=len(kotlin_files),
                ok=bool(kotlin_ok),
                elapsed_ms=int((time.time() - t_kotlin0) * 1000),
                nodes=(len(frag.get("nodes") or {}) if isinstance(frag, dict) else 0),
                edges=(len(frag.get("edges") or []) if isinstance(frag, dict) else 0),
                out_listing=_list_dir(kotlin_out, max_items=30),
            )
        except Exception as e:
            bucket_errors["kotlin"] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(
                "BUCKETS:kotlin_failed",
                err=repr(e),
                files=len(kotlin_files),
                elapsed_ms=int((time.time() - t_kotlin0) * 1000),
                out_listing=_list_dir(kotlin_out, max_items=20),
            )
    else:
        log_event("BUCKETS:kotlin_skipped", reason="no_kotlin_files", out=str(kotlin_out))
    return kotlin_ok, kotlin_partial_extraction

def _run_ruby_bucket(*, bucket_errors, cfg_like, language_coverage, ruby_files, ruby_out, scan_root):
    """Ruby bucket: extractor, call graph and fragment, with failure evidence."""
    import time

    ruby_ok = False
    if ruby_files:
        t_ruby0 = time.time()
        try:
            from analyzer.ruby.ruby_run import analyze_files_ruby  # type: ignore
            from analyzer.ruby.ruby_config import RubyAnalyzerCfg  # type: ignore

            if isinstance(cfg_like, RubyAnalyzerCfg):
                ruby_cfg = cfg_like
            else:
                defaults = RubyAnalyzerCfg()
                base = cfg_like
                ruby_cfg = RubyAnalyzerCfg(
                    max_file_bytes=getattr(
                        base,
                        "max_file_bytes",
                        getattr(base, "max_bytes_per_file", defaults.max_file_bytes),
                    ),
                    max_bytes_per_file=getattr(
                        base,
                        "max_bytes_per_file",
                        getattr(base, "max_file_bytes", defaults.max_bytes_per_file),
                    ),
                    include_tests=getattr(base, "include_tests", defaults.include_tests),
                    include_generated=getattr(base, "include_generated", defaults.include_generated),
                    rubyparser_cli_path=getattr(base, "rubyparser_cli_path", defaults.rubyparser_cli_path),
                    rubyparser_timeout_s=getattr(base, "rubyparser_timeout_s", defaults.rubyparser_timeout_s),
                    ruby_bin=getattr(base, "ruby_bin", defaults.ruby_bin),
                    rails_mode=getattr(base, "rails_mode", defaults.rails_mode),
                    ruby_include_external_edges=getattr(
                        base, "ruby_include_external_edges",
                        getattr(base, "emit_external_edges", defaults.ruby_include_external_edges),
                    ),
                    nodefacts_name=getattr(base, "nodefacts_name", defaults.nodefacts_name),
                    edges_name=getattr(base, "edges_name", defaults.edges_name),
                    folder_index_name=getattr(base, "folder_index_name", defaults.folder_index_name),
                    include_globs=getattr(base, "include_globs", defaults.include_globs),
                    exclude_globs=getattr(base, "exclude_globs", defaults.exclude_globs),
                )

            log_event(
                "BUCKETS:ruby_start",
                out=str(ruby_out),
                files=int(len(ruby_files)),
                cfg={
                    "max_file_bytes": getattr(ruby_cfg, "max_file_bytes", None),
                    "max_bytes_per_file": getattr(ruby_cfg, "max_bytes_per_file", None),
                    "include_tests": getattr(ruby_cfg, "include_tests", None),
                    "include_generated": getattr(ruby_cfg, "include_generated", None),
                    "ruby_include_external_edges": getattr(ruby_cfg, "ruby_include_external_edges", None),
                    "rubyparser_cli_path": str(getattr(ruby_cfg, "rubyparser_cli_path", "") or ""),
                    "rubyparser_timeout_s": getattr(ruby_cfg, "rubyparser_timeout_s", None),
                    "rails_mode": getattr(ruby_cfg, "rails_mode", None),
                    "nodefacts_name": getattr(ruby_cfg, "nodefacts_name", None),
                    "edges_name": getattr(ruby_cfg, "edges_name", None),
                    "folder_index_name": getattr(ruby_cfg, "folder_index_name", None),
                    "rubyparser_cli_selected": _helper_selection("pviz-ruby-extract", getattr(ruby_cfg, "rubyparser_cli_path", None)),
                    "ruby_runtime_selected": _interpreter_selection("ruby", "ruby_runtime", getattr(ruby_cfg, "ruby_bin", None)),
                },
                sample=str(ruby_files[0]) if ruby_files else "",
            )

            frag = analyze_files_ruby(
                repo_root=scan_root,
                artifact_dir=ruby_out,
                cfg=ruby_cfg,
                files=ruby_files,
                folder_index_name=getattr(ruby_cfg, "folder_index_name", "folder_index_ruby.json"),
                build_edges=True,
                write_nodefacts=True,
            )

            ruby_frag_err = _frag_error(frag)
            fmeta = frag.get("meta") if isinstance(frag, dict) else None
            if isinstance(fmeta, dict) and isinstance(fmeta.get("coverage"), dict):
                language_coverage["ruby"] = dict(fmeta["coverage"])
            if ruby_frag_err:
                bucket_errors["ruby"] = {"type": "RunnerReportedError", "message": ruby_frag_err[:240]}
                log_event("BUCKETS:ruby_runner_reported_error", error=ruby_frag_err)
            else:
                ruby_ok = True
            log_event(
                "BUCKETS:ruby_done",
                out=str(ruby_out),
                files=len(ruby_files),
                ok=bool(ruby_ok),
                elapsed_ms=int((time.time() - t_ruby0) * 1000),
                nodes=(len(frag.get("nodes") or {}) if isinstance(frag, dict) else 0),
                edges=(len(frag.get("edges") or []) if isinstance(frag, dict) else 0),
                out_listing=_list_dir(ruby_out, max_items=30),
            )
        except Exception as e:
            bucket_errors["ruby"] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(
                "BUCKETS:ruby_failed",
                err=repr(e),
                files=len(ruby_files),
                elapsed_ms=int((time.time() - t_ruby0) * 1000),
                out_listing=_list_dir(ruby_out, max_items=20),
            )
    else:
        log_event("BUCKETS:ruby_skipped", reason="no_ruby_files", out=str(ruby_out))
    return ruby_ok

def _run_registered_buckets(*, analyzers_root, bucket_errors, cfg_like, files, language_coverage, scan_root):
    """Buckets of the registered (structural) languages, and their summary event."""
    import time

    # Fork patch 0042: registered bucket languages (analyzer/bucket_languages.py), each run
    # exactly like the buckets above: its own artifact dir, its fragment's meta.error as a
    # hard failure, meta.coverage as per-language coverage. Only buckets with input files
    # appear in the result meta, so runs without them are unchanged.
    registered_meta: Dict[str, Any] = {}
    try:
        from analyzer.bucket_languages import registered as _registered_buckets, resolve as _resolve_runner

        _reg_specs = _registered_buckets()
    except Exception as e:  # pragma: no cover - the registry is a stdlib-only leaf
        _reg_specs = ()
        log_event("BUCKETS:registered_unavailable", err=repr(e))
    reg_files = _bucket_registered_files(scan_root=scan_root, manifest_files=files) if _reg_specs else {}
    for spec in _reg_specs:
        lang_files = reg_files.get(spec.bucket) or []
        if not lang_files:
            continue
        lang_out = analyzers_root / spec.bucket
        lang_out.mkdir(parents=True, exist_ok=True)
        lang_ok = False
        t_lang0 = time.time()
        log_event(f"BUCKETS:{spec.bucket}_start", out=str(lang_out), files=len(lang_files),
                  sample=str(lang_files[0]),
                  helper_selected=_helper_selection(spec.helper, None) if spec.helper else None)
        try:
            frag = _resolve_runner(spec.runner)(scan_root=scan_root, artifact_dir=lang_out, files=lang_files,
                                                cfg=cfg_like)
            lang_err = _frag_error(frag)
            fmeta = frag.get("meta") if isinstance(frag, dict) else None
            if isinstance(fmeta, dict) and isinstance(fmeta.get("coverage"), dict):
                language_coverage[spec.bucket] = dict(fmeta["coverage"])
            # Fork patch 0043: files analyzed without part of their structure (pipeline -> partial)
            if isinstance(fmeta, dict) and isinstance(fmeta.get("partial_extraction"), dict):
                registered_meta[f"{spec.bucket}_partial_extraction"] = dict(fmeta["partial_extraction"])
            if lang_err:
                bucket_errors[spec.bucket] = {"type": "RunnerReportedError", "message": lang_err[:240]}
                log_event(f"BUCKETS:{spec.bucket}_runner_reported_error", error=lang_err)
            else:
                lang_ok = True
            log_event(f"BUCKETS:{spec.bucket}_done", out=str(lang_out), files=len(lang_files), ok=bool(lang_ok),
                      elapsed_ms=int((time.time() - t_lang0) * 1000), out_listing=_list_dir(lang_out, max_items=30))
        except Exception as e:
            bucket_errors[spec.bucket] = {"type": type(e).__name__, "message": str(e)[:240]}
            log_event(f"BUCKETS:{spec.bucket}_failed", err=repr(e), files=len(lang_files),
                      elapsed_ms=int((time.time() - t_lang0) * 1000), out_listing=_list_dir(lang_out, max_items=20))
        registered_meta[f"{spec.bucket}_out"] = str(lang_out)
        registered_meta[f"{spec.bucket}_ok"] = bool(lang_ok)
        registered_meta[f"{spec.bucket}_files"] = int(len(lang_files))
    if registered_meta:
        registered_meta["registered_buckets"] = sorted(
            k[: -len("_files")] for k in registered_meta if k.endswith("_files"))
    return registered_meta


def run_bucket_analyzers_default(
    *,
    scan_root: Path,
    store_root: Path,
    artifacts_dir: Path,
    cfg_like: Any,
    manifest_path: Optional[Path],
) -> Optional[Dict[str, Any]]:
    import time
    from collections import Counter

    # PVIZ-080: structured per-language failure evidence, keyed by language.
    # Populated whenever a bucket either raises (caught below, same as
    # before) OR returns normally but its own fragment meta reports an
    # internal error (e.g. go_run.py's "go_ast_required_failed" -- the
    # exact Pass-24 shape where the Python call itself never raises, so the
    # per-language `_ok` flag used to stay True even though the bucket
    # produced an empty-but-structurally-valid artifact set). Consumed by
    # core/build_pipeline/pipeline.py to turn a BUCKET_HARD_FAILURE into a
    # canonical ctx.record_degradation(...) entry -- never a parallel health
    # subsystem, just evidence for the one that already exists.
    bucket_errors: Dict[str, Dict[str, Any]] = {}
    # PVIZ-RELAUNCH-013 (engine patches 0009, 0011): per-language coverage of completed buckets
    language_coverage: Dict[str, Dict[str, Any]] = {}
    ts_partial_extraction: Dict[str, Any] = {}  # fork patch 0024 (Gate B): internal, for the pipeline only
    _reset_per_run_helper_records()

    if not manifest_path:
        log_event("BUCKETS:skip_no_manifest_path")
        return None

    if not manifest_path.exists():
        log_event("BUCKETS:skip_missing_manifest", path=str(manifest_path))
        return None

    t0 = time.time()
    log_event(
        "BUCKETS:begin",
        scan_root=str(scan_root),
        store_root=str(store_root),
        artifacts_dir=str(artifacts_dir),
        manifest_path=str(manifest_path),
        manifest_stat=_safe_stat(manifest_path),
    )

    files = _load_discovery_manifest(manifest_path)
    if not files:
        log_event("BUCKETS:skip_empty_manifest", path=str(manifest_path))
        return None

    try:
        ext_counts = Counter(
            Path(_extract_rel_path(f) or "").suffix.lower()
            for f in files
            if isinstance(f, dict)
        )
        top_ext = dict(ext_counts.most_common(12))
    except Exception as e:
        top_ext = {"err": repr(e)}

    log_event(
        "BUCKETS:manifest_loaded",
        path=str(manifest_path),
        total_files=int(len(files)),
        ext_top=top_ext,
        sample_files=[str(x) for x in (files[:5] if isinstance(files, list) else [])],
    )

    t_bucket0 = time.time()
    bucketed = _bucket_manifest_files(
        scan_root=scan_root,
        manifest_files=files,
    )
    t_bucket1 = time.time()

    if isinstance(bucketed, tuple) and len(bucketed) == 8:
        py_files, ts_files, go_files, java_files, rust_files, kotlin_files, ruby_files, bucket_summary = bucketed
        log_event("BUCKETS:bucket_version", shape=8, kotlin_enabled=True, ruby_enabled=True)
    elif isinstance(bucketed, tuple) and len(bucketed) == 7:
        py_files, ts_files, go_files, java_files, rust_files, kotlin_files, bucket_summary = bucketed
        ruby_files = []
        log_event("BUCKETS:bucket_version_compat", shape=7, ruby_defaulted=True)
    elif isinstance(bucketed, tuple) and len(bucketed) == 6:
        py_files, ts_files, go_files, java_files, rust_files, bucket_summary = bucketed
        kotlin_files = []
        ruby_files = []
        log_event("BUCKETS:bucket_version_compat", shape=6, kotlin_ruby_defaulted=True)
    elif isinstance(bucketed, tuple) and len(bucketed) == 5:
        py_files, ts_files, go_files, java_files, bucket_summary = bucketed
        rust_files = []
        kotlin_files = []
        ruby_files = []
        log_event("BUCKETS:bucket_version_compat", shape=5, rust_kotlin_ruby_defaulted=True)
    elif isinstance(bucketed, tuple) and len(bucketed) == 4:
        py_files, ts_files, go_files, bucket_summary = bucketed
        java_files = []
        rust_files = []
        kotlin_files = []
        ruby_files = []
        log_event("BUCKETS:bucket_version_compat", shape=4, java_rust_kotlin_ruby_defaulted=True)
    else:
        log_event(
            "BUCKETS:bucketed_unexpected_shape",
            shape=repr(type(bucketed)),
            repr_bucketed=repr(bucketed)[:500],
        )
        return None

    log_event("BUCKETS:bucketed", **(bucket_summary or {}))
    log_event(
        "BUCKETS:bucket_counts",
        elapsed_ms=int((t_bucket1 - t_bucket0) * 1000),
        py=int(len(py_files) if py_files else 0),
        ts=int(len(ts_files) if ts_files else 0),
        go=int(len(go_files) if go_files else 0),
        java=int(len(java_files) if java_files else 0),
        rust=int(len(rust_files) if rust_files else 0),
        kotlin=int(len(kotlin_files) if kotlin_files else 0),
        ruby=int(len(ruby_files) if ruby_files else 0),
        rust_sample=str(rust_files[0]) if rust_files else "",
        kotlin_sample=str(kotlin_files[0]) if kotlin_files else "",
        ruby_sample=str(ruby_files[0]) if ruby_files else "",
        java_sample=str(java_files[0]) if java_files else "",
        go_sample=str(go_files[0]) if go_files else "",
        ts_sample=str(ts_files[0]) if ts_files else "",
    )

    analyzers_root = artifacts_dir / "analyzers"

    ts_out = analyzers_root / "ts"
    ts_out.mkdir(parents=True, exist_ok=True)

    go_out = analyzers_root / "go"
    go_out.mkdir(parents=True, exist_ok=True)

    java_out = analyzers_root / "java"
    java_out.mkdir(parents=True, exist_ok=True)

    rust_out = analyzers_root / "rust"
    rust_out.mkdir(parents=True, exist_ok=True)

    kotlin_out = analyzers_root / "kotlin"
    kotlin_out.mkdir(parents=True, exist_ok=True)

    ruby_out = analyzers_root / "ruby"
    ruby_out.mkdir(parents=True, exist_ok=True)

    log_event(
        "BUCKETS:out_dirs_ready",
        analyzers_root=str(analyzers_root),
        ts_out=str(ts_out),
        go_out=str(go_out),
        java_out=str(java_out),
        rust_out=str(rust_out),
        kotlin_out=str(kotlin_out),
        ruby_out=str(ruby_out),
        analyzers_root_listing=_list_dir(analyzers_root, max_items=30),
    )

    if py_files:
        log_event(
            "BUCKETS:python_deferred",
            reason="python_runs_after_buckets",
            files=len(py_files),
        )
    # 2026-12-02: incremental analysis by bucket (opt-in, PVIZ_INCREMENTAL_CACHE; core/build_pipeline/bucket_cache.py)
    from core.build_pipeline.bucket_cache import Cache as _BucketCache

    _cache = _BucketCache(
        scan_root=scan_root, store_root=store_root, artifacts_dir=artifacts_dir,
        manifest_rels=[r for r in (_extract_rel_path(f) if isinstance(f, Mapping) else None for f in files) if r],
        # Kotlin + Java together: the Java run rewrites the Kotlin call graph (settles Kotlin calls into Java), so
        # neither is a function of its own inputs alone and both always run
        bucket_files={"ts": ts_files or [], "go": go_files or [],
                      "kotlin": [] if (kotlin_files and java_files) else (kotlin_files or []),
                      "java": [] if (kotlin_files and java_files) else (java_files or []),
                      "rust": rust_files or [], "ruby": ruby_files or []},
        python_files=py_files or [], cfg_like=cfg_like)
    _cache_args = dict(language_coverage=language_coverage, bucket_errors=bucket_errors)
    ts_ok, ts_partial_extraction = _cache.run("ts", ts_out, lambda: _run_ts_bucket(bucket_errors=bucket_errors, cfg_like=cfg_like, files=files, language_coverage=language_coverage, scan_root=scan_root, ts_files=ts_files, ts_out=ts_out, ts_partial_extraction=ts_partial_extraction), language_key="ts", **_cache_args)
    go_ok = _cache.run("go", go_out, lambda: _run_go_bucket(bucket_errors=bucket_errors, cfg_like=cfg_like, go_files=go_files, go_out=go_out, language_coverage=language_coverage, scan_root=scan_root), language_key="go", **_cache_args)
    kotlin_ok, kotlin_partial_extraction = _cache.run("kotlin", kotlin_out, lambda: _run_kotlin_bucket(bucket_errors=bucket_errors, cfg_like=cfg_like, kotlin_files=kotlin_files, kotlin_out=kotlin_out, language_coverage=language_coverage, scan_root=scan_root, repo_has_java=bool(java_files)), language_key="kotlin", **_cache_args)
    java_ok, java_partial_extraction = _cache.run("java", java_out, lambda: _run_java_bucket(bucket_errors=bucket_errors, cfg_like=cfg_like, java_files=java_files, java_out=java_out, language_coverage=language_coverage, scan_root=scan_root, kotlin_out=kotlin_out if kotlin_files else None), language_key="java", **_cache_args)
    rust_ok = _cache.run("rust", rust_out, lambda: _run_rust_bucket(bucket_errors=bucket_errors, cfg_like=cfg_like, rust_files=rust_files, rust_out=rust_out, scan_root=scan_root), language_key="rust", **_cache_args)
    ruby_ok = _cache.run("ruby", ruby_out, lambda: _run_ruby_bucket(bucket_errors=bucket_errors, cfg_like=cfg_like, language_coverage=language_coverage, ruby_files=ruby_files, ruby_out=ruby_out, scan_root=scan_root), language_key="ruby", **_cache_args)
    log_event("BUCKETS:incremental_cache", **_cache.summary())
    registered_meta = _run_registered_buckets(analyzers_root=analyzers_root, bucket_errors=bucket_errors, cfg_like=cfg_like, files=files, language_coverage=language_coverage, scan_root=scan_root)

    log_event(
        "BUCKETS:end",
        elapsed_ms=int((time.time() - t0) * 1000),
        ts_ok=bool(ts_ok),
        go_ok=bool(go_ok),
        java_ok=bool(java_ok),
        rust_ok=bool(rust_ok),
        kotlin_ok=bool(kotlin_ok),
        ruby_ok=bool(ruby_ok),
        ts_out_listing=_list_dir(ts_out, max_items=15),
        go_out_listing=_list_dir(go_out, max_items=15),
        java_out_listing=_list_dir(java_out, max_items=15),
        rust_out_listing=_list_dir(rust_out, max_items=15),
        kotlin_out_listing=_list_dir(kotlin_out, max_items=15),
        ruby_out_listing=_list_dir(ruby_out, max_items=15),
    )

    return {
        "meta": {
            "scan_root": str(scan_root),
            "store_root": str(store_root),
            "mode": "bucket_analyzers_default_ts_go_java_rust_kotlin_ruby",
            "bucket_summary": bucket_summary,
            # PVIZ-080: structured hard-failure evidence per language, keyed
            # by language id; absent/empty when every bucket that had input
            # files succeeded. core/build_pipeline/pipeline.py turns each
            # entry here (where the language also had >0 input files) into
            # a canonical ctx.record_degradation(...) call.
            "bucket_errors": dict(bucket_errors),
            # PVIZ-RELAUNCH-013 (engine patch 0009): per-language file coverage of
            # a bucket that completed (Ruby: files the extractor could not analyze).
            "language_coverage": dict(language_coverage),
            # Fork patch 0024 (Gate B): only present when some TS/JS file was extracted partially.
            **({"ts_partial_extraction": dict(ts_partial_extraction)} if ts_partial_extraction else {}),
            **({"kotlin_partial_extraction": dict(kotlin_partial_extraction)} if kotlin_partial_extraction else {}),
            **({"java_partial_extraction": dict(java_partial_extraction)} if java_partial_extraction else {}),  # 0120

            "ts_out": str(ts_out),
            "ts_ok": bool(ts_ok),
            "ts_files": int(len(ts_files) if ts_files else 0),

            "go_out": str(go_out),
            "go_ok": bool(go_ok),
            "go_files": int(len(go_files) if go_files else 0),

            "java_out": str(java_out),
            "java_ok": bool(java_ok),
            "java_files": int(len(java_files) if java_files else 0),

            "rust_out": str(rust_out),
            "rust_ok": bool(rust_ok),
            "rust_files": int(len(rust_files) if rust_files else 0),

            "kotlin_out": str(kotlin_out),
            "kotlin_ok": bool(kotlin_ok),
            "kotlin_files": int(len(kotlin_files) if kotlin_files else 0),

            "ruby_out": str(ruby_out),
            "ruby_ok": bool(ruby_ok),
            "ruby_files": int(len(ruby_files) if ruby_files else 0),

            "py_files": int(len(py_files) if py_files else 0),
            **registered_meta,
        },
        "nodes": {},
        "edges": [],
    }