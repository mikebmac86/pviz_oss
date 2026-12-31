# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, Optional, cast, List
 
from ..build_context import BuildContext
from ..degradation import write_degradations_artifact
from .types import (
    AnalyzerBuildResult,
    InitArtifactsCtxFn,
    AttachWorkspaceDirFn,
    RunBucketAnalyzersFn,
    PrepareZonesModeFn,
    CleanupTempFn,
    BuildZonesFn,
    RunClassicBuildFn,
    ZonesLoggerFn,
    PublishCanonicalFn,
)
from .json_io import safe_load_json
from .normalize import ensure_nodes_dict, edges_list
from .buckets import _load_discovery_manifest

from analyzer.language_registry import FAMILY_TO_PARSER_FAMILY, classify_filename, family_of
from analyzer.bucket_languages import registered as _registered_bucket_languages  # fork patch 0042
from .. import stage_failures  # fork patch 0119

try:
    from diagnostics.logging import log_event
except Exception:  # pragma: no cover
    def log_event(*_a: Any, **_k: Any) -> None:
        return


def manifest_bucket_for(lang: Any, rel: str) -> Optional[str]:
    """Discovery-manifest row -> language bucket (the parser family; TS and
    JS share the "ts" bucket), or None.

    PVIZ-162 (PASS-54): an explicit, registry-known `lang` (family code,
    canonical name or alias) decides; otherwise the path suffix is classified
    by analyzer/language_registry. String-form rows therefore route .js/.mjs/
    .cjs/.jsx like their dict-form equivalents.
    """
    family = family_of(lang) if isinstance(lang, str) else None
    if family is None:
        family = classify_filename(rel)
    if family is None:
        return None
    parser_family = FAMILY_TO_PARSER_FAMILY[family]
    return "ts" if parser_family == "ts_js" else parser_family


def _foreign_shebang(path: Path) -> bool:
    """2026-12-11: the file's first line is a `#!` naming an interpreter that is not Python (`#!/usr/bin/env ruby`,
    `#!/bin/bash`, `#!/usr/bin/env node`). False when unreadable, without a shebang, or the shebang names python."""
    try:
        with open(path, "rb") as f:
            first = f.readline(512)
    except OSError:  # trace: ignore an unreadable file keeps its normal parse-failure accounting
        return False
    if not first.startswith(b"#!"):
        return False
    return b"python" not in first.lower()


def _default_cleanup_tmp(tmp_root: Path) -> None:
    if not tmp_root.exists():
        return
    for p in sorted(tmp_root.rglob("*"), reverse=True):
        try:
            if p.is_file() or p.is_symlink():
                p.unlink(missing_ok=True)
            elif p.is_dir():
                p.rmdir()
        except Exception as _exc:
            swallowed("core/build_pipeline/pipeline:_default_cleanup_tmp", _exc)
            pass

def _norm_from_canonical(artifacts_dir: Path) -> Optional[Dict[str, Any]]:
    try:
        # ------------------------------------------------------------------
        # Priority 1: root canonical artifacts (written by publish_canonical_from_sets).
        # This is the expected path for any repo that ran the full pipeline.
        # ------------------------------------------------------------------
        if (artifacts_dir / "nodefacts.json").exists():
            nf_p = artifacts_dir / "nodefacts.json"

            # Prefer root edges.json; fall back to classic/edges/full.json.
            if (artifacts_dir / "edges.json").exists():
                e_p = artifacts_dir / "edges.json"
            elif (artifacts_dir / "classic" / "edges" / "full.json").exists():
                e_p = artifacts_dir / "classic" / "edges" / "full.json"
            else:
                e_p = artifacts_dir / "edges.json"   # may not exist; handled below

            loaded_base = artifacts_dir

        else:
            # ------------------------------------------------------------------
            # Priority 2: per-language analyzer subdirs, in descending preference.
            #
            # Each entry is (base_dir, [edge_filename_candidates]).
            # Edge candidates are tried in order; first existing file wins.
            # Language-prefixed names (edges_go.json) are tried before the
            # generic fallback (edges.json) so the right artifact is always used.
            #
            # Legacy flat dirs (ts/, go/, java/) are included for repos that were
            # scanned before the analyzers/ prefix convention was introduced.
            # Kotlin, Rust, and Ruby never had legacy paths.
            # ------------------------------------------------------------------
            lang_candidates: list = [
                # Current convention
                (artifacts_dir / "analyzers" / "go",
                    ["edges_go.json", "edges.json"]),
                (artifacts_dir / "analyzers" / "java",
                    ["edges_java.json", "edges.json"]),
                (artifacts_dir / "analyzers" / "kotlin",
                    ["edges_kotlin.json", "edges.json"]),
                (artifacts_dir / "analyzers" / "rust",
                    ["edges_rust.json", "edges.json"]),
                (artifacts_dir / "analyzers" / "ruby",
                    ["edges.json"]),
                (artifacts_dir / "analyzers" / "ts",
                    ["edges.json"]),
                # Fork patch 0042: registered bucket languages (analyzer/bucket_languages.py)
                *[(artifacts_dir / _b.artifact_dir, ["edges.json"]) for _b in _registered_bucket_languages()],
                # Legacy flat dirs
                (artifacts_dir / "go",
                    ["edges_go.json", "edges.json"]),
                (artifacts_dir / "java",
                    ["edges_java.json", "edges.json"]),
                (artifacts_dir / "ts",
                    ["edges.json"]),
            ]

            nf_p = artifacts_dir / "nodefacts.json"   # default; overwritten below
            e_p = artifacts_dir / "edges.json"         # default; overwritten below
            loaded_base = None

            for base, edge_names in lang_candidates:
                nf = base / "nodefacts.json"
                if not nf.exists():
                    continue

                # Find the best available edge file for this language dir.
                e = None
                for edge_name in edge_names:
                    candidate = base / edge_name
                    if candidate.exists():
                        e = candidate
                        break
                # Use the preferred name even if it doesn't exist yet
                # (safe_load_json returns {} for missing files).
                if e is None:
                    e = base / edge_names[-1]

                nf_p = nf
                e_p = e
                loaded_base = base
                break

        # ------------------------------------------------------------------
        # Load and normalise
        # ------------------------------------------------------------------
        nf_obj = safe_load_json(nf_p) if nf_p.exists() else {}
        e_obj  = safe_load_json(e_p)  if e_p.exists()  else []

        # nodefacts: accept {"nodes": {...}} or a raw dict/list
        nodes_src = nf_obj.get("nodes") if isinstance(nf_obj, dict) else nf_obj
        nodes = ensure_nodes_dict(nodes_src)

        # edges: accept a bare list or {"edges": [...]}
        if isinstance(e_obj, dict) and isinstance(e_obj.get("edges"), list):
            edges_src = e_obj["edges"]
        else:
            edges_src = e_obj
        edges = edges_list(edges_src)

        log_event(
            "BUILDPIPE:norm_from_canonical_loaded",
            source=str(loaded_base.relative_to(artifacts_dir)) if loaded_base else "root",
            nf=str(nf_p.relative_to(artifacts_dir)) if nf_p.exists() else None,
            edges_path=str(e_p.relative_to(artifacts_dir)) if e_p.exists() else None,
            nodes=len(nodes),
            edges=len(edges),
        )

        return {"meta": {"mode": "classic_only"}, "nodes": nodes, "edges": edges}

    except Exception as e:
        log_event("BUILDPIPE:norm_from_canonical_failed", err=repr(e))
        return None
    
def _ensure_ctx(obj: Any, *, hook_name: str, prior_ctx: BuildContext) -> BuildContext:
    """
    Enforce that pipeline hooks return a BuildContext.

    This is the canonical expectation of run_analyzer_build_pipeline().
    If a hook returns an old/legacy shape (e.g. Path or (art, artifacts_dir)),
    raise with a helpful message rather than letting ctx become a Path.
    """
    if isinstance(obj, BuildContext):
        return obj

    # Very common footgun during refactors: returning a Path.
    if isinstance(obj, Path):
        raise TypeError(
            f"{hook_name} must return BuildContext, got Path: {obj!r}. "
            f"Did you accidentally return workspace_dir/artifacts_dir instead of ctx?"
        )

    # Legacy UI-style init helper sometimes returned (art, artifacts_for_mode).
    # We do NOT support coercing that here because the pipeline needs ctx.
    if isinstance(obj, tuple) and len(obj) == 2:
        raise TypeError(
            f"{hook_name} must return BuildContext, got tuple(len=2): {obj!r}. "
            f"Update the hook to mutate/return ctx (e.g., set ctx.artifacts_dir / ctx.workspace_dir)."
        )

    # Anything else: fail loudly with type info.
    raise TypeError(
        f"{hook_name} must return BuildContext, got {type(obj).__name__}: {obj!r}. "
        f"Update the hook to return ctx."
    )


def _ctx_debug_snapshot(ctx: BuildContext) -> Dict[str, Any]:
    """
    Small, safe snapshot for logs. Avoid dumping huge ctx state.
    """
    d: Dict[str, Any] = {"ctx_type": type(ctx).__name__}
    for k in ("scan_root", "store_root", "workspace_dir", "artifacts_dir", "mode", "output_path", "clean"):
        if hasattr(ctx, k):
            try:
                v = getattr(ctx, k)
                d[k] = str(v) if isinstance(v, Path) else v
            except Exception:
                d[k] = "<err>"
    return d

def run_analyzer_build_pipeline(
    *,
    ctx: BuildContext,
    scan_root: Path,
    store_root: Path,
    allow_output_in_repo: bool,
    output_path: Optional[Path],
    clean: bool,
    cfg_like: Any,
    init_artifacts_ctx: InitArtifactsCtxFn,
    attach_workspace_dir: AttachWorkspaceDirFn,
    run_bucket_analyzers: Optional[RunBucketAnalyzersFn],
    prepare_zones_mode: Optional[PrepareZonesModeFn],
    build_zones: Optional[BuildZonesFn],
    cleanup_temp: Optional[CleanupTempFn],
    run_classic_build: RunClassicBuildFn,
    zones_logger: Optional[ZonesLoggerFn],
    publish_canonical: Optional[PublishCanonicalFn] = None,
) -> Optional[AnalyzerBuildResult]:
    """
    Orchestrates:
      1) init artifacts context (hook; must return BuildContext)
      2) attach workspace (hook; must return BuildContext)
      3) discovery manifest (if present)
      4) classic build (seeded with py files if available)
      5) optional bucket analyzers (manifest-driven)
      6) optional canonical publish (merge per-language sets)
      7) optional zones mode prep/build (prep never aborts the pipeline)
      8) cleanup temp
      9) return AnalyzerBuildResult

    PVIZ-010 (PASS-46): the former "follow-ups" stage (injected
    follow_up_analyzer hook + maybe_run_ts_followup importing the nonexistent
    analyzer/ts/followup.py) was removed. Every caller passed None, so the
    stage never ran; TS/JS and every other non-Python language is covered by
    the bucket analyzers + publish_canonical.

    Key behavior change (multi-language):
      - If discovery_manifest.json exists and contains python files, we feed those
        into ctx.files BEFORE classic build, so classic doesn't run "files=0".
      - We DO NOT let bucket results overwrite canonical/norm unless they are non-empty.
        (Prevents "published_canonical nodes=0 edges=0" from wiping the classic graph.)
    """
    log_event(
        "BUILDPIPE:init_ctx_begin",
        scan_root=str(scan_root),
        store_root=str(store_root),
        allow_output_in_repo=bool(allow_output_in_repo),
        output_path=str(output_path) if output_path else None,
        clean=bool(clean),
    )

    # ---- Init artifacts ctx
    try:
        ctx2 = init_artifacts_ctx(
            ctx=ctx,
            store_root=store_root,
            scan_root=scan_root,
            allow_output_in_repo=allow_output_in_repo,
            output_path=output_path,
            clean=clean,
        )
    except Exception as e:
        log_event("BUILDPIPE:init_artifacts_ctx_call_failed", err=repr(e), **_ctx_debug_snapshot(ctx))
        return None

    if ctx2 is None:
        log_event("BUILDPIPE:init_ctx_failed", **_ctx_debug_snapshot(ctx))
        return None

    try:
        ctx = _ensure_ctx(ctx2, hook_name="init_artifacts_ctx", prior_ctx=ctx)
    except Exception as e:
        log_event("BUILDPIPE:init_ctx_bad_return", err=repr(e))
        return None

    # Defensive: artifacts_dir is required downstream.
    if not hasattr(ctx, "artifacts_dir") or getattr(ctx, "artifacts_dir", None) is None:
        log_event("BUILDPIPE:init_ctx_missing_artifacts_dir", **_ctx_debug_snapshot(ctx))
        return None

    # ---- Attach workspace
    try:
        ctx3 = attach_workspace_dir(ctx=ctx, store_root=store_root)
    except Exception as e:
        log_event("BUILDPIPE:attach_workspace_call_failed", err=repr(e), **_ctx_debug_snapshot(ctx))
        return None

    if ctx3 is None:
        log_event("BUILDPIPE:attach_workspace_failed", **_ctx_debug_snapshot(ctx))
        return None

    try:
        ctx = _ensure_ctx(ctx3, hook_name="attach_workspace_dir", prior_ctx=ctx)
    except Exception as e:
        log_event("BUILDPIPE:attach_workspace_bad_return", err=repr(e))
        return None

    artifacts_dir = cast(Path, ctx.artifacts_dir)
    language_coverage: Dict[str, Dict[str, Any]] = {}  # PVIZ-RELAUNCH-013 (patch 0009)
    stage_failures.drain()  # fork patch 0119: nothing recorded by an earlier run in this process

    # ---- Discovery manifest (and seed ctx.files with python files)
    discovery_manifest_path: Optional[Path] = None
    discovery_manifest_summary: Optional[Dict[str, Any]] = None

    py_files_from_manifest: List[Path] = []
    ts_files_from_manifest: List[Path] = []
    go_files_from_manifest: List[Path] = []
    java_files_from_manifest: List[Path] = []
    kotlin_files_from_manifest: List[Path] = []
    rust_files_from_manifest: List[Path] = []
    ruby_files_from_manifest: List[Path] = []

    try:
        mp = artifacts_dir / "discovery_manifest.json"
        if mp.exists():
            discovery_manifest_path = mp
            rows = _load_discovery_manifest(mp) or []

            # Summaries we can log and also return in AnalyzerBuildResult
            discovery_manifest_summary = {"files": len(rows)}

            log_event("BUILDPIPE:manifest_found", path=str(mp), files=len(rows))

            # PVIZ-RELAUNCH-013 (engine patch 0010): files discovery had to leave out.
            try:
                mmeta = (safe_load_json(mp) or {}).get("meta") or {}
            except Exception as _exc:
                swallowed("core/build_pipeline/pipeline:run_analyzer_build_pipeline", _exc)
                mmeta = {}
            skipped_n = int(mmeta.get("unrepresentable_paths") or 0) if isinstance(mmeta, dict) else 0
            if skipped_n > 0:
                ctx.record_degradation(
                    stage="discovery",
                    component="discovery_paths",
                    affected_outputs=["discovery", "nodes"],
                    exc=RuntimeError(f"UnrepresentablePath: {skipped_n} file name(s) are not valid UTF-8"),
                    fallback=f"{skipped_n} file(s) left out of the analysis; examples in discovery meta",
                    severity="medium",
                )

            # If manifest rows are dict-like, prefer lang/path; if it's just strings, treat as paths.
            # PVIZ-162 (PASS-54): bucket routing derives from the language
            # registry (see manifest_bucket_for) instead of suffix tuples.
            buckets_from_manifest: Dict[str, List[Path]] = {
                "python": py_files_from_manifest,
                "ts": ts_files_from_manifest,
                "go": go_files_from_manifest,
                "java": java_files_from_manifest,
                "kotlin": kotlin_files_from_manifest,
                "rust": rust_files_from_manifest,
                "ruby": ruby_files_from_manifest,
            }
            for r in rows:
                if isinstance(r, dict):
                    lang = r.get("lang")
                    rel = r.get("path")
                    if not (isinstance(rel, str) and rel):
                        continue
                elif isinstance(r, str) and r:
                    lang, rel = None, r
                else:
                    continue

                bucket = manifest_bucket_for(lang, rel)
                if bucket is not None:
                    # Fork patch 0042: a registered bucket language (analyzer/bucket_languages.py)
                    # gets its own list here instead of a KeyError on the fixed dict above.
                    buckets_from_manifest.setdefault(bucket, []).append(scan_root / rel)

            # De-dupe deterministically (stable order)
            def _uniq_paths(xs: List[Path]) -> List[Path]:
                seen = set()
                out: List[Path] = []
                for x in xs:
                    k = str(x)
                    if k in seen:
                        continue
                    seen.add(k)
                    out.append(x)
                return out

            py_files_from_manifest = _uniq_paths(py_files_from_manifest)
            ts_files_from_manifest = _uniq_paths(ts_files_from_manifest)
            go_files_from_manifest = _uniq_paths(go_files_from_manifest)
            java_files_from_manifest = _uniq_paths(java_files_from_manifest)
            kotlin_files_from_manifest = _uniq_paths(kotlin_files_from_manifest)
            rust_files_from_manifest = _uniq_paths(rust_files_from_manifest)
            ruby_files_from_manifest = _uniq_paths(ruby_files_from_manifest)

            # Feed python files into classic run (Python-only)
            if py_files_from_manifest:
                try:
                    ctx.files = list(py_files_from_manifest)  # type: ignore[attr-defined]
                except Exception:
                    pass

            # Best-effort: expose language buckets on ctx for downstream hooks
            # (non-breaking: ignore failures if ctx is frozen/typed)
            try:
                setattr(
                    ctx,
                    "files_by_lang",
                    {
                        "python": [p for p in py_files_from_manifest],
                        "ts": [p for p in ts_files_from_manifest],
                        "go": [p for p in go_files_from_manifest],
                        "java": [p for p in java_files_from_manifest],
                        "kotlin": [p for p in kotlin_files_from_manifest],
                        "rust": [p for p in rust_files_from_manifest],
                        "ruby": [p for p in ruby_files_from_manifest],
                    },
                )
            except Exception:
                pass

            log_event(
                "BUILDPIPE:manifest_lang_summary",
                py_files=len(py_files_from_manifest),
                ts_files=len(ts_files_from_manifest),
                go_files=len(go_files_from_manifest),
                java_files=len(java_files_from_manifest),
                kotlin_files=len(kotlin_files_from_manifest),
                rust_files=len(rust_files_from_manifest),
                ruby_files=len(ruby_files_from_manifest),

            )

            log_event(
                "BUILDPIPE:classic_seeded_from_manifest",
                py_files=len(py_files_from_manifest),
            )
        else:
            log_event("BUILDPIPE:manifest_missing", path=str(mp))
    except Exception as e:
        log_event("BUILDPIPE:manifest_err", err=repr(e))

    # ---- Classic build (only if we have python files)
    run_classic = True

    # If we found a manifest and it has no python files, classic would run files=0 and fail.
    if discovery_manifest_path is not None and len(py_files_from_manifest) == 0:
        run_classic = False
        log_event(
            "BUILDPIPE:classic_skipped",
            reason="no_python_files_in_manifest",
            artifacts_dir=str(artifacts_dir),
        )

    art = None
    classic_failed = False  # fork patch 0119
    if run_classic:
        log_event("BUILDPIPE:classic_begin", artifacts_dir=str(artifacts_dir))
        try:
            art = run_classic_build(ctx=ctx)
        except Exception as e:
            # Fork patch 0119: a failure of the classic (Python) stage used to end the whole build
            # here (`return None`), discarding every other language of the repository. It is Python's
            # hard failure, in the form the buckets use (PVIZ-080): the build continues, Python is
            # reported unavailable, and a repository with nothing else still ends without a graph.
            log_event("BUILDPIPE:classic_failed", err=repr(e), artifacts_dir=str(artifacts_dir))
            classic_failed = True
            art = None
            ctx.record_degradation(
                stage="classic",
                component="python_bucket",
                affected_outputs=["python_nodes", "python_edges", "python_call_graph"],
                exc=e,
                fallback=(f"the classic stage had {len(py_files_from_manifest)} python file(s) but did not "
                          f"complete; continuing without python coverage for this run"),
                severity="high",
            )
        log_event("BUILDPIPE:classic_done", artifacts_dir=str(artifacts_dir),
                  **({"note": "failed"} if classic_failed else {}))

        # Fork patch 0117: Python has no bucket, so nothing reported the files its (classic) stage could
        # not parse; the run stayed "complete" at full fidelity. They are a partial analysis in the same
        # form as a bucket's (patch 0009): a `python_coverage` degradation and the counts for
        # meta.language_analysis.
        try:
            # the classic stage writes its artifact set under sets/classic/ (older layouts: the root)
            py_fi_path = artifacts_dir / "sets" / "classic" / "folder_index.json"
            if not py_fi_path.exists():
                py_fi_path = artifacts_dir / "folder_index.json"
            py_fi = safe_load_json(py_fi_path) if py_fi_path.exists() else None
            py_rows = [r for r in ((py_fi or {}).get("files") or {}).values() if isinstance(r, dict)] \
                if isinstance(py_fi, dict) and isinstance((py_fi or {}).get("files"), dict) else []
            py_failed = sorted(str(r.get("file") or "") for r in py_rows if r.get("parse_status") == "error")
            # 2026-12-11: a `.py` file whose first line is a shebang of ANOTHER interpreter is not Python (lobsters'
            # bin/stackprof-gprof2dot.py is `#!/usr/bin/env ruby`): its parse failure is no missing Python coverage
            py_not_python = [f for f in py_failed if _foreign_shebang(scan_root / f)]
            if py_not_python:
                log_event("BUILDPIPE:python_files_not_python", count=len(py_not_python), examples=py_not_python[:3])
                py_failed = [f for f in py_failed if f not in set(py_not_python)]
            if py_failed:
                language_coverage["python"] = {
                    "files_requested": len(py_rows),
                    "files_failed": len(py_failed),
                    "examples": py_failed[:10],
                }
                ctx.record_degradation(
                    stage="classic",
                    component="python_coverage",
                    affected_outputs=["python_nodes", "python_edges", "python_call_graph"],
                    exc=RuntimeError(f"PartialCoverage: {len(py_failed)} of {len(py_rows)} python file(s) "
                                     f"could not be parsed; e.g. {'; '.join(py_failed[:3])}"),
                    fallback=(f"the other {len(py_rows) - len(py_failed)} python file(s) are analyzed; an unparsed "
                              f"file is a node without imports, symbols or calls"),
                    severity="medium",
                )
            # Fork patch 0118: Python files whose normalized module id another file already holds.
            py_meta = py_fi.get("meta") if isinstance(py_fi, dict) and isinstance(py_fi.get("meta"), dict) else {}
            py_collisions = int(py_meta.get("id_collisions_count") or 0)
            if py_collisions > 0:
                py_lost = int(py_meta.get("id_collisions_lost_count") or 0)
                try:
                    import json as _json
                    py_examples = list(_json.loads(py_meta.get("id_collisions_lost" if py_lost else "id_collisions_kept") or "[]"))
                except Exception as _exc:
                    swallowed("core/build_pipeline/pipeline:run_analyzer_build_pipeline", _exc)
                    py_examples = []
                ctx.record_degradation(
                    stage="classic",
                    component="python_module_ids",
                    affected_outputs=["python_edges"] + (["python_nodes"] if py_lost else []),
                    exc=RuntimeError(
                        f"ModuleIdCollision: {py_collisions} python file(s) share their import name with a file "
                        f"under another import root"
                        + (f"; {py_lost} could not be kept" if py_lost else "")
                        + (f"; e.g. {'; '.join(str(x) for x in py_examples[:3])}" if py_examples else "")),
                    fallback=("the files are in the bundle under their repository-root module id; an import of "
                              "the shared name resolves to the file under the importer's own import root and "
                              "is unresolved for an importer outside those roots"),
                    severity="medium" if py_lost else "low",
                )
        except Exception as e:
            log_event("BUILDPIPE:python_coverage_err", err=repr(e))
    else:
        log_event("BUILDPIPE:classic_done", artifacts_dir=str(artifacts_dir), note="skipped")

    # ---- Bucket analyzers
    # IMPORTANT: buckets are allowed to run, but must not replace norm unless non-empty.
    norm: Optional[Dict[str, Any]] = None
    if run_bucket_analyzers is not None:
        try:
            bucket_norm = run_bucket_analyzers(
                scan_root=scan_root,
                store_root=store_root,
                artifacts_dir=artifacts_dir,
                cfg_like=cfg_like,
                manifest_path=discovery_manifest_path,
            )

            bucket_nodes = 0
            bucket_edges = 0
            if isinstance(bucket_norm, dict):
                n = bucket_norm.get("nodes")
                e = bucket_norm.get("edges")
                if isinstance(n, dict):
                    bucket_nodes = len(n)
                if isinstance(e, list):
                    bucket_edges = len(e)

            # PVIZ-080: surface BUCKET_HARD_FAILURE for any language that
            # had source input but whose bucket did not complete
            # trustworthily (raised, or returned normally with its own
            # fragment meta reporting an internal error -- see
            # buckets.py's `bucket_errors`). This is evaluated regardless
            # of the aggregate `bucket_nodes` guardrail below: a healthy
            # Python/Java bucket must never mask a hard Go failure in the
            # SAME run just because the combined node count is non-zero.
            # A language with zero input files is NOT a degradation
            # (NO_SOURCE_FILES is legitimate) -- only `<lang>_files > 0`
            # and `not <lang>_ok` counts as a hard failure here.
            bmeta = bucket_norm.get("meta") if isinstance(bucket_norm, dict) else None
            if isinstance(bmeta, dict):
                bucket_errors = bmeta.get("bucket_errors") or {}
                # Fork patch 0042: + the registered buckets that ran (bucket meta "registered_buckets").
                for lang in ("ts", "go", "java", "rust", "kotlin", "ruby",
                             *[str(b) for b in (bmeta.get("registered_buckets") or [])]):
                    files_n = int(bmeta.get(f"{lang}_files") or 0)
                    lang_ok = bool(bmeta.get(f"{lang}_ok"))
                    if files_n <= 0 or lang_ok:
                        continue
                    err_info = bucket_errors.get(lang) if isinstance(bucket_errors, dict) else None
                    if isinstance(err_info, dict):
                        err_type = str(err_info.get("type") or "UnknownError")
                        err_message = str(err_info.get("message") or "")
                    else:
                        err_type, err_message = "UnknownError", ""
                    synthetic = RuntimeError(f"{err_type}: {err_message}" if err_message else err_type)
                    log_event(
                        "BUILDPIPE:bucket_hard_failure",
                        language=lang,
                        files_in=files_n,
                        error_type=err_type,
                        error_message=err_message,
                    )
                    ctx.record_degradation(
                        stage="buckets",
                        component=f"{lang}_bucket",
                        affected_outputs=[f"{lang}_nodes", f"{lang}_edges"],
                        exc=synthetic,
                        fallback=(
                            f"{lang} bucket had {files_n} source file(s) but did not "
                            f"complete trustworthily; continuing without {lang} "
                            f"coverage for this run"
                        ),
                        severity="high",
                    )

            # PVIZ-RELAUNCH-013 (engine patch 0009): a bucket that completed but
            # could not analyze some of its files is a partial analysis, never a
            # complete one. The counts go to meta.language_analysis via the sidecar.
            if isinstance(bmeta, dict) and isinstance(bmeta.get("language_coverage"), dict):
                for lang, cov in sorted(bmeta["language_coverage"].items()):
                    if not isinstance(cov, dict):
                        continue
                    language_coverage[lang] = cov
                    failed_n = int(cov.get("files_failed") or 0)
                    unresolved_n = int(cov.get("unresolved_internal_imports") or 0)
                    if not bool(bmeta.get(f"{lang}_ok")):
                        continue
                    requested_n = int(cov.get("files_requested") or 0)
                    if unresolved_n > 0:
                        # PVIZ-RELAUNCH-013 (engine patch 0011): no go.mod in scope
                        ctx.record_degradation(
                            stage="buckets",
                            component=f"{lang}_coverage",
                            affected_outputs=[f"{lang}_edges"],
                            exc=RuntimeError(f"UnresolvedModuleRoot: no go.mod in scope; {unresolved_n} import "
                                             f"path(s) name in-scope packages and cannot be resolved"),
                            fallback="packages are analyzed; relationships between them are missing",
                            severity="medium",
                        )
                    # Fork patch 0024 (Gate B): TS/JS files analyzed without part of their structure (call
                    # evidence, export evidence, decorator facts) are a partial analysis too.
                    part = bmeta.get(f"{lang}_partial_extraction") if isinstance(bmeta.get(f"{lang}_partial_extraction"), dict) else {}
                    part_n = int(part.get("files") or 0)
                    if part_n > 0:
                        comps = ", ".join(f"{c}: {n}" for c, n in sorted((part.get("components") or {}).items()))
                        examples = "; ".join(list(part.get("examples") or [])[:3])
                        ctx.record_degradation(
                            stage="buckets",
                            component=f"{lang}_coverage",
                            affected_outputs=[f"{lang}_call_graph", f"{lang}_framework_facts", f"{lang}_edges"],
                            exc=RuntimeError(f"PartialExtraction: {part_n} of {requested_n} {lang} file(s) were analyzed "
                                             f"without part of their structure ({comps}); e.g. {examples}"),
                            fallback="their imports and symbols are in the bundle; the missing parts are not",
                            severity="medium",
                        )
                    if failed_n <= 0:
                        continue
                    ctx.record_degradation(
                        stage="buckets",
                        component=f"{lang}_coverage",
                        affected_outputs=[f"{lang}_nodes", f"{lang}_edges"],
                        exc=RuntimeError(f"PartialCoverage: {failed_n} of {requested_n} {lang} file(s) could not be analyzed"),
                        fallback=f"the other {max(0, requested_n - failed_n)} {lang} file(s) are in the bundle",
                        severity="medium",
                    )

            # Guardrail: do not allow empty bucket output to wipe canonical.
            if isinstance(bucket_norm, dict) and bucket_nodes > 0:
                norm = bucket_norm
                log_event(
                    "BUILDPIPE:buckets_done",
                    ok=True,
                    nodes=bucket_nodes,
                    edges=bucket_edges,
                )
            else:
                # PVIZ-022 (PASS-46): the default bucket runner returns only a
                # meta summary (per-language nodes/edges are written as sets
                # and merged by publish_canonical below), so this branch is the
                # normal successful path. It used to log ok=False with
                # note="ignored_empty_bucket_norm", which read like an error on
                # every run. `ok` now reports whether the runner returned a
                # result; hard failures are surfaced separately above
                # (BUILDPIPE:bucket_hard_failure / degradations).
                log_event(
                    "BUILDPIPE:buckets_done",
                    ok=isinstance(bucket_norm, dict),
                    nodes=bucket_nodes,
                    edges=bucket_edges,
                    note=(
                        "bucket_norm_discarded_by_design"
                        if isinstance(bucket_norm, dict)
                        else "bucket_runner_returned_no_result"
                    ),
                )
                norm = None
        except Exception as e:
            log_event("BUILDPIPE:buckets_failed", err=repr(e))
            ctx.record_degradation(
                stage="buckets",
                component="run_bucket_analyzers",
                affected_outputs=["nodes", "edges"],
                exc=e,
                fallback="bucket-analyzer merge skipped; continuing without bucket-contributed nodes/edges",
                severity="high",
            )
            norm = None
    else:
        log_event("BUILDPIPE:buckets_skipped")

    # ---- Stage failures without a BuildContext (fork patch 0119, core/stage_failures.py)
    for _f in stage_failures.drain():
        ctx.record_degradation(
            stage=_f["stage"],
            component=_f["component"],
            affected_outputs=_f["affected_outputs"],
            exc=RuntimeError(_f["error"]),
            fallback=_f["fallback"],
            severity=_f["severity"],
        )

    # ---- Publish canonical artifacts (merge per-language sets)
    #
    # This MUST happen before the zones stage below: build_zones reads
    # canonical nodefacts.json/edges.json from the artifacts root, and those
    # files only exist after this merge runs. Previously this merge ran
    # *after* the whole pipeline returned (in the caller), so the zones
    # stage always saw an empty/missing canonical graph, always produced
    # zero zones, and callers silently fell back to directory-based
    # clustering on every single run regardless of repository shape.
    if publish_canonical is not None:
        log_event("BUILDPIPE:publish_canonical_begin", artifacts_dir=str(artifacts_dir))
        try:
            publish_summary = publish_canonical(ctx=ctx)
            log_event(
                "BUILDPIPE:publish_canonical_done",
                **((publish_summary or {}).get("counts") or {}),
            )
        except Exception as e:
            log_event("BUILDPIPE:publish_canonical_failed", err=repr(e))
            ctx.record_degradation(
                stage="publish_canonical",
                component="publish_canonical_hook",
                affected_outputs=["nodes", "edges", "architecture", "code_quality", "zones"],
                exc=e,
                fallback="canonical artifact merge skipped; downstream stages continue against stale/missing canonical nodefacts/edges",
                severity="high",
            )

    # ---- Prepare zones mode
    #
    # PVIZ-026 (PASS-46): contract is "always continues". The only real hook
    # (core/json_export.py::_headless_prepare_zones_mode) never raises and
    # never returns None -- it falls back to the canonical artifacts root
    # itself. The pipeline used to hard-abort (return None) on a raising or
    # None-returning hook, a branch the real headless path could never reach.
    # A contract-violating hook now degrades exactly like the real hook's own
    # fallback: record a degradation and continue with artifacts_dir.
    artifacts_for_mode: Optional[Path] = artifacts_dir

    if prepare_zones_mode is not None:
        log_event("BUILDPIPE:prepare_zones_mode_begin")
        zdir: Optional[Path] = None
        hook_err: Optional[BaseException] = None
        try:
            zdir = prepare_zones_mode(ctx=ctx)
        except Exception as e:
            log_event("BUILDPIPE:prepare_zones_mode_err", err=repr(e))
            hook_err = e
        hook_ok = zdir is not None

        if not hook_ok:
            ctx.record_degradation(
                stage="prepare_zones_mode",
                component="prepare_zones_mode_hook",
                affected_outputs=["zones"],
                exc=hook_err if hook_err is not None else RuntimeError(
                    "prepare_zones_mode hook returned None"
                ),
                fallback="fell back to the canonical artifacts root as the zones-mode output directory",
                severity="medium",
            )
            zdir = artifacts_dir

        log_event(
            "BUILDPIPE:prepare_zones_mode_done",
            ok=hook_ok,
            zdir=str(zdir),
        )

        artifacts_for_mode = zdir

    # ---- Build zones
    if build_zones is not None and artifacts_for_mode is not None:
        log_event("BUILDPIPE:zones_build_begin", artifacts_dir=str(artifacts_for_mode))
        try:
            zones_art = build_zones(ctx=ctx, artifacts_dir=artifacts_for_mode)
            if zones_logger is not None:
                try:
                    zones_logger(ctx=ctx, zones_art=zones_art)
                except Exception as e:
                    log_event("BUILDPIPE:zones_logger_failed", err=repr(e))
            log_event("BUILDPIPE:zones_build_done")
        except Exception as e:
            log_event("BUILDPIPE:zones_build_failed", err=repr(e))
            ctx.record_degradation(
                stage="build_zones",
                component="build_zones_hook",
                affected_outputs=["zones"],
                exc=e,
                fallback="zone generation skipped; bundle will have no zones section rather than a genuinely-empty one",
                severity="high",
            )

    # ---- Cleanup temp
    cleanup_root = artifacts_dir / "_tmp"
    log_event("BUILDPIPE:cleanup_temp_begin", art_root=str(cleanup_root))
    try:
        if cleanup_temp is not None:
            cleanup_temp(tmp_root=cleanup_root)
        else:
            _default_cleanup_tmp(cleanup_root)
    except Exception as e:
        log_event("BUILDPIPE:cleanup_temp_failed", err=repr(e))
        ctx.record_degradation(
            stage="cleanup_temp",
            component="cleanup_temp_hook",
            affected_outputs=[],
            exc=e,
            fallback=f"temp artifacts under {cleanup_root} may remain on disk; does not affect bundle content",
            severity="low",
        )
    log_event("BUILDPIPE:cleanup_temp_done")

    # ---- Ensure norm (prefer canonical artifacts)
    if norm is None:
        norm = _norm_from_canonical(artifacts_dir)
        if norm is not None:
            log_event(
                "BUILDPIPE:norm_from_canonical_ok",
                nodes=len(norm.get("nodes") or {}),
                edges=len(norm.get("edges") or []),
            )

    # Fork patch 0119: the classic stage failed and no other language produced a node: there is no
    # graph, exactly as before this patch (the caller reports the failed build).
    if classic_failed and not (isinstance(norm, dict) and norm.get("nodes")):
        log_event("BUILDPIPE:classic_failed_no_graph")
        return None

    # ---- Persist bundle-visible degradation records
    #
    # ctx.degradations accumulates records from every hook invoked above
    # (buckets/publish_canonical/prepare_zones_mode/build_zones/
    # cleanup_temp) since they all share this ctx. Write it as a sidecar
    # artifact next to nodefacts.json/edges.json so the LLM-bundle exporter
    # (which reads artifacts off disk, not this in-process result object)
    # can surface it as meta.pipeline_degradations / meta.analysis_health.
    degradations = ctx.degradations.to_list()
    write_degradations_artifact(artifacts_dir, degradations, language_coverage=language_coverage)

    log_event(
        "BUILDPIPE:return_result",
        ok=bool(isinstance(norm, dict) and (norm.get("nodes") is not None)),
        artifacts_for_mode=str(artifacts_for_mode) if artifacts_for_mode else None,
        degradations=len(degradations),
    )

    return AnalyzerBuildResult(
        norm=norm,
        artifacts_for_mode=artifacts_for_mode,
        art=art,
        discovery_manifest_path=discovery_manifest_path,
        discovery_manifest_summary=discovery_manifest_summary,
        degradations=degradations,
    )
