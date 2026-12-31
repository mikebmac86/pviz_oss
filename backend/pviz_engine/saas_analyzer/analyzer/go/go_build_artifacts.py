# SPDX-License-Identifier: AGPL-3.0-only
# backend/saas_analyzer/analyzer/go/build_artifacts.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

"""
Go artifact builders (FolderIndex -> NodeFacts + Edges).

This module must NOT invent its own normalization rules.
All normalization/classification/resolution lives in:
  - analyzer/go/canonical_go.py

Inputs:
  - Go FolderIndex (FolderIndex.files: "<pkgid>::<relfile>" -> FileEntry)
    where FileEntry.id is the package-id (import path) and
    FileEntry.imports_internal is already canonicalized package-id space.

Outputs:
  - NodeFacts object
    - scc_id / scc_size are computed from the Go package dependency graph
  - Edges object (edges@v1 compatible shape)
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.degree_counts import apply_degree_fields, count_importers
from analyzer.scc_labels import scc_from_deps
from analyzer_store.types import FileEntry, FolderIndex, NODEFACTS_SCHEMA

from analyzer.go.go_canonical import (
    normalize_import_spec,
    normalize_module_path,
    build_internal_edge_scopes_from_folder_index,
)

from analyzer.go.go_nodefacts_symbols import parse_symbols_for_nodefacts
from analyzer.go.go_module_layout import GoImportResolver

try:
    from diagnostics.logging import log_event  # type: ignore
except Exception:  # pragma: no cover
    def log_event(*_a, **_k):
        return

def _stable_unique_strs(vals: Iterable[str]) -> Tuple[str, ...]:
    s: Set[str] = set()
    for v in vals or ():
        if not v:
            continue
        vv = str(v).strip()
        if vv:
            s.add(vv)
    return tuple(sorted(s))


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(value)
    except Exception:
        return default


def _safe_nonnegative_int(value: Any, default: int = 0) -> int:
    return max(_safe_int(value, default), 0)


def _comment_pct(comment_lines: int, loc: int) -> Optional[float]:
    return (comment_lines / loc) if loc else None


def _upgrade_parse_status(cur: str, new: str) -> str:
    cur = (cur or "").strip() or "ok"
    new = (new or "").strip() or "ok"
    rank = {"ok": 0, "warn": 1, "error": 2}
    return new if rank.get(new, 0) > rank.get(cur, 0) else cur


def _go_file_is_test(fe: FileEntry) -> bool:
    """
    Return whether a Go FolderIndex record originates from a test source file.

    Newer FolderIndexes persist this under language_facts["go"]["is_test_file"].
    The filename fallback keeps production SCC computation correct for older
    FolderIndexes that predate that metadata.
    """
    try:
        language_facts = getattr(fe, "language_facts", {}) or {}
        go_facts = language_facts.get("go", {}) if isinstance(language_facts, dict) else {}
        raw = go_facts.get("is_test_file") if isinstance(go_facts, dict) else None
        if raw is not None:
            return bool(raw)
    except Exception as _exc:
        swallowed("analyzer/go/go_build_artifacts:_go_file_is_test", _exc)
        pass

    try:
        return str(getattr(fe, "file", "") or "").replace("\\", "/").endswith("_test.go")
    except Exception as _exc:
        swallowed("analyzer/go/go_build_artifacts:_go_file_is_test", _exc)
        return False


def _pkg_name_from_id(pkg_id: str) -> str:
    s = normalize_import_spec(pkg_id)
    if not s:
        return ""
    return s.rsplit("/", 1)[-1]


def _stub_pkg_node(pkg_id: str) -> Dict[str, Any]:
    pid = normalize_import_spec(pkg_id)
    return {
        "id": pid,
        "name": _pkg_name_from_id(pid) or pid,
        "language": "go",
        "lang": "go",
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
        "crosstalk_candidates_go_v1": (),
    }


def _chunked(seq: Sequence[Path], n: int) -> Iterable[List[Path]]:
    if n <= 0:
        yield list(seq)
        return
    buf: List[Path] = []
    for p in seq:
        buf.append(p)
        if len(buf) >= n:
            yield buf
            buf = []
    if buf:
        yield buf


def _maybe_preload_go_ast_batch(
    *,
    repo_root: Path,
    files: Sequence[FileEntry],
    cfg: Any,
) -> None:
    try:
        enable = bool(getattr(cfg, "enable_go_ast", False))
        if not enable:
            return
    except Exception:
        return

    try:
        from analyzer.go.go_parse_dispatch import get_go_batch_parser
    except Exception:
        return

    try:
        include_docs = bool(getattr(cfg, "goextract_include_docs", True))
        include_imports = bool(getattr(cfg, "goextract_include_imports", True))
        include_build = bool(getattr(cfg, "goextract_include_build", True))
        timeout_s = int(getattr(cfg, "goextract_timeout_s", 180) or 180)
        batch_size = int(getattr(cfg, "goextract_batch_size", 0) or 0)
        goextract_bin = getattr(cfg, "goextract_bin", None)
    except Exception:
        include_docs, include_imports, include_build, timeout_s, batch_size, goextract_bin = True, True, True, 180, 0, None

    abs_paths: List[Path] = []
    for fe in files:
        try:
            rel = str(getattr(fe, "file", "") or "").strip()
            if not rel or not rel.lower().endswith(".go"):
                continue

            eligible = bool(getattr(fe, "eligible", True))
            allow_oversize = bool(getattr(cfg, "allow_oversize_files", False))
            if not eligible and not allow_oversize:
                continue

            abs_paths.append((repo_root / rel).resolve(strict=False))
        except Exception:
            continue

    if not abs_paths:
        return

    try:
        bp = get_go_batch_parser()

        try:
            if goextract_bin:
                bp.helper_bin = Path(goextract_bin)  # type: ignore[attr-defined]
        except Exception:
            pass

        total = 0
        for chunk in _chunked(abs_paths, batch_size):
            bp.load_batch(
                chunk,
                include_docs=include_docs,
                include_imports=include_imports,
                include_build=include_build,
                timeout_s=timeout_s,
            )
            total += len(chunk)

        log_event(
            "GO:ast_batch_preloaded",
            files=total,
            docs=bool(include_docs),
            imports=bool(include_imports),
            build=bool(include_build),
            chunk_size=int(batch_size or 0),
        )
    except Exception as e:
        log_event("GO:ast_batch_preload_failed", err=f"{type(e).__name__}: {e}"[:200])


def build_nodefacts_from_folder_index(
    idx: FolderIndex,
    *,
    repo_root: Path,
    cfg: Any,
    module_path: Optional[str] = None,
) -> Dict[str, Any]:
    t0 = None
    try:
        import time
        t0 = time.perf_counter()
    except Exception:
        t0 = None

    repo_root = Path(repo_root).absolute()
    mp = normalize_module_path(module_path)

    files_map = getattr(idx, "files", {}) or {}
    files_list: List[FileEntry] = [fe for fe in files_map.values() if isinstance(fe, FileEntry)]

    _maybe_preload_go_ast_batch(repo_root=repo_root, files=files_list, cfg=cfg)

    pkg_loc_total: Dict[str, int] = {}
    pkg_sloc_total: Dict[str, int] = {}
    pkg_comment_lines_total: Dict[str, int] = {}
    pkg_blank_lines_total: Dict[str, int] = {}
    pkg_file_count: Dict[str, int] = {}
    pkg_imports_all_raw: Dict[str, Set[str]] = {}
    pkg_imports_external: Dict[str, Set[str]] = {}
    by_pkg: Dict[str, Dict[str, Any]] = {}
    pkg_rep_file: Dict[str, str] = {}
    pkg_declared_name: Dict[str, str] = {}
    # PVIZ-102 (PASS-37): Go dead-code identity facts. NodeFacts nodes are
    # PACKAGE ids while ownership/call-graph evidence is keyed by FILE id;
    # these let analyzer/go/go_dead_code_identity.py join the two exactly.
    pkg_member_files: Dict[str, Set[str]] = {}
    # PVIZ-154 (PASS-53): member files that are Go test sources (_test.go).
    pkg_test_member_files: Dict[str, Set[str]] = {}
    pkg_free_functions: Dict[str, Set[str]] = {}
    # PVIZ-128 (PASS-44): pkg -> bucket -> name -> {(member file, line)}.
    pkg_symbol_sites: Dict[str, Dict[str, Dict[str, Set[Tuple[str, int]]]]] = {}

    parsed_ok = 0
    parsed_warn = 0
    parsed_err = 0

    for fe in files_list:
        pkg_id = normalize_import_spec(getattr(fe, "id", "") or "")
        rel_file = str(getattr(fe, "file", "") or "").strip()
        if not pkg_id or not rel_file:
            continue

        fe_loc = _safe_nonnegative_int(getattr(fe, "loc", None), 0)
        fe_sloc = _safe_nonnegative_int(getattr(fe, "sloc", None), 0)
        fe_comment_lines = _safe_nonnegative_int(getattr(fe, "comment_lines", None), 0)
        fe_blank_lines = _safe_nonnegative_int(getattr(fe, "blank_lines", None), 0)

        pkg_loc_total[pkg_id] = pkg_loc_total.get(pkg_id, 0) + fe_loc
        pkg_sloc_total[pkg_id] = pkg_sloc_total.get(pkg_id, 0) + fe_sloc
        pkg_comment_lines_total[pkg_id] = pkg_comment_lines_total.get(pkg_id, 0) + fe_comment_lines
        pkg_blank_lines_total[pkg_id] = pkg_blank_lines_total.get(pkg_id, 0) + fe_blank_lines

        if pkg_id not in pkg_declared_name or pkg_declared_name[pkg_id].endswith("_test"):
            try:
                go_facts_fe = (getattr(fe, "language_facts", None) or {}).get("go", {})
                declared = str(go_facts_fe.get("declared_package") or "").strip()
                # accuracy overhaul (Go): the package's own name, not that of an external test package
                # (`package promql_test`) whose file happened to come first in the directory
                if declared and (pkg_id not in pkg_declared_name or not declared.endswith("_test")):
                    pkg_declared_name[pkg_id] = declared
            except Exception as _exc:
                swallowed("analyzer/go/go_build_artifacts:build_nodefacts_from_folder_index", _exc)
                pass
        pkg_file_count[pkg_id] = pkg_file_count.get(pkg_id, 0) + 1

        raw_acc = pkg_imports_all_raw.setdefault(pkg_id, set())
        for raw in (getattr(fe, "imports_all", None) or ()):
            spec = normalize_import_spec(raw or "")
            if spec:
                raw_acc.add(spec)

        ext_acc = pkg_imports_external.setdefault(pkg_id, set())
        for raw in (getattr(fe, "imports_external", None) or ()):
            spec = normalize_import_spec(raw or "")
            if spec:
                ext_acc.add(spec)

        abs_path = (repo_root / rel_file).absolute()
        syms = parse_symbols_for_nodefacts(abs_path, cfg)

        status = _upgrade_parse_status(
            str(getattr(fe, "parse_status", "ok") or "ok"),
            syms.parse_status,
        )

        if status == "ok":
            parsed_ok += 1
        elif status == "warn":
            parsed_warn += 1
        else:
            parsed_err += 1

        if pkg_id not in by_pkg:
            by_pkg[pkg_id] = {
                "id": pkg_id,
                "name": _pkg_name_from_id(pkg_id) or pkg_id,
                "language": "go",
                "lang": "go",
                "imports": (),
                "exports": (),
                "imports_all_raw": (),
                "imports_external": (),
                "language_facts": {},
                "classes": (),
                "functions": (),
                "globals": (),
                "gen_seq": 0,
                "importers_count": 0,
                "dependencies_count": 0,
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
                "crosstalk_candidates_go_v1": (),
            }
            pkg_rep_file[pkg_id] = rel_file
        else:
            node0 = by_pkg[pkg_id]
            node0["parse_status"] = _upgrade_parse_status(node0.get("parse_status", "ok"), status)

            try:
                cur = pkg_rep_file.get(pkg_id) or node0.get("file") or ""
                if rel_file and (not cur or rel_file < cur):
                    pkg_rep_file[pkg_id] = rel_file
                    node0["file"] = rel_file
            except Exception as _exc:
                swallowed("analyzer/go/go_build_artifacts:build_nodefacts_from_folder_index", _exc)
                pass

            try:
                if node0.get("size_bytes") is None and getattr(fe, "size_bytes", None) is not None:
                    node0["size_bytes"] = getattr(fe, "size_bytes", None)
            except Exception as _exc:
                swallowed("analyzer/go/go_build_artifacts:build_nodefacts_from_folder_index", _exc)
                pass

            try:
                if node0.get("mtime") is None and getattr(fe, "mtime", None) is not None:
                    node0["mtime"] = getattr(fe, "mtime", None)
            except Exception as _exc:
                swallowed("analyzer/go/go_build_artifacts:build_nodefacts_from_folder_index", _exc)
                pass

        node = by_pkg[pkg_id]
        node["exports"] = _stable_unique_strs(tuple(node.get("exports", ())) + tuple(syms.exports))
        node["classes"] = _stable_unique_strs(tuple(node.get("classes", ())) + tuple(syms.classes))
        node["functions"] = _stable_unique_strs(tuple(node.get("functions", ())) + tuple(syms.functions))
        node["globals"] = _stable_unique_strs(tuple(node.get("globals", ())) + tuple(syms.globals))
        pkg_member_files.setdefault(pkg_id, set()).add(rel_file)
        if _go_file_is_test(fe):
            pkg_test_member_files.setdefault(pkg_id, set()).add(rel_file)
        pkg_free_functions.setdefault(pkg_id, set()).update(getattr(syms, "free_functions", ()) or ())
        sites = pkg_symbol_sites.setdefault(pkg_id, {})
        for bucket, sym_name, sym_line in getattr(syms, "symbol_lines", ()) or ():
            sites.setdefault(bucket, {}).setdefault(sym_name, set()).add((rel_file, int(sym_line)))

    # Keep the complete package graph for import/query facts and emitted edges.
    # Build a second graph only for architectural SCCs: Go test files may legally
    # create relationships that would look cyclic if they were merged into the
    # production package graph.
    deps_by_pkg: Dict[str, Set[str]] = {}
    production_deps_by_pkg: Dict[str, Set[str]] = {}
    test_origin_internal_edge_count = 0

    for fe in files_list:
        src = normalize_import_spec(getattr(fe, "id", "") or "")
        if not src:
            continue

        deps = deps_by_pkg.setdefault(src, set())
        is_test_file = _go_file_is_test(fe)
        production_deps = None if is_test_file else production_deps_by_pkg.setdefault(src, set())

        for dst0 in (getattr(fe, "imports_internal", None) or ()):
            dst = normalize_import_spec(dst0 or "")
            if not dst or dst == src:
                continue

            deps.add(dst)
            if production_deps is not None:
                production_deps.add(dst)
            else:
                test_origin_internal_edge_count += 1

    # One count per distinct (importing package, imported package) pair.
    importers_count = count_importers(dst for deps in deps_by_pkg.values() for dst in deps)

    for src, deps in deps_by_pkg.items():
        if src not in by_pkg:
            by_pkg[src] = _stub_pkg_node(src)
        for dst in deps:
            if dst not in by_pkg:
                by_pkg[dst] = _stub_pkg_node(dst)

    # Public SCC fields describe production architecture only. Test-origin
    # imports remain available in deps_by_pkg and emitted edges, but do not
    # manufacture package cycles in scc_id / scc_size.
    scc_id_by_node, scc_size_by_id = scc_from_deps(
        by_pkg.keys(),
        production_deps_by_pkg,
    )

    for pkg_id, node in by_pkg.items():
        deps = deps_by_pkg.get(pkg_id, set())

        loc_total = int(pkg_loc_total.get(pkg_id, 0))
        comment_total = int(pkg_comment_lines_total.get(pkg_id, 0))

        node["imports"] = tuple(sorted(deps))
        imports_all_raw = tuple(sorted(pkg_imports_all_raw.get(pkg_id, set())))
        imports_external = tuple(sorted(pkg_imports_external.get(pkg_id, set())))

        node["imports_all_raw"] = imports_all_raw
        node["imports_external"] = imports_external
        apply_degree_fields(node, pkg_id, deps, importers_count)

        sid = scc_id_by_node.get(pkg_id, pkg_id)
        node["scc_id"] = sid
        node["scc_size"] = scc_size_by_id.get(sid, 1)

        node["loc"] = loc_total
        node["sloc"] = int(pkg_sloc_total.get(pkg_id, 0))
        node["comment_lines"] = comment_total
        node["blank_lines"] = int(pkg_blank_lines_total.get(pkg_id, 0))
        node["comment_pct"] = _comment_pct(comment_total, loc_total)

        node["file_count"] = int(pkg_file_count.get(pkg_id, 0))

        go_facts: Dict[str, Any] = {
            "package_id": pkg_id,
            "scc_scope": "production_only",
        }

        if mp:
            go_facts["module_path"] = mp

        if node.get("file"):
            go_facts["representative_file"] = node.get("file")

        if imports_all_raw:
            go_facts["imports"] = list(imports_all_raw)

        if imports_external:
            go_facts["imports_external"] = list(imports_external)

        if node.get("exports"):
            go_facts["exports"] = list(node.get("exports") or ())

        if node.get("classes"):
            go_facts["classes"] = list(node.get("classes") or ())

        if node.get("functions"):
            go_facts["functions"] = list(node.get("functions") or ())

        if node.get("globals"):
            go_facts["globals"] = list(node.get("globals") or ())

        if pkg_member_files.get(pkg_id):
            go_facts["member_files"] = sorted(pkg_member_files[pkg_id])
            # PVIZ-154 (PASS-53): package-level test provenance comes from ALL
            # member files, never the representative `file` (the
            # lexicographically smallest member, often `a_test.go`): the
            # package is a test module only if every member is a test file
            # (Kotlin node is_test parity). Published explicitly so
            # summary.node_is_test never falls back to the filename.
            test_members = pkg_test_member_files.get(pkg_id, set())
            pkg_is_test = len(test_members) == len(pkg_member_files[pkg_id])
            node["is_test"] = pkg_is_test
            go_facts["is_test_file"] = pkg_is_test
            if test_members:
                go_facts["test_member_files"] = sorted(test_members)
            # Exact call-graph identity of each package-level function (the
            # callee_symbol qualifier is the bare name), consumed by
            # dead_code._exact_function_symbols: a call to method T.Name never
            # credits a free function Name.
            go_facts["function_symbols"] = {
                name: [name] for name in sorted(pkg_free_functions.get(pkg_id, ()))
            }
            # Exact declaration site(s) of every package-level symbol, so a
            # finding on a multi-file package node reports the member file
            # and line it is declared at (PVIZ-128) and is test-like only if
            # that file is (PVIZ-130). Several sites = build-tag variants.
            go_facts["symbol_locations"] = {
                bucket: {
                    name: [[f, ln] for f, ln in sorted(sites)]
                    for name, sites in sorted(by_name.items())
                }
                for bucket, by_name in sorted(pkg_symbol_sites.get(pkg_id, {}).items())
            }
        node["language_facts"] = {
            "go": go_facts,
        }

    nodes = {k: by_pkg[k] for k in sorted(by_pkg.keys())}

    loc_total_all = int(sum(pkg_loc_total.values()))
    sloc_total_all = int(sum(pkg_sloc_total.values()))
    comment_lines_total_all = int(sum(pkg_comment_lines_total.values()))
    blank_lines_total_all = int(sum(pkg_blank_lines_total.values()))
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
        "language": "go",
        "nodes": nodes,
        "meta": {
            "module_path": mp or "",
            "packages": len(nodes),
            "files_indexed": len(files_map),
            "parse_ok": parsed_ok,
            "parse_warn": parsed_warn,
            "parse_err": parsed_err,
            "nodes_with_imports_all_raw": int(nodes_with_raw_imports),
            "raw_import_specs_total": int(raw_import_specs_total),
            "nodes_with_imports_external": int(nodes_with_external_imports),
            "external_import_specs_total": int(external_import_specs_total),
            "nodes_with_language_facts": int(nodes_with_language_facts),
            "scc_scope": "production_only",
            "test_origin_internal_edges_excluded_from_scc": int(test_origin_internal_edge_count),
            "loc_total": loc_total_all,
            "sloc_total": sloc_total_all,
            "comment_lines_total": comment_lines_total_all,
            "blank_lines_total": blank_lines_total_all,
            "comment_pct": _comment_pct(comment_lines_total_all, loc_total_all),
        },
    }

    try:
        if t0 is not None:
            import time
            log_event(
                "GO:nodefacts_built",
                packages=len(nodes),
                loc_total=loc_total_all,
                sloc_total=sloc_total_all,
                comment_lines_total=comment_lines_total_all,
                blank_lines_total=blank_lines_total_all,
                nodes_with_imports_all_raw=int(nodes_with_raw_imports),
                raw_import_specs_total=int(raw_import_specs_total),
                external_import_specs_total=int(external_import_specs_total),
                nodes_with_language_facts=int(nodes_with_language_facts),
                scc_scope="production_only",
                test_origin_internal_edges_excluded_from_scc=int(test_origin_internal_edge_count),
                ms=int((time.perf_counter() - t0) * 1000),
            )
    except Exception:
        pass

    # Publish package-level export/declared-name indexes for the edges
    # builder: resolving a selector-qualified reference (`pkg.Name`) to a
    # canonical internal edge requires knowing (a) what package a given
    # import alias/qualifier actually refers to, and (b) whether `Name` is
    # really a known export of that package, rather than guessing.
    try:
        setattr(cfg, "go_pkg_exports", {k: set(v.get("exports") or ()) for k, v in nodes.items()})
        setattr(cfg, "go_pkg_declared_name", dict(pkg_declared_name))
    except Exception as _exc:
        swallowed("analyzer/go/go_build_artifacts:build_nodefacts_from_folder_index", _exc)
        pass

    return out


def _effective_import_qualifier(
    *,
    spec: str,
    alias: str,
    resolved_internal: Optional[str],
    pkg_declared_name: Mapping[str, str],
) -> str:
    """
    Determine the identifier Go source code actually uses to qualify
    references to this import (`qualifier.Name`).

    An explicit alias always wins. Otherwise, for an import that resolves
    internally, use that package's real declared name (known for certain,
    since we parsed it) rather than guessing from the import path's last
    segment, which is not always the declared package name.
    """
    a = (alias or "").strip()
    if a and a not in ("_", "."):
        return a
    if resolved_internal:
        declared = pkg_declared_name.get(resolved_internal)
        if declared:
            return declared
    return spec.rsplit("/", 1)[-1] if spec else ""


def build_edges_from_folder_index(
    idx: FolderIndex,
    *,
    module_path: Optional[str] = None,
    internal_only: bool = True,
    include_external: bool = False,
    drop_self_edges: bool = True,
    cfg: Any = None,
) -> Dict[str, Any]:
    mp = normalize_module_path(module_path)

    edges_out: List[Dict[str, object]] = []
    seen: Set[Tuple[str, str, str]] = set()

    def _add_edge(
        src: str,
        dst: str,
        kind: str,
        confidence: float,
        *,
        label: Optional[str] = None,
        spec: Optional[str] = None,
        reason: Optional[str] = None,
        scope: Optional[Dict[str, bool]] = None,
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
        if scope is not None:
            edge["scope"] = {
                "production": bool(scope.get("production")),
                "test": bool(scope.get("test")),
            }

        edges_out.append(edge)

    files = getattr(idx, "files", {}) or {}

    internal_edge_scopes: List[Dict[str, Any]] = []

    if internal_only:
        internal_edge_scopes = build_internal_edge_scopes_from_folder_index(
            idx,
            drop_self_edges=drop_self_edges,
        )
        for record in internal_edge_scopes:
            src = str(record.get("src") or "")
            dst = str(record.get("dst") or "")
            raw_scope = record.get("scope")
            scope = raw_scope if isinstance(raw_scope, dict) else {}
            kind = "go:import:internal"
            _add_edge(
                src,
                dst,
                kind,
                0.8,
                reason="go_import_internal",
                scope={
                    "production": bool(scope.get("production")),
                    "test": bool(scope.get("test")),
                },
            )

    # -------------------------
    # SEMANTIC EDGES (calls / constructs / type_ref / embeds)
    # -------------------------
    # goextract only emits selector-qualified (`pkg.Name`) evidence (see
    # SelectorRef in main.go): Go's canonical node is per-package, so an
    # unqualified reference is always same-node and carries no edge signal.
    # Resolve each qualifier to an internal package using the file's own
    # imports (alias, or the target's real declared package name), then
    # require the referenced name to be a confirmed export of that package
    # before emitting an edge. Unresolved qualifiers (local variables,
    # receivers, external packages) are omitted rather than guessed.
    go_pkg_exports: Dict[str, Set[str]] = dict(getattr(cfg, "go_pkg_exports", {}) or {}) if cfg else {}
    go_pkg_declared_name: Dict[str, str] = dict(getattr(cfg, "go_pkg_declared_name", {}) or {}) if cfg else {}

    if go_pkg_exports:
        # PVIZ-218 (PASS-81): per importing file's module visibility.
        import_resolver = GoImportResolver(files.values(), mp)

        for _k, fe in files.items():
            src = normalize_import_spec(getattr(fe, "id", "") or "")
            if not src:
                continue

            go_facts = (getattr(fe, "language_facts", None) or {}).get("go", {})
            if not isinstance(go_facts, Mapping):
                continue

            is_test_file = _go_file_is_test(fe)
            scope = {"production": not is_test_file, "test": is_test_file}

            qualifier_to_pkg: Dict[str, str] = {}
            for imp in go_facts.get("imports_structured") or ():
                if not isinstance(imp, Mapping):
                    continue
                spec = normalize_import_spec(str(imp.get("path") or ""))
                alias = str(imp.get("alias") or "")
                if not spec:
                    continue

                rr = import_resolver.resolve(fe, spec)
                resolved = rr.resolved if rr.kind == "internal" else None
                if not resolved or resolved == src:
                    continue

                qualifier = _effective_import_qualifier(
                    spec=spec,
                    alias=alias,
                    resolved_internal=resolved,
                    pkg_declared_name=go_pkg_declared_name,
                )
                if qualifier:
                    qualifier_to_pkg[qualifier] = resolved

            def _emit_selector_edges(field: str, kind: str, confidence: float, reason: str) -> None:
                for rec in go_facts.get(field) or ():
                    if not isinstance(rec, Mapping):
                        continue
                    qualifier = str(rec.get("qualifier") or "")
                    name = str(rec.get("name") or "")
                    if not qualifier or not name:
                        continue

                    dst = qualifier_to_pkg.get(qualifier)
                    if not dst or dst == src:
                        continue

                    if name not in go_pkg_exports.get(dst, set()):
                        continue

                    _add_edge(src, dst, kind, confidence, reason=reason, scope=scope)

            _emit_selector_edges("refs_embed", "go:embeds", 0.85, "go_embeds_resolved")
            _emit_selector_edges("refs_construct", "go:constructs", 0.75, "go_constructs_resolved")
            _emit_selector_edges("refs_call", "go:calls", 0.55, "go_calls_resolved_heuristic")
            _emit_selector_edges("refs_type", "go:type_ref", 0.5, "go_type_ref_resolved")

    if include_external:
        external_resolver = GoImportResolver(files.values(), mp)

        for _k, fe in files.items():
            src = normalize_import_spec(getattr(fe, "id", "") or "")
            if not src:
                continue

            for raw in (getattr(fe, "imports_all", None) or ()):
                spec = normalize_import_spec(raw or "")
                if not spec:
                    continue

                rr = external_resolver.resolve(fe, spec)

                if rr.kind == "internal":
                    continue

                kind = f"go:import:{rr.kind}"
                dst = spec

                _add_edge(
                    src,
                    dst,
                    kind,
                    0.4,
                    label=spec,
                    spec=spec,
                    reason=f"go_import_{rr.kind}",
                )

    edges_out.sort(key=lambda e: (str(e.get("kind", "")), str(e.get("src", "")), str(e.get("dst", ""))))

    out = {
        "schema_version": "edges@v1",
        "language": "go",
        "edges": edges_out,
        "meta": {
            "module_path": mp or "",
            "total": len(edges_out),
            "internal": sum(1 for e in edges_out if e.get("kind") == "go:import:internal"),
            "internal_scope_production_only": sum(
                1
                for record in internal_edge_scopes
                if bool((record.get("scope") or {}).get("production"))
                and not bool((record.get("scope") or {}).get("test"))
            ),
            "internal_scope_test_only": sum(
                1
                for record in internal_edge_scopes
                if not bool((record.get("scope") or {}).get("production"))
                and bool((record.get("scope") or {}).get("test"))
            ),
            "internal_scope_both": sum(
                1
                for record in internal_edge_scopes
                if bool((record.get("scope") or {}).get("production"))
                and bool((record.get("scope") or {}).get("test"))
            ),
        },
    }
    return out