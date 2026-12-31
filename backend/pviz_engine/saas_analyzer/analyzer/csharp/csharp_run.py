# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/csharp/csharp_run.py
"""C# bucket (fork patch 0047, LANGUAGE-EXPANSION-01): the registered bucket language `csharp`
(analyzer/bucket_languages.py), analyzed by the trusted Roslyn helper tools/csharpextract
(`pviz-csharp-extract`) through the shared structural builder (analyzer/structural).

The helper never builds, restores or evaluates the repository: project files are read as data
(ProjectReference / PackageReference / ImplicitUsings / Sdk), compilations are made from the
repository sources against the helper's trusted reference assemblies, and symbols from packages
that are not available stay unresolved (counted; call sites hinted `missing_dependency`).

Fidelity: `semantic` mode is the full engine. Files analyzed without a semantic model (the
semantic step disabled, or the helper's heap limit reached) are a partial extraction
(`semantic_resolution` component), so the language is reported with reduced fidelity, never as
equivalent to resolved semantics.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List, Optional

LANGUAGE = "csharp"
BUCKET = "csharp"
HELPER_KEY = "pviz-csharp-extract"
COMMENT_SYNTAX = (("//",), ("/*", "*/"))
DEFAULT_HEAP_LIMIT_MB = 768


def _heap_limit_bytes() -> int:
    raw = os.environ.get("PVIZ_CSHARP_HEAP_LIMIT_MB", "").strip()
    try:
        mb = int(raw) if raw else DEFAULT_HEAP_LIMIT_MB
    except ValueError:
        mb = DEFAULT_HEAP_LIMIT_MB
    return max(128, mb) * 1024 * 1024


def helper_env() -> Dict[str, str]:
    """The .NET runtime settings the helper runs with: workstation non-concurrent GC under a hard
    heap limit (the analysis shares one memory cgroup with the engine), no telemetry, no first-run
    work, invariant globalization."""
    return {
        "DOTNET_GCHeapHardLimit": hex(_heap_limit_bytes()),
        "DOTNET_gcServer": "0",
        "DOTNET_gcConcurrent": "0",
        "DOTNET_CLI_TELEMETRY_OPTOUT": "1",
        "DOTNET_NOLOGO": "1",
        "DOTNET_SKIP_FIRST_TIME_EXPERIENCE": "1",
        "DOTNET_SYSTEM_GLOBALIZATION_INVARIANT": "1",
        "DOTNET_TieredPGO": "0",
    }


def _command_prefix(helper: Path) -> Optional[List[str]]:
    return [str(helper)]


def _partial_extraction(model: Any) -> Optional[Dict[str, Any]]:
    a = model.analysis or {}
    if model.mode != "semantic":
        n = len(model.files)
    else:
        n = int(a.get("files_without_semantic_model") or 0)
    if n <= 0:
        return None
    reason = ("helper heap limit reached" if a.get("semantic_memory_limit_reached")
              else "semantic resolution disabled" if model.mode != "semantic"
              else "no semantic model for the file")
    return {"files": n, "components": {"semantic_resolution": n}, "examples": [reason]}


def analyze_files_csharp(*, scan_root: Path, artifact_dir: Path, files: List[Path], cfg: Any = None) -> Dict[str, Any]:
    from analyzer.structural.bucket import run_structural_bucket

    from .aspnet import aspnet_adapter
    from .http_clients import csharp_http_clients
    from analyzer.framework.grpc_polyglot import grpc_csharp_adapter

    semantic = os.environ.get("PVIZ_CSHARP_SEMANTIC", "1").strip() != "0"

    def run(options):
        return run_structural_bucket(
            language=LANGUAGE,
            bucket=BUCKET,
            helper_key=HELPER_KEY,
            scan_root=scan_root,
            artifact_dir=artifact_dir,
            files=files,
            command_prefix=_command_prefix,
            comment_syntax=COMMENT_SYNTAX,
            options=options,
            timeout_env="PVIZ_CSHARP_HELPER_TIMEOUT_S",
            framework_adapters=(aspnet_adapter, csharp_http_clients, grpc_csharp_adapter),
            partial_extraction=_partial_extraction,
            extra_env=helper_env(),
        )

    res = run({"semantic": semantic})
    err = str(((res or {}).get("meta") or {}).get("error") or "")
    if semantic and ("OutOfMemory" in err or "Out of memory" in err):
        # fork patch 0057: the heap limit was reached before the helper's per-file fallback could apply
        # (parsing, building compilations): one retry in a fresh process, syntax-only, disclosed as the
        # heap limit (partial extraction), instead of an unavailable language
        res = run({"semantic": False, "semantic_memory_limit_reached": True})
    return res


def probe():
    """Engine status of C#: full when the trusted helper resolves analyzer-relative (its build
    identity is checked by the image preflight, like every compiled helper)."""
    from analyzer.helper_resolution import HELPER_SPECS, resolve_helper
    from core.language_engine_status import (
        AVAILABILITY_AVAILABLE, AVAILABILITY_UNAVAILABLE, FIDELITY_FULL, FIDELITY_UNAVAILABLE, EngineStatus,
    )

    res = resolve_helper(HELPER_SPECS[HELPER_KEY], None)
    if res.available and res.path is not None:
        return EngineStatus(configured_engine="roslyn", engine_used="roslyn", engine_kind="external",
                            availability=AVAILABILITY_AVAILABLE, fidelity=FIDELITY_FULL, degraded=False,
                            reason=f"pviz-csharp-extract (Roslyn) resolved: {res.path}")
    return EngineStatus(configured_engine="roslyn", engine_used="none", engine_kind="external",
                        availability=AVAILABILITY_UNAVAILABLE, fidelity=FIDELITY_UNAVAILABLE, degraded=True,
                        reason=f"pviz-csharp-extract unavailable: {res.reason}",
                        affected_capabilities=("csharp_nodes", "csharp_edges", "csharp_call_graph"))
