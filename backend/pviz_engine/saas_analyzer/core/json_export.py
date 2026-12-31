# SPDX-License-Identifier: AGPL-3.0-only
# core/json_export.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
import json
import shutil
from diagnostics.logging import log_event
from analyzer.discovery_manifest import ensure_discovery_manifest
from analyzer.config import AnalyzerCfg
from core.build_context import BuildContext, make_build_context
from core.build_pipeline import (
    AnalyzerBuildResult,
    run_analyzer_build_pipeline,
    run_bucket_analyzers_default,
)
from core.artifacts_headless import (
    init_artifacts_ctx_headless,
    cleanup_temp_headless,
)
from i_o.export_llm_json import (
    LLMExportConfig,
    export_llm_bundle,
    LLMJsonExportError,
)
from i_o.export_llm_json.builders_call_graph import diagnostic_population_sidecar_name
from core.build_pipeline.buckets import merge_folder_indexes
# ---------------------------------------------------------------------------
# Simple headless "bus" (can be replaced with your real event bus)
# ---------------------------------------------------------------------------


class NullBus:
    def emit(self, *_a: Any, **_k: Any) -> None:
        pass


def _make_headless_ctx(
    *,
    scan_root: Path,
    store_root: Path,
    artifacts_dir: Path,
    cfg: AnalyzerCfg,
    files: Sequence[Path],
    home_id: str,
    mode: str = "zones",
    eff_mode: Optional[str] = None,
) -> BuildContext:
    """
    Construct a UI-free BuildContext suitable for the shared build pipeline.
    """
    bus = NullBus()
    return make_build_context(
        scan_root=scan_root,
        store_root=store_root,
        artifacts_dir=artifacts_dir,
        cfg=cfg,
        mode=mode,
        eff_mode=eff_mode,
        files=list(files),
        home_id=home_id,
        bus=bus,
    )


# ---------------------------------------------------------------------------
# Headless adapters for core.build_pipeline
# ---------------------------------------------------------------------------


def _headless_init_artifacts_ctx(
    *,
    ctx: BuildContext,
    store_root: Path,
    scan_root: Path,
    allow_output_in_repo: bool = False,
    output_path: Optional[Path] = None,
    clean: bool = False,
    **_kw: Any,
) -> BuildContext:
    """
    build_pipeline hook: initialize headless artifacts and return updated ctx.
    """
    mode = (
        getattr(ctx, "mode", None)
        or getattr(ctx, "build_mode", None)
        or getattr(ctx, "graph_mode", None)
    )
    if not mode:
        raise RuntimeError("headless init_artifacts_ctx: ctx is missing 'mode'")

    artifacts_dir = getattr(ctx, "artifacts_dir", None)
    if artifacts_dir is None:
        artifacts_dir = Path(store_root) / ".pviz" / "artifacts"

    art, artifacts_for_mode = init_artifacts_ctx_headless(
        store_root=store_root,
        artifacts_dir=Path(artifacts_dir),
        mode=str(mode),
    )

    if artifacts_for_mode is None:
        artifacts_for_mode = Path(artifacts_dir)

    ctx.artifacts_dir = Path(artifacts_for_mode)

    # Mirror common ctx fields if present.
    if hasattr(ctx, "scan_root"):
        ctx.scan_root = scan_root
    if hasattr(ctx, "store_root"):
        ctx.store_root = store_root
    if hasattr(ctx, "allow_output_in_repo"):
        ctx.allow_output_in_repo = allow_output_in_repo
    if hasattr(ctx, "output_path"):
        ctx.output_path = output_path
    if hasattr(ctx, "clean"):
        ctx.clean = clean

    # NOTE: BuildContext has no `art` field (dataclass, fixed fields), so a
    # `ctx.art = art` assignment here was always dead: `hasattr(ctx, "art")`
    # is unconditionally False. `art` (the classic-build return value) is
    # already threaded through AnalyzerBuildResult.art for callers that need
    # it; nothing downstream ever read it off ctx.

    return ctx


def _headless_attach_workspace_dir(
    *,
    ctx: BuildContext,
    store_root: Optional[Path] = None,
    **_kw: Any,
) -> BuildContext:
    """
    build_pipeline hook: attach workspace dir to ctx and return ctx.

    Headless convention: workspace dir = <store_root>/.pviz
    """
    if store_root is None:
        store_root = getattr(ctx, "store_root", None)

    ws = getattr(ctx, "workspace_dir", None) or getattr(ctx, "workspace_path", None)
    if ws is None and store_root is not None:
        ws = Path(store_root) / ".pviz"

    if hasattr(ctx, "workspace_dir"):
        try:
            ctx.workspace_dir = Path(ws) if ws is not None else None
        except Exception:
            pass

    return ctx


def _headless_prepare_zones_mode(*, ctx: BuildContext) -> Optional[Path]:
    """
    build_pipeline hook: prepare zones mode and return the artifacts dir to use.
    """
    try:
        from core.zones_headless import prepare_zones_mode_headless
    except Exception:  # pragma: no cover
        return getattr(ctx, "artifacts_dir", None)

    scan_root = Path(getattr(ctx, "scan_root"))
    store_root = Path(getattr(ctx, "store_root"))
    artifacts_dir = Path(getattr(ctx, "artifacts_dir"))
    cfg_like = getattr(ctx, "cfg", None)
    bus = getattr(ctx, "bus", None)

    try:
        zdir = prepare_zones_mode_headless(
            scan_root=scan_root,
            store_root=store_root,
            artifacts_dir=artifacts_dir,
            cfg_like=cfg_like,
            bus=bus,
        )
        return zdir or artifacts_dir
    except Exception as e:
        ctx.record_degradation(
            stage="prepare_zones_mode",
            component="prepare_zones_mode_headless",
            affected_outputs=["zones"],
            exc=e,
            fallback="fell back to the canonical artifacts root as the zones-mode output directory",
            severity="medium",
        )
        return artifacts_dir


def _headless_cleanup_temp(*, tmp_root: Path) -> None:
    """
    build_pipeline hook: cleanup tmp root.
    """
    try:
        cleanup_temp_headless(tmp_root.parent)
        return
    except Exception:
        pass

    try:
        if tmp_root.exists():
            shutil.rmtree(tmp_root, ignore_errors=True)
    except Exception as _exc:
        swallowed("core/json_export:_headless_cleanup_temp", _exc)
        pass


def _write_canonical_from_norm(*, artifacts_dir: Path, norm: Dict[str, Any]) -> None:
    """
    Persist canonical artifacts from a normalized graph dict.

    CRITICAL: write BOTH nodefacts.json and edges.json when present.
    """
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    nodes = norm.get("nodes") or {}
    (artifacts_dir / "nodefacts.json").write_text(
        json.dumps({"nodes": nodes}, indent=2),
        encoding="utf-8",
    )

    if "edges" in norm:
        edges = norm.get("edges") or []
        (artifacts_dir / "edges.json").write_text(
            json.dumps(edges, indent=2),
            encoding="utf-8",
        )

def _headless_run_classic(*, ctx: BuildContext) -> Dict[str, Any]:
    """
    build_pipeline hook: run the classic analyzer and return a normalized graph dict.

    Path policy:
      - Classic writes into a step-specific set dir: <artifacts_root>/sets/classic/
      - Classic MUST NOT publish canonical artifacts to <artifacts_root>/ (that is done later)
    """
    try:
        from analyzer.build_classic import build_classic  # your actual entrypoint
    except Exception as e:  # pragma: no cover
        raise RuntimeError(f"classic analyzer not available: {e}") from e

    scan_root = Path(getattr(ctx, "scan_root"))
    store_root = Path(getattr(ctx, "store_root"))
    artifacts_root = Path(getattr(ctx, "artifacts_dir"))  # canonical root (NOT where classic writes)
    cfg_like = getattr(ctx, "cfg", None)
    bus = getattr(ctx, "bus", None)
    home_id = getattr(ctx, "home_id", None)

    # Classic output set dir
    classic_dir = artifacts_root / "sets" / "classic"
    classic_dir.mkdir(parents=True, exist_ok=True)

    files_seq = getattr(ctx, "files", None) or []
    files: List[Path] = []
    for f in files_seq:
        files.append(f if isinstance(f, Path) else Path(str(f)))

    # IMPORTANT: build_classic must accept artifacts_dir and forward it to build_artifacts_and_emit()
    norm = build_classic(
        scan_root=scan_root,
        store_root=store_root,
        artifacts_dir=classic_dir,
        files=files,
        cfg=cfg_like,
        bus=bus,
        home_id=home_id,
    )

    if not isinstance(norm, dict):
        raise RuntimeError("classic build did not return a normalized graph dict")

    # Do NOT publish canonical here. Canonicalization/merge happens later.
    return norm

def _headless_build_zones(*, ctx: BuildContext, artifacts_dir: Path) -> Optional[dict]:
    """
    build_pipeline hook: zones build.

    Contract:
      - READ canonical nodefacts+edges from <artifacts_root>/ (ctx.artifacts_dir)
      - WRITE zones artifacts into the provided artifacts_dir (zones output set dir)

    NOTE on degradation reporting: the early `return None`s below (no
    canonical nodefacts/edges yet, no pkgzones module, no home_id) are
    legitimate "nothing to build from" cases, not failures - they do not
    record a degradation. Only the except blocks around actually loading
    canonical artifacts and running build_package_zones represent a stage
    that attempted real work and crashed; those are the cases a consuming
    agent must be able to tell apart from "this repo genuinely has no
    zones" (see meta.pipeline_degradations / meta.analysis_health).
    """
    artifacts_root = Path(getattr(ctx, "artifacts_dir"))  # canonical root
    zones_out_dir = Path(artifacts_dir)                   # zones output dir (set)
    zones_out_dir.mkdir(parents=True, exist_ok=True)

    # Load canonical nodefacts+edges from artifacts_root
    norm: Optional[Dict[str, Any]] = None
    try:
        nf_p = artifacts_root / "nodefacts.json"
        e_p = artifacts_root / "edges.json"

        if nf_p.exists() and e_p.exists():
            nf = json.loads(nf_p.read_text(encoding="utf-8"))
            ed = json.loads(e_p.read_text(encoding="utf-8"))

            nodes = nf.get("nodes") if isinstance(nf, dict) else None
            edges = ed if isinstance(ed, list) else (ed.get("edges") if isinstance(ed, dict) else None)

            if isinstance(nodes, dict) and isinstance(edges, list):
                norm = {"meta": {"mode": "canonical"}, "nodes": nodes, "edges": edges}
    except Exception as e:
        swallowed("core/json_export:_headless_build_zones", e)
        ctx.record_degradation(
            stage="build_zones",
            component="load_canonical_graph",
            affected_outputs=["zones"],
            exc=e,
            fallback="zones omitted from bundle; could not load canonical nodefacts.json/edges.json",
            severity="high",
        )
        norm = None

    if not isinstance(norm, dict):
        return None

    try:
        from core.pkgzones.builder import build_package_zones, zones_to_artifact
    except Exception:  # pragma: no cover
        return None

    home_id = getattr(ctx, "home_id", None)
    if not isinstance(home_id, str) or not home_id:
        return None

    try:
        zones, _seen = build_package_zones(graph=norm, seed=home_id, cfg=None)
        artifact = zones_to_artifact(zones, graph_meta=(norm.get("meta") or {}))

        out_path = zones_out_dir / "zones_by_package@v1.json"
        # Fork patch 0014: stream the encoder's chunks to a temporary file and replace the target, instead of
        # building the whole JSON text in memory first (same encoder and options: identical bytes). The target
        # is left untouched if encoding fails, as before.
        tmp = out_path.with_name(out_path.name + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8") as f:
                json.dump(artifact, f, indent=2)
            tmp.replace(out_path)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

        return artifact
    except Exception as e:
        swallowed("core/json_export:_headless_build_zones", e)
        ctx.record_degradation(
            stage="build_zones",
            component="build_package_zones",
            affected_outputs=["zones"],
            exc=e,
            fallback="zones omitted from bundle (zones_by_package@v1.json not written); not a genuine empty-zones result",
            severity="high",
        )
        return None


def _headless_publish_canonical(*, ctx: BuildContext) -> Optional[Dict[str, Any]]:
    """
    build_pipeline hook: merge per-language artifact sets (classic/ts/ruby/...)
    into canonical nodefacts.json + edges.json at the artifacts root.

    Runs inside the pipeline, after classic/bucket analysis and before the
    zones stage, because build_zones reads canonical nodefacts/edges from the
    artifacts root and needs them to already exist.
    """
    artifacts_root = Path(getattr(ctx, "artifacts_dir"))

    try:
        from core.artifact_sets_merge import publish_canonical_from_sets

        python_set_dir = artifacts_root / "sets" / "classic"
        ts_set_dir = artifacts_root / "sets" / "analyzers" / "ts"
        ruby_set_dir = artifacts_root / "analyzers" / "ruby"

        return publish_canonical_from_sets(
            artifacts_root=artifacts_root,
            python_set_dir=python_set_dir,
            ts_set_dir=ts_set_dir,
            ruby_set_dir=ruby_set_dir if ruby_set_dir.exists() else None,
            out_dir=artifacts_root,  # canonical root for exporter + zones
            merge_folder_indexes_fn=merge_folder_indexes,
        )
    except Exception as e:
        from diagnostics.logging import log_event as _log_event

        _log_event("CANON:publish_from_sets_failed", err=repr(e))
        ctx.record_degradation(
            stage="publish_canonical",
            component="publish_canonical_from_sets",
            affected_outputs=["nodes", "edges", "architecture", "code_quality", "zones"],
            exc=e,
            fallback="per-language artifact sets were not merged into canonical nodefacts.json/edges.json this run",
            severity="high",
        )
        return None


def _headless_zones_logger(*, ctx: BuildContext, zones_art: Any) -> None:
    """
    build_pipeline zones_logger hook: receives ctx + zones_art.
    """
    try:
        from diagnostics.logging import log_event as _log_event
    except Exception:  # pragma: no cover
        return

    try:
        size = None
        if isinstance(zones_art, dict):
            z = zones_art.get("zones")
            if isinstance(z, list):
                size = len(z)
        _log_event("HEADLESS:zones_built", zones_count=size)
    except Exception as _exc:
        swallowed("core/json_export:_headless_zones_logger", _exc)
        pass


# ---------------------------------------------------------------------------
# Public headless API: build + JSON export
# ---------------------------------------------------------------------------

# PVIZ-013 (PASS-22): build_llm_json_headless (raw-graph-to-JSON entry point)
# removed -- zero callers anywhere in production code or tests. The live
# headless entry point is build_llm_bundle_headless below (cli.py,
# services/analyzer.py); it shares every _headless_* helper this function
# used, so none of those helpers were dead.


def build_llm_bundle_headless(*, scan_root: Path, **kwargs):
    """Headless bundle build; the whole analysis runs inside the dependency gate's scan-root context (signature packs
    speak only for libraries the repository's manifests declare; analyzer/dependency_gate.py). Signature and result are
    those of `_build_llm_bundle_headless`."""
    from analyzer.dependency_gate import scan_root_context

    with scan_root_context(Path(scan_root)):
        return _build_llm_bundle_headless(scan_root=scan_root, **kwargs)


def _build_llm_bundle_headless(
    *,
    scan_root: Path,
    store_root: Path,
    cfg: AnalyzerCfg,
    clean: bool,
    files: Sequence[Path],
    home_id: str,
    bundle_output: Path,
    mode: str = "zones",
    eff_mode: Optional[str] = None,
    use_bucket_analyzers: bool = True,
) -> tuple[Path, AnalyzerBuildResult]:
    """
    Headless entry to:
      1) Run the standard analyzer pipeline into the sandbox.
      2) Publish merged canonical artifacts from per-language artifact sets.
      3) Emit an LLM bundle JSON using canonical artifacts.

    Returns:
        (bundle_path, result). The compressed (schema-encoded) bundle was retired on 2026-12-12: this writes the standard
        bundle only.
    """
    artifacts_root = store_root / ".pviz" / "artifacts"

    # Ensure discovery manifest exists so BUCKETS can dispatch.
    try:
        manifest_path, _summary = ensure_discovery_manifest(
            scan_root=scan_root,
            artifacts_dir=artifacts_root,
            force=False,
        )

        compat_manifest = artifacts_root / "discovery_manifest.json"
        if not compat_manifest.exists():
            try:
                compat_manifest.write_text(
                    manifest_path.read_text(encoding="utf-8"),
                    encoding="utf-8",
                )
            except Exception as _exc:
                swallowed("core/json_export:_build_llm_bundle_headless", _exc)
                pass
    except Exception as _exc:
        swallowed("core/json_export:_build_llm_bundle_headless", _exc)
        pass

    ctx = _make_headless_ctx(
        scan_root=scan_root,
        store_root=store_root,
        artifacts_dir=artifacts_root,
        cfg=cfg,
        files=files,
        home_id=home_id,
        mode=mode,
        eff_mode=eff_mode,
    )

    result = run_analyzer_build_pipeline(
        ctx=ctx,
        scan_root=scan_root,
        store_root=store_root,
        allow_output_in_repo=False,
        output_path=bundle_output,
        clean=clean,
        cfg_like=cfg,
        init_artifacts_ctx=_headless_init_artifacts_ctx,
        attach_workspace_dir=_headless_attach_workspace_dir,
        run_bucket_analyzers=(run_bucket_analyzers_default if use_bucket_analyzers else None),
        prepare_zones_mode=_headless_prepare_zones_mode if mode == "zones" else None,
        build_zones=_headless_build_zones if mode == "zones" else None,
        cleanup_temp=_headless_cleanup_temp,
        run_classic_build=_headless_run_classic,
        zones_logger=_headless_zones_logger,
        # IMPORTANT: this must run *inside* the pipeline, before the zones
        # stage. zones build reads canonical nodefacts.json/edges.json from
        # the artifacts root; publishing them only after the pipeline
        # returns (the previous design) meant the zones stage always saw an
        # empty canonical graph and always produced zero zones.
        publish_canonical=_headless_publish_canonical,
    )

    if result is None or not isinstance(result.norm, dict):
        raise RuntimeError("Headless analyzer build failed or produced no graph")

    # Fork patch 0018 (A2): result.norm (the canonical graph parsed once more) and result.art (the classic
    # Python graph) are not read by the export, but holding them in the result kept two graph-sized
    # structures alive through it. The check above is their last use: the result keeps a summary instead.
    result.graph_summary = {
        "nodes": len(result.norm.get("nodes") or {}),
        "edges": len(result.norm.get("edges") or []),
        "meta": result.norm.get("meta"),
    }
    result.norm = None
    result.art = None

    repo_root = scan_root
    repo_name = repo_root.name

    # Self-contained bundle (owner decision 2026-11-12): the bundle is the complete picture on its own.
    # Its call-diagnostic, framework and code-quality lists are complete and the framework records are
    # inline (`framework.population`), so no population file is written beside it any more. A file left
    # there by an earlier engine version would describe another run: it is removed.
    from i_o.export_llm_json.builders_code_quality import code_quality_sidecar_name
    from i_o.export_llm_json.builders_framework import framework_sidecar_name

    for _stale in (diagnostic_population_sidecar_name(bundle_output.name), framework_sidecar_name(bundle_output.name),
                   code_quality_sidecar_name(bundle_output.name)):
        try:
            (bundle_output.parent / _stale).unlink()
        except OSError as _exc:
            swallowed("core/json_export:_build_llm_bundle_headless", _exc)
            pass

    cfg_llm_standard = LLMExportConfig(
        artifact_dir=Path(artifacts_root),
        output_path=bundle_output,
        repo_root=repo_root,
        repo_name=repo_name,
        mode=mode,
    )

    try:
        export_llm_bundle(cfg_llm_standard)
    except LLMJsonExportError as e:
        raise RuntimeError(f"LLM bundle export (standard) failed: {e}") from e

    return bundle_output, result
