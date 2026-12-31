# SPDX-License-Identifier: AGPL-3.0-only
"""Independent source check of Python package import cycles (stdlib ast only, read-only).

usage: python3 -I py_import_truth.py TREE PKG_DIR PKG_NAME OUT_JSON
   e.g. py_import_truth.py <flask tree> src/flask flask out.json
Every `import` / `from ... import` inside PKG_DIR that targets a module of the package
(absolute or relative, including `from pkg import submodule`) is classified by where
it sits: module level, inside `if TYPE_CHECKING:` (any spelling ending in
TYPE_CHECKING), or inside a function body. Strongly connected components are then
computed for three graphs:
  all            every internal import (what a "conceptual" graph contains)
  runtime        all except TYPE_CHECKING-guarded imports
  import_time    module-level imports outside TYPE_CHECKING only (what Python executes
                 when the module is first imported)
`from pkg import Name` where Name is not a submodule is attributed to pkg/__init__.py.
"""
import ast, json, sys
from pathlib import Path

tree, pkg_dir, pkg = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
root = tree / pkg_dir
mods = {}
for p in root.rglob("*.py"):
    rel = p.relative_to(root).with_suffix("")
    parts = [pkg, *rel.parts]
    if parts[-1] == "__init__":
        parts = parts[:-1]
    mods[".".join(parts)] = str(p.relative_to(tree)).replace("\\", "/")

def is_pkg(m):
    return mods.get(m, "").endswith("__init__.py")

def resolve(cur, node):
    base_parts = cur.split(".")
    if not is_pkg(cur):
        base_parts = base_parts[:-1]
    out = []
    if isinstance(node, ast.Import):
        for a in node.names:
            name = a.name
            while name and name not in mods:
                name = name.rpartition(".")[0]
            if name:
                out.append(name)
        return out
    if node.level:
        base = base_parts[: len(base_parts) - (node.level - 1)]
        target = ".".join(base + ([node.module] if node.module else []))
    else:
        target = node.module or ""
    if not target.startswith(pkg):
        return []
    for a in node.names:
        sub = f"{target}.{a.name}"
        if sub in mods:
            out.append(sub)
        else:
            t = target
            while t and t not in mods:
                t = t.rpartition(".")[0]
            if t:
                out.append(t)
    return out

edges = []
class V(ast.NodeVisitor):
    def __init__(self, cur):
        self.cur, self.fn, self.tc = cur, 0, 0
    def visit_FunctionDef(self, n):
        self.fn += 1; self.generic_visit(n); self.fn -= 1
    visit_AsyncFunctionDef = visit_FunctionDef
    def visit_If(self, n):
        t = ast.unparse(n.test)
        guard = t.endswith("TYPE_CHECKING")
        self.tc += guard
        for s in n.body:
            self.visit(s)
        self.tc -= guard
        for s in n.orelse:
            self.visit(s)
    def _imp(self, n):
        for dst in resolve(self.cur, n):
            if dst != self.cur:
                kind = "type_checking" if self.tc else ("function" if self.fn else "module")
                edges.append({"src": mods[self.cur], "dst": mods[dst], "where": kind, "line": n.lineno})
    visit_Import = visit_ImportFrom = _imp

for m, f in mods.items():
    V(m).visit(ast.parse((tree / f).read_text(encoding="utf-8")))

def sccs(es):
    adj = {}
    for e in es:
        adj.setdefault(e["src"], set()).add(e["dst"])
    idx, low, st, on, res, c = {}, {}, [], set(), [], [0]
    sys.setrecursionlimit(10000)
    def sc(v):
        idx[v] = low[v] = c[0]; c[0] += 1; st.append(v); on.add(v)
        for w in adj.get(v, ()):
            if w not in idx:
                sc(w); low[v] = min(low[v], low[w])
            elif w in on:
                low[v] = min(low[v], idx[w])
        if low[v] == idx[v]:
            comp = []
            while True:
                w = st.pop(); on.discard(w); comp.append(w)
                if w == v:
                    break
            if len(comp) > 1:
                res.append(sorted(comp))
    for v in list(mods.values()):
        if v not in idx:
            sc(v)
    return sorted(res, key=len, reverse=True)

graphs = {"all": edges, "runtime": [e for e in edges if e["where"] != "type_checking"],
          "import_time": [e for e in edges if e["where"] == "module"]}
out = {"tree": str(tree.name), "package": pkg, "modules": len(mods), "edges_by_where": {},
       "graphs": {}}
for e in edges:
    out["edges_by_where"][e["where"]] = out["edges_by_where"].get(e["where"], 0) + 1
for k, es in graphs.items():
    s = sccs(es)
    out["graphs"][k] = {"edges": len({(e['src'], e['dst']) for e in es}), "scc_count": len(s),
                        "scc_sizes": [len(x) for x in s], "sccs": s}
    print(k, out["graphs"][k]["edges"], "SCC sizes", out["graphs"][k]["scc_sizes"])
out["edges"] = edges
json.dump(out, open(sys.argv[4], "w", encoding="utf-8"), indent=1)
