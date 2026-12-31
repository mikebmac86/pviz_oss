# SPDX-License-Identifier: AGPL-3.0-only
"""Compare the analysis outputs of two profiled runs (P7 correctness gate). Standard library only.

usage: python3 compare_bundles.py RUN_A RUN_B
Each RUN has bundle/ (kept with PROF_KEEP_BUNDLE=1): bundle.json, bundle.compressed.json and the side
files. Run-specific fields are removed first (job_id, generated_at / created_utc timestamps, the bundle
path in the guide), and the checkout-derived source mtimes (drop_checkout_mtimes; keep them with
COMPARE_KEEP_CHECKOUT_MTIME=1); everything else must be identical. Prints one JSON line: per file the normalized
SHA-256 of both runs and whether they match, the graph invariants (nodes, edges, analysis_health,
degradations, per-language fidelity) and, on a mismatch, the first differing paths.
"""
import hashlib
import json
import sys
from pathlib import Path

import os

VOLATILE = {"generated_at", "created_utc", "job_id", "bundle_path"}
# P7-optimize: across engine revisions (the P6b engine vs the fork-local revision) the injected engine
# identity differs by design (provenance, not analysis output). COMPARE_IGNORE_ENGINE_IDENTITY=1 drops it.
if os.environ.get("COMPARE_IGNORE_ENGINE_IDENTITY") == "1":
    VOLATILE |= {"pviz_engine"}


def norm(x):
    if isinstance(x, dict):
        return {k: norm(v) for k, v in x.items() if k not in VOLATILE}
    if isinstance(x, list):
        return [norm(v) for v in x]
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


def first_diffs(a, b, path="", out=None, limit=8):
    out = [] if out is None else out
    if len(out) >= limit:
        return out
    if type(a) is not type(b):
        out.append(f"{path}: type")
    elif isinstance(a, dict):
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}/{k}: missing in {'A' if k not in a else 'B'}")
            else:
                first_diffs(a[k], b[k], f"{path}/{k}", out, limit)
    elif isinstance(a, list):
        if len(a) != len(b):
            out.append(f"{path}: length {len(a)} vs {len(b)}")
        else:
            for i, (u, v) in enumerate(zip(a, b)):
                first_diffs(u, v, f"{path}[{i}]", out, limit)
    elif a != b:
        out.append(f"{path}: {str(a)[:60]!r} vs {str(b)[:60]!r}")
    return out


def invariants(b):
    meta = b.get("meta") or {}
    nodes, edges = b.get("nodes"), b.get("edges")
    return {"nodes": len(nodes) if isinstance(nodes, (list, dict)) else None,
            "edges": len(edges) if isinstance(edges, (list, dict)) else None,
            "analysis_health": meta.get("analysis_health"),
            "pipeline_degradations": len(meta.get("pipeline_degradations") or []),
            "fidelity": {x.get("language"): x.get("fidelity") for x in meta.get("language_analysis") or [] if isinstance(x, dict)}}


def main():
    a, b = Path(sys.argv[1]) / "bundle", Path(sys.argv[2]) / "bundle"
    res = {"a": sys.argv[1], "b": sys.argv[2], "files": {}, "identical": True}
    for f in sorted({p.name for p in a.iterdir()} | {p.name for p in b.iterdir()}):
        fa, fb = a / f, b / f
        if not fa.exists() or not fb.exists():
            res["files"][f] = {"match": False, "missing": "A" if not fa.exists() else "B"}
            res["identical"] = False
            continue
        ja, jb = json.loads(fa.read_text()), json.loads(fb.read_text())
        if os.environ.get("COMPARE_KEEP_CHECKOUT_MTIME") != "1":
            ja, jb = drop_checkout_mtimes(ja), drop_checkout_mtimes(jb)
        ja, jb = norm(ja), norm(jb)
        da, db = digest(ja), digest(jb)
        entry = {"match": da == db, "sha_a": da[:16], "sha_b": db[:16], "bytes_a": fa.stat().st_size, "bytes_b": fb.stat().st_size}
        if f == "bundle.json":
            entry["invariants_a"], entry["invariants_b"] = invariants(ja), invariants(jb)
        if da != db:
            entry["first_diffs"] = first_diffs(ja, jb)
            res["identical"] = False
        res["files"][f] = entry
    print(json.dumps(res))


if __name__ == "__main__":
    main()
