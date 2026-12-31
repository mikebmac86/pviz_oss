# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/ts/run.py
from __future__ import annotations

import dataclasses
from pathlib import Path
from typing import Dict, List, Optional, Sequence
import time

from analyzer.degree_counts import apply_degree_fields, count_importers

from .config import TSAnalyzerCfg
from .discover import discover_files
from .extract_imports import extract_export_evidence, extract_imports_and_crosstalk
from .extract_imports import extract_crosstalk_candidates_ts_v1, extract_imports  # fork patch 0035
from .model import RawImport, ResolvedImport
from .parser_runtime import TSRuntime
from .resolve_imports import resolve_specifier_to_file
from .build_artifacts import FileFacts, build_edges, build_semantic_edges, build_folder_index, build_nodefacts
from .write_artifacts import write_json
from .symbols_js import extract_js_symbols
from .extract_calls import collect_declared_member_names, extract_call_evidence
from .extract_decorators import extract_decorator_facts

from .canonical_web import canon_web_file_id, is_repo_relative, strip_query_and_hash
from .tsconfig_paths import (
    TSPathMap,
    load_effective_repo_tsconfig_paths,
    get_pathmap_for_file,
)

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
    print(f"[TS] {name} {parts}".rstrip())


def _count_ts_js_metrics(text: str) -> Dict[str, object]:
    """
    Approximate line metrics for TypeScript / JavaScript.

    Definitions
    -----------
    loc:
        Physical line count, including blank lines.

    sloc:
        Lines containing executable/code text after stripping comments.

    comment_lines:
        Comment-only physical lines. Inline comments on code lines are not
        counted as separate comment lines.

    blank_lines:
        Physical blank/whitespace-only lines.

    comment_pct:
        comment_lines / loc.

    Notes
    -----
    This is intentionally a lightweight scanner, not a full JS/TS lexer. It
    handles // comments and /* ... */ block comments, including multi-line
    block comments. It may misclassify comment markers inside string or regex
    literals, but is stable and fast for large repository metrics.
    """
    loc = 0
    sloc = 0
    comment_lines = 0
    blank_lines = 0
    in_block = False

    for raw in text.splitlines():
        loc += 1

        if not raw.strip():
            blank_lines += 1
            continue

        i = 0
        n = len(raw)
        code_chars: List[str] = []
        saw_comment = False

        while i < n:
            if in_block:
                saw_comment = True
                end = raw.find("*/", i)
                if end == -1:
                    i = n
                    break

                in_block = False
                i = end + 2
                continue

            idx_line = raw.find("//", i)
            idx_block = raw.find("/*", i)

            next_idx = None
            kind = None

            if idx_line != -1 and (idx_block == -1 or idx_line < idx_block):
                next_idx = idx_line
                kind = "line"
            elif idx_block != -1:
                next_idx = idx_block
                kind = "block"

            if next_idx is None:
                code_chars.append(raw[i:])
                break

            if next_idx > i:
                code_chars.append(raw[i:next_idx])

            saw_comment = True

            if kind == "line":
                i = n
                break

            in_block = True
            i = next_idx + 2

        has_code = bool("".join(code_chars).strip())

        if has_code:
            sloc += 1
        elif saw_comment:
            comment_lines += 1

    comment_pct = (comment_lines / loc) if loc else None

    return {
        "loc": loc,
        "sloc": sloc,
        "comment_lines": comment_lines,
        "blank_lines": blank_lines,
        "comment_pct": comment_pct,
    }


def _filefacts_kwargs_with_metrics(
    *,
    rel_posix: str,
    loc: int,
    sloc: int,
    comment_lines: int,
    blank_lines: int,
    comment_pct: Optional[float],
    parse_status: str,
    imports: List[str],
    exports: List[str],
    functions: List[str],
    classes: List[str],
    globals: List[str],
    facts: Dict[str, object],
    crosstalk_candidates_ts_v1: List[object],
) -> Dict[str, object]:
    """
    Build FileFacts kwargs including the normalized metrics.

    Important:
      imports must remain the raw syntax import specs extracted from
      extract_imports(). Do not replace this list with resolved targets.
      build_artifacts.py receives resolved_by_src separately and derives:
        - imports
        - imports_all_raw
        - imports_unresolved
    """
    return {
        "rel_posix": rel_posix,
        "loc": loc,
        "sloc": sloc,
        "comment_lines": comment_lines,
        "blank_lines": blank_lines,
        "comment_pct": comment_pct,
        "parse_status": parse_status,
        "imports": imports,
        "exports": exports,
        "functions": functions,
        "classes": classes,
        "globals": globals,
        "facts": facts,
        "crosstalk_candidates_ts_v1": crosstalk_candidates_ts_v1,
    }


def _same_pathmap(a: TSPathMap, b: TSPathMap) -> bool:
    """
    Compare effective TS path maps.

    TSPathMap no longer exposes raw base_url. Use paths_base_dir and
    uses_legacy_base_url instead.
    """
    return (
        a.tsconfig_rel_dir == b.tsconfig_rel_dir
        and a.paths_base_dir == b.paths_base_dir
        and a.paths == b.paths
        and a.uses_legacy_base_url == b.uses_legacy_base_url
    )


def _safe_resolve_spec(
    *,
    repo_root: Path,
    src: str,
    spec: str,
    cfg: TSAnalyzerCfg,
    file_pathmaps: Sequence[TSPathMap] | None,
) -> str | None:
    """
    Safe wrapper around resolve_specifier_to_file().

    Resolution should never crash artifact generation because of pathological
    import strings. This is defensive only; import extraction should still stay
    syntax-strict upstream.
    """
    spec_clean = strip_query_and_hash((spec or "").strip())
    if not spec_clean:
        return None

    # Do not probe absurd literal strings as paths.
    if len(spec_clean.encode("utf-8", errors="ignore")) > 512:
        return None

    # Skip schemes / virtual package prefixes that should not hit disk.
    if spec_clean.startswith((
        "data:",
        "http:",
        "https:",
        "node:",
        "file:",
        "npm:",
        "bun:",
        "deno:",
        "virtual:",
        "#",
    )):
        return None

    try:
        return resolve_specifier_to_file(
            repo_root=repo_root,
            src_rel_posix=src,
            spec=spec_clean,
            treat_slash_root_as_repo_root=cfg.treat_slash_root_as_repo_root,
            pathmaps=file_pathmaps if file_pathmaps else None,
            pathmap=None,
        )
    except OSError as e:
        # Common on pathological path probes: filename too long.
        if getattr(e, "errno", None) == 36:
            return None
        raise


def _summarize_resolved_imports(
    *,
    file_facts: List[FileFacts],
    resolved_by_src: Dict[str, List[ResolvedImport]],
    unresolved_after: int,
) -> None:
    """
    Non-mutating replacement for the old imports_updated_in_facts block.

    The old behavior overwrote FileFacts.imports with a mixed list of:
      - resolved dst_node_id
      - unresolved original spec

    That polluted imports_all_raw downstream. This function only logs summary
    counts and leaves ff.imports untouched.
    """
    files_with_resolved_imports = 0
    total_resolved_imports = 0

    for ff in file_facts:
        resolved_imports = resolved_by_src.get(ff.rel_posix, [])
        resolved_count = sum(1 for ri in resolved_imports if ri.dst_node_id)
        if resolved_count:
            files_with_resolved_imports += 1
            total_resolved_imports += resolved_count

    log_event(
        "TS:imports_resolved_summary",
        files_with_resolved_imports=files_with_resolved_imports,
        total_imports_resolved=total_resolved_imports,
        total_imports_unresolved=unresolved_after,
    )


def analyze_repo(*, repo_root: Path, artifact_dir: Path, cfg: TSAnalyzerCfg) -> None:
    t_all = time.perf_counter()

    repo_root = repo_root.resolve()
    artifact_dir = artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    log_event("TS:analyze_repo_begin", repo_root=str(repo_root), artifact_dir=str(artifact_dir))

    t0 = time.perf_counter()
    pm_root = load_effective_repo_tsconfig_paths(repo_root)
    log_event("TS:tsconfig_root_loaded", ok=(pm_root is not None), ms=int((time.perf_counter() - t0) * 1000))

    discovered = discover_files(
        repo_root=repo_root,
        include_globs=cfg.include_globs,
        exclude_globs=cfg.exclude_globs,
    )
    log_event("TS:discover_done", files=len(discovered))

    if cfg.skip_d_ts:
        before = len(discovered)
        discovered = [d for d in discovered if not d.rel_posix.endswith((".d.ts", ".d.mts", ".d.cts"))]
        log_event("TS:skip_d_ts_applied", before=before, after=len(discovered))

    runtime = TSRuntime()

    file_facts: List[FileFacts] = []
    raw_imports_by_file: Dict[str, List[RawImport]] = {}

    total_bytes = 0
    parsed_ok = 0
    parsed_err = 0
    skipped_large = 0

    total_loc = 0
    total_sloc = 0
    total_comment_lines = 0
    total_blank_lines = 0

    for d in discovered:
        src_id = canon_web_file_id(d.rel_posix, repo_root)

        t_parse = time.perf_counter()
        try:
            data = d.abs_path.read_bytes()
            size_bytes = len(data)
            total_bytes += size_bytes

            if cfg.max_bytes_per_file and size_bytes > cfg.max_bytes_per_file:
                skipped_large += 1
                file_facts.append(
                    FileFacts(
                        **_filefacts_kwargs_with_metrics(
                            rel_posix=src_id,
                            loc=0,
                            sloc=0,
                            comment_lines=0,
                            blank_lines=0,
                            comment_pct=None,
                            parse_status="skipped_too_large",
                            imports=[],
                            exports=[],
                            functions=[],
                            classes=[],
                            globals=[],
                            facts={"facts": {"size_bytes": size_bytes}},
                            crosstalk_candidates_ts_v1=[],
                        )
                    )
                )
                raw_imports_by_file[src_id] = []
                continue

            tree = runtime.parse(rel_path=src_id, source_bytes=data)

            ris, cands = extract_imports_and_crosstalk(tree=tree, source=data)
            raw_imports_by_file[src_id] = ris

            syms = extract_js_symbols(tree=tree, source=data)

            text = data.decode("utf-8", errors="replace")
            metrics = _count_ts_js_metrics(text)

            loc = int(metrics["loc"] or 0)
            sloc = int(metrics["sloc"] or 0)
            comment_lines = int(metrics["comment_lines"] or 0)
            blank_lines = int(metrics["blank_lines"] or 0)
            comment_pct = metrics["comment_pct"]
            comment_pct_f = float(comment_pct) if comment_pct is not None else None

            total_loc += loc
            total_sloc += sloc
            total_comment_lines += comment_lines
            total_blank_lines += blank_lines

            # Keep this as raw syntax imports only.
            imports_specs = [r.spec for r in ris]

            syms_facts = dict(getattr(syms, "facts", {}) or {})
            syms_facts["size_bytes"] = size_bytes
            syms_facts["loc"] = loc
            syms_facts["sloc"] = sloc
            syms_facts["comment_lines"] = comment_lines
            syms_facts["blank_lines"] = blank_lines
            syms_facts["comment_pct"] = comment_pct_f

            parsed_ok += 1
            file_facts.append(
                FileFacts(
                    **_filefacts_kwargs_with_metrics(
                        rel_posix=src_id,
                        loc=loc,
                        sloc=sloc,
                        comment_lines=comment_lines,
                        blank_lines=blank_lines,
                        comment_pct=comment_pct_f,
                        parse_status="ok",
                        imports=imports_specs,
                        exports=syms.exports,
                        functions=syms.functions,
                        classes=syms.classes,
                        globals=syms.globals,
                        facts={"facts": syms_facts},
                        crosstalk_candidates_ts_v1=cands or [],
                    )
                )
            )

        except Exception as e:
            print("TS PARSE ERROR:", src_id, type(e).__name__, repr(e))
            parsed_err += 1
            file_facts.append(
                FileFacts(
                    **_filefacts_kwargs_with_metrics(
                        rel_posix=src_id,
                        loc=0,
                        sloc=0,
                        comment_lines=0,
                        blank_lines=0,
                        comment_pct=None,
                        parse_status="parse_error",
                        imports=[],
                        exports=[],
                        functions=[],
                        classes=[],
                        globals=[],
                        facts={
                            "facts": {
                                "error": repr(e),
                            }
                        },
                        crosstalk_candidates_ts_v1=[],
                    )
                )
            )
            raw_imports_by_file[src_id] = []

    comment_pct_total = (total_comment_lines / total_loc) if total_loc else None

    log_event(
        "TS:parse_summary",
        discovered=len(discovered),
        facts=len(file_facts),
        parsed_ok=parsed_ok,
        parsed_err=parsed_err,
        skipped_large=skipped_large,
        total_bytes=total_bytes,
        total_loc=total_loc,
        total_sloc=total_sloc,
        total_comment_lines=total_comment_lines,
        total_blank_lines=total_blank_lines,
        comment_pct=comment_pct_total,
    )

    resolved_all: List[ResolvedImport] = []
    resolved_by_src: Dict[str, List[ResolvedImport]] = {}

    pm_near_cache: Dict[str, Optional[TSPathMap]] = {}

    def _pathmaps_for_src(src: str) -> Sequence[TSPathMap]:
        out: List[TSPathMap] = []
        if pm_root is not None:
            out.append(pm_root)

        if src not in pm_near_cache:
            pm_near_cache[src] = get_pathmap_for_file(repo_root=repo_root, src_file_rel_posix=src)

        pm_near = pm_near_cache[src]
        if pm_near is None:
            return out

        if not out:
            out.append(pm_near)
            return out

        if not _same_pathmap(pm_near, out[0]):
            out.append(pm_near)

        return out

    t_resolve = time.perf_counter()
    for ff in file_facts:
        src = ff.rel_posix
        ris = raw_imports_by_file.get(src, [])
        file_pathmaps = _pathmaps_for_src(src)

        for r in ris:
            dst = _safe_resolve_spec(
                repo_root=repo_root,
                src=src,
                spec=r.spec,
                cfg=cfg,
                file_pathmaps=file_pathmaps,
            )

            if dst and not is_repo_relative(dst):
                dst = None

            ri = ResolvedImport(
                src_node_id=src,
                spec=r.spec,
                kind=r.kind,
                symbols=r.symbols,
                dst_node_id=dst,
                unresolved=(dst is None),
                loc=r.loc,
                bindings=r.bindings,
                type_only=bool(getattr(r, "type_only", False)),
            )
            resolved_all.append(ri)
            resolved_by_src.setdefault(src, []).append(ri)

    unresolved_before = sum(1 for ri in resolved_all if ri.unresolved)
    total_before = len(resolved_all)

    if getattr(cfg, "dedup_edges", True):
        seen: Dict[tuple, int] = {}
        deduped: List[ResolvedImport] = []
        for ri in resolved_all:
            spec_key = strip_query_and_hash((ri.spec or "").strip())
            if len(spec_key) > 1024:
                spec_key = spec_key[:1024]
            key = (ri.src_node_id, ri.dst_node_id or "", ri.kind, spec_key)
            if key in seen:
                # Type-only holds for the collapsed import only when every statement is type-only.
                pos = seen[key]
                if deduped[pos].type_only and not ri.type_only:
                    deduped[pos] = dataclasses.replace(deduped[pos], type_only=False)
                continue
            seen[key] = len(deduped)
            deduped.append(ri)
        resolved_all = deduped

        rebuilt: Dict[str, List[ResolvedImport]] = {}
        for ri in resolved_all:
            rebuilt.setdefault(ri.src_node_id, []).append(ri)
        resolved_by_src = rebuilt

    unresolved_after = sum(1 for ri in resolved_all if ri.unresolved)
    log_event(
        "TS:resolve_summary",
        ms=int((time.perf_counter() - t_resolve) * 1000),
        resolved_total_before=total_before,
        unresolved_before=unresolved_before,
        resolved_total_after=len(resolved_all),
        unresolved_after=unresolved_after,
        dedup=(getattr(cfg, "dedup_edges", True)),
    )

    _summarize_resolved_imports(
        file_facts=file_facts,
        resolved_by_src=resolved_by_src,
        unresolved_after=unresolved_after,
    )

    referenced: set[str] = set()
    for ri in resolved_all:
        if ri.src_node_id:
            referenced.add(ri.src_node_id)
        if ri.dst_node_id:
            referenced.add(ri.dst_node_id)

    t_art = time.perf_counter()
    nodefacts = build_nodefacts(
        files=file_facts,
        repo_root=repo_root,
        extra_node_ids=sorted(referenced),
        resolved_by_src=resolved_by_src,
    )
    edges = build_edges(resolved=resolved_all, repo_root=repo_root)
    semantic_edges = build_semantic_edges(files=file_facts, resolved=resolved_all, repo_root=repo_root)
    edges["edges"].extend(semantic_edges.get("edges") or [])
    folder_index = build_folder_index(files=file_facts, resolved_by_src=resolved_by_src, repo_root=repo_root)

    enrich_nodefacts_with_degrees(nodefacts, edges)

    write_json(artifact_dir / cfg.nodefacts_name, nodefacts)
    write_json(artifact_dir / cfg.edges_name, edges)
    write_json(artifact_dir / cfg.folder_index_name, folder_index)

    log_event(
        "TS:artifacts_written",
        ms=int((time.perf_counter() - t_art) * 1000),
        nodefacts=str(artifact_dir / cfg.nodefacts_name),
        edges=str(artifact_dir / cfg.edges_name),
        folder_index=str(artifact_dir / cfg.folder_index_name),
        nodes=(len(nodefacts.get("nodes", [])) if isinstance(nodefacts, dict) else None),
        edges_n=(len(edges.get("edges", [])) if isinstance(edges, dict) else None),
    )

    log_event("TS:analyze_repo_end", total_ms=int((time.perf_counter() - t_all) * 1000))


def enrich_nodefacts_with_degrees(nodefacts, edges):
    """
    Enrich nodefacts with degree metrics computed from edges.
    Modifies nodefacts in-place.

    dependencies_count:
        How many files this file imports.

    importers_count:
        How many files import this file.
    """
    nodes = nodefacts.get("nodes", {})
    edge_list = edges.get("edges", [])

    importers_count = count_importers(e["dst"] for e in edge_list if isinstance(e, dict) and e.get("dst"))

    for node_id, node in nodes.items():
        apply_degree_fields(node, node_id, node.get("imports", []), importers_count)


def analyze_files_ts(
    *,
    repo_root: Path,
    artifact_dir: Path,
    cfg: TSAnalyzerCfg,
    files: Sequence[Path],
    consume_producer_receivers: bool = True,
    sfc_candidates: Optional[Sequence[Path]] = None,
) -> Dict[str, object]:
    """
    Bucket/file-list entrypoint.

    FW-20 (campaign PVIZ-FRAMEWORK-20261020, pass F04): `.vue` / `.svelte` /
    `.astro` files join the run when their framework is detected for their
    npm manifest scope (analyzer/ts/sfc.py). `sfc_candidates` are the
    discovery manifest's SFC rows; None searches `repo_root`.
    """
    t_all = time.perf_counter()

    repo_root = repo_root.resolve()
    artifact_dir = artifact_dir.resolve()
    artifact_dir.mkdir(parents=True, exist_ok=True)

    log_event("TS:analyze_files_begin", repo_root=str(repo_root), artifact_dir=str(artifact_dir), files_in=len(files))

    t0 = time.perf_counter()
    pm_root = load_effective_repo_tsconfig_paths(repo_root)
    log_event("TS:tsconfig_root_loaded", ok=(pm_root is not None), ms=int((time.perf_counter() - t0) * 1000))

    rel_posix_list: List[str] = []
    outside = 0
    missing = 0
    for p in files:
        try:
            ap = p.resolve()
        except Exception:
            continue
        if not ap.exists() or not ap.is_file():
            missing += 1
            continue
        try:
            rel = ap.relative_to(repo_root).as_posix()
        except Exception:
            outside += 1
            continue
        rel_posix_list.append(rel)

    if cfg.skip_d_ts:
        before = len(rel_posix_list)
        rel_posix_list = [r for r in rel_posix_list if not r.endswith((".d.ts", ".d.mts", ".d.cts"))]
        log_event("TS:skip_d_ts_applied", before=before, after=len(rel_posix_list))

    log_event("TS:files_normalized", files_used=len(rel_posix_list), skipped_outside=outside, skipped_missing=missing)

    # FW-20 (pass F04): detected single-file components (masked script
    # source, identity line mapping) + their template element facts.
    sfc_rel: List[str] = []
    sfc_report: Dict[str, object] = {}
    try:
        from analyzer.ts.sfc import select_sfc_files

        sfc_rel, sfc_report = select_sfc_files(repo_root, sfc_candidates)
    except Exception as e:
        log_event("TS:sfc_selection_failed", err=f"{type(e).__name__}:{str(e)[:200]}")
    if sfc_rel:
        _known = set(rel_posix_list)
        rel_posix_list.extend(r for r in sfc_rel if r not in _known)
    log_event("TS:sfc_selected", **{k: v for k, v in sfc_report.items() if k != "degraded_files"})

    runtime = TSRuntime()

    file_facts: List[FileFacts] = []
    raw_imports_by_file: Dict[str, List[RawImport]] = {}

    # Function-level call-graph evidence (PVIZ-005 PASS-9 / PVIZ-039),
    # additive alongside the existing symbol/import extraction.
    calls_by_file: Dict[str, List[Dict[str, object]]] = {}
    decls_by_file: Dict[str, List[Dict[str, object]]] = {}
    classes_by_file: Dict[str, List[str]] = {}
    producer_hints_by_file: Dict[str, List[Dict[str, object]]] = {}
    # PVIZ-071 (PASS-21): bounded local receiver-binding evidence.
    receiver_binds_by_file: Dict[str, List[Dict[str, object]]] = {}
    # Rich per-class facts (name/extends/implements), needed only for the
    # PVIZ-051 / PASS-16 method-ownership join -- `classes_by_file` above
    # (plain names) is not enough to recover supertype relations.
    class_details_by_file: Dict[str, List[Dict[str, object]]] = {}
    # PVIZ-048/064 (PASS-34): per-class `extends` syntax + member names
    # (with static-ness) from the same extract_calls.py walk, consumed only
    # by the TS/JS call-graph resolver's inheritance-chain lookup.
    class_records_by_file: Dict[str, List[Dict[str, object]]] = {}
    # PVIZ-066 (PASS-52): owner-qualified class-field decorator evidence,
    # consumed only by the method-ownership artifact's `field_metadata`.
    field_decorators_by_file: Dict[str, List[Dict[str, object]]] = {}
    # PVIZ-049 (PASS-64): non-callable local bindings (lexical shadowing)
    # and PVIZ-117 (PASS-64): each module's own default/local export
    # evidence, both consumed only by the TS/JS call-graph resolver.
    lexical_bindings_by_file: Dict[str, List[Dict[str, object]]] = {}
    export_evidence_by_file: Dict[str, Dict[str, object]] = {}
    # FW-08/FW-09 (pass F02): registration-evidence call sites + string
    # constants, consumed only by the framework registration adapters.
    call_sites_by_file: Dict[str, List[Dict[str, object]]] = {}
    const_literals_by_file: Dict[str, List[Dict[str, object]]] = {}
    # Fork patch 0108 (CALLGRAPH-02): property names each file declares; consumed only by the call-graph classifier.
    declared_names_by_file: Dict[str, Dict[str, object]] = {}
    # FW-16/FW-17 + PVIZ-259 (pass F03): decorator / declared-type facts,
    # consumed by the framework declarative + DI adapter and by the call
    # graph's declared-type receiver typing.
    decorator_facts_by_file: Dict[str, Dict[str, object]] = {}
    # FW-19/FW-20/FW-21 (pass F04): JSX / tagged-template / decorator-template
    # element facts, `export default` value facts and SFC facts, consumed
    # only by the framework file-route and component adapters.
    jsx_elements_by_file: Dict[str, List[Dict[str, object]]] = {}
    templates_by_file: Dict[str, List[Dict[str, object]]] = {}
    decorator_templates_by_file: Dict[str, List[Dict[str, object]]] = {}
    default_exports_by_file: Dict[str, Dict[str, object]] = {}
    cjs_exports_by_file: Dict[str, Dict[str, object]] = {}   # `module.exports = <value>`, same record shape
    sfc_facts_by_file: Dict[str, Dict[str, object]] = {}
    sfc_ids = set(sfc_rel)

    total_bytes = 0
    parsed_ok = 0
    parsed_err = 0
    skipped_large = 0
    # Fork patch 0024 (Gate B): per-file extraction completeness. A file whose import/symbol extraction failed
    # is a whole-file failure (parse_error); a file analyzed without one of its other components (call
    # evidence, export evidence, decorator facts / templates) is a partial extraction; a file tree-sitter
    # parsed with error recovery is counted as recovered. Reported as the bucket's coverage (patch 0009).
    failed_examples: List[str] = []
    partial_files: Dict[str, List[str]] = {}
    recovered_files: List[str] = []

    def _partial(file_id: str, component: str) -> None:
        partial_files.setdefault(file_id, []).append(component)

    total_loc = 0
    total_sloc = 0
    total_comment_lines = 0
    total_blank_lines = 0

    for rel_posix in rel_posix_list:
        abs_path = repo_root / rel_posix
        src_id = canon_web_file_id(rel_posix, repo_root)

        t_parse = time.perf_counter()
        try:
            data = abs_path.read_bytes()
            size_bytes = len(data)
            total_bytes += size_bytes

            if cfg.max_bytes_per_file and size_bytes > cfg.max_bytes_per_file:
                skipped_large += 1
                file_facts.append(
                    FileFacts(
                        **_filefacts_kwargs_with_metrics(
                            rel_posix=src_id,
                            loc=0,
                            sloc=0,
                            comment_lines=0,
                            blank_lines=0,
                            comment_pct=None,
                            parse_status="skipped_too_large",
                            imports=[],
                            exports=[],
                            functions=[],
                            classes=[],
                            globals=[],
                            facts={"facts": {"size_bytes": size_bytes}},
                            crosstalk_candidates_ts_v1=[],
                        )
                    )
                )
                raw_imports_by_file[src_id] = []
                continue

            sfc_meta: Optional[Dict[str, object]] = None
            if rel_posix in sfc_ids:
                from analyzer.ts.sfc import parse_sfc, sfc_kind

                sfc = parse_sfc(str(sfc_kind(rel_posix)), data)
                if sfc is None:
                    raise RuntimeError("sfc_grammar_unavailable")
                data = sfc.masked
                sfc_meta = sfc.to_meta()
                sfc_facts_by_file[src_id] = {**sfc_meta, "elements": sfc.elements}
                tree = runtime.parse(rel_path=src_id, source_bytes=data, grammar=sfc.grammar)
            else:
                tree = runtime.parse(rel_path=src_id, source_bytes=data)
            try:
                if tree.root_node().has_error():
                    recovered_files.append(src_id)
            except Exception:
                pass

            # Fork patch 0035 (PSQ01): imports as before (a failure is the whole file's, state 4); the crosstalk
            # candidates separately, so that their failure is this file's partial extraction (patch 0024) and
            # not an empty result that cannot be told apart from "no crosstalk in this file".
            ris = extract_imports(tree=tree, source=data)
            cands = []
            if extract_crosstalk_candidates_ts_v1 is not None:
                try:
                    cands = extract_crosstalk_candidates_ts_v1(tree=tree, source=data)
                except Exception as e:
                    log_event("TS:crosstalk_extraction_failed", file=src_id, err=f"{type(e).__name__}:{str(e)[:200]}")
                    _partial(src_id, "crosstalk")
                    cands = []
            raw_imports_by_file[src_id] = ris
            try:
                export_evidence_by_file[src_id] = extract_export_evidence(tree=tree, source=data)
            except Exception as e:
                log_event("TS:export_evidence_extraction_failed", file=src_id, err=f"{type(e).__name__}:{str(e)[:200]}")
                _partial(src_id, "export_evidence")

            syms = extract_js_symbols(tree=tree, source=data)
            class_details_by_file[src_id] = list(
                (syms.facts or {}).get("classes") or ()
            )

            try:
                class_records: List[Dict[str, object]] = []
                field_decorators: List[Dict[str, object]] = []
                lexical_bindings: List[Dict[str, object]] = []
                call_sites: List[Dict[str, object]] = []
                const_literals: List[Dict[str, object]] = []
                jsx_elements: List[Dict[str, object]] = []
                templates: List[Dict[str, object]] = []
                default_export: Dict[str, object] = {}
                cjs_export: Dict[str, object] = {}
                object_members: List[Dict[str, object]] = []  # fork patch 0142
                call_evidence, decl_evidence, class_names, producer_hints, receiver_binds = extract_call_evidence(
                    tree=tree, source=data, class_records_out=class_records,
                    field_decorators_out=field_decorators,
                    lexical_bindings_out=lexical_bindings,
                    call_sites_out=call_sites,
                    const_literals_out=const_literals,
                    jsx_elements_out=jsx_elements,
                    templates_out=templates,
                    default_export_out=default_export,
                    object_members_out=object_members,
                    cjs_export_out=cjs_export,
                )
                call_sites_by_file[src_id] = call_sites
                _vars: set = set()  # fork patch 0144
                _callables: set = set()  # finding M18: member names that hold a function
                _dn, _dyn, _ci = collect_declared_member_names(tree=tree, source=data, variables_out=_vars,
                                                               callables_out=_callables)
                declared_names_by_file[src_id] = {"names": _dn, "dynamic": _dyn, "computed_idents": _ci,
                                                  "variables": sorted(_vars), "callable_names": sorted(_callables)}
                if jsx_elements:
                    jsx_elements_by_file[src_id] = jsx_elements
                if templates:
                    templates_by_file[src_id] = templates
                if default_export:
                    default_exports_by_file[src_id] = default_export
                if cjs_export:
                    cjs_exports_by_file[src_id] = cjs_export
                if b"template" in data and b"@" in data:
                    try:
                        from analyzer.ts.extract_components import decorator_templates

                        dts = decorator_templates(tree, data)
                        if dts:
                            decorator_templates_by_file[src_id] = dts
                    except Exception as e:
                        log_event("TS:decorator_templates_failed", file=src_id, err=f"{type(e).__name__}:{str(e)[:200]}")
                        _partial(src_id, "decorator_templates")
                const_literals_by_file[src_id] = const_literals
                try:
                    decorator_facts_by_file[src_id] = extract_decorator_facts(tree=tree, source=data)
                    if object_members:
                        decorator_facts_by_file[src_id]["object_members"] = object_members
                except Exception as e:
                    log_event("TS:decorator_facts_extraction_failed", file=src_id, err=f"{type(e).__name__}:{str(e)[:200]}")
                    _partial(src_id, "decorator_facts")
                class_records_by_file[src_id] = class_records
                lexical_bindings_by_file[src_id] = lexical_bindings
                field_decorators_by_file[src_id] = field_decorators
                calls_by_file[src_id] = call_evidence
                decls_by_file[src_id] = decl_evidence
                classes_by_file[src_id] = class_names
                producer_hints_by_file[src_id] = producer_hints
                receiver_binds_by_file[src_id] = receiver_binds
            except Exception as e:
                log_event("TS:call_evidence_extraction_failed", file=src_id, err=f"{type(e).__name__}:{str(e)[:200]}")
                _partial(src_id, "call_evidence")
                declared_names_by_file[src_id] = {"names": [], "dynamic": True, "failed": True}
                calls_by_file[src_id] = []
                decls_by_file[src_id] = []
                classes_by_file[src_id] = []
                producer_hints_by_file[src_id] = []
                receiver_binds_by_file[src_id] = []
                class_records_by_file[src_id] = []
                field_decorators_by_file[src_id] = []
                lexical_bindings_by_file[src_id] = []

            text = data.decode("utf-8", errors="replace")
            metrics = _count_ts_js_metrics(text)

            loc = int(metrics["loc"] or 0)
            sloc = int(metrics["sloc"] or 0)
            comment_lines = int(metrics["comment_lines"] or 0)
            blank_lines = int(metrics["blank_lines"] or 0)
            comment_pct = metrics["comment_pct"]
            comment_pct_f = float(comment_pct) if comment_pct is not None else None

            total_loc += loc
            total_sloc += sloc
            total_comment_lines += comment_lines
            total_blank_lines += blank_lines

            # Keep this as raw syntax imports only.
            imports_specs = [r.spec for r in ris]

            syms_facts = dict(getattr(syms, "facts", {}) or {})
            syms_facts["size_bytes"] = size_bytes
            syms_facts["loc"] = loc
            syms_facts["sloc"] = sloc
            syms_facts["comment_lines"] = comment_lines
            syms_facts["blank_lines"] = blank_lines
            syms_facts["comment_pct"] = comment_pct_f
            if sfc_meta is not None:
                syms_facts["sfc"] = sfc_meta

            parsed_ok += 1
            file_facts.append(
                FileFacts(
                    **_filefacts_kwargs_with_metrics(
                        rel_posix=src_id,
                        loc=loc,
                        sloc=sloc,
                        comment_lines=comment_lines,
                        blank_lines=blank_lines,
                        comment_pct=comment_pct_f,
                        parse_status="ok",
                        imports=imports_specs,
                        exports=syms.exports,
                        functions=syms.functions,
                        classes=syms.classes,
                        globals=syms.globals,
                        facts={"facts": syms_facts},
                        crosstalk_candidates_ts_v1=cands or [],
                    )
                )
            )

        except Exception as e:
            print("TS PARSE ERROR:", src_id, type(e).__name__, repr(e))
            parsed_err += 1
            partial_files.pop(src_id, None)
            if src_id in recovered_files:
                recovered_files.remove(src_id)
            if len(failed_examples) < 10:
                failed_examples.append(src_id)
            file_facts.append(
                FileFacts(
                    **_filefacts_kwargs_with_metrics(
                        rel_posix=src_id,
                        loc=0,
                        sloc=0,
                        comment_lines=0,
                        blank_lines=0,
                        comment_pct=None,
                        parse_status="parse_error",
                        imports=[],
                        exports=[],
                        functions=[],
                        classes=[],
                        globals=[],
                        facts={
                            "facts": {
                                "error": repr(e),
                            }
                        },
                        crosstalk_candidates_ts_v1=[],
                    )
                )
            )
            raw_imports_by_file[src_id] = []

    comment_pct_total = (total_comment_lines / total_loc) if total_loc else None

    log_event(
        "TS:parse_summary",
        files_used=len(rel_posix_list),
        facts=len(file_facts),
        parsed_ok=parsed_ok,
        parsed_err=parsed_err,
        skipped_large=skipped_large,
        total_bytes=total_bytes,
        total_loc=total_loc,
        total_sloc=total_sloc,
        total_comment_lines=total_comment_lines,
        total_blank_lines=total_blank_lines,
        comment_pct=comment_pct_total,
    )

    resolved_all: List[ResolvedImport] = []
    resolved_by_src: Dict[str, List[ResolvedImport]] = {}

    pm_near_cache: Dict[str, Optional[TSPathMap]] = {}

    def _pathmaps_for_src(src: str) -> Sequence[TSPathMap]:
        out: List[TSPathMap] = []
        if pm_root is not None:
            out.append(pm_root)

        if src not in pm_near_cache:
            pm_near_cache[src] = get_pathmap_for_file(repo_root=repo_root, src_file_rel_posix=src)

        pm_near = pm_near_cache[src]
        if pm_near is None:
            return out

        if not out:
            out.append(pm_near)
            return out

        if not _same_pathmap(pm_near, out[0]):
            out.append(pm_near)

        return out

    t_resolve = time.perf_counter()
    for ff in file_facts:
        src = ff.rel_posix
        ris = raw_imports_by_file.get(src, [])
        file_pathmaps = _pathmaps_for_src(src)

        for r in ris:
            dst = _safe_resolve_spec(
                repo_root=repo_root,
                src=src,
                spec=r.spec,
                cfg=cfg,
                file_pathmaps=file_pathmaps,
            )

            if dst and not is_repo_relative(dst):
                dst = None

            ri = ResolvedImport(
                src_node_id=src,
                spec=r.spec,
                kind=r.kind,
                symbols=r.symbols,
                dst_node_id=dst,
                unresolved=(dst is None),
                loc=r.loc,
                bindings=r.bindings,
                type_only=bool(getattr(r, "type_only", False)),
            )

            resolved_all.append(ri)
            resolved_by_src.setdefault(src, []).append(ri)

    unresolved_before = sum(1 for ri in resolved_all if ri.unresolved)
    total_before = len(resolved_all)

    if getattr(cfg, "dedup_edges", True):
        seen: Dict[tuple, int] = {}
        deduped: List[ResolvedImport] = []
        for ri in resolved_all:
            spec_key = strip_query_and_hash((ri.spec or "").strip())
            if len(spec_key) > 1024:
                spec_key = spec_key[:1024]
            key = (ri.src_node_id, ri.dst_node_id or "", ri.kind, spec_key)
            if key in seen:
                # PVIZ-117 (PASS-64): two statements naming one module
                # (`import A from "./m"; import { b } from "./m";`, or two
                # re-export clauses) collapse into one edge, but every
                # statement's bindings stay call-graph evidence.
                if ri.bindings:
                    pos = seen[key]
                    kept = deduped[pos]
                    merged = list(kept.bindings or [])
                    merged += [b for b in ri.bindings if b not in merged]
                    deduped[pos] = dataclasses.replace(kept, bindings=merged)
                # Type-only holds for the collapsed import only when every statement is type-only
                # (`import type { T } from "./m"; import { run } from "./m";` is a run-time dependency).
                pos = seen[key]
                if deduped[pos].type_only and not ri.type_only:
                    deduped[pos] = dataclasses.replace(deduped[pos], type_only=False)
                continue
            seen[key] = len(deduped)
            deduped.append(ri)
        resolved_all = deduped

        rebuilt: Dict[str, List[ResolvedImport]] = {}
        for ri in resolved_all:
            rebuilt.setdefault(ri.src_node_id, []).append(ri)
        resolved_by_src = rebuilt

    unresolved_after = sum(1 for ri in resolved_all if ri.unresolved)
    log_event(
        "TS:resolve_summary",
        ms=int((time.perf_counter() - t_resolve) * 1000),
        resolved_total_before=total_before,
        unresolved_before=unresolved_before,
        resolved_total_after=len(resolved_all),
        unresolved_after=unresolved_after,
        dedup=(getattr(cfg, "dedup_edges", True)),
    )

    _summarize_resolved_imports(
        file_facts=file_facts,
        resolved_by_src=resolved_by_src,
        unresolved_after=unresolved_after,
    )

    referenced: set[str] = set()
    for ri in resolved_all:
        if ri.src_node_id:
            referenced.add(ri.src_node_id)
        if ri.dst_node_id:
            referenced.add(ri.dst_node_id)

    t_art = time.perf_counter()
    nodefacts = build_nodefacts(
        files=file_facts,
        repo_root=repo_root,
        extra_node_ids=sorted(referenced),
        resolved_by_src=resolved_by_src,
    )
    edges = build_edges(resolved=resolved_all, repo_root=repo_root)
    semantic_edges = build_semantic_edges(files=file_facts, resolved=resolved_all, repo_root=repo_root)
    edges["edges"].extend(semantic_edges.get("edges") or [])
    folder_index = build_folder_index(files=file_facts, resolved_by_src=resolved_by_src, repo_root=repo_root)

    write_json(artifact_dir / cfg.nodefacts_name, nodefacts)
    write_json(artifact_dir / cfg.edges_name, edges)
    write_json(artifact_dir / cfg.folder_index_name, folder_index)

    # Function-level call graph (PVIZ-005 PASS-9 / PVIZ-039) -- additive,
    # best-effort, built from the already-extracted per-file evidence (no
    # re-parsing).
    try:
        from analyzer.ts.ts_js_call_graph import build_ts_js_call_graph, build_ts_js_producers
        from analyzer_store.call_graph_types import CALL_GRAPH_SCHEMA_VERSION

        ts_js_calls = build_ts_js_call_graph(
            calls_by_file=calls_by_file,
            decls_by_file=decls_by_file,
            classes_by_file=classes_by_file,
            resolved_imports_by_file=resolved_by_src,
            producer_hints_by_file=producer_hints_by_file,
            receiver_binds_by_file=receiver_binds_by_file,
            consume_producer_receivers=consume_producer_receivers,
            class_records_by_file=class_records_by_file,
            lexical_bindings_by_file=lexical_bindings_by_file,
            export_evidence_by_file=export_evidence_by_file,
            declared_types_by_file=decorator_facts_by_file,
            declared_names_by_file=declared_names_by_file,
            const_literals_by_file=const_literals_by_file,
        )
        # accuracy overhaul (2026-12-11): the type-checker oracle re-decides only the calls left open (off unless
        # PVIZ_TS_ORACLE=1; see analyzer/ts/ts_oracle.py)
        try:
            from analyzer.ts.ts_oracle import apply_oracle
            oracle_meta = apply_oracle(ts_js_calls, repo_root=Path(repo_root),
                                       files=set(calls_by_file) | set(decls_by_file), decls_by_file=decls_by_file)
        except Exception as _oe:  # the oracle is additive: the engine's own rows stand
            from diagnostics.logging import swallowed
            swallowed("analyzer/ts/run:type_checker_oracle", _oe)
            oracle_meta = {"enabled": True, "status": "error", "error": f"{type(_oe).__name__}: {str(_oe)[:200]}"}
        ts_js_producers = build_ts_js_producers(
            producer_hints_by_file=producer_hints_by_file,
            calls_by_file=calls_by_file,
            decls_by_file=decls_by_file,
            classes_by_file=classes_by_file,
            resolved_imports_by_file=resolved_by_src,
            class_records_by_file=class_records_by_file,
            export_evidence_by_file=export_evidence_by_file,
            lexical_bindings_by_file=lexical_bindings_by_file,
        )
        status_counts: Dict[str, int] = {}
        for c in ts_js_calls:
            status_counts[c.status] = status_counts.get(c.status, 0) + 1

        call_graph_path = artifact_dir / "call_graph_ts_js.json"
        write_json(
            call_graph_path,
            {
                "schema_version": CALL_GRAPH_SCHEMA_VERSION,
                "language": "typescript_javascript",
                "calls": [c.to_dict() for c in ts_js_calls],
                "producers": ts_js_producers,
                "meta": {
                    "call_sites_total": len(ts_js_calls),
                    "status_counts": status_counts,
                    "producers_total": len(ts_js_producers),
                    "type_checker_oracle": oracle_meta,
                },
            },
        )
        log_event(
            "TS:call_graph_built",
            call_sites=len(ts_js_calls),
            status_counts=status_counts,
            producers=len(ts_js_producers),
        )
    except Exception as e:
        log_event(
            "TS:call_graph_build_failed",
            err=f"{type(e).__name__}:{str(e)[:200]}",
        )

    # Method-owner identity join (PVIZ-051 / PASS-16) -- additive,
    # best-effort, built from the same already-extracted decls/class-detail
    # evidence as the call graph above (no re-parsing).
    try:
        from analyzer_store.method_ownership import build_ts_js_method_ownership

        from analyzer.ts.ts_js_call_graph import ts_js_parent_resolver

        ts_js_ownership = build_ts_js_method_ownership(
            decls_by_file=decls_by_file,
            class_details_by_file=class_details_by_file,
            field_decorators_by_file=field_decorators_by_file,
            # PVIZ-205 (PASS-75): identity-resolved parents.
            parent_resolver=ts_js_parent_resolver(
                calls_by_file=calls_by_file,
                decls_by_file=decls_by_file,
                classes_by_file=classes_by_file,
                resolved_imports_by_file=resolved_by_src,
                class_records_by_file=class_records_by_file,
                lexical_bindings_by_file=lexical_bindings_by_file,
                export_evidence_by_file=export_evidence_by_file,
            ),
        )
        ownership_path = artifact_dir / "method_ownership_ts_js.json"
        write_json(ownership_path, ts_js_ownership.to_dict())
        log_event(
            "TS:method_ownership_built",
            owners=ts_js_ownership.meta.get("owners"),
            methods=ts_js_ownership.meta.get("methods"),
        )
    except Exception as e:
        log_event(
            "TS:method_ownership_build_failed",
            err=f"{type(e).__name__}:{str(e)[:200]}",
        )

    # Fork patch 0030 (EL02 Gate G, TS-L1): the per-file call evidence, the resolved call graph and producers,
    # the ownership model and its inputs, the folder index and the import list have no reader after this
    # point, but stayed bound through the framework stage (the language_inputs below do not include them).
    calls_by_file = ts_js_calls = ts_js_producers = ts_js_ownership = None
    class_details_by_file = field_decorators_by_file = folder_index = resolved_all = seen = None
    module_globals_by_file = {f.rel_posix: list(f.globals or ()) for f in file_facts}
    file_facts = None

    # FW-01 (campaign PVIZ-FRAMEWORK-20261020, pass F01): framework facts
    # (detection + package.json main/bin runtime entries).
    from analyzer.framework.stage import run_language_stage

    run_language_stage(
        language="typescript_javascript", scan_root=repo_root, artifact_dir=artifact_dir,
        files=list(files) + [repo_root / r for r in sfc_rel],
        # FW-13 (pass F02): the same per-file evidence the call graph used.
        language_inputs={
            "call_sites_by_file": call_sites_by_file,
            "const_literals_by_file": const_literals_by_file,
            # FW-16/FW-17 (pass F03)
            "decorator_facts_by_file": decorator_facts_by_file,
            # FW-19/FW-20/FW-21 (pass F04)
            "f04_inputs": {
                "jsx_elements_by_file": jsx_elements_by_file,
                "templates_by_file": templates_by_file,
                "decorator_templates_by_file": decorator_templates_by_file,
                "default_exports_by_file": default_exports_by_file,
                "cjs_exports_by_file": cjs_exports_by_file,
                "sfc_facts_by_file": sfc_facts_by_file,
                "sfc_report": sfc_report,
                "files": sorted(set(rel_posix_list)),
                "module_globals_by_file": module_globals_by_file,
            },
            "raw_imports_by_file": raw_imports_by_file,
            "graph_inputs": {
                "decls_by_file": decls_by_file,
                "classes_by_file": classes_by_file,
                "resolved_imports_by_file": resolved_by_src,
                "producer_hints_by_file": producer_hints_by_file,
                "receiver_binds_by_file": receiver_binds_by_file,
                "consume_producer_receivers": consume_producer_receivers,
                "class_records_by_file": class_records_by_file,
                "lexical_bindings_by_file": lexical_bindings_by_file,
                "export_evidence_by_file": export_evidence_by_file,
            },
        },
    )

    nodes_obj = nodefacts.get("nodes") if isinstance(nodefacts, dict) else None
    edges_list = edges.get("edges") if isinstance(edges, dict) else None

    nodes_dict = nodes_obj if isinstance(nodes_obj, dict) else {}
    edges_out = edges_list if isinstance(edges_list, list) else []

    log_event(
        "TS:fragment_ready",
        nodes=len(nodes_dict),
        edges=len(edges_out),
        ms=int((time.perf_counter() - t_art) * 1000),
    )

    return {
        "nodes": nodes_dict if isinstance(nodes_dict, dict) else {},
        "edges": edges_out if isinstance(edges_out, list) else [],
        "meta": {
            "analyzer": "ts",
            "files_in": len(files),
            "files_used": len(rel_posix_list),
            "parsed_ok": parsed_ok,
            "parsed_err": parsed_err,
            "skipped_large": skipped_large,
            "total_bytes": total_bytes,
            "total_loc": total_loc,
            "total_sloc": total_sloc,
            "total_comment_lines": total_comment_lines,
            "total_blank_lines": total_blank_lines,
            "comment_pct": comment_pct_total,
            # Fork patch 0024 (Gate B): what the bundle covers of the TS/JS files analyzed this run, in the
            # coverage form of patch 0009 (files_with_warnings = partially extracted or syntax-recovered
            # files); the partial-extraction detail is for the bucket stage's degradation record.
            "coverage": {
                "files_requested": parsed_ok + parsed_err,
                "files_failed": parsed_err,
                "files_not_returned": 0,
                "files_with_warnings": len(set(partial_files) | set(recovered_files)),
                "failed_examples": list(failed_examples),
            },
            "partial_extraction": {
                "files": len(partial_files),
                "components": {c: sum(1 for cs in partial_files.values() if c in cs)
                               for c in sorted({c for cs in partial_files.values() for c in cs})},
                "examples": [f"{f} ({', '.join(cs)})" for f, cs in sorted(partial_files.items())[:10]],
                "syntax_recovered": len(recovered_files),
            },
            "artifact_dir": str(artifact_dir),
            "sfc": dict(sfc_report),
        },
    }