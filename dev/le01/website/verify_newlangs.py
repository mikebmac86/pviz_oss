# SPDX-License-Identifier: AGPL-3.0-only
"""Independent source checks for the C# and PHP demos (read-only; no analyzer code is used).

usage: python3 -I verify_newlangs.py php|csharp SOURCE_TREE BUNDLE_JSON > OUT.json

php     PSR-4: every PHP class, interface, trait or enum the analyzer declares in a file under a
        composer.json autoload.psr-4 directory must sit at the path PSR-4 prescribes
        (namespace prefix -> directory, remaining namespace segments -> folders, name -> file).
        Routes: literal `Route::<verb>('path'` registrations counted with a regular expression in
        routes/*.php, compared with the analyzer's Laravel route inventory for those files.
csharp  Declared types: `class|interface|record|struct|enum Name` declarations found with a regular
        expression (comments and strings blanked) compared, per file, with the analyzer's types.
        Routes: literal `.Map{Get,Post,Put,Delete,Patch}("path"` calls counted the same way and
        compared with the analyzer's minimal-API route inventory.
"""
import json, re, sys
from collections import Counter
from pathlib import Path

mode, src, bundle_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
B = json.load(open(bundle_path, encoding="utf-8"))
nodes = B["nodes"]
# the bundle is self-contained: it embeds every framework registration (older bundles kept them in a side file)
fw_rows = ((B.get("framework") or {}).get("population") or {}).get("registrations")
if fw_rows is None:
    side = bundle_path.with_name(bundle_path.stem + ".framework_facts.json")
    fw_rows = json.load(open(side))["registrations"] if side.exists() else []
routes = [r for r in fw_rows if r.get("kind") == "ROUTE_HANDLER"]
out = {"mode": mode}

# one pass in source order, so `//` inside a string is not a comment and quotes inside comments are not strings
TOKEN = re.compile(r'@"(?:[^"]|"")*"' + r'|"(?:\\.|[^"\\\n])*"' + r"|'(?:\\.|[^'\\\n])*'" + r"|//[^\n]*|/\*.*?\*/|#[^\n\[][^\n]*", re.S)


def blank(text, php=False):
    """comments removed (newlines kept), string contents blanked (lengths kept)"""
    def rep(m):
        t = m.group(0)
        if t.startswith(("//", "/*")) or (php and t.startswith("#")):
            return re.sub(r"[^\n]", " ", t)
        if t.startswith("#"):
            return t
        q = 2 if t.startswith('@"') else 1
        return t[:q] + re.sub(r"[^\n]", " ", t[q:-1]) + t[-1]
    return TOKEN.sub(rep, text)


def strip_comments(text, php=False):
    """comments removed, strings kept (for counting literal registrations)"""
    def rep(m):
        t = m.group(0)
        if t.startswith(("//", "/*")) or (php and t.startswith("#")):
            return re.sub(r"[^\n]", " ", t)
        return t
    return TOKEN.sub(rep, text)


def site_file(r):
    return (r.get("site") or {}).get("file") or ""


if mode == "php":
    comp = json.load(open(src / "composer.json"))
    psr4 = {}
    for sect in ("autoload", "autoload-dev"):
        for ns, d in ((comp.get(sect) or {}).get("psr-4") or {}).items():
            for dd in ([d] if isinstance(d, str) else d):
                psr4[ns] = dd.rstrip("/") + "/"
    checked, ok, bad = 0, 0, []
    for rel, n in nodes.items():
        if not rel.endswith(".php") or rel.endswith(".blade.php"):
            continue
        dirs = [(ns, d) for ns, d in psr4.items() if rel.startswith(d)]
        if not dirs:
            continue
        for fq in n.get("declared_types_fq") or []:
            checked += 1
            hit = False
            for ns, d in dirs:
                if fq.startswith(ns):
                    hit = hit or (d + fq[len(ns):].replace("\\", "/") + ".php") == rel
            if hit:
                ok += 1
            else:
                bad.append([rel, fq])
    out["psr4"] = {"map": psr4, "types_checked": checked, "consistent": ok, "inconsistent": len(bad), "examples": bad[:20]}
    verbs = re.compile(r"Route::(get|post|put|patch|delete|options)\(\s*'")
    src_count = Counter()
    for f in sorted((src / "routes").glob("*.php")):
        src_count[f"routes/{f.name}"] = len(verbs.findall(strip_comments(f.read_text(errors="replace"), php=True)))
    inv = Counter(site_file(r) for r in routes if (r.get("site") or {}).get("registrar", "").split(":")[-1] in
                  ("get", "post", "put", "patch", "delete", "options"))
    out["routes"] = {"source_literal_verb_registrations": dict(src_count), "analyzer_verb_routes_by_file": {k: inv.get(k, 0) for k in src_count},
                     "analyzer_routes_total": len(routes), "analyzer_routes_by_registrar": dict(Counter((r.get("site") or {}).get("registrar") for r in routes))}
elif mode == "csharp":
    decl = re.compile(r"\b(?:class|interface|record|struct|enum)\s+(?:class\s+|struct\s+)?([A-Za-z_][A-Za-z0-9_]*)")
    per_file_src, per_file_an = {}, {}
    for rel, n in nodes.items():
        if not rel.endswith(".cs"):
            continue
        text = blank((src / rel).read_text(encoding="utf-8-sig", errors="replace"))
        names = Counter(decl.findall(text))
        names.pop("where", None)
        per_file_src[rel] = names
        per_file_an[rel] = Counter(n.get("declared_types") or [])
    files = sorted(per_file_src)
    match = sum(1 for f in files if per_file_src[f] == per_file_an[f])
    diffs = [[f, sorted((per_file_src[f] - per_file_an[f]).elements()), sorted((per_file_an[f] - per_file_src[f]).elements())]
             for f in files if per_file_src[f] != per_file_an[f]]
    out["projects"] = sum(1 for _ in src.rglob("*.csproj"))
    out["types"] = {"files": len(files), "files_identical": match, "source_declarations": sum(sum(c.values()) for c in per_file_src.values()),
                    "analyzer_declarations": sum(sum(c.values()) for c in per_file_an.values()), "differences": diffs[:30],
                    "files_different": len(diffs)}
    mapre = re.compile(r"\.Map(Get|Post|Put|Delete|Patch)\(\s*\"")
    src_routes = 0
    for rel in files:
        raw = (src / rel).read_text(encoding="utf-8-sig", errors="replace")
        src_routes += len(mapre.findall(strip_comments(raw)))
    minimal = [r for r in routes if (r.get("site") or {}).get("registrar", "").startswith("aspnetcore:Map")]
    out["routes"] = {"source_literal_map_calls": src_routes, "analyzer_minimal_api_routes": len(minimal),
                     "analyzer_routes_total": len(routes),
                     "path_status": dict(Counter(r["attributes"]["route"].get("path_status") for r in routes)),
                     "target_status": dict(Counter((r.get("target") or {}).get("status") for r in routes))}
print(json.dumps(out, indent=1))
