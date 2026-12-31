# SPDX-License-Identifier: AGPL-3.0-only
"""Build the Ruby framework API pack: what a class inherits from the framework root its superclass chain ends in -- ActiveRecord::Base for
models, ActionController::Base / ::API for controllers (accuracy overhaul L2 for Rails apps).

    python dev/overhaul/build_ruby_framework_pack.py OUT.json GEMS_DIR

GEMS_DIR holds unpacked gems (`gem fetch` + `gem unpack`): activerecord, activemodel, actionpack. The pack lists, per root class, the names a
subclass and its instances answer through the framework: the public `def`s of the gems'
lib/ (a `private` / `protected` section, `private def` and `# :nodoc:` members are left out), the names the gems delegate (`delegate
:a, :b, to: ...`), alias and `attr_*` names, and the dynamic-finder prefixes. A model class's own declarations, and anything a
repository ancestor declares, are never taken from the pack (ruby_call_graph checks the ancestry first). Nothing here touches the
network.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

DEF = re.compile(r"^(\s*)def\s+(?:self\.)?([a-zA-Z_]\w*[?!=]?)")
PRIVATE = re.compile(r"^(\s*)(private|protected)\s*(#.*)?$")
PUBLIC = re.compile(r"^(\s*)public\s*(#.*)?$")
DELEGATE = re.compile(r"^\s*delegate\s*\(?\s*((?::\w+[?!=]?\s*,\s*)*:\w+[?!=]?)")
ALIAS = re.compile(r"^\s*alias_method\s+:(\w+[?!=]?)\s*,")
ATTR = re.compile(r"^\s*(?:cattr|mattr|attr)_(?:reader|writer|accessor)\s+(.+)")
SYM = re.compile(r":(\w+[?!=]?)")
FINDER_PREFIXES = ["find_by_", "find_all_by_", "find_last_by_", "scoped_by_", "find_or_create_by_", "find_or_initialize_by_"]


def names_of(root: Path) -> set[str]:
    out: set[str] = set()
    for f in sorted(root.rglob("*.rb")):
        private_indent = None
        for line in f.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            indent = len(line) - len(line.lstrip())
            if private_indent is not None and indent < private_indent:
                private_indent = None
            m = PRIVATE.match(line)
            if m:
                private_indent = len(m.group(1))
                continue
            if PUBLIC.match(line):
                private_indent = None
                continue
            m = DEF.match(line)
            if m and private_indent is None and ":nodoc:" not in line and "private def" not in line:
                out.add(m.group(2))
            m = DELEGATE.match(line)
            if m:
                out.update(SYM.findall(m.group(1)))
            m = ALIAS.match(line)
            if m:
                out.add(m.group(1))
            m = ATTR.match(line)
            if m:
                out.update(SYM.findall(m.group(1)))
    return {n for n in out if not n.startswith("_") and n not in ("initialize", "method_missing", "respond_to_missing?")}


# Methods of a controller whose result is a framework object (documented attributes of ActionController::Metal / Base): a call chain
# rooted at one of them (`params[:id].to_s`, `session.keys`, `request.remote_ip`) is the framework's whatever the callee.
CONTROLLER_CHAIN_ROOTS = ["params", "request", "response", "session", "cookies", "flash", "headers", "logger", "action_name",
                          "controller_name", "formats", "view_context", "url_options"]


def main(argv: list[str]) -> int:
    out, gems = Path(argv[1]), Path(argv[2])
    sources = []
    found: dict[str, Path] = {}
    for gem in ("activerecord", "activemodel", "actionpack"):
        d = next(iter(sorted(gems.glob(f"{gem}-[0-9]*"))), None)
        if d is None or not d.is_dir():
            raise SystemExit(f"{gem} not found under {gems}")
        sources.append({"gem": gem, "version": d.name[len(gem) + 1:]})
        found[gem] = d
    ar = names_of(found["activerecord"] / "lib/active_record") | names_of(found["activemodel"] / "lib/active_model")
    ac = (names_of(found["actionpack"] / "lib/action_controller") | names_of(found["actionpack"] / "lib/abstract_controller")
          | set(CONTROLLER_CHAIN_ROOTS) | {"render", "redirect_to", "head", "send_data", "send_file", "respond_to", "default_url_options"})
    roots = {"ActiveRecord::Base": {"requires": {"ecosystem": "gem", "any": ["activerecord", "rails"]}, "names": sorted(ar),
                                    "dynamic_prefixes": FINDER_PREFIXES, "chain_roots": []}}
    for base in ("ActionController::Base", "ActionController::API"):
        roots[base] = {"requires": {"ecosystem": "gem", "any": ["actionpack", "rails"]}, "names": sorted(ac),
                       "dynamic_prefixes": [], "chain_roots": CONTROLLER_CHAIN_ROOTS}
    pack = {"schema": "ruby_framework_pack@v1", "roots": roots, "sources": sources}
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(pack, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(len(ar), "ActiveRecord names,", len(ac), "ActionController names ->", out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
