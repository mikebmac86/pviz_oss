# SPDX-License-Identifier: AGPL-3.0-only
"""Read one run's kept outputs outside the measured container (P8, PVIZ-RELAUNCH-012). Standard library only.

usage: python inspect_bundle.py BUNDLE_DIR OUT_JSON
BUNDLE_DIR is a run's bundle/ (analyze_capped.py copies bundle.json, bundle.compressed.json and the side
files there). Writes: analysis health, pipeline degradations, languages and per-language fidelity from
the bundle meta; graph node / edge counts (and the most frequent node and edge kinds); per file the raw
SHA-256 and the normalized SHA-256 of compare_bundles.py (run-specific fields removed; `norm_noengine`
also drops the injected engine identity; `norm_content` also the checkout-derived source mtimes). Equal normalized digests between runs mean identical outputs,
so determinism and cross-version identity are checked without keeping the bundles.
"""
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

VOLATILE = {"generated_at", "created_utc", "job_id", "bundle_path"}


def norm(x, drop):
    if isinstance(x, dict):
        return {k: norm(v, drop) for k, v in x.items() if k not in drop}
    if isinstance(x, list):
        return [norm(v, drop) for v in x]
    return x


def drop_checkout_mtimes(obj):
    """P9 (PVIZ-RELAUNCH-013) E2: the source files' modification times (folders.files.<f>.mtime and
    nodes.<id>.facts.mtime) are those of the git checkout, so two checkouts of one commit differ there
    (P8 REGRESSION_RESULTS.md, determinism). Only these two fields are removed; the file content hash
    beside them, the graph, the language coverage and every other field are compared as before."""
    if not isinstance(obj, dict):
        return obj
    files = (obj.get("folders") or {}).get("files") if isinstance(obj.get("folders"), dict) else None
    for entry in (files.values() if isinstance(files, dict) else ()):
        if isinstance(entry, dict):
            entry.pop("mtime", None)
    nodes = obj.get("nodes")
    if isinstance(nodes, dict) and isinstance(nodes.get("schema"), list) and isinstance(nodes.get("rows"), list):
        # the compressed bundle: node rows, the facts in the column the legend names "fc" (facts)
        col = nodes["schema"].index("fc") if "fc" in nodes["schema"] else None
        for row in nodes["rows"] if col is not None else ():
            if isinstance(row, list) and len(row) > col and isinstance(row[col], dict):
                row[col].pop("mtime", None)
        return obj
    for node in (nodes.values() if isinstance(nodes, dict) else ()):
        facts = node.get("facts") if isinstance(node, dict) else None
        if isinstance(facts, dict):
            facts.pop("mtime", None)
    return obj


def digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def raw_sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def kinds(items, keys=("kind", "type")):
    c = Counter()
    seq = items.values() if isinstance(items, dict) else (items or [])
    for it in seq:
        if isinstance(it, dict):
            c[next((str(it[k]) for k in keys if it.get(k) is not None), "?")] += 1
    return dict(c.most_common(12))


def main():
    d, out = Path(sys.argv[1]), Path(sys.argv[2])
    info = {"files": {}}
    for p in sorted(d.glob("*.json")):
        obj = json.loads(p.read_text(encoding="utf-8"))
        info["files"][p.name] = {"bytes": p.stat().st_size, "sha256": raw_sha(p),
                                 "norm": digest(norm(obj, VOLATILE)),
                                 "norm_noengine": digest(norm(obj, VOLATILE | {"pviz_engine"})),
                                 # P9: also without the checkout-derived source mtimes
                                 "norm_content": digest(norm(drop_checkout_mtimes(obj), VOLATILE | {"pviz_engine"}))}
        if p.name == "bundle.json":
            meta = obj.get("meta") or {}
            info["analysis_health"] = meta.get("analysis_health")
            info["pipeline_degradations"] = meta.get("pipeline_degradations") or []
            info["languages"] = meta.get("languages")
            info["language_analysis"] = [{k: x.get(k) for k in ("language", "engine_used", "availability", "fidelity",
                                                                 "degraded", "files", "reason")}
                                         for x in (meta.get("language_analysis") or []) if isinstance(x, dict)]
            nodes, edges = obj.get("nodes"), obj.get("edges")
            info["graph"] = {"nodes": len(nodes) if isinstance(nodes, (list, dict)) else None,
                             "edges": len(edges) if isinstance(edges, (list, dict)) else None,
                             "node_kinds": kinds(nodes), "edge_kinds": kinds(edges)}
            info["top_level_keys"] = sorted(obj.keys())
        del obj
    out.write_text(json.dumps(info, indent=1))
    print(json.dumps({"health": info.get("analysis_health"), "graph": {k: (info.get("graph") or {}).get(k)
                                                                       for k in ("nodes", "edges")}}))


if __name__ == "__main__":
    main()
