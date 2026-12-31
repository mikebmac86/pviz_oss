#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/ci/image_scan.py - compare a Trivy image report with the accepted findings.

    image_scan.py REPORT.json ACCEPTED.json [--write-accepted]

REPORT.json: `trivy image --scanners vuln --severity HIGH,CRITICAL --ignore-unfixed --format json`.
ACCEPTED.json (dev/ci/image_scan_accepted.json): the fixable HIGH / CRITICAL findings that are known
and have a written reason, as {"<package type>:<package>": {"reason": "..", "ids": ["CVE-..", ..]}}.

The gate is "nothing new": a finding that is not in ACCEPTED.json fails (exit 1) and is printed with
its fixed version. An accepted finding that no longer occurs is reported so the entry can be removed
(not a failure). --write-accepted rewrites ACCEPTED.json from the report, keeping existing reasons
and marking new groups "REVIEW: reason missing": a deliberate, reviewed step, never CI's.
Standard library only.
"""
from __future__ import annotations

import json
import sys
from collections import defaultdict
from pathlib import Path


def findings(report: dict) -> dict:
    out: dict = defaultdict(dict)
    for res in report.get("Results") or []:
        for v in res.get("Vulnerabilities") or []:
            key = f"{res.get('Type') or '?'}:{v.get('PkgName') or '?'}"
            out[key][v["VulnerabilityID"]] = {
                "severity": v.get("Severity"), "installed": v.get("InstalledVersion"),
                "fixed": v.get("FixedVersion"), "target": res.get("Target"),
            }
    return out


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith("--")]
    if len(args) != 2:
        print(__doc__)
        return 2
    report = json.loads(Path(args[0]).read_text(encoding="utf-8"))
    accepted_path = Path(args[1])
    accepted = json.loads(accepted_path.read_text(encoding="utf-8")) if accepted_path.exists() else {}
    found = findings(report)
    if "--write-accepted" in argv:
        new = {}
        for key in sorted(found):
            new[key] = {"reason": (accepted.get(key) or {}).get("reason") or "REVIEW: reason missing",
                        "ids": sorted(found[key])}
        accepted_path.write_text(json.dumps(new, indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"IMAGE_SCAN wrote {sum(len(v['ids']) for v in new.values())} accepted finding(s) in {len(new)} package(s)")
        return 0
    new_rows, gone = [], []
    for key, vulns in sorted(found.items()):
        ok = set((accepted.get(key) or {}).get("ids") or ())
        for vid, info in sorted(vulns.items()):
            if vid not in ok:
                new_rows.append((info["severity"], key, vid, info["installed"], info["fixed"]))
    for key, entry in sorted(accepted.items()):
        if "REVIEW" in str(entry.get("reason") or ""):
            new_rows.append(("-", key, "accepted without a reason", "", ""))
        for vid in entry.get("ids") or ():
            if vid not in found.get(key, {}):
                gone.append(f"{key} {vid}")
    total = sum(len(v) for v in found.values())
    for g in gone:
        print(f"IMAGE_SCAN note: accepted finding no longer present (remove it): {g}")
    if new_rows:
        print(f"IMAGE_SCAN FAIL: {len(new_rows)} fixable HIGH/CRITICAL finding(s) not in {accepted_path.name}")
        for sev, key, vid, inst, fixed in new_rows:
            print(f"  {sev:<8} {key:<40} {vid:<22} installed {inst}  fixed in {fixed}")
        return 1
    print(f"IMAGE_SCAN PASS: {total} fixable HIGH/CRITICAL finding(s), all accepted with a reason; nothing new")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
