# SPDX-License-Identifier: AGPL-3.0-only
"""Build the JS/TS library API pack: the member names of libraries whose call chains test code builds
(accuracy overhaul L2 for TS/JS; currently supertest / superagent).

    python dev/overhaul/build_js_library_pack.py OUT.json PKGS_DIR HTTP_METHODS.txt

PKGS_DIR holds `npm pack` + unpacked packages (`supertest-X/package`, `superagent-Y/package`). A chain `request(app).get(u).set(h)
.expect(200)` is rooted at a call of the imported `request`; every link is a method of the object the library returns, so a
link named in the pack is the library's even when the repository declares a method of that name (Express declares `get`,
`set`, `send`). Names come from the packages' own sources (`X.prototype.name =` and class methods) plus the HTTP verbs the
library installs from node's `http.METHODS` (the third argument, lower-cased). The same file lists the web-platform global `fetch`: its result's members are the `Response` / `Body` / `Headers` interfaces
of TypeScript's lib.dom.d.ts (`typescript-X/package/lib/lib.dom.d.ts` under PKGS_DIR). Nothing here touches the network.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

FILES = {
    "supertest": ["lib/test.js", "lib/agent.js", "index.js"],
    "superagent": ["lib/request-base.js", "lib/response-base.js", "lib/node/index.js", "lib/node/response.js",
                   "lib/node/agent.js", "lib/agent-base.js"],
}
SPECS = ["supertest", "superagent"]
PROTO = re.compile(r"\.prototype\.(\w+)\s*=")
METHOD = re.compile(r"^\s{2}(?:async\s+)?(\w+)\([^)]*\)\s*\{", re.M)


def dom_members(dts: Path, interfaces: list[str]) -> set[str]:
    """Property and method names declared by the given `interface X {` blocks of lib.dom.d.ts."""
    text = dts.read_text(encoding="utf-8", errors="ignore")
    out: set[str] = set()
    for iface in interfaces:
        m = re.search(rf"^interface {iface}(?: extends [\w, ]+)? \{{\n(.*?)^\}}", text, re.M | re.S)
        if m:
            out.update(re.findall(r"^\s{4}(?:readonly )?(\w+)\??[(:]", m.group(1), re.M))
    return out


IFACE_HEAD = re.compile(r"^interface (\w+)")
MEMBER = re.compile(r"^\s{4}(?:readonly )?(\w+)\??\s*[(:<]", re.M)


def _strip_generics(text: str) -> str:
    """`<T extends X = Y>` removed, nesting included, so an `extends` inside it is not the interface's own."""
    out, depth = [], 0
    for ch in text:
        if ch == "<":
            depth += 1
        elif ch == ">" and depth:
            depth -= 1
        elif not depth:
            out.append(ch)
    return "".join(out)


def lib_types(lib_dir: Path) -> dict:
    """Every `interface X ... {` of TypeScript's lib.*.d.ts (ES and DOM): its own members and the interfaces it extends; declarations
    of one name across files merge (Array<T> is declared in a dozen of them). Members are the 4-space-indented property / method names."""
    types: dict = {}
    for f in sorted(lib_dir.glob("lib.*.d.ts")):
        text = f.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r"^interface \w+[^\n]*\{\n", text, re.M):
            head = _strip_generics(m.group(0))
            hm = re.match(r"interface (\w+)(?: extends ([^{]+))?\s*\{", head)
            if not hm:
                continue
            end = text.find("\n}", m.end())
            if end < 0:
                continue
            slot = types.setdefault(hm.group(1), {"members": set(), "extends": set()})
            slot["members"].update(MEMBER.findall(text[m.end():end + 1]))
            if hm.group(2):
                slot["extends"].update(x.strip() for x in hm.group(2).split(",") if x.strip())
    return {k: {"members": sorted(v["members"]), "extends": sorted(v["extends"])} for k, v in sorted(types.items())}


def lib_globals(lib_dir: Path) -> dict:
    """`declare var window: Window & typeof globalThis;` -> {"window": "Window"}: the lib type of each global variable."""
    out: dict = {}
    for f in sorted(lib_dir.glob("lib.*.d.ts")):
        for m in re.finditer(r"^declare var (\w+): (\w+)\b", f.read_text(encoding="utf-8", errors="ignore"), re.M):
            out.setdefault(m.group(1), m.group(2))
    return dict(sorted(out.items()))


def main(argv: list[str]) -> int:
    out, pkgs, http = Path(argv[1]), Path(argv[2]), Path(argv[3])
    names: set[str] = set()
    sources = []
    for pkg, files in FILES.items():
        d = next(iter(sorted(pkgs.glob(f"{pkg}-[0-9]*"))), None)
        if d is None:
            raise SystemExit(f"{pkg} not found under {pkgs}")
        sources.append({"package": pkg, "version": d.name[len(pkg) + 1:]})
        for rel in files:
            p = d / "package" / rel
            if p.is_file():
                t = p.read_text(encoding="utf-8", errors="ignore")
                names.update(PROTO.findall(t))
                names.update(METHOD.findall(t))
    verbs = http.read_text(encoding="utf-8").split("|")[0].split()
    names.update(verbs)
    names.update({"del"})
    names = {n for n in names if not n.startswith("_") and n not in ("constructor", "apply", "toJSON", "toError")}
    ts = next(iter(sorted(pkgs.glob("typescript-[0-9]*"))), None)
    globals_ = []
    if ts is not None:
        sources.append({"package": "typescript", "version": ts.name[len("typescript-"):]})
        web = dom_members(ts / "package" / "lib" / "lib.dom.d.ts", ["Response", "Body", "Headers"])
        globals_.append({"roots": ["fetch"], "names": sorted(web)})
        libt = lib_types(ts / "package" / "lib")
        libg = lib_globals(ts / "package" / "lib")
    # TypeScript's own lib types (accuracy overhaul): a receiver declared `string`, `T[]`, `Map<..>`, `CanvasRenderingContext2D` calls
    # into the runtime when the repository declares no type of that name (`lib_types`: own members + extends)
    pack = {"schema": "js_library_pack@v1", "sources": sources, "lib_types": libt if ts is not None else {},
            "lib_globals": libg if ts is not None else {},
            "libraries": [{"specs": SPECS, "names": sorted(names),
                           "requires": {"ecosystem": "npm", "any": ["supertest", "superagent"]}}], "globals": globals_}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(len(names), "names ->", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
