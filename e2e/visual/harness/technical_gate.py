# SPDX-License-Identifier: AGPL-3.0-only
"""Technical rendering gate. usage: technical_gate.py <capture_dir> <known_issues.json> [--write-known]

Fails (exit 1) only on technical failures NOT recorded in known_issues.json:
navigation errors, uncaught page errors, hydration errors, missing same-origin assets,
broken same-origin images, broken internal links, horizontal overflow, failed scripted actions.
Design/pixel differences are never judged here (report-only until approved references exist).
--write-known records the current issues as the accepted baseline (P1 only, owner-reviewed)."""
import json, sys
from pathlib import Path
from urllib.parse import urlparse

d = Path(sys.argv[1]); known_path = Path(sys.argv[2]); write = "--write-known" in sys.argv
f = json.load(open(d / "findings.json")); links = json.load(open(d / "links.json")) if (d / "links.json").exists() else {"broken": []}
host = urlparse(f["base_url"]).hostname
issues = set()
for r in f["results"]:
    k = f"{r['slug']}@{r['viewport']}"
    if r.get("nav_error"): issues.add(f"{k}:NAV_ERROR")
    if r.get("page_errors"): issues.add(f"{k}:PAGE_ERROR")
    if r.get("hydration_errors"): issues.add(f"{k}:HYDRATION")
    if r.get("missing_assets"): issues.add(f"{k}:MISSING_ASSET")
    if any(urlparse(u).hostname in (None, host) for u in r.get("broken_images") or []): issues.add(f"{k}:BROKEN_IMAGE")
    if r.get("horizontal_overflow"): issues.add(f"{k}:H_OVERFLOW")
    if r.get("action_errors"): issues.add(f"{k}:ACTION_FAILED")
for b in links.get("broken", []):
    issues.add(f"link:{b['url']}:BROKEN_LINK")
if write:
    known_path.write_text(json.dumps({"note": "Technical issues accepted as the P1 baseline (existing defects, not approvals). Remove entries as they are fixed.",
                                      "issues": sorted(issues)}, indent=1))
    print(f"wrote {len(issues)} known issues to {known_path}"); sys.exit(0)
known = set(json.load(open(known_path))["issues"]) if known_path.exists() else set()
new, fixed = sorted(issues - known), sorted(known - issues)
(d / "technical_gate.json").write_text(json.dumps({"new": new, "fixed_or_absent": fixed, "known_still_present": sorted(issues & known)}, indent=1))
print(f"TECHNICAL_GATE new={len(new)} known_present={len(issues & known)} no_longer_present={len(fixed)}")
for i in new: print("  NEW", i)
sys.exit(1 if new else 0)
