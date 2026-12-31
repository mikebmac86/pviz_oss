# SPDX-License-Identifier: AGPL-3.0-only
"""Build the Ruby core API pack (accuracy overhaul, Ruby core typing) from the `rbs` gem's core signatures.

    python dev/overhaul/build_ruby_core_pack.py OUT.json RBS_GEM_DIR GEM_SHA256

RBS_GEM_DIR is an unpacked `rbs` gem (`gem fetch rbs -v X` + `tar`), GEM_SHA256 the registry checksum it was verified against
(written into the pack's provenance). Nothing here touches the network or runs code from the gem: `core/*.rbs` is read as text.

For every core class / module: its kind, superclass, included modules, and its instance and singleton methods (public and
private apart), each with the ONE class every overload returns -- a plain class name (generic arguments dropped), or "self" for
`self` / `instance` -- or null when the overloads disagree or return anything else (a union, an optional `T?`, `bool`, a type
alias such as `string` / `int`, `untyped`, `void`). A null return never types the next link of a chain.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DECL = re.compile(r"^(\s*)(class|module|interface)\s+([A-Za-z_][\w:]*)(\[[^\]]*\])?\s*(?:<\s*([A-Za-z_][\w:]*))?")
DEF = re.compile(r"^\s*(private\s+|public\s+)?def\s+(self\??\.)?([^\s:]+)\s*:\s*(.*)$")
ALIAS = re.compile(r"^\s*alias\s+(self\.)?(\S+)\s+(self\.)?(\S+)")
ATTR = re.compile(r"^\s*(?:private\s+|public\s+)?attr_(reader|accessor|writer)\s+(self\.)?(\w+)(\s*\(\s*@?\w*\s*\))?\s*:\s*(.*)$")
MIXIN = re.compile(r"^\s*(include|extend|prepend)\s+([A-Z][\w:]*)")
CLASS_NAME = re.compile(r"^(?:::)?([A-Z]\w*(?:::[A-Z]\w*)*)(\[.*\])?$")


def _split_top(text: str, sep: str) -> list[str]:
    """Split on `sep` outside (), [], {}."""
    out, depth, cur, i = [], 0, [], 0
    while i < len(text):
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
        if depth == 0 and text.startswith(sep, i):
            out.append("".join(cur))
            cur = []
            i += len(sep)
            continue
        cur.append(c)
        i += 1
    out.append("".join(cur))
    return out


def _return_of(overload: str) -> object:
    """The return class of one overload (`(..) ?{ .. } -> T`), "self", or None."""
    parts = _split_top(overload, "->")
    if len(parts) < 2:
        return None
    ret = parts[-1].strip().split("#", 1)[0].strip()
    if ret.startswith("(") and ret.endswith(")"):
        ret = ret[1:-1].strip()
    if ret in ("self", "instance"):
        return "self"
    m = CLASS_NAME.match(ret)
    return m.group(1) if m else None


def _returns(sig: str) -> object:
    rets = {_return_of(o) for o in _split_top(sig, "|") if o.strip()}
    return next(iter(rets)) if len(rets) == 1 else None


def parse_file(text: str, classes: dict) -> None:
    stack: list[tuple[str, str, int]] = []  # (fq name or "", kind, indent)
    private = [False]
    pending = None  # (target dict, name, signature so far) while overload continuation lines follow

    def flush():
        nonlocal pending
        if pending is not None:
            table, name, sig = pending
            table.setdefault(name, _returns(sig))
            pending = None

    for raw in text.splitlines():
        line = raw.split("#", 1)[0].rstrip() if not raw.lstrip().startswith("#") else ""
        if not line.strip():
            continue
        if pending is not None and line.lstrip().startswith("|"):
            pending = (pending[0], pending[1], pending[2] + " " + line.strip())
            continue
        flush()
        m = DECL.match(line)
        if m:
            indent, kind, name = len(m.group(1)), m.group(2), m.group(3).lstrip(":")
            outer = next((s[0] for s in reversed(stack) if s[0]), "")
            fq = name if not outer or kind == "interface" else f"{outer}::{name}"
            if kind == "interface":
                stack.append(("", kind, indent))
            else:
                rec = classes.setdefault(fq, {"kind": kind, "superclass": None, "includes": [], "instance": {}, "singleton": {},
                                              "private": {}})
                if kind == "class" and m.group(5):
                    rec["superclass"] = m.group(5).lstrip(":")
                elif kind == "class" and rec["superclass"] is None and fq != "BasicObject":
                    rec["superclass"] = "Object"
                stack.append((fq, kind, indent))
            private.append(False)
            continue
        if line.strip() == "end":
            if stack:
                stack.pop()
                private.pop()
            continue
        if not stack or not stack[-1][0]:
            continue  # interface bodies, type aliases at the top
        rec = classes[stack[-1][0]]
        s = line.strip()
        if s in ("private", "public"):
            private[-1] = s == "private"
            continue
        mm = MIXIN.match(line)
        if mm:
            if mm.group(1) == "include":
                rec["includes"].append(mm.group(2).lstrip(":"))
            continue
        dm = DEF.match(line)
        if dm:
            vis, recv, name, sig = dm.group(1), dm.group(2), dm.group(3), dm.group(4)
            is_private = (vis or "").strip() == "private" or (private[-1] and (vis or "").strip() != "public")
            if recv == "self?.":  # module_function: a singleton method and a private instance method
                pending = (rec["singleton"], name, sig)
                rec["private"].setdefault(name, None)
                continue
            table = rec["singleton"] if recv else (rec["private"] if is_private else rec["instance"])
            pending = (table, name, sig)
            continue
        am = ATTR.match(line)
        if am:
            kind, name, typ = am.group(1), am.group(3), am.group(5).strip()
            table = rec["singleton"] if am.group(2) else rec["instance"]
            if kind in ("reader", "accessor"):
                c = CLASS_NAME.match(typ)
                table.setdefault(name, c.group(1) if c else None)
            if kind in ("writer", "accessor"):
                table.setdefault(name + "=", None)
            continue
        al = ALIAS.match(line)
        if al:
            table = rec["singleton"] if al.group(1) else rec["instance"]
            src = table if al.group(4) in table else rec["private"]
            table.setdefault(al.group(2), src.get(al.group(4)))
    flush()


def main(argv: list[str]) -> int:
    out, gem_dir, sha = Path(argv[1]), Path(argv[2]), argv[3]
    version = gem_dir.name.rsplit("-", 1)[-1]
    classes: dict = {}
    for f in sorted((gem_dir / "core").rglob("*.rbs")):
        parse_file(f.read_text(encoding="utf-8"), classes)
    for rec in classes.values():
        rec["includes"] = sorted(set(rec["includes"]), key=rec["includes"].index)
        for k in ("instance", "singleton", "private"):
            rec[k] = dict(sorted(rec[k].items()))
    pack = {
        "schema": "ruby_core_pack@v1",
        "provenance": {"artifacts": [{"ecosystem": "gem", "name": "rbs", "version": version, "registry_sha256": sha,
                                      "artifact_sha256": sha, "verified": "registry-sha256", "files": "core/*.rbs"}]},
        "classes": dict(sorted(classes.items())),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    n = sum(len(r["instance"]) + len(r["singleton"]) for r in classes.values())
    typed = sum(1 for r in classes.values() for t in ("instance", "singleton") for v in r[t].values() if v)
    print(f"{len(classes)} classes/modules, {n} public methods, {typed} with a return class")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
