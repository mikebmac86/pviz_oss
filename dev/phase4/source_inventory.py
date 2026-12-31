#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase4/source_inventory.py - where a tree's SLOC comes from.

Runs INSIDE the backend image (--network none, backend env). For every
supported-language file under ROOT, records its SLOC with the API pre-scan's
own counter (services.repo_scan._count_file_sloc) and whether the pre-scan's
exclusions keep it. Groups by directory prefix (DEPTH components) and by
language. Writes <out>.

usage: source_inventory.py ROOT OUT.json [--depth N]
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, "/app")


def main() -> int:
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    depth = int(sys.argv[sys.argv.index("--depth") + 1]) if "--depth" in sys.argv else 2
    from services.repo_scan import (SUPPORTED_EXTENSIONS, _count_file_sloc, _discover_all_code_files,
                                    _extension_to_language)
    eligible = set(_discover_all_code_files(root)[0])
    by_dir = defaultdict(lambda: {"files": 0, "sloc": 0, "excluded_files": 0, "excluded_sloc": 0,
                                  "languages": defaultdict(int)})
    by_lang = defaultdict(lambda: {"files": 0, "sloc": 0})
    totals = {"files": 0, "sloc": 0, "excluded_files": 0, "excluded_sloc": 0}
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in SUPPORTED_EXTENSIONS or ".git" in p.relative_to(root).parts:
            continue
        rel = p.relative_to(root)
        key = "/".join(rel.parts[:depth]) if len(rel.parts) > depth else "/".join(rel.parts[:-1]) or "."
        sloc = int(_count_file_sloc(p))
        d = by_dir[key]
        if p in eligible:
            lang = _extension_to_language(p.suffix.lower())
            d["files"] += 1
            d["sloc"] += sloc
            d["languages"][lang] += sloc
            by_lang[lang]["files"] += 1
            by_lang[lang]["sloc"] += sloc
            totals["files"] += 1
            totals["sloc"] += sloc
        else:
            d["excluded_files"] += 1
            d["excluded_sloc"] += sloc
            totals["excluded_files"] += 1
            totals["excluded_sloc"] += sloc
    report = {"root": str(root), "depth": depth, "totals": totals,
              "by_language": dict(sorted(by_lang.items(), key=lambda kv: -kv[1]["sloc"])),
              "by_dir": dict(sorted(((k, {**v, "languages": dict(v["languages"])}) for k, v in by_dir.items()),
                                    key=lambda kv: -(kv[1]["sloc"] + kv[1]["excluded_sloc"])))}
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps({"totals": totals, "by_language": report["by_language"]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
