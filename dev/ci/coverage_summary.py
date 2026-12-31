#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/ci/coverage_summary.py - a readable summary of coverage.xml files (REMEDIATION Phase 3, item 3).

    python3 dev/ci/coverage_summary.py NAME=path/to/coverage.xml [NAME=path ...] [--depth N]

Prints a Markdown table per report: line coverage by package (the first N path components under
/app, default 3), least covered first, and the total. A report, not a gate: it never fails on a
percentage. It exits 1 only when a named report is missing or unreadable, so that a suite that
silently stopped producing coverage is noticed.
"""
from __future__ import annotations

import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Dict, List, Tuple


def read(path: Path, depth: int) -> Tuple[Dict[str, List[int]], List[int]]:
    """({group: [lines, covered]}, [lines, covered]) of one Cobertura report."""
    groups: Dict[str, List[int]] = defaultdict(lambda: [0, 0])
    total = [0, 0]
    for cls in ET.parse(path).getroot().iter("class"):
        name = (cls.get("filename") or "").replace("\\", "/")
        if name.startswith("/app/"):
            name = name[len("/app/"):]
        parts = name.split("/")
        group = "/".join(parts[:depth]) if len(parts) > depth else "/".join(parts[:-1]) or "."
        for line in cls.iter("line"):
            hit = 1 if int(line.get("hits") or 0) > 0 else 0
            groups[group][0] += 1
            groups[group][1] += hit
            total[0] += 1
            total[1] += hit
    return groups, total


def pct(lines: int, covered: int) -> str:
    return f"{100.0 * covered / lines:.1f}%" if lines else "n/a"


def main(argv: List[str]) -> int:
    depth = 3
    if "--depth" in argv:
        i = argv.index("--depth")
        depth = int(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
    if not argv:
        print(__doc__)
        return 2
    rc = 0
    for arg in argv:
        name, _, raw = arg.partition("=")
        path = Path(raw)
        try:
            groups, total = read(path, depth)
        except (OSError, ET.ParseError) as e:
            print(f"### Coverage: {name}\n\nCOVERAGE_REPORT_MISSING {path}: {type(e).__name__}: {e}\n")
            rc = 1
            continue
        if not total[0]:
            print(f"### Coverage: {name}\n\nCOVERAGE_REPORT_EMPTY {path}\n")
            rc = 1
            continue
        print(f"### Coverage: {name}\n")
        print(f"Lines covered by this suite: **{pct(*total)}** ({total[1]:,} of {total[0]:,}). A report, not a gate.\n")
        print("| Package | Lines | Covered | % |")
        print("|---|---:|---:|---:|")
        for group, (lines, covered) in sorted(groups.items(), key=lambda kv: (kv[1][1] / kv[1][0] if kv[1][0] else 1, kv[0])):
            print(f"| `{group}` | {lines:,} | {covered:,} | {pct(lines, covered)} |")
        print()
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
