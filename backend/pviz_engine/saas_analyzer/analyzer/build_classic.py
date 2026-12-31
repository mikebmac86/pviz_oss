# SPDX-License-Identifier: AGPL-3.0-only
# backend/saas_analyzer/analyzer/build_classic.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, List, Optional
import time as _t
import json
from dataclasses import asdict

from analyzer.config import AnalyzerCfg
from analyzer_store.integration import build_artifacts_and_emit, ensure_cfg
from adapters.analyzer_bridge import enrich_graph
try:
    from diagnostics.logging import log_event
except Exception:  # pragma: no cover
    def log_event(*_a: Any, **_k: Any) -> None:
        return

def _read_json(path: Path, default: Any) -> Any:
    """
    Minimal JSON loader that never raises.
    """
    try:
        if not path.exists():
            return default
        with path.open("r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as _exc:
        swallowed("analyzer/build_classic:_read_json", _exc)
        return default


def build_classic(
    *,
    scan_root: Path,
    store_root: Path,
    files: List[Path],
    cfg: Any,
    bus: Any,
    home_id: str,
    artifacts_dir: Optional[Path] = None,
) -> Optional[dict]:
    """
    Core analyzer classic build (no Qt / no ui.*).

    Returns:
      - A normalized graph dict (nodes/edges/meta/metrics/..)
        or None on failure.

    Notes / fixes vs previous version:
      - Uses the pipeline-provided artifacts_dir when available (prevents split-brain).
      - PASSES artifacts_dir into build_artifacts_and_emit (so it actually writes there).
      - Tolerantly loads edges.json whether it's a list OR {"edges":[...]}.
      - No TS/JS "polyglot hook": BUCKETS owns TS/JS (PVIZ-010, PASS-46 removed the
        disabled hook that imported the nonexistent analyzer.test.analyzer_ts).
      - Logging edge counts uses list semantics (no {} default).
    """
    log_event(
        "CLASSIC:enter",
        scan_root=str(scan_root),
        store_root=str(store_root),
        files=len(files),
        home_id=home_id,
    )

    cfg_eff: AnalyzerCfg = ensure_cfg(scan_root, cfg)
    log_event("CLASSIC:ensure_cfg_done")

    t0 = _t.perf_counter()
    log_event(
        "CLASSIC:build_begin",
        scan_root=str(scan_root),
        store_root=str(store_root),
        files=len(files),
        home_id=home_id,
    )

    # Canonical artifact dir for this classic run:
    # prefer pipeline-provided artifacts_dir; fallback to store_root/.pviz/artifacts
    art_dir = (
        Path(artifacts_dir) if artifacts_dir is not None else (store_root / ".pviz" / "artifacts")
    ).resolve()
    art_dir.mkdir(parents=True, exist_ok=True)

    log_event("CLASSIC:artifacts_begin", artifacts_dir=str(art_dir))
    res = build_artifacts_and_emit(
        scan_root=str(scan_root.as_posix()),
        store_root=str(store_root.as_posix()),
        files=[p.as_posix() for p in files] if files else None,
        cfg=cfg_eff,
        bus=bus,
        seed_id=home_id,
        direction="classic",
        emit_plan=True,
        artifacts_dir=art_dir,  # CRITICAL: ensure classic writes to the intended dir
    )
    elapsed_ms = (_t.perf_counter() - t0) * 1000.0
    log_event("CLASSIC:artifacts_end", elapsed_ms=elapsed_ms, artifacts_dir=str(art_dir))

    graph_like = (res or {}).get("contracts") if isinstance(res, dict) else None
    has_contracts = bool(graph_like)
    log_event("CLASSIC:contracts_present", present=has_contracts)

    def _load_edges_file(p: Path) -> List[Any]:
        """
        edges.json can be stored as:
          - a list[edge]
          - a dict {"edges": list[edge]}
        Return list[edge] in all cases.
        """
        ed = _read_json(p, None)
        if isinstance(ed, list):
            return ed
        if isinstance(ed, dict) and isinstance(ed.get("edges"), list):
            return ed["edges"]
        return []

    # If contracts are missing, fall back to artifacts we just wrote.
    if not graph_like:
        log_event("CLASSIC:fallback_begin", artifacts_dir=str(art_dir))
        try:
            nf = _read_json(art_dir / "nodefacts.json", {}) or {}
            edges_list = _load_edges_file(art_dir / "edges.json")
            log_event("CLASSIC:fallback_artifacts_used", folder=str(art_dir))
            graph_like = {
                "nodes": nf.get("nodes") or {},
                "edges": edges_list,
            }
        except Exception as e:  # pragma: no cover
            log_event("CLASSIC:fallback_artifacts_err", err=repr(e), artifacts_dir=str(art_dir))
            graph_like = None

    if not isinstance(graph_like, dict) or not graph_like.get("nodes"):
        log_event("CLASSIC:build_failed_no_nodes", elapsed_ms=elapsed_ms, artifacts_dir=str(art_dir))
        log_event("CLASSIC:return_no_nodes", artifacts_dir=str(art_dir))
        return None

    try:
        n_nodes = len(graph_like.get("nodes") or {})
        edges_val = graph_like.get("edges") or []
        n_edges = len(edges_val) if isinstance(edges_val, list) else 0
        log_event("CLASSIC:graph_summary", nodes=n_nodes, edges=n_edges, elapsed_ms=elapsed_ms)
    except Exception:
        log_event("CLASSIC:graph_summary_err")

    norm: dict = dict(graph_like)
    norm.setdefault("_contracts_format", "normalized")

    # Normalize edges to list shape (defensive)
    if not isinstance(norm.get("edges"), list):
        norm["edges"] = []

    log_event("CLASSIC:enrich_begin")
    try:
        enriched = enrich_graph(norm) or {}
        if isinstance(enriched.get("metrics"), dict):
            m = norm.setdefault("metrics", {})
            if isinstance(m, dict):
                m.update(enriched["metrics"])
        if isinstance(enriched.get("meta"), dict):
            mm = norm.setdefault("meta", {})
            if isinstance(mm, dict):
                for k, v in enriched["meta"].items():
                    mm.setdefault(k, v)
        log_event("CLASSIC:enrich_end")
    except Exception as e:  # pragma: no cover
        log_event("CLASSIC:enrich_err", err=repr(e))

    norm["analyzer_cfg"] = asdict(cfg_eff)
    log_event("CLASSIC:analyzer_cfg_attached")

    if not norm.get("nodes"):
        log_event("CLASSIC:build_empty_after_enrich")
        log_event("CLASSIC:return_empty_after_enrich")
        return None

    log_event(
        "CLASSIC:build_end_ok",
        nodes=len(norm.get("nodes") or {}),
        edges=len(norm.get("edges") or []),
    )
    log_event(
        "CLASSIC:return",
        nodes=len(norm.get("nodes") or {}),
        edges=len(norm.get("edges") or []),
    )
    return norm
