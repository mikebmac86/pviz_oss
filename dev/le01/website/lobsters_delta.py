# SPDX-License-Identifier: AGPL-3.0-only
"""Module-dependency delta of the Lobsters demo: the October 2026 demo's bundle against the current one.

usage: python3 -I lobsters_delta.py OCTOBER_READABLE_BUNDLE CURRENT_BUNDLE > inputs/source-verification/lobsters-ks01-graph-delta.json
The October bundle is the readable bundle inside the October download, which is in this repository's history:
  git show 50737b7:frontend/public/demos/2026-10/lobsters/lobsters-reference-full.zip > october.zip
Module dependencies are counted as the demo pages count them (facts.structural_pairs). A lost dependency is
attributed to the reopened-constant artifact when either end is one of the two files that reopen a framework
constant; to a misread `require` when October recorded it only as an import (`params.require(:story)` was read as
`require "story"`); every other lost dependency came from a use of another file's value constant.
"""
import json, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import facts as DF  # noqa: E402

REOPENING = ("config/initializers/console_methods.rb", "lib/tasks/build.rake")
OCT = json.load(open(sys.argv[1], encoding="utf-8"))
before = DF.structural_pairs(OCT)
after = DF.structural_pairs(json.load(open(sys.argv[2], encoding="utf-8")))
lost, gained = sorted(before - after), sorted(after - before)
reopen = [p for p in lost if p[0] in REOPENING or p[1] in REOPENING]
kinds = {}
for e in OCT["edges"]:
    kinds.setdefault((DF.norm(e["src"]), DF.norm(e["dst"])), set()).add(e["kind"])
requires = [p for p in lost if p not in reopen and kinds[p] == {"import"}]
print(json.dumps({"pairs_before": len(before), "pairs_after": len(after), "gained": len(gained), "lost": len(lost),
                  "lost_to_reopening_files": len(reopen), "lost_misread_requires": len(requires),
                  "lost_constant_uses": len(lost) - len(reopen) - len(requires),
                  "reopening_files": list(REOPENING), "gained_pairs": gained,
                  "lost_misread_require_pairs": requires,
                  "lost_constant_use_pairs": [p for p in lost if p not in reopen and p not in requires]}, indent=1))
