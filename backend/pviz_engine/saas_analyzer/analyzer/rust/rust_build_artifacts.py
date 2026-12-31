# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

"""
Rust artifact builders (FolderIndex -> NodeFacts + Edges).

UPDATED to support the expanded RustParsedFile model (traits/impls/derives/attributes/type_aliases,
unsafe/async flags, problems, loc_code, etc.) WITHOUT requiring a compiler.

Key upgrades in this revision:
  - Cache-aware symbol extraction that can consume RustParsedFile records directly
    (no re-parse; best-effort conversion to NodeFactsSymbols).
  - NodeFacts enrichment (optional, schema-safe additive keys) when cache records
    have richer fields (traits/impls/derives/attributes/type_aliases/mod_decls).
  - Edge enrichment upgraded to use the expanded model safely (derive edges,
    trait supertrait edges, impl->trait edges, and optional module declaration edges).
  - Emits nodefacts@v1.9-compatible payloads.
  - Preserves raw imports, unresolved external imports, and Rust-specific facts
    through language_facts["rust"].  - Preserves raw Rust use/import specs from FileEntry.imports_all as imports_all_raw,
    separate from resolved graph imports.

Schema constraints:
  - NodeFacts: nodefacts@v1.9 compatible (nodes dict, meta)    - scc_id / scc_size are computed from the Rust internal dependency graph
  - Edges: edges@v1 compatible (edges list of {src,dst,kind,confidence})
"""

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple
from concurrent.futures import ProcessPoolExecutor, as_completed
import time
import os
import re

from analyzer.degree_counts import apply_degree_fields, count_importers
from analyzer.scc_labels import scc_from_deps
from analyzer_store.types import FileEntry, FolderIndex, NODEFACTS_SCHEMA
from adapters.canonical import to_posix

from analyzer.rust.rust_canonical import (
    normalize_rust_use_path,
    resolve_rust_use,
)

from analyzer.rust.rust_nodefacts_symbols import NodeFactsSymbols, parse_symbols_for_nodefacts

# Diagnostics logging
try:
    from diagnostics.logging import log_event  # type: ignore
except Exception:  # pragma: no cover
    def log_event(*_a, **_k):
        return


# ---------------------------------------------------------------------------
# Utilities
# ---------------------------------------------------------------------------

def _stable_unique_strs(vals: Iterable[str]) -> Tuple[str, ...]:
    s: Set[str] = set()
    for v in vals or ():
        if not v:
            continue
        vv = str(v).strip()
        if vv:
            s.add(vv)
    return tuple(sorted(s))


def _norm_parse_status(s: str) -> str:
    """
    Normalize parse statuses into: ok | warn | error
    Keeps this tolerant because upstream sources may emit many variants.
    """
    ss = str(s or "").strip().lower()
    if not ss:
        return "ok"
    if "error" in ss or "fail" in ss or "exception" in ss or ss in {"err"}:
        return "error"
    if "warn" in ss or ss in {"partial", "degraded"}:
        return "warn"
    if ss in {"ok", "success"}:
        return "ok"
    # Unknown -> warn (safer than pretending ok)
    return "warn"


def _upgrade_parse_status(cur: str, new: str) -> str:
    """
    Promote parse status across multiple sources:

      ok > warn > error
    """
    cur_n = _norm_parse_status(cur)
    new_n = _norm_parse_status(new)
    rank = {"ok": 0, "warn": 1, "error": 2}
    return new_n if rank.get(new_n, 0) > rank.get(cur_n, 0) else cur_n


def _rust_name_from_id(node_id: str) -> str:
    s = str(node_id or "").strip()
    if not s:
        return ""
    if "/" in s:
        return s.rsplit("/", 1)[-1]
    if "::" in s:
        return s.rsplit("::", 1)[-1]
    return s


def _stub_node(node_id: str) -> Dict[str, Any]:
    nid = str(node_id or "").strip()
    return {
        "id": nid,
        "name": _rust_name_from_id(nid) or nid,
        "language": "rust",
        "lang": "rust",
        "imports": (),
        "imports_all_raw": (),
        "imports_external": (),
        "language_facts": {},
        "exports": (),
        "classes": (),
        "functions": (),
        "globals": (),
        "gen_seq": 0,
        "importers_count": 0,
        "dependencies_count": 0,
        "scc_id": "",
        "scc_size": 1,
        "file": "",
        "hash": None,
        "loc": None,
        "sloc": None,
        "comment_lines": None,
        "blank_lines": None,
        "comment_pct": None,
        "file_count": 0,
        "size_bytes": None,
        "mtime": None,
        "du": None,
        "dd": None,
        "parse_status": "warn",
        "crosstalk_candidates_rust_v1": (),

        # rust enrichment (optional)
        "module_path": None,
        "declared_types": (),
        "declared_types_fq": (),
        "public_exports": (),
        "annotations": (),
    }


def _rust_nf_cfg_payload(cfg: Any) -> Dict[str, Any]:
    """
    Small, picklable cfg payload for worker processes (and cache-path conversions).
    """
    return {
        "max_file_bytes": getattr(cfg, "max_file_bytes", None),
        "max_bytes_per_file": getattr(cfg, "max_bytes_per_file", None),
        "include_tests": getattr(cfg, "include_tests", None),
        "rustparser_cli_path": getattr(cfg, "rustparser_cli_path", None),
    }


def _chunk(seq: List[str], n: int) -> List[List[str]]:
    chunks: List[List[str]] = []
    base = len(seq) // n
    extra = len(seq) % n
    start = 0
    for i in range(n):
        size = base + (1 if i < extra else 0)
        if size <= 0:
            continue
        end = start + size
        chunks.append(seq[start:end])
        start = end
    return chunks


def _chunk_by_bytes(
    rel_files: List[str],
    *,
    repo_root: Path,
    max_workers: int,
    target_batch_bytes: int = 256_000,
) -> List[List[str]]:
    batches: List[List[str]] = [[]]
    cur_bytes = 0

    for rf in rel_files:
        try:
            size = (repo_root / rf).stat().st_size
        except Exception as _exc:
            swallowed("analyzer/rust/rust_build_artifacts:_chunk_by_bytes", _exc)
            size = 8_000

        if cur_bytes + size > target_batch_bytes and batches[-1]:
            batches.append([])
            cur_bytes = 0

        batches[-1].append(rf)
        cur_bytes += size

    if len(batches) < max_workers:
        return _chunk(rel_files, max_workers)

    return batches


def _is_like_parsed_file(x: object) -> bool:
    """
    Structural check for RustParsedFile-like objects.
    We avoid isinstance checks because cache objects may originate from a different import context.
    """
    try:
        if x is None:
            return False
        # strong hints
        if hasattr(x, "parse_status") and hasattr(x, "ok"):
            return True
        # weaker hints
        if hasattr(x, "use_statements") and hasattr(x, "functions"):
            return True
    except Exception:
        pass
    return False


def _folder_index_rust_facts(fe: FileEntry) -> Dict[str, Any]:
    """Return the persisted Rust facts for a FolderIndex file entry."""
    language_facts = getattr(fe, "language_facts", {}) or {}
    if not isinstance(language_facts, dict):
        return {}

    rust_facts = language_facts.get("rust", {}) or {}
    return dict(rust_facts) if isinstance(rust_facts, dict) else {}


def _canonical_module_from_file_entry(fe: FileEntry) -> Optional[str]:
    """
    Return the Cargo-derived module identity persisted by FolderIndex.

    This is authoritative for NodeFacts. Parser-provided module paths are
    intentionally not used here: the CLI can only apply a path heuristic and
    does not know the FolderIndex target-root selection.
    """
    module = str(
        _folder_index_rust_facts(fe).get("module_path", "") or ""
    ).strip()
    return module or None


def _parser_module_from_file_entry(fe: FileEntry) -> Optional[str]:
    """
    Return the Rust CLI's best-effort module path for diagnostics only.

    It is deliberately separate from `_canonical_module_from_file_entry` so a
    malformed parser heuristic cannot overwrite the Cargo-derived module id.
    """
    module = str(
        _folder_index_rust_facts(fe).get("parser_module_path", "") or ""
    ).strip()
    return module or None


class _SymsShim:
    """
    Minimal attribute-bag compatible with NodeFacts builder consumption.
    We use this when NodeFactsSymbols construction differs across contexts.
    """
    def __init__(
        self,
        *,
        ok: bool,
        parse_status: str,
        module_path: Optional[str],
        loc_code: Optional[int],
        exports: Tuple[str, ...],
        classes: Tuple[str, ...],
        functions: Tuple[str, ...],
        globals: Tuple[str, ...],
        declared_types: Tuple[str, ...],
        declared_types_fq: Tuple[str, ...],
        public_exports: Tuple[str, ...],
        annotations: Tuple[str, ...],
    ) -> None:
        self.ok = ok
        self.parse_status = parse_status
        self.module_path = module_path
        self.loc_code = loc_code
        self.exports = exports
        self.classes = classes
        self.functions = functions
        self.globals = globals
        self.declared_types = declared_types
        self.declared_types_fq = declared_types_fq
        self.public_exports = public_exports
        self.annotations = annotations


def _parsedfile_to_nodefacts_symbols(rec: Any, cfg_payload: Dict[str, Any]) -> Optional[NodeFactsSymbols]:
    """
    Best-effort conversion: RustParsedFile -> NodeFactsSymbols

    Preferred: call parse_symbols_for_nodefacts(rec, cfg_payload) if it supports it.
    Fallback: synthesize a shim with the fields NodeFacts builder actually consumes.
    """
    # Preferred: unified call-shape (if supported by your implementation)
    try:
        syms = parse_symbols_for_nodefacts(rec, cfg_payload)
        return syms
    except Exception:
        pass

    # Fallback synthesis (populate the fields the builder expects)
    try:
        ok = bool(getattr(rec, "ok", True))
        parse_status = _norm_parse_status(str(getattr(rec, "parse_status", "ok") or "ok"))
        module_path = str(getattr(rec, "module_path", "") or "").strip() or None
        loc_code = getattr(rec, "loc_code", None)

        # classes: structs + enums + traits
        # PVIZ-174 (PASS-57): block-local items are not module-scope items.
        struct_objs = tuple(x for x in (getattr(rec, "structs", None) or ()) if not getattr(x, "in_fn", False))
        enum_objs = tuple(x for x in (getattr(rec, "enums", None) or ()) if not getattr(x, "in_fn", False))
        trait_objs = tuple(x for x in (getattr(rec, "traits", None) or ()) if not getattr(x, "in_fn", False))
        fn_objs = tuple(x for x in (getattr(rec, "functions", None) or ()) if not getattr(x, "in_fn", False))

        struct_names = tuple(sorted({
            str(getattr(s, "name", "") or "").strip()
            for s in struct_objs
            if str(getattr(s, "name", "") or "").strip()
        }))
        enum_names = tuple(sorted({
            str(getattr(e, "name", "") or "").strip()
            for e in enum_objs
            if str(getattr(e, "name", "") or "").strip()
        }))
        trait_names = tuple(sorted({
            str(getattr(t, "name", "") or "").strip()
            for t in trait_objs
            if str(getattr(t, "name", "") or "").strip()
        }))
        fn_names = tuple(sorted({
            str(getattr(f, "name", "") or "").strip()
            for f in fn_objs
            if str(getattr(f, "name", "") or "").strip()
        }))

        classes = tuple(sorted(set(struct_names) | set(enum_names) | set(trait_names)))

        # exports: pub items
        exports_set: Set[str] = set()
        for s in struct_objs:
            if bool(getattr(s, "is_pub", False)):
                n = str(getattr(s, "name", "") or "").strip()
                if n:
                    exports_set.add(n)
        for e in enum_objs:
            if bool(getattr(e, "is_pub", False)):
                n = str(getattr(e, "name", "") or "").strip()
                if n:
                    exports_set.add(n)
        for t in trait_objs:
            if bool(getattr(t, "is_pub", False)):
                n = str(getattr(t, "name", "") or "").strip()
                if n:
                    exports_set.add(n)
        for f in fn_objs:
            if bool(getattr(f, "is_pub", False)):
                n = str(getattr(f, "name", "") or "").strip()
                if n:
                    exports_set.add(n)
        exports = tuple(sorted(exports_set))

        # globals: best-effort legacy struct fields list (names only)
        globals_set: Set[str] = set()
        for s in struct_objs:
            try:
                fields = getattr(s, "fields", None) or ()
                for v in fields:
                    vv = str(v or "").strip()
                    if vv:
                        globals_set.add(vv)
            except Exception:
                continue
        globals_ = tuple(sorted(globals_set))

        # Declared types: align with classes (safe, simple)
        declared_types = classes
        declared_types_fq = tuple()  # only if you have per-symbol FQ info elsewhere
        public_exports = exports
        annotations = tuple()  # keep empty unless you have a safe source

        shim = _SymsShim(
            ok=ok,
            parse_status=parse_status,
            module_path=module_path,
            loc_code=loc_code,
            exports=exports,
            classes=classes,
            functions=fn_names,
            globals=globals_,
            declared_types=declared_types,
            declared_types_fq=declared_types_fq,
            public_exports=public_exports,
            annotations=annotations,
        )
        return shim  # type: ignore[return-value]
    except Exception:
        return None


def _rust_nf_build_symbols_batch(
    repo_root_str: str,
    rel_files: List[str],
    cfg_payload: Dict[str, Any],
) -> Tuple[Dict[str, Optional[NodeFactsSymbols]], Dict[str, str], Dict[str, str]]:
    """
    Batch worker: parse symbols for rel_files and return:
      - syms_by_relfile
      - status_by_relfile
      - file_id_to_module (BEST-EFFORT; keyed by rel_file POSIX)
    """
    repo_root = Path(repo_root_str)

    syms_by_rel: Dict[str, Optional[NodeFactsSymbols]] = {}
    status_by_rel: Dict[str, str] = {}
    module_by_relposix: Dict[str, str] = {}

    for rel in rel_files:
        rel_file = str(rel or "").strip()
        if not rel_file:
            continue

        try:
            abs_path = (repo_root / rel_file).resolve(strict=False)
            syms = parse_symbols_for_nodefacts(abs_path, cfg_payload)
            st = getattr(syms, "parse_status", "ok") if syms is not None else "error"
        except Exception:
            syms, st = None, "error"

        syms_by_rel[rel_file] = syms
        status_by_rel[rel_file] = _norm_parse_status(str(st or "ok"))

        if syms is not None:
            try:
                module = str(getattr(syms, "module_path", "") or "").strip()
                relp = to_posix(rel_file)
                if module and relp:
                    module_by_relposix[relp] = module
            except Exception:
                pass

    return syms_by_rel, status_by_rel, module_by_relposix


# ---------------------------------------------------------------------------
# NodeFacts builder (from FolderIndex)
# ---------------------------------------------------------------------------

def build_nodefacts_from_folder_index(
    idx: FolderIndex,
    *,
    repo_root: Path,
    cfg: Any,
    module_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Build NodeFacts from a Rust FolderIndex.

    Supports parse cache:
      - cfg.rust_parse_cache: Dict[...] (from folder_index phase)
        Values may be RustParsedFile records.

    IMPORTANT:
      - The canonical cache key is FileEntry.id (repo-relative POSIX file id).
      - We still allow fallback lookup by rel_file / abs_path for transition, but we track it.

    Import fields:
      - imports: resolved internal dependency targets used for graph edges/SCCs.
      - imports_all_raw: normalized Rust use specs from FileEntry.imports_all.
        This preserves external/unresolved/raw use surface without polluting the graph.
    """
    t0 = time.perf_counter()

    repo_root = Path(repo_root).resolve()
    files = getattr(idx, "files", {}) or {}

    node_id_space = str(getattr(cfg, "rust_node_id_space", "file") or "file").strip().lower()
    symbols_mode = str(getattr(cfg, "rust_nodefacts_symbols", "dispatcher") or "dispatcher").strip().lower()

    if node_id_space == "module" and symbols_mode == "none":
        log_event("RUST:nodefacts_module_mode_disabled", reason="symbols_mode=none")
        node_id_space = "file"

    node_loc_total: Dict[str, int] = {}
    node_sloc_total: Dict[str, int] = {}
    node_comment_lines_total: Dict[str, int] = {}
    node_blank_lines_total: Dict[str, int] = {}
    node_file_count: Dict[str, int] = {}

    by_node: Dict[str, Dict[str, Any]] = {}
    node_rep_file: Dict[str, str] = {}

    parsed_ok_files = 0
    parsed_warn_files = 0
    parsed_err_files = 0

    fe_list: List[FileEntry] = [fe for fe in files.values() if isinstance(fe, FileEntry)]
    fe_list.sort(
        key=lambda fe: (
            to_posix(str(getattr(fe, "id", "") or "").strip()),
            to_posix(str(getattr(fe, "file", "") or "").strip()),
        )
    )

    syms_by_relfile: Dict[str, Optional[NodeFactsSymbols]] = {}
    syms_status_by_relfile: Dict[str, str] = {}

    # file-id space module map (keyed by FileEntry.id POSIX).
    # Populate only from FolderIndex Cargo-derived identities.
    file_id_to_module: Dict[str, str] = {}

    parse_cache = getattr(cfg, "rust_parse_cache", None)
    cfg_payload = _rust_nf_cfg_payload(cfg)

    # FolderIndex has already resolved Cargo target roots and assigned canonical
    # crate-qualified identities. Seed the file-id map from that authoritative
    # source before any parser/cache symbol conversion occurs.
    for fe in fe_list:
        fidp = to_posix(str(getattr(fe, "id", "") or "").strip())
        canonical_module = _canonical_module_from_file_entry(fe)
        if fidp and canonical_module:
            file_id_to_module[fidp] = canonical_module

    # Optional per-node enrichment from cache (no schema change; additive)
    enrich_from_cache = bool(getattr(cfg, "rust_nodefacts_enrichment", True))
    enrich_keys = (
        "rust_traits",
        "rust_impl_traits",
        "rust_derives",
        "rust_attributes",
        "rust_type_aliases",
        "rust_mod_decls",
        "rust_function_local_items",
    )
    sym_keys = (
        "public_exports",
        "declared_types",
        "declared_types_fq",
        "annotations",
        "exports",
        "classes",
        "functions",
        "globals",
    )

    # -------------------------
    # Symbol extraction (cache-aware)
    # -------------------------
    if symbols_mode != "none":
        rel_files: List[str] = []
        for fe in fe_list:
            rel_file = str(getattr(fe, "file", "") or "").strip()
            if rel_file:
                rel_files.append(rel_file)

        # Canonical cache lookups
        cache_hits = 0
        cache_misses = 0
        cache_fallback_hits = 0

        def _cache_get(*, fe: FileEntry) -> Optional[object]:
            """
            Canonical cache key is FileEntry.id (POSIX repo-relative).
            We still allow fallback keys for transition but track them.
            """
            nonlocal cache_fallback_hits
            if not isinstance(parse_cache, dict) or not parse_cache:
                return None

            fe_id = to_posix(str(getattr(fe, "id", "") or "").strip())
            rel_file = str(getattr(fe, "file", "") or "").strip()
            relp = to_posix(rel_file)

            # 1) canonical
            if fe_id and fe_id in parse_cache:
                return parse_cache[fe_id]

            # 2) transitional fallbacks
            for k in (rel_file, relp):
                if k and k in parse_cache:
                    cache_fallback_hits += 1
                    return parse_cache[k]

            try:
                if rel_file:
                    abs_key = str((repo_root / rel_file).resolve(strict=False))
                    if abs_key in parse_cache:
                        cache_fallback_hits += 1
                        return parse_cache[abs_key]
            except Exception:
                pass

            return None

        if rel_files and isinstance(parse_cache, dict) and parse_cache:
            log_event(
                "RUST_NODEFACTS:using_parse_cache",
                root=str(repo_root),
                cache_size=len(parse_cache),
                files_needed=len(rel_files),
            )

            t_transform = time.perf_counter()

            for fe in fe_list:
                rel_file = str(getattr(fe, "file", "") or "").strip()
                if not rel_file:
                    continue

                cached = _cache_get(fe=fe)

                syms: Optional[NodeFactsSymbols] = None
                try:
                    if cached is not None and _is_like_parsed_file(cached):
                        syms = _parsedfile_to_nodefacts_symbols(cached, cfg_payload)
                        cache_hits += 1
                    else:
                        abs_path = (repo_root / rel_file).resolve(strict=False)
                        syms = parse_symbols_for_nodefacts(abs_path, cfg_payload)
                        cache_misses += 1
                except Exception:
                    syms = None

                syms_by_relfile[rel_file] = syms

                st = getattr(syms, "parse_status", None) if syms is not None else None
                if not st and cached is not None and _is_like_parsed_file(cached):
                    st = getattr(cached, "parse_status", None)
                syms_status_by_relfile[rel_file] = _norm_parse_status(str(st or "error"))

                # FolderIndex-derived module ids were pre-seeded above and
                # are the only source allowed into the canonical module map.
                # Do not backfill missing entries from parser/cache heuristics.

            log_event(
                "RUST_NODEFACTS:cache_transform_done",
                root=str(repo_root),
                cache_hits=cache_hits,
                cache_misses=cache_misses,
                cache_fallback_hits=cache_fallback_hits,
                ms=int((time.perf_counter() - t_transform) * 1000),
                module_map=len(file_id_to_module),
            )

        elif rel_files:
            # Non-cache: parallel parsing (with small repo guardrail)
            from analyzer_store.io_utils import effective_cpu_count

            cpu_count = effective_cpu_count()  # fork patch 0017: the container's CPUs, not the host's
            cfg_workers = int(getattr(cfg, "rust_max_workers", 0) or 0)
            base_workers = int(getattr(cfg, "max_workers", cpu_count) or cpu_count)
            want = cfg_workers if cfg_workers > 0 else base_workers
            max_workers = min(max(1, want), len(rel_files))

            # avoid process-pool overhead on small batches
            if max_workers <= 1 or len(rel_files) < 10:
                batch_syms, batch_status, batch_module = _rust_nf_build_symbols_batch(
                    str(repo_root), rel_files, cfg_payload
                )
                syms_by_relfile.update(batch_syms)
                syms_status_by_relfile.update(batch_status)
                # FolderIndex is authoritative for canonical module ids.
                # batch_module is intentionally not merged into file_id_to_module.
            else:
                # keep workers sane
                max_workers = min(max_workers, int(getattr(cfg, "rust_max_workers_cap", 8) or 8))
                batches = _chunk_by_bytes(rel_files, repo_root=repo_root, max_workers=max_workers)

                relposix_to_module: Dict[str, str] = {}
                with ProcessPoolExecutor(max_workers=max_workers) as ex:
                    futures = {
                        ex.submit(_rust_nf_build_symbols_batch, str(repo_root), batch, cfg_payload): idxb
                        for idxb, batch in enumerate(batches)
                    }
                    for fut in as_completed(futures):
                        try:
                            batch_syms, batch_status, batch_module = fut.result()
                        except Exception:
                            batch_syms, batch_status, batch_module = {}, {}, {}
                        syms_by_relfile.update(batch_syms)
                        syms_status_by_relfile.update(batch_status)
                        relposix_to_module.update(batch_module)

                # FolderIndex is authoritative for canonical module ids.
                # relposix_to_module is intentionally not merged into
                # file_id_to_module.

    # -------------------------
    # module mode safety gate
    # -------------------------
    if node_id_space == "module":
        want = sum(1 for fe in fe_list if to_posix(str(getattr(fe, "id", "") or "").strip()))
        have = len(file_id_to_module)
        if have < max(1, int(want * 0.95)):
            log_event(
                "RUST:nodefacts_module_mode_disabled",
                reason="insufficient_module_map_file_id_space",
                have=have,
                want=want,
            )
            node_id_space = "file"

    # publish map for downstream
    try:
        setattr(cfg, "rust_file_id_to_module", dict(file_id_to_module))
    except Exception:
        pass

    def _node_id_for_file(*, fe: FileEntry) -> str:
        if node_id_space == "module":
            fid = to_posix(str(getattr(fe, "id", "") or "").strip())
            module = str(file_id_to_module.get(fid, "") or "").strip()
            return module or "crate"
        return to_posix(str(getattr(fe, "id", "") or "").strip())

    # helper: get cached record for enrichment (canonical first)
    def _cache_get_for_fe(fe: FileEntry) -> Optional[object]:
        if not isinstance(parse_cache, dict) or not parse_cache:
            return None
        fe_id = to_posix(str(getattr(fe, "id", "") or "").strip())
        if fe_id and fe_id in parse_cache:
            return parse_cache[fe_id]
        rel_file = str(getattr(fe, "file", "") or "").strip()
        relp = to_posix(rel_file)
        for k in (rel_file, relp):
            if k and k in parse_cache:
                return parse_cache[k]
        try:
            if rel_file:
                abs_key = str((repo_root / rel_file).resolve(strict=False))
                if abs_key in parse_cache:
                    return parse_cache[abs_key]
        except Exception:
            pass
        return None

    # -------------------------
    # Build nodes (aggregation)
    # -------------------------
    for fe in fe_list:
        rel_file = str(getattr(fe, "file", "") or "").strip()
        if not rel_file:
            continue

        syms: Optional[NodeFactsSymbols] = syms_by_relfile.get(rel_file) if symbols_mode != "none" else None
        node_id = _node_id_for_file(fe=fe)
        if not node_id:
            continue

        fe_loc = max(int(getattr(fe, "loc", 0) or 0), 0)
        fe_sloc = max(int(getattr(fe, "sloc", 0) or 0), 0)
        fe_comment_lines = max(int(getattr(fe, "comment_lines", 0) or 0), 0)
        fe_blank_lines = max(int(getattr(fe, "blank_lines", 0) or 0), 0)

        node_loc_total[node_id] = node_loc_total.get(node_id, 0) + fe_loc
        node_sloc_total[node_id] = node_sloc_total.get(node_id, 0) + fe_sloc
        node_comment_lines_total[node_id] = node_comment_lines_total.get(node_id, 0) + fe_comment_lines
        node_blank_lines_total[node_id] = node_blank_lines_total.get(node_id, 0) + fe_blank_lines
        node_file_count[node_id] = node_file_count.get(node_id, 0) + 1

        sym_status = "ok"
        if symbols_mode != "none":
            sym_status = syms_status_by_relfile.get(
                rel_file,
                getattr(syms, "parse_status", "ok") if syms is not None else "error",
            )

        status = _upgrade_parse_status(
            str(getattr(fe, "parse_status", "ok") or "ok"),
            str(sym_status or "ok"),
        )

        if status == "ok":
            parsed_ok_files += 1
        elif status == "warn":
            parsed_warn_files += 1
        else:
            parsed_err_files += 1

        if node_id not in by_node:
            node_rep_file[node_id] = rel_file
            by_node[node_id] = {
                "id": node_id,
                "name": _rust_name_from_id(node_id) or node_id,
                "language": "rust",
                "lang": "rust",

                # graph-facing imports
                "imports": (),
                "importers_count": 0,
                "dependencies_count": 0,

                # raw parser/folder-index use surface
                "imports_all_raw": (),

                "imports_external": (),
                "language_facts": {},                
                "exports": (),
                "classes": (),
                "functions": (),
                "globals": (),

                # Rust module identity: FolderIndex/Cargo target-root mapping
                # is authoritative. The parser heuristic is retained separately
                # under language_facts.rust.parser_module_path below.
                "module_path": _canonical_module_from_file_entry(fe),
                "parser_module_path": _parser_module_from_file_entry(fe),
                "declared_types": (),
                "declared_types_fq": (),
                "public_exports": (),
                "annotations": (),

                "gen_seq": 0,
                "scc_id": "",
                "scc_size": 1,
                "file": rel_file,
                "hash": getattr(fe, "hash", None),
                "loc": 0,
                "sloc": 0,
                "comment_lines": 0,
                "blank_lines": 0,
                "comment_pct": None,
                "file_count": 0,
                "size_bytes": getattr(fe, "size_bytes", None),
                "mtime": getattr(fe, "mtime", None),
                "du": None,
                "dd": None,
                "parse_status": status,

                "crosstalk_candidates_rust_v1": (),
            }

            # scratch accumulators
            by_node[node_id]["__acc_imports_all_raw"] = set()
            by_node[node_id]["__acc_imports_external"] = set()
            for k in sym_keys:
                by_node[node_id][f"__acc_{k}"] = set()  # type: ignore[assignment]
            for k in enrich_keys:
                by_node[node_id][f"__acc_{k}"] = set()  # type: ignore[assignment]
        else:
            by_node[node_id]["parse_status"] = _upgrade_parse_status(by_node[node_id].get("parse_status", "ok"), status)

        node = by_node[node_id]

        # Preserve raw Rust use/import specs from FolderIndex.
        #
        # This is intentionally separate from node["imports"], which is reserved for
        # resolved internal dependency targets used by graph edges/SCCs.
        raw_acc = node.get("__acc_imports_all_raw")
        if isinstance(raw_acc, set):
            for raw in (getattr(fe, "imports_all", None) or ()):
                spec = str(raw or "").strip()
                if spec:
                    raw_acc.add(spec)

        ext_acc = node.get("__acc_imports_external")
        if isinstance(ext_acc, set):
            for raw in (getattr(fe, "imports_external", None) or ()):
                spec = str(raw or "").strip()
                if spec:
                    ext_acc.add(spec)

        # FolderIndex/Cargo target-root identity is the sole source of the
        # public NodeFacts module_path. A missing canonical identity remains
        # missing; parser/cache heuristics must never fill this field.
        canonical_module = _canonical_module_from_file_entry(fe)
        if canonical_module:
            node["module_path"] = canonical_module

        parser_module_path = _parser_module_from_file_entry(fe)
        if parser_module_path and not node.get("parser_module_path"):
            node["parser_module_path"] = parser_module_path

        # merge NodeFactsSymbols -> sets
        if syms is not None:
            for k in sym_keys:
                try:
                    vals = getattr(syms, k, ()) or ()
                except Exception:
                    vals = ()
                acc = node.get(f"__acc_{k}")
                if isinstance(acc, set):
                    for v in vals:
                        vv = str(v or "").strip()
                        if vv:
                            acc.add(vv)

        # OPTIONAL: enrich from cached RustParsedFile (traits/impls/derives/attributes/etc.)
        if enrich_from_cache:
            rec = _cache_get_for_fe(fe)
            if rec is not None and _is_like_parsed_file(rec):
                try:
                    traits = getattr(rec, "traits", None) or ()
                    acc = node.get("__acc_rust_traits")
                    if isinstance(acc, set):
                        for t in traits:
                            name = str(getattr(t, "name", "") or "").strip()
                            if name and not getattr(t, "in_fn", False):
                                acc.add(name)
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

                # PVIZ-174 (PASS-57): scope evidence for block-local items
                # ("struct:outer::Local", body label from rustparser_cli
                # fn_scope), published instead of a module-scope identity.
                try:
                    acc = node.get("__acc_rust_function_local_items")
                    if isinstance(acc, set):
                        for attr, kind in (
                            ("traits", "trait"), ("structs", "struct"), ("enums", "enum"),
                            ("functions", "fn"),  # PVIZ-184 (PASS-73)
                        ):
                            for item in (getattr(rec, attr, None) or ()):
                                name = str(getattr(item, "name", "") or "").strip()
                                if name and getattr(item, "in_fn", False):
                                    body = str(getattr(item, "fn_scope", None) or "<fn>").strip()
                                    acc.add(f"{kind}:{body}::{name}")
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

                try:
                    impls = getattr(rec, "impls", None) or ()
                    acc = node.get("__acc_rust_impl_traits")
                    if isinstance(acc, set):
                        for im in impls:
                            tn = str(getattr(im, "trait_name", "") or "").strip()
                            if tn:
                                acc.add(tn)
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

                try:
                    acc = node.get("__acc_rust_derives")
                    if isinstance(acc, set):
                        for st in (getattr(rec, "structs", None) or ()):
                            for d in (getattr(st, "derives", None) or ()):
                                dd = str(d or "").strip()
                                if dd:
                                    acc.add(dd)
                        for en in (getattr(rec, "enums", None) or ()):
                            for d in (getattr(en, "derives", None) or ()):
                                dd = str(d or "").strip()
                                if dd:
                                    acc.add(dd)
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

                try:
                    attrs = getattr(rec, "attributes", None) or ()
                    acc = node.get("__acc_rust_attributes")
                    if isinstance(acc, set):
                        for a in attrs:
                            aa = str(a or "").strip()
                            if aa:
                                acc.add(aa)
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

                try:
                    acc = node.get("__acc_rust_type_aliases")
                    if isinstance(acc, set):
                        for ta in (getattr(rec, "type_aliases", None) or ()):
                            name = str(getattr(ta, "name", "") or "").strip()
                            if name:
                                acc.add(name)
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

                try:
                    acc = node.get("__acc_rust_mod_decls")
                    if isinstance(acc, set):
                        for md in (getattr(rec, "mod_declarations", None) or ()):
                            name = str(getattr(md, "name", "") or "").strip()
                            if name:
                                acc.add(name)
                except Exception as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_nodefacts_from_folder_index", _exc)
                    pass

    # deps/importers from imports_internal
    deps_by_node: Dict[str, Set[str]] = {}
    import_targets: List[str] = []

    for fe in fe_list:
        src_file = to_posix(str(getattr(fe, "id", "") or "").strip())
        if not src_file:
            continue
        src = file_id_to_module.get(src_file, "") if node_id_space == "module" else src_file
        if not src:
            continue

        deps = deps_by_node.setdefault(src, set())
        for dst0 in (getattr(fe, "imports_internal", None) or ()):
            dst_file = to_posix(str(dst0 or "").strip())
            if not dst_file:
                continue
            dst = file_id_to_module.get(dst_file, "") if node_id_space == "module" else dst_file
            if not dst or dst == src:
                continue
            deps.add(dst)
            import_targets.append(dst)

    importers_count = count_importers(import_targets)

    # ensure stubs for unseen referenced nodes
    for src, deps in deps_by_node.items():
        if src not in by_node:
            by_node[src] = _stub_node(src)
        for dst in deps:
            if dst not in by_node:
                by_node[dst] = _stub_node(dst)

    # SCC computation from finalized Rust dependency graph
    scc_id_by_node, scc_size_by_id = scc_from_deps(
        by_node.keys(),
        deps_by_node,
    )

    # finalize nodes
    for node_id, node in by_node.items():
        deps = deps_by_node.get(node_id, set())

        # Graph-facing imports: resolved internal dependency targets.
        node["imports"] = tuple(sorted(deps))

        # Raw Rust use/import specs: preserve full FolderIndex imports_all surface.
        raw_acc = node.pop("__acc_imports_all_raw", None)
        node["imports_all_raw"] = tuple(sorted(raw_acc)) if isinstance(raw_acc, set) else tuple(node.get("imports_all_raw", ()) or ())
        ext_acc = node.pop("__acc_imports_external", None)
        node["imports_external"] = (
            tuple(sorted(ext_acc))
            if isinstance(ext_acc, set)
            else tuple(node.get("imports_external", ()) or ())
        )

        apply_degree_fields(node, node_id, deps, importers_count)
        sid = scc_id_by_node.get(node_id, node_id)
        node["scc_id"] = sid
        node["scc_size"] = scc_size_by_id.get(sid, 1)
        loc_total = int(node_loc_total.get(node_id, 0))
        comment_total = int(node_comment_lines_total.get(node_id, 0))

        node["loc"] = loc_total
        node["sloc"] = int(node_sloc_total.get(node_id, 0))
        node["comment_lines"] = comment_total
        node["blank_lines"] = int(node_blank_lines_total.get(node_id, 0))
        node["comment_pct"] = (comment_total / loc_total) if loc_total else None
        node["file_count"] = int(node_file_count.get(node_id, 0))

        rep = node_rep_file.get(node_id)
        if rep and node.get("file") != rep:
            node["file"] = rep

        for k in sym_keys:
            acc = node.pop(f"__acc_{k}", None)
            node[k] = tuple(sorted(acc)) if isinstance(acc, set) else tuple(node.get(k, ()) or ())

        # additive enrichment keys
        for k in enrich_keys:
            acc = node.pop(f"__acc_{k}", None)
            if isinstance(acc, set) and acc:
                node[k] = tuple(sorted(acc))

        rust_facts: Dict[str, Any] = {}

        if node.get("module_path"):
            rust_facts["module_path"] = node.get("module_path")

        # Diagnostic only: preserve the raw parser heuristic separately. It is
        # never used to construct Rust graph identities or dependency edges.
        if node.get("parser_module_path"):
            rust_facts["parser_module_path"] = node.get("parser_module_path")

        if node.get("imports_all_raw"):
            rust_facts["use_statements"] = list(node.get("imports_all_raw") or ())

        if node.get("imports_external"):
            rust_facts["imports_external"] = list(node.get("imports_external") or ())

        if node.get("public_exports"):
            rust_facts["public_exports"] = list(node.get("public_exports") or ())

        if node.get("declared_types"):
            rust_facts["declared_types"] = list(node.get("declared_types") or ())

        if node.get("declared_types_fq"):
            rust_facts["declared_types_fq"] = list(node.get("declared_types_fq") or ())

        if node.get("annotations"):
            rust_facts["annotations"] = list(node.get("annotations") or ())

        for old_key, fact_key in (
            ("rust_traits", "traits"),
            ("rust_impl_traits", "impl_traits"),
            ("rust_derives", "derives"),
            ("rust_attributes", "attributes"),
            ("rust_type_aliases", "type_aliases"),
            ("rust_mod_decls", "mod_declarations"),
            ("rust_function_local_items", "function_local_items"),
        ):
            if node.get(old_key):
                rust_facts[fact_key] = list(node.get(old_key) or ())

        if rust_facts:
            node["language_facts"] = {
                "rust": rust_facts,
            }

        # Keep the public NodeFacts top level focused on canonical module_path;
        # parser_module_path is diagnostic metadata under language_facts.rust.
        node.pop("parser_module_path", None)

    nodes = {k: by_node[k] for k in sorted(by_node.keys())}
    loc_total_all = int(sum(node_loc_total.values()))
    sloc_total_all = int(sum(node_sloc_total.values()))
    comment_lines_total_all = int(sum(node_comment_lines_total.values()))
    blank_lines_total_all = int(sum(node_blank_lines_total.values()))
    comment_pct_total = (comment_lines_total_all / loc_total_all) if loc_total_all else None

    nodes_with_raw_imports = sum(
        1 for node in nodes.values()
        if node.get("imports_all_raw")
    )
    raw_import_specs_total = sum(
        len(node.get("imports_all_raw") or ())
        for node in nodes.values()
    )
    nodes_with_external_imports = sum(
        1 for node in nodes.values()
        if node.get("imports_external")
    )
    external_import_specs_total = sum(
        len(node.get("imports_external") or ())
        for node in nodes.values()
    )
    nodes_with_language_facts = sum(
        1 for node in nodes.values()
        if node.get("language_facts")
    )

    out = {
        "schema_version": NODEFACTS_SCHEMA,
        "language": "rust",
        "nodes": nodes,
        "meta": {
            "module_name": (module_name or ""),
            "nodes": len(nodes),
            "files_indexed": len(files),
            "parse_ok_files": parsed_ok_files,
            "parse_warn_files": parsed_warn_files,
            "parse_err_files": parsed_err_files,
            "loc_total": loc_total_all,
            "sloc_total": sloc_total_all,
            "comment_lines_total": comment_lines_total_all,
            "blank_lines_total": blank_lines_total_all,
            "comment_pct": comment_pct_total,
            "rust_node_id_space": node_id_space,
            "rust_nodefacts_symbols": symbols_mode,
            "used_parse_cache": bool(isinstance(parse_cache, dict) and parse_cache),
            "nodefacts_enrichment": bool(enrich_from_cache),
            "rust_file_id_to_module": dict(file_id_to_module),
            "nodes_with_imports_all_raw": int(nodes_with_raw_imports),
            "nodes_with_imports_external": int(nodes_with_external_imports),
            "external_import_specs_total": int(external_import_specs_total),
            "nodes_with_language_facts": int(nodes_with_language_facts),
            "raw_import_specs_total": int(raw_import_specs_total),
        },
    }

    log_event(
        "RUST:nodefacts_built",
        nodes=len(nodes),
        nodes_with_imports_all_raw=int(nodes_with_raw_imports),
        external_import_specs_total=int(external_import_specs_total),
        nodes_with_language_facts=int(nodes_with_language_facts),
        raw_import_specs_total=int(raw_import_specs_total),
        ms=int((time.perf_counter() - t0) * 1000),
    )
    return out


# ---------------------------------------------------------------------------
# Edge builder (from FolderIndex)
# ---------------------------------------------------------------------------

def _rust_internal_provenance_by_target(fe: FileEntry) -> Dict[str, Dict[str, Any]]:
    """
    Select one coherent internal-provenance record for each resolved target.

    FolderIndex may record multiple valid Rust facts for the same directed
    source -> target pair. For example, a parent module can both declare
    `mod child;` and import an item from that child. The final edge schema
    retains one edge per (src, dst, kind), so its label, spec, reason, and
    confidence must come from the same resolved_uses record.

    Precedence is deterministic:
      1. rust_mod_declaration
      2. rust_use_internal
      3. any other internal reason

    This makes parent -> declared-child edges explainable as module
    declarations without removing legitimate reciprocal child -> parent use
    edges.
    """
    language_facts = getattr(fe, "language_facts", {}) or {}
    if not isinstance(language_facts, dict):
        return {}

    rust_facts = language_facts.get("rust", {}) or {}
    if not isinstance(rust_facts, dict):
        return {}

    resolved_uses = rust_facts.get("resolved_uses", []) or ()
    if not isinstance(resolved_uses, (list, tuple)):
        return {}

    def _priority(reason: str) -> int:
        if reason == "rust_mod_declaration":
            return 0
        if reason == "rust_use_internal":
            return 1
        return 2

    selected: Dict[str, Dict[str, Any]] = {}
    used: Set[str] = set()   # targets some record other than a `mod` declaration reaches (a real use)

    for raw_rec in resolved_uses:
        if not isinstance(raw_rec, dict):
            continue

        if str(raw_rec.get("kind", "") or "").strip() != "internal":
            continue

        target = to_posix(str(raw_rec.get("target", "") or "").strip())
        spec = str(raw_rec.get("spec", "") or "").strip()
        reason = str(raw_rec.get("reason", "") or "").strip()
        if not target:
            continue

        try:
            confidence = float(raw_rec.get("confidence", 0.8))
        except (TypeError, ValueError) as _exc:
            swallowed("analyzer/rust/rust_build_artifacts:_rust_internal_provenance_by_target", _exc)
            confidence = 0.8

        record = {
            "target": target,
            "spec": spec,
            "reason": reason,
            "confidence": confidence,
        }
        if reason != "rust_mod_declaration":
            used.add(target)
        current = selected.get(target)
        if current is None:
            selected[target] = record
            continue

        candidate_key = (
            _priority(reason),
            spec,
            reason,
            -confidence,
        )
        current_key = (
            _priority(str(current.get("reason", "") or "")),
            str(current.get("spec", "") or ""),
            str(current.get("reason", "") or ""),
            -float(current.get("confidence", 0.8)),
        )
        if candidate_key < current_key:
            selected[target] = record

    # accuracy overhaul (owner decision 2026-12-12): `mod child;` says where a module lives, not that the parent depends on
    # it. A pair with nothing but the declaration is kept as an edge (navigation, the declaration's explanation) but is not
    # structural: left out of cycle detection, coupling and the importer counts. A pair that is also used stays structural.
    for target, record in selected.items():
        if record.get("reason") == "rust_mod_declaration" and target not in used:
            record["declaration_only"] = True
    return selected



def build_edges_from_folder_index(
    idx: FolderIndex,
    *,
    internal_only: bool = True,
    include_external: bool = False,
    drop_self_edges: bool = True,
    cfg: Any = None,
) -> Dict[str, Any]:
    """
    Build an edges@v1 object from a Rust FolderIndex.

    Internal edges:
      - from FileEntry.imports_internal

    Optional enrichment edges (no schema changes):
      - rust:impl:trait        (file/module -> trait path)
      - rust:trait:supertrait  (file/module -> supertrait bound)
      - rust:derive            (file/module -> derive macro name)
      - rust:mod:declares      (file/module -> "mod <name>" declaration) [optional]
      - rust:attribute         (file/module -> attribute token string)   [optional, can be noisy]
    """
    node_id_space = str(getattr(cfg, "rust_node_id_space", "file") or "file").strip().lower() if cfg else "file"

    # If imports_internal may include more than "use" edges, default to a neutral kind.
    internal_kind = str(getattr(cfg, "rust_internal_edge_kind", "rust:dep:internal") or "rust:dep:internal") if cfg else "rust:dep:internal"

    edges_out: List[Dict[str, object]] = []
    seen: Set[Tuple[str, str, str]] = set()
    edge_by_key: Dict[Tuple[str, str, str], Dict[str, object]] = {}

    files = getattr(idx, "files", {}) or {}
    fe_list: List[FileEntry] = [fe for fe in files.values() if isinstance(fe, FileEntry)]

    # Map in file-id space (POSIX)
    file_id_to_module: Dict[str, str] = {}
    if node_id_space == "module" and cfg is not None:
        m = getattr(cfg, "rust_file_id_to_module", None)
        if not isinstance(m, dict) or not m:
            m = getattr(cfg, "rust_file_id_to_module_map", None)
        if not isinstance(m, dict) or not m:
            m = getattr(cfg, "meta_rust_file_id_to_module", None)
        if isinstance(m, dict):
            file_id_to_module = {to_posix(str(k)): str(v) for (k, v) in m.items() if k and v}
        if not file_id_to_module:
            node_id_space = "file"

    def _map_node_id(file_id: str) -> str:
        fid = to_posix(str(file_id or "").strip())
        if not fid:
            return ""
        if node_id_space != "module":
            return fid
        return str(file_id_to_module.get(fid, "") or "").strip()

    def _add_edge(
        src: str,
        dst: str,
        kind: str,
        confidence: float,
        *,
        label: Optional[str] = None,
        spec: Optional[str] = None,
        reason: Optional[str] = None,
        evidence: Optional[Dict[str, Any]] = None,
    ) -> None:
        if not src or not dst or not kind:
            return
        if drop_self_edges and src == dst:
            return
        key = (src, dst, kind)
        if key in seen:
            return
        seen.add(key)
        edge: Dict[str, object] = {
            "src": src,
            "dst": dst,
            "kind": kind,
            "confidence": float(confidence),
            "weight": float(confidence),
        }
        if label:
            edge["label"] = label
        if spec:
            edge["spec"] = spec
        if reason:
            edge["reason"] = reason
        if evidence:
            edge["evidence"] = evidence
        edges_out.append(edge)
        edge_by_key[key] = edge
    # -------------------------
    # Internal edges
    # -------------------------
    if internal_only:
        for fe in fe_list:
            src_file = to_posix(str(getattr(fe, "id", "") or "").strip())
            src = _map_node_id(src_file)
            if not src:
                continue

            provenance_by_target = _rust_internal_provenance_by_target(fe)

            for dst0 in (getattr(fe, "imports_internal", None) or ()):
                dst_file = to_posix(str(dst0 or "").strip())
                dst = _map_node_id(dst_file)
                if not dst:
                    continue
                if drop_self_edges and dst == src:
                    continue

                provenance = provenance_by_target.get(dst_file, {})
                spec = str(provenance.get("spec", "") or "").strip() or None
                reason = str(provenance.get("reason", "") or "").strip() or None
                try:
                    confidence = float(provenance.get("confidence", 0.8))
                except (TypeError, ValueError) as _exc:
                    swallowed("analyzer/rust/rust_build_artifacts:build_edges_from_folder_index", _exc)
                    confidence = 0.8

                _add_edge(
                    src,
                    dst,
                    internal_kind,
                    confidence,
                    label=spec,
                    spec=spec,
                    reason=(
                        reason
                        or (
                            "rust_use_internal:resolved_uses"
                            if spec
                            else "rust_dep_internal"
                        )
                    ),
                )
                if provenance.get("declaration_only"):
                    edge_by_key[(src, dst, internal_kind)]["structural"] = False
    # -------------------------
    # External edges (optional)
    # -------------------------
    if include_external:
        module_to_file = getattr(cfg, "rust_module_to_file", None) if cfg else None
        crate_to_files = getattr(cfg, "rust_crate_to_files", None) if cfg else None

        for fe in fe_list:
            src_file = to_posix(str(getattr(fe, "id", "") or "").strip())
            src = _map_node_id(src_file)
            if not src:
                continue

            # imports_all is expected to already be in a normalized spec format
            for raw in (getattr(fe, "imports_all", None) or ()):
                spec = str(raw or "").strip()
                if not spec:
                    continue

                if module_to_file and crate_to_files:
                    results = resolve_rust_use(spec, module_to_file=module_to_file, crate_to_files=crate_to_files)
                    for rr in results:
                        if getattr(rr, "kind", "") == "internal":
                            continue
                        kind = f"rust:use:{getattr(rr, 'kind', 'external')}"
                        dst_spec = str(getattr(rr, "spec", spec) or spec).strip()
                        dst = f"ext::{dst_spec}" if dst_spec else f"ext::{spec}"
                        _add_edge(
                            src,
                            dst,
                            kind,
                            0.4,
                            label=dst_spec,
                            spec=dst_spec,
                            reason="rust_use_external_resolved",
                        )
                else:
                    # last-resort: keep raw spec, but namespace it to avoid collisions with module node ids
                    _add_edge(
                        src,
                        f"ext::{spec}",
                        "rust:use:external_raw",
                        0.2,
                        label=spec,
                        spec=spec,
                        reason="rust_use_external_raw",
                    )

    # -------------------------
    # Semantic enrichment edges (from parse cache)
    # -------------------------
    # Trait implementation, supertraits, and type-reference edges are core
    # PVIZ-004 semantics and are always computed when parse_cache evidence is
    # available (no opt-in flag). `mod`-declaration and raw-attribute edges
    # remain opt-in: they are secondary/verbose metadata, not part of the
    # minimum Rust semantic set, and existing callers may not expect them.
    include_mod_edges = bool(getattr(cfg, "rust_edges_mod_decls", False)) if cfg else False
    include_attr_edges = bool(getattr(cfg, "rust_edges_attributes", False)) if cfg else False

    parse_cache = getattr(cfg, "rust_parse_cache", None) if cfg else None

    def _cache_get(fe: FileEntry) -> Optional[object]:
        if not isinstance(parse_cache, dict) or not parse_cache:
            return None

        # Canonical key first: FileEntry.id (POSIX)
        fe_id = to_posix(str(getattr(fe, "id", "") or "").strip())
        if fe_id and fe_id in parse_cache:
            return parse_cache[fe_id]

        # fallbacks
        rel_file = str(getattr(fe, "file", "") or "").strip()
        relp = to_posix(rel_file)
        for k in (rel_file, relp):
            if k and k in parse_cache:
                return parse_cache[k]
        try:
            repo_root = getattr(cfg, "repo_root", None)
            if repo_root and rel_file:
                abs_key = str((Path(repo_root) / rel_file).resolve(strict=False))
                if abs_key in parse_cache:
                    return parse_cache[abs_key]
        except Exception:
            pass
        return None

    def _base_type_path(ty: Optional[str]) -> Optional[str]:
        """
        Reduce a best-effort Rust type token string to the outermost named
        type PATH, e.g. "&'a mut pkg::Foo<Bar>" -> "pkg::Foo<Bar>" (generic
        arguments are normalized away by the trait/type identity resolver;
        PVIZ-173, PASS-57: the module path is kept so it is resolved, not
        reduced to a simple name). Returns None for tokens with no plausible
        path (closures, tuples, `dyn`/`impl` bounds, ...).
        """
        s = (ty or "").strip()
        if not s:
            return None
        while s.startswith("&"):
            s = s[1:].strip()
            if s.startswith("mut "):
                s = s[4:].strip()
        if s.startswith("'"):
            parts = s.split(None, 1)
            s = parts[1].strip() if len(parts) > 1 else ""
        if not s or s.startswith(("(", "[", "dyn ", "impl ")):
            return None
        return s or None

    _GENERIC_PARAM = re.compile(r"(?:^|[<,])\s*(?:const\s+)?([A-Za-z_][A-Za-z0-9_]*)")

    def _generic_params(*generics: Optional[str]) -> Set[str]:
        """Type/const parameter names declared by `<T: X, const N: usize>`
        clauses: a bare `T` there names the parameter, not a declaration."""
        out: Set[str] = set()
        for g in generics:
            for m in _GENERIC_PARAM.finditer(str(g or "")):
                out.add(m.group(1))
        return out

    # Exact module-qualified struct/enum/trait index (`module_path::Name`),
    # used only for parser output that carries no lexical scope (pre-PASS-35
    # binaries). PVIZ-173 (PASS-57): there is no repository-global
    # unique-simple-name fallback any more -- impl/supertrait/type-reference
    # targets resolve through RustTraitIdentityIndex scoping only. Items
    # declared inside function bodies (PVIZ-174) are not module-scope items.
    rust_fq_symbol_to_file: Dict[str, str] = {}

    if isinstance(parse_cache, dict) and parse_cache:
        for fe in fe_list:
            fe_id = to_posix(str(getattr(fe, "id", "") or "").strip())
            rec = _cache_get(fe)
            if rec is None or not _is_like_parsed_file(rec):
                continue

            module_path = str(getattr(rec, "module_path", "") or "").strip()
            if not module_path:
                continue
            for attr in ("structs", "enums", "traits"):
                for item in (getattr(rec, attr, None) or ()):
                    n = str(getattr(item, "name", "") or "").strip()
                    if not n or bool(getattr(item, "in_fn", False)):
                        continue
                    fq = f"{module_path}::{n}"
                    if fq not in rust_fq_symbol_to_file:
                        rust_fq_symbol_to_file[fq] = fe_id

    # PVIZ-119 (PASS-53): impl -> trait file edges use the canonical trait
    # identity resolver (analyzer/rust/rust_trait_identity.py, the same proof
    # the ownership supertypes use), keyed by canonical FileEntry ids. A
    # repository-global unique simple name is never evidence for this edge.
    trait_identity = None
    if isinstance(parse_cache, dict) and parse_cache:
        try:
            from analyzer.rust.rust_trait_identity import build_rust_trait_identity_index

            by_fe_id: Dict[str, Any] = {}
            for fe in fe_list:
                fe_id = to_posix(str(getattr(fe, "id", "") or "").strip())
                rec = _cache_get(fe)
                if fe_id and rec is not None and _is_like_parsed_file(rec):
                    by_fe_id[fe_id] = rec
            trait_identity = build_rust_trait_identity_index(by_fe_id)
        except Exception:
            trait_identity = None

    from analyzer.rust.rust_trait_identity import KIND_TRAIT, KIND_TYPE, rust_path_label

    def _impl_trait_target(impl: Any, *, src_file: str, trait_name: str) -> Tuple[str, Optional[str]]:
        """("internal", file) | ("same_file", None) | ("skip", None) |
        ("external", None) for one `impl Trait for T`."""
        if trait_identity is None:
            return "skip", None
        return _proof_target(trait_identity.resolve(src_file, impl), src_file=src_file, label=trait_name)

    index_root = str((getattr(idx, "meta", None) or {}).get("root") or "")

    def _glob_consumer_code(file_id: str) -> str:
        """PVIZ-229: `file_id`'s source with comments blanked ("" when
        unreadable -- no glob credit then)."""
        if not index_root:
            return ""
        try:
            from analyzer.occurrence_comments import strip_comments_for_occurrences
            path = Path(index_root) / file_id
            return strip_comments_for_occurrences(path, path.read_text(encoding="utf-8", errors="replace"))
        except Exception as _exc:
            swallowed("analyzer/rust/rust_build_artifacts:_glob_consumer_code", _exc)
            return ""

    def _proof_target(proof: Any, *, src_file: str, label: str) -> Tuple[str, Optional[str]]:
        """Map one RustTraitIdentityIndex outcome to an edge decision (shared
        by impl->trait and, PVIZ-173, supertrait bounds)."""
        if proof.proven:
            if not proof.trait_file or proof.trait_file == src_file:
                return "same_file", None
            return "internal", proof.trait_file
        if proof.resolution == "scope_unknown":
            # Pre-PASS-35 parser output (no lexical scope): only an exact
            # module-qualified declaration can be trusted.
            direct = rust_fq_symbol_to_file.get(label)
            if direct:
                return ("same_file", None) if direct == src_file else ("internal", direct)
            return "external", None
        if proof.resolution == "ambiguous":
            # Several internal candidates: neither an edge nor "external".
            return "skip", None
        # external / unresolved (prelude, macro, re-export chain) / unsupported
        return "external", None

    if isinstance(parse_cache, dict) and parse_cache:
        for fe in fe_list:
            src_file = to_posix(str(getattr(fe, "id", "") or "").strip())
            src = _map_node_id(src_file)
            if not src:
                continue

            rec = _cache_get(fe)
            if rec is None or not _is_like_parsed_file(rec):
                continue

            # impl Trait for Type -> edge to the proven trait declaration's
            # file, else a namespaced external reference; never a fabricated
            # "sym::" placeholder masquerading as a file id. PVIZ-187
            # (PASS-73): the internal edge carries the module-qualified
            # identities of the proven traits it implements
            # (`evidence.implemented_traits`), so the trait declaration in
            # the destination file is credited as used by dead-code analysis
            # (an unimplemented trait gets no such evidence).
            try:
                implemented: Dict[str, Set[str]] = {}
                for impl in (getattr(rec, "impls", None) or ()):
                    raw_trait = str(getattr(impl, "trait_name", None) or "").strip()
                    if not raw_trait:
                        continue
                    # `a :: Shape` -> `a::Shape`, `Visit < 'ast >` -> `Visit`
                    # (PVIZ-173: one label per trait path, not per token text)
                    trait_name = rust_path_label(raw_trait)
                    how, resolved = _impl_trait_target(impl, src_file=src_file, trait_name=trait_name)
                    if how == "internal" and resolved:
                        dst = _map_node_id(resolved)
                        if dst and dst != src:
                            ident = trait_identity.owner_identity(trait_identity.resolve(src_file, impl)) if trait_identity else None
                            implemented.setdefault(dst, set()).add(ident or trait_name)
                    elif how == "external":
                        _add_edge(
                            src,
                            f"ext::{trait_name}",
                            "rust:impl:trait:external",
                            0.3,
                            label=trait_name,
                            reason="rust_impl_trait_unresolved",
                        )
                for dst in sorted(implemented):
                    _add_edge(
                        src, dst, "rust:impl:trait", 0.8, reason="rust_impl_trait_resolved",
                        evidence={"implemented_traits": sorted(implemented[dst])},
                    )
            except Exception:
                pass

            # trait supertraits -> edge to bound (same resolve-or-external
            # policy as impl->trait). PVIZ-173 (PASS-57): resolved through the
            # trait identity index from the declaring trait's own scope;
            # lifetimes/`?Sized` are not trait relations; an ambiguous bound
            # gets no edge at all.
            try:
                for tr in (getattr(rec, "traits", None) or ()):
                    for st in (getattr(tr, "supertraits", None) or ()):
                        bound = str(st or "").strip()
                        if not bound or trait_identity is None:
                            continue
                        proof = trait_identity.resolve_path(src_file, bound, tr, kind=KIND_TRAIT)
                        if proof.resolution == "unsupported":
                            continue
                        label = rust_path_label(bound)
                        how, resolved = _proof_target(proof, src_file=src_file, label=label)
                        if how == "internal" and resolved:
                            dst = _map_node_id(resolved)
                            if dst and dst != src:
                                _add_edge(src, dst, "rust:trait:supertrait", 0.8, reason="rust_supertrait_resolved")
                        elif how == "external":
                            _add_edge(
                                src,
                                f"ext::{label}",
                                "rust:trait:supertrait:external",
                                0.3,
                                label=label,
                                reason="rust_supertrait_unresolved",
                            )
            except Exception:
                pass

            # type/reference relationships: struct fields, fn params/returns,
            # enum variant fields. Internal-only: unlike trait implementation,
            # a type reference that doesn't resolve internally is almost
            # always a stdlib/external type (String, Vec, Option, ...) and
            # emitting it would be noise, not signal. PVIZ-173 (PASS-57): each
            # path is resolved from its declaring item's scope (same module,
            # `use`, glob, crate/self/super path, function body) through the
            # trait/type identity index -- never by a repository-global
            # unique simple name; generic parameters are never types.
            # PVIZ-225 (PASS-79): each type_ref edge carries the
            # module-qualified identities of the types it names
            # (`evidence.referenced_types`), and every internal type a `use`
            # item resolves to (from the use's own scope, same resolver)
            # is recorded on that file's `rust:dep:internal` edge to the
            # declaring file -- or, with no such edge, on a type_ref edge.
            # Dead-code analysis credits these identities exactly, never by
            # simple name.
            try:
                scoped: List[Tuple[Any, str]] = []

                def _ref(owner: Any, ty: Any, params: Set[str]) -> None:
                    t = _base_type_path(ty)
                    if not t or t in params or t == "Self" or t.startswith("Self::"):
                        return
                    scoped.append((owner, t))

                for st in (getattr(rec, "structs", None) or ()):
                    params = _generic_params(getattr(st, "generics", None))
                    for f in (getattr(st, "fields_rich", None) or ()):
                        _ref(st, getattr(f, "ty", None), params)
                for en in (getattr(rec, "enums", None) or ()):
                    params = _generic_params(getattr(en, "generics", None))
                    for variant in (getattr(en, "variants_rich", None) or ()):
                        for f in (getattr(variant, "fields", None) or ()):
                            _ref(en, getattr(f, "ty", None), params)
                for fn in (getattr(rec, "functions", None) or ()):
                    params = _generic_params(getattr(fn, "generics", None))
                    for prm in (getattr(fn, "params_rich", None) or ()):
                        _ref(fn, getattr(prm, "ty", None), params)
                    _ref(fn, getattr(fn, "return_type", None), params)
                for impl in (getattr(rec, "impls", None) or ()):
                    params = _generic_params(getattr(impl, "generics", None))
                    for fn in (getattr(impl, "methods_rich", None) or ()):
                        fparams = params | _generic_params(getattr(fn, "generics", None))
                        for prm in (getattr(fn, "params_rich", None) or ()):
                            # PVIZ-188 (PASS-73): the receiver names no type
                            if str(getattr(prm, "name", "") or "").strip() == "self":
                                continue
                            _ref(impl, getattr(prm, "ty", None), fparams)
                        _ref(impl, getattr(fn, "return_type", None), fparams)

                def _type_target(owner: Any, t: str) -> Tuple[Optional[str], Optional[str]]:
                    """(declaring file, identity) of an internal type path
                    named in another file, else (None, None)."""
                    proof = trait_identity.resolve_path(src_file, t, owner, kind=KIND_TYPE)
                    if proof.proven and proof.trait_file and proof.trait_file != src_file:
                        return proof.trait_file, trait_identity.type_owner_identity(proof)
                    if proof.resolution == "scope_unknown":
                        label = rust_path_label(t)
                        direct = rust_fq_symbol_to_file.get(label)
                        if direct and direct != src_file:
                            return direct, label
                    return None, None

                resolved_types: Dict[str, Set[str]] = {}
                use_types: Dict[str, Set[str]] = {}
                if trait_identity is not None:
                    for owner, t in scoped:
                        target, ident = _type_target(owner, t)
                        if target:
                            idents = resolved_types.setdefault(target, set())
                            if ident:
                                idents.add(ident)
                    for use in (getattr(rec, "use_statements", None) or ()):
                        path = str(getattr(use, "path", "") or "").strip()
                        if not path or bool(getattr(use, "is_glob", False)) or not hasattr(use, "lexical_module_path"):
                            continue
                        target, ident = _type_target(use, path)
                        if target and ident:
                            use_types.setdefault(target, set()).add(ident)
                    # PVIZ-229 (PASS-89): a glob `use m::*;` names no type,
                    # so it is resolved against m's declared types: a type
                    # whose name occurs in this file's code (comments
                    # blanked) and that `resolve_path` proves from the
                    # glob's own scope (own declarations, explicit uses and
                    # competing globs win) is credited by its identity.
                    glob_uses = [u for u in (getattr(rec, "use_statements", None) or ())
                                 if bool(getattr(u, "is_glob", False)) and hasattr(u, "lexical_module_path")]
                    code = _glob_consumer_code(src_file) if glob_uses else ""
                    for use in glob_uses:
                        for name in trait_identity.glob_type_candidates(src_file, use):
                            if not re.search(r"(?<![A-Za-z0-9_])" + re.escape(name) + r"(?![A-Za-z0-9_])", code):
                                continue
                            target, ident = _type_target(use, name)
                            if target and ident:
                                use_types.setdefault(target, set()).add(ident)
                for resolved, idents in sorted(use_types.items()):
                    dst = _map_node_id(resolved)
                    if not dst or dst == src:
                        continue
                    dep_edge = edge_by_key.get((src, dst, internal_kind))
                    if dep_edge is not None:
                        ev = dep_edge.get("evidence")
                        ev = dict(ev) if isinstance(ev, dict) else {}
                        ev["referenced_types"] = sorted(set(ev.get("referenced_types") or ()) | idents)
                        dep_edge["evidence"] = ev
                    else:
                        resolved_types.setdefault(resolved, set()).update(idents)
                for resolved in sorted(resolved_types):
                    dst = _map_node_id(resolved)
                    if dst and dst != src:
                        idents = resolved_types[resolved]
                        _add_edge(
                            src, dst, "rust:type_ref", 0.5, reason="rust_type_ref_resolved",
                            evidence={"referenced_types": sorted(idents)} if idents else None,
                        )
            except Exception as _exc:
                swallowed("analyzer/rust/rust_build_artifacts:build_edges_from_folder_index", _exc)
                pass

            # derives -> edge to macro
            try:
                for st in (getattr(rec, "structs", None) or ()):
                    for d in (getattr(st, "derives", None) or ()):
                        dst0 = str(d or "").strip()
                        if dst0:
                            _add_edge(src, f"derive::{dst0}", "rust:derive", 0.5)
            except Exception:
                pass
            try:
                for en in (getattr(rec, "enums", None) or ()):
                    for d in (getattr(en, "derives", None) or ()):
                        dst0 = str(d or "").strip()
                        if dst0:
                            _add_edge(src, f"derive::{dst0}", "rust:derive", 0.5)
            except Exception:
                pass

            # mod declarations -> file/module declares "mod foo"
            if include_mod_edges:
                try:
                    for md in (getattr(rec, "mod_declarations", None) or ()):
                        name = str(getattr(md, "name", "") or "").strip()
                        if name:
                            _add_edge(src, f"sym::mod::{name}", "rust:mod:declares", 0.4)
                except Exception:
                    pass

            # raw attributes -> opt-in only (namespaced)
            if include_attr_edges:
                try:
                    for a in (getattr(rec, "attributes", None) or ()):
                        aa = str(a or "").strip()
                        if aa:
                            _add_edge(src, f"attr::{aa}", "rust:attribute", 0.2)
                except Exception:
                    pass

    # Deterministic edge order
    edges_out.sort(key=lambda e: (str(e.get("kind", "")), str(e.get("src", "")), str(e.get("dst", ""))))

    out = {
        "schema_version": "edges@v1",
        "language": "rust",
        "edges": edges_out,
        "meta": {
            "total": len(edges_out),
            "internal": sum(1 for e in edges_out if e.get("kind") == internal_kind),
            "rust_node_id_space": node_id_space,
            "internal_kind": internal_kind,
            "external_included": bool(include_external),
            "semantic_edges_included": bool(isinstance(parse_cache, dict) and parse_cache),
            "mod_decl_edges": bool(include_mod_edges and isinstance(parse_cache, dict) and parse_cache),
            "attribute_edges": bool(include_attr_edges and isinstance(parse_cache, dict) and parse_cache),
        },
    }
    return out