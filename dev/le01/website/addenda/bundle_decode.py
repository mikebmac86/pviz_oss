# SPDX-License-Identifier: AGPL-3.0-only
"""(LE01 copy of dev/phase6c/website/tools/bundle_decode.py; adds call-graph and framework-inventory
path fields so replayed compressed bundles can stand in for readable ones.)

Minimal decoder for PViz compressed bundles (v1.1 and v1.3): nodes, edges, discovery paths.

Only what the comparisons need is decoded: node id/file and scalar fields, edges
(src, dst, kind), and discovery_manifest file paths. Rules from the bundle's own
_format block: path_id = (-v) - 1 for negative ints; non-negative ints in path fields
(file, node_id, imports, src, dst) are direct path ids; full path =
prefixes[entry[0]] + entry[1]; edges kind = edges.kinds[k].

    from bundle_decode import load_any
    b = load_any(path)   # readable bundles are returned unchanged
"""
import json

PATH_FIELDS = {"file", "node_id", "imports", "src", "dst", "path"}


def _paths(d):
    pl = d.get("path_legend") or {}
    pre, paths = pl.get("prefixes") or [], pl.get("paths") or []
    out = []
    for p in paths:
        if isinstance(p, list) and len(p) == 2:
            out.append((pre[p[0]] if p[0] is not None and p[0] < len(pre) else "") + p[1])
        else:
            out.append(str(p))
    return out


def _path(v, paths, direct):
    if isinstance(v, int) and not isinstance(v, bool):
        if v < 0:
            return paths[-v - 1]
        if direct:
            return paths[v]
    return v


def decode(d):
    paths = _paths(d)
    ns = d["nodes"]
    legend = ns.get("legend") or {}
    schema = [legend.get(s, s) for s in ns["schema"]]
    enums = ns.get("enums") or {}
    nodes = {}
    for row in ns["rows"]:
        rec = {}
        for name, v in zip(schema, row):
            if name in PATH_FIELDS:
                v = [_path(x, paths, True) for x in v] if isinstance(v, list) else _path(v, paths, True)
            elif name in enums and isinstance(v, int):
                v = enums[name][v]
            rec[name] = v
        nid = rec.get("node_id") or rec.get("file")
        nodes[str(nid)] = rec
    es = d["edges"]
    elegend = es.get("legend") or {}
    eschema = [elegend.get(s, s) for s in es["schema"]]
    kinds = es.get("kinds") or []
    edges = []
    for row in es["rows"]:
        rec = dict(zip(eschema, row))
        rec["src"] = _path(rec.get("src"), paths, True)
        rec["dst"] = _path(rec.get("dst"), paths, False)
        if isinstance(rec.get("kind"), int):
            rec["kind"] = kinds[rec["kind"]]
        edges.append(rec)
    out = {k: v for k, v in d.items() if k not in ("nodes", "edges", "path_legend", "_format")}
    out["nodes"], out["edges"] = nodes, edges
    cg = out.get("call_graph")
    if isinstance(cg, dict) and isinstance(cg.get("edges"), list):
        cg["edges"] = [dict(e, caller_file=_path(e.get("caller_file"), paths, False), callee_file=_path(e.get("callee_file"), paths, False))
                       for e in cg["edges"]]
    fw = out.get("framework")
    if isinstance(fw, dict):
        for k, rows in (fw.get("inventories") or {}).items():
            if isinstance(rows, list):
                fw["inventories"][k] = [dict(r, site_file=_path(r.get("site_file"), paths, False)) if isinstance(r, dict) else r for r in rows]
        for det in fw.get("detections") or []:
            for ev in det.get("evidence") or []:
                if "file" in ev:
                    ev["file"] = _path(ev["file"], paths, False)
    dm = d.get("discovery_manifest")
    if isinstance(dm, dict) and isinstance(dm.get("files"), list):
        out["discovery_manifest"] = dict(dm, files=[dict(f, path=_path(f.get("path"), paths, True)) for f in dm["files"]])
    return out


def load_any(path):
    d = json.load(open(path, encoding="utf-8"))
    if isinstance(d.get("nodes"), dict) and "schema" in d["nodes"] and "rows" in d["nodes"]:
        return decode(d)
    return d
