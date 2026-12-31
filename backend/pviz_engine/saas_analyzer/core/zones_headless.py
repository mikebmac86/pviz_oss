# SPDX-License-Identifier: AGPL-3.0-only
# core/zones_headless.py
#
# Zones-MODE output-directory resolution for the headless pipeline.
#
# PVIZ-011/022 (PASS-46): this is NOT the zones builder. Package zones
# (bundle `zones` section, zones_by_package@v1.json) are built by
# core/pkgzones/* via core/json_export.py::_headless_build_zones. This module
# only resolves the directory the zones stage writes into. The former
# core/zones_ctx.py (GUI-era zones@v1.json context, a file nothing writes)
# was removed together with the discarded build_zones_context() call that
# read it on every run.
from __future__ import annotations

from pathlib import Path
from typing import Optional, Any

from diagnostics.logging import log_event as _log_event


def _zlog(event: str, **fields: Any) -> None:
    _log_event(f"ZONES:{event}", **fields)


def discovery_graph_path(artifacts_dir: Path) -> Path:
    return Path(artifacts_dir).resolve() / "discovery" / "graph.json"


def prepare_zones_mode_headless(
    *,
    scan_root: Path,
    store_root: Path,
    artifacts_dir: Optional[Path],
    cfg_like: object,
    bus: object,
    zone_kind: str = "by-package",
) -> Optional[Path]:
    """
    Headless counterpart of the GUI zones-mode preparation.

    Resolves the effective zones artifact directory (zdir): the given
    artifacts_dir (default <store_root>/.pviz/artifacts/zones), resolved.
    Discovery graph building is a UI-only concern and is omitted here; the
    GUI's prior-context / window-dir reuse never applied headless.
    """
    _zlog("mode_zones_enter")

    try:
        if artifacts_dir is None:
            artifacts_dir = store_root / ".pviz" / "artifacts" / "zones"

        zdir = Path(artifacts_dir).resolve()

        d_graph = discovery_graph_path(zdir)
        _zlog("discovery_check", path=str(d_graph), exists=d_graph.exists())
        _zlog("zones_artifacts_dir", dir=str(zdir))

    except Exception as e:
        _zlog("zones_artifacts_dir_err", err=repr(e))
        _log_event("BUILD:zones_artifacts_dir_err", err=repr(e))
        return None

    return zdir