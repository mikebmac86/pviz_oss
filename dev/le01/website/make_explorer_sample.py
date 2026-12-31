# SPDX-License-Identifier: AGPL-3.0-only
"""Reduce a full PViz bundle to what the browser Explorer reads, for the Explorer's "Try a sample" button.

usage: python make_explorer_sample.py <bundle.json> <repo name> <out.json>

The Explorer (frontend/lib/explorer/model.ts parseBundle) uses only: nodes (file, language, sloc, hash, scc id and size),
structural edges, resolved call edges, the repository name and the engine version. Everything else in a bundle (guide,
architecture, framework inventory, ...) is dropped, which turns a multi-megabyte bundle into a few hundred kilobytes.
The output is still a valid bundle for the Explorer and for the slicer's loader checks that look for nodes and edges.
"""
import json
import sys


def reduce_bundle(b: dict, repo: str) -> dict:
    nodes_in = b["nodes"]
    items = list(nodes_in.values()) if isinstance(nodes_in, dict) else list(nodes_in)
    nodes = []
    for n in items:
        row = {
            "node_id": n["node_id"],
            "file": n.get("file") or n["node_id"],
            "sloc": n.get("sloc"),
            "scc_id": n.get("scc_id"),
            "scc_size": n.get("scc_size", 1),
        }
        lang = n.get("language") or n.get("lang")
        if n.get("language"):
            row["language"] = lang
        else:
            row["lang"] = lang
        h = (n.get("facts") or {}).get("hash")
        if h:
            row["facts"] = {"hash": h}
        nodes.append(row)
    edges = [
        {"src": e["src"], "dst": e["dst"], **({"structural": False} if e.get("structural") is False else {})}
        for e in b["edges"]
    ]
    calls = [
        {
            "caller_symbol": e["caller_symbol"],
            "callee_symbol": e["callee_symbol"],
            "call_site_count": e.get("call_site_count", 1),
        }
        for e in (b.get("call_graph") or {}).get("edges", [])
        if e.get("caller_symbol") and e.get("callee_symbol")
    ]
    return {
        "meta": {"repo_name": repo, "note": "Reduced sample for the PViz Explorer: files, imports, calls and cycles only."},
        "pviz_engine": {"version": (b.get("pviz_engine") or {}).get("version")},
        "nodes": nodes,
        "edges": edges,
        "call_graph": {"edges": calls},
    }


if __name__ == "__main__":
    src, repo, out = sys.argv[1:4]
    with open(src, encoding="utf-8") as f:
        reduced = reduce_bundle(json.load(f), repo)
    with open(out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(reduced, f, separators=(",", ":"))
    print(f"{len(reduced['nodes'])} files, {len(reduced['edges'])} edges, {len(reduced['call_graph']['edges'])} calls")
