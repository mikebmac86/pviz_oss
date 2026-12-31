# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from collections import Counter
from typing import Any, Dict, List, Mapping

from .utils import node_files_from_nodes, node_ids_from_nodes, normalize_posix
from analyzer.language_registry import classify_filename as _classify_code_filename

def build_discovery(discovery_data: Mapping[str, Any], *, nodes: Mapping[str, Any]) -> Dict[str, Any]:
    meta = discovery_data.get("meta", {}) if isinstance(discovery_data.get("meta"), Mapping) else {}
    files = discovery_data.get("files", [])
    file_items: List[Mapping[str, Any]] = [x for x in files if isinstance(x, Mapping)]

    manifest_paths: List[str] = []
    langs_counter: Counter = Counter()
    code_files: List[tuple] = []     # (rel path, language family) of every discovered code file

    for it in file_items:
        rel: str | None = None
        for k in ("rel_posix", "relpath", "rel_path", "path", "file", "rel"):
            v = it.get(k)
            if isinstance(v, str) and v.strip():
                rel = v.strip()
                break
        if rel:
            manifest_paths.append(normalize_posix(rel))

        lang = it.get("lang") or it.get("language") or it.get("kind")
        if isinstance(lang, str) and lang.strip():
            langs_counter[lang.strip().lower()] += 1
            if rel and _classify_code_filename(rel.lower()) is not None:
                code_files.append((normalize_posix(rel), lang.strip().lower()))
        else:
            if isinstance(rel, str):
                low = rel.lower()
                family = _classify_code_filename(low)
                if family is not None:
                    langs_counter[family] += 1
                    code_files.append((normalize_posix(rel), family))
                elif low.endswith(".css"):
                    langs_counter["css"] += 1
                else:
                    langs_counter["other"] += 1

    manifest_set = set(manifest_paths)

    node_ids = node_ids_from_nodes(nodes)
    node_files = node_files_from_nodes(nodes)

    # --- Bundled language breakdown (from nodes) ---
    bundled_langs: Counter = Counter()

    for _nid, n in (nodes or {}).items():
        if not isinstance(n, Mapping):
            continue
        lang = n.get("lang")
        if isinstance(lang, str) and lang.strip():
            bundled_langs[lang.strip().lower()] += 1
        else:
            # fallback: infer from file path if present
            f = n.get("file") or n.get("node_id") or _nid
            if isinstance(f, str):
                low = f.lower()
                # PVIZ-162 (PASS-54): registry families, same as discovered_by_lang.
                family = _classify_code_filename(low)
                if family is not None:
                    bundled_langs[family] += 1
                elif low.endswith(".css"):
                    bundled_langs["css"] += 1
                else:
                    bundled_langs["other"] += 1

    bundled_languages = sorted(bundled_langs.keys())

    # Code files with no node of their own, by path (accuracy overhaul, trace review): `discovered_by_lang` folds .tsx into ts and .mjs into
    # js while a node's `lang` keeps them apart, and a Go node is a PACKAGE (its directory), so comparing the two language counts reported
    # files that are analysed as missing. A file is covered when a node names it, or (Go) a Go node sits in its directory.
    go_dirs = {n.get("file", "").rsplit("/", 1)[0] for n in (nodes or {}).values()
               if isinstance(n, Mapping) and str(n.get("lang") or "").lower() == "go" and isinstance(n.get("file"), str)}
    without_node: Counter = Counter()
    for rel, fam in code_files:
        if rel in node_files or rel in node_ids:
            continue
        if fam == "go" and rel.rsplit("/", 1)[0] in go_dirs:
            continue
        without_node[fam] += 1

    missing_by_node_id = sorted(manifest_set - node_ids)
    missing_by_file = sorted(manifest_set - node_files)

    missing = missing_by_file if len(missing_by_file) <= len(missing_by_node_id) else missing_by_node_id
    discovered_total = meta.get("total_files") if isinstance(meta.get("total_files"), int) else len(manifest_set)

    return {
        "meta": {
            "created_utc": meta.get("created_utc") or meta.get("created_at"),
            "scan_root": meta.get("scan_root"),
            "total_files": meta.get("total_files"),
        },
        "counts": {
            "discovered_total_files": discovered_total,
            "discovered_by_lang": dict(langs_counter),
            "bundled_nodes": len(node_ids),
            "bundled_by_lang": dict(bundled_langs),
            "bundled_languages": bundled_languages,
            "missing_files_count": len(missing),
            "missing_by_node_id_count": len(missing_by_node_id),
            "missing_by_file_count": len(missing_by_file),
            "code_files_without_a_node_by_lang": dict(sorted(without_node.items())),
        },
        # REMEDIATION Phase 5 item 3: what the ignore policy left out (per reason and language) and how
        # many analysed files a generator wrote (analyzer/ignore_policy.py).
        **({"not_analysed": dict(meta["not_analysed"])} if isinstance(meta.get("not_analysed"), Mapping) else {}),
        **({"generated_files": dict(meta["generated_files"])} if isinstance(meta.get("generated_files"), Mapping) else {}),
        **({"ignore_policy": dict(meta["ignore_policy"])} if isinstance(meta.get("ignore_policy"), Mapping) else {}),
    }
