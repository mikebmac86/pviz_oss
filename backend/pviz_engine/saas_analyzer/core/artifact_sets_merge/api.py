# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional
import shutil
from .scc import inject_scc_fields_from_edges
from .config import LANGUAGE_SPECS, LanguageSpec
from typing import Tuple

BASE_LANGUAGE_SPECS = LANGUAGE_SPECS  # fork patch 0042: the seven original languages


def registered_language_specs(artifacts_root) -> Tuple[LanguageSpec, ...]:
    """Fork patch 0042: merge specs of the registered bucket languages
    (analyzer/bucket_languages.py) whose bucket wrote an artifact set under
    `artifacts_root` (nodefacts.json present). Appended after the original specs by
    publish_canonical_from_sets, so a run without such a set merges exactly as before."""
    from analyzer.bucket_languages import registered

    out = []
    for b in registered():
        if (Path(artifacts_root) / b.artifact_dir / "nodefacts.json").is_file():
            out.append(LanguageSpec(
                lang=b.bucket,
                key=b.bucket,
                fallback_dir=b.artifact_dir,
                nodefacts_candidates=("nodefacts.json",),
                edges_candidates=("edges.json",),
                folder_index_candidates=(b.folder_index_name,),
            ))
    return tuple(out)
from .crosstalk import generate_crosstalk_edges
from .discovery import discover_language_inputs, resolve_optional_dir
from .edges import dedupe_edges, merge_edges_by_language
from .folder_index import merge_folder_indexes
from .io import load_discovered_inputs
from .meta import compute_typescript_metadata_stats, first_mapping
from .metrics import compute_code_metrics_summary_from_folder_index
from .nodes import merge_nodes_by_language
from .normalize import as_edges_list, as_nodes_map
from .publish import (
    build_counts_report,
    build_edges_payload,
    build_inputs_report,
    build_nodefacts_payload,
    publish_artifacts,
)


def publish_canonical_from_sets(
    *,
    artifacts_root: Path,
    python_set_dir: Path,
    ts_set_dir: Path,
    go_set_dir: Optional[Path] = None,
    java_set_dir: Optional[Path] = None,
    kotlin_set_dir: Optional[Path] = None,
    rust_set_dir: Optional[Path] = None,
    ruby_set_dir: Optional[Path] = None,
    out_dir: Optional[Path] = None,
    merge_folder_indexes_fn: Optional[Any] = None,
    persist_folder_index: bool = False,
    persist_reachable: bool = True,
) -> Dict[str, Any]:
    artifacts_root = artifacts_root.resolve()
    out_dir = (out_dir or artifacts_root).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    set_dirs: Dict[str, Optional[Path]] = {
        "python": python_set_dir.resolve(),
        "ts": ts_set_dir.resolve(),
        "go": resolve_optional_dir(go_set_dir),
        "java": resolve_optional_dir(java_set_dir),
        "kotlin": resolve_optional_dir(kotlin_set_dir),
        "rust": resolve_optional_dir(rust_set_dir),
        "ruby": resolve_optional_dir(ruby_set_dir),
    }
    # Fork patch 0042: the registered bucket languages that wrote an artifact set this run
    # (analyzer/bucket_languages.py) join every per-language step below; without one,
    # LANGUAGE_SPECS = the seven original languages, exactly as before.
    reg_specs = registered_language_specs(artifacts_root)
    for _spec in reg_specs:
        set_dirs[_spec.lang] = (artifacts_root / _spec.fallback_dir).resolve()
    LANGUAGE_SPECS = BASE_LANGUAGE_SPECS + reg_specs

    discovered = discover_language_inputs(
        artifacts_root=artifacts_root,
        set_dirs=set_dirs,
        specs=LANGUAGE_SPECS,
    )
    loaded, load_errors = load_discovered_inputs(discovered)

    nodefacts_by_lang: Dict[str, Any] = {
        spec.lang: loaded.get(spec.lang, {}).get("nodefacts")
        for spec in LANGUAGE_SPECS
    }
    edges_payloads_by_lang: Dict[str, Any] = {
        spec.lang: loaded.get(spec.lang, {}).get("edges")
        for spec in LANGUAGE_SPECS
    }
    folder_indexes_by_lang: Dict[str, Any] = {
        spec.lang: loaded.get(spec.lang, {}).get("folder_index")
        for spec in LANGUAGE_SPECS
    }
    reachable_by_lang: Dict[str, Any] = {
        spec.lang: loaded.get(spec.lang, {}).get("reachable")
        for spec in LANGUAGE_SPECS
    }

    nodes_by_lang: Dict[str, Dict[str, Dict[str, Any]]] = {
        spec.lang: as_nodes_map(nodefacts_by_lang.get(spec.lang))
        for spec in LANGUAGE_SPECS
    }
    edges_by_lang: Dict[str, list[dict[str, Any]]] = {
        spec.lang: as_edges_list(edges_payloads_by_lang.get(spec.lang))
        for spec in LANGUAGE_SPECS
    }

    merged_nodes = merge_nodes_by_language(nodes_by_lang, LANGUAGE_SPECS)
    merged_edges = merge_edges_by_language(edges_by_lang, LANGUAGE_SPECS)

    # REMEDIATION_PLAN Phase 7 (decisions 1 and 2): the key joins of the old cross-talk rule (a Python file and
    # a TypeScript file naming the same environment variable or the same HTTP route) are no longer edges of the
    # module graph. Two readers of one setting do not depend on each other (bundle `shared_configuration`), and
    # a client call and its route are joined by the framework cross-runtime engine (`framework.cross_runtime`),
    # which proves the client and knows the direction. The joins are still counted in `crosstalk_stats`.
    _retired_joins, crosstalk_stats = generate_crosstalk_edges(nodes_by_lang=nodes_by_lang)
    crosstalk_stats["joins_not_in_graph"] = len(_retired_joins)
    crosstalk_stats["edges_created"] = 0
    crosstalk_edges: list[dict[str, Any]] = []

    canonical_scc_meta = inject_scc_fields_from_edges(
        merged_nodes,
        merged_edges,
        include_runtime=True,
    )

    merged_fi = merge_folder_indexes(
        folder_indexes_by_lang=folder_indexes_by_lang,
        merge_folder_indexes_fn=merge_folder_indexes_fn,
        specs=LANGUAGE_SPECS,
    )

    metrics_summary = None
    if isinstance(merged_fi, dict):
        try:
            ms = compute_code_metrics_summary_from_folder_index(merged_fi)
            metrics_summary = ms if isinstance(ms, dict) else None
        except Exception:
            metrics_summary = None

    ts_meta_stats = compute_typescript_metadata_stats(merged_nodes)
    merged_reach = first_mapping(reachable_by_lang.get(spec.lang) for spec in LANGUAGE_SPECS)

    sources_meta = {
        spec.lang: bool(nodefacts_by_lang.get(spec.lang) is not None)
        for spec in LANGUAGE_SPECS
    }
    sources_meta["ts"] = sources_meta.pop("ts", False)

    nf_payload = build_nodefacts_payload(
        merged_nodes=merged_nodes,
        nodefacts_by_lang=nodefacts_by_lang,
        sources_meta=sources_meta,
        metrics_summary=metrics_summary,
        ts_meta_stats=ts_meta_stats,
        canonical_scc_meta=canonical_scc_meta,
    )
    edges_payload = build_edges_payload(
        merged_edges=merged_edges,
        crosstalk_edges=crosstalk_edges,
    )

    published = publish_artifacts(
        out_dir=out_dir,
        nf_payload=nf_payload,
        edges_payload=edges_payload,
        merged_fi=merged_fi,
        merged_reach=merged_reach,
        persist_folder_index=persist_folder_index,
        persist_reachable=persist_reachable,
    )

    # After publish_artifacts call, add:
    ruby_sd = set_dirs.get("ruby")
    if ruby_sd and Path(ruby_sd).exists():
        src = Path(ruby_sd) / "ruby_analysis_indexes.json"
        if src.exists():
            try:
                shutil.copy2(src, out_dir / "ruby_analysis_indexes.json")
            except Exception:
                pass

    inputs = build_inputs_report(discovered=discovered, specs=LANGUAGE_SPECS)
    counts = build_counts_report(
        nodes_by_lang=nodes_by_lang,
        edges_by_lang=edges_by_lang,
        merged_nodes=merged_nodes,
        merged_edges=merged_edges,
        crosstalk_edges=crosstalk_edges,
        merged_fi=merged_fi,
        merged_reach=merged_reach,
        metrics_summary=metrics_summary,
        specs=LANGUAGE_SPECS,
    )

    return {
        "out_dir": str(out_dir),
        "python_set_dir": str(set_dirs["python"]),
        "ts_set_dir": str(set_dirs["ts"]),
        "go_set_dir": str(set_dirs["go"]) if set_dirs["go"] else None,
        "java_set_dir": str(set_dirs["java"]) if set_dirs["java"] else None,
        "kotlin_set_dir": str(set_dirs["kotlin"]) if set_dirs["kotlin"] else None,
        "rust_set_dir": str(set_dirs["rust"]) if set_dirs["rust"] else None,
        "ruby_set_dir": str(set_dirs["ruby"]) if set_dirs["ruby"] else None,
        **({"registered_set_dirs": {s.lang: str(set_dirs[s.lang]) for s in reg_specs}} if reg_specs else {}),
        "options": {
            "persist_folder_index": bool(persist_folder_index),
            "persist_reachable": bool(persist_reachable),
        },
        "inputs": inputs,
        "load_errors": load_errors,
        "counts": counts,
        "metrics_summary": metrics_summary,
        "crosstalk_stats": crosstalk_stats,
        "typescript_metadata": ts_meta_stats,
        "published": published,
    }