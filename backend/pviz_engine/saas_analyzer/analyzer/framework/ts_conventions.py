# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_conventions.py
"""
TS/JS pass-F04 adapters (campaign PVIZ-FRAMEWORK-20261020): file-convention
routes (FW-19, analyzer/framework/file_routes.py), the component model
(FW-21, analyzer/framework/components.py) and the SFC ingestion report
(FW-20, analyzer/ts/sfc.py). Fed by the TS run's own already-extracted
facts (`f04_inputs`); output is the stage's `_declarative` channel
(registrations / relations / declarations / diagnostics).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from analyzer_store import framework_facts as ff

LANG = "typescript_javascript"
MAX_DEGRADED_ROWS = 50


def ts_conventions(
    *,
    detection: Any,
    scan_root: Path,
    f04: Mapping[str, Any],
    call_sites_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    raw_imports_by_file: Mapping[str, Sequence[Any]],
    graph_inputs: Mapping[str, Any],
    decorator_facts_by_file: Optional[Mapping[str, Any]] = None,
    **_unused: Any,
) -> Dict[str, List[Dict[str, Any]]]:
    from analyzer.framework.components import component_facts
    from analyzer.framework.file_routes import file_route_facts
    from analyzer.framework.ts_values import TsValueResolver

    root = Path(scan_root)

    def read_text(rel: str) -> Optional[str]:
        p = (root / rel)
        try:
            p.resolve().relative_to(root.resolve())
            return p.read_text(encoding="utf-8", errors="replace") if p.is_file() else None
        except Exception as _exc:
            swallowed("analyzer/framework/ts_conventions:read_text", _exc)
            return None

    sfc_facts = f04.get("sfc_facts_by_file") or {}
    files = list(f04.get("files") or ())
    resolver = TsValueResolver(graph_inputs=graph_inputs, raw_imports_by_file=raw_imports_by_file,
                               sfc_files=sorted(sfc_facts),
                               module_globals_by_file=f04.get("module_globals_by_file") or {})
    out: Dict[str, List[Dict[str, Any]]] = {}
    routes = file_route_facts(
        detection=detection, resolver=resolver, files=files, sfc_ids=set(sfc_facts),
        default_exports_by_file=f04.get("default_exports_by_file") or {},
        cjs_exports_by_file=f04.get("cjs_exports_by_file") or {},
        export_evidence_by_file=graph_inputs.get("export_evidence_by_file") or {},
        call_sites_by_file=call_sites_by_file, raw_imports_by_file=raw_imports_by_file, read_text=read_text)
    comps = component_facts(
        detection=detection, resolver=resolver, files=files,
        jsx_elements_by_file=f04.get("jsx_elements_by_file") or {},
        templates_by_file=f04.get("templates_by_file") or {},
        decorator_templates_by_file=f04.get("decorator_templates_by_file") or {},
        sfc_facts_by_file=sfc_facts,
        default_exports_by_file=f04.get("default_exports_by_file") or {},
        decorator_facts_by_file=decorator_facts_by_file or {},
        call_sites_by_file=call_sites_by_file,
        class_records_by_file=graph_inputs.get("class_records_by_file") or {},
        read_text=read_text)
    for part in (routes, comps):
        for k, v in part.items():
            out.setdefault(k, []).extend(v)
    # FW-20: SFC degradation (grammar unavailable) is reported, never hidden
    report = f04.get("sfc_report") or {}
    for i, rel in enumerate(sorted(report.get("degraded_files") or ())):
        if i >= MAX_DEGRADED_ROWS:
            break
        kind = Path(rel).suffix.lstrip(".")
        out.setdefault("diagnostics", []).append({
            "framework": {"vue": "vue", "svelte": "svelte", "astro": "astro"}.get(kind, kind),
            "language": LANG, "kind": "SFC_INGESTION", "status": ff.UNRESOLVED,
            "reason": "sfc_grammar_unavailable", "site": {"file": rel}, "raw": rel, "rule": "sfc.ingestion",
        })
    return out
