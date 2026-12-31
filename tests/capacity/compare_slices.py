# SPDX-License-Identifier: AGPL-3.0-only
"""Compare the 25 slice outputs of two bundles (P7 correctness gate). Standard library only.

usage: python3 compare_slices.py SLICES_A SLICES_B
Each directory is an OUT_DIR of slice_all.sh: <slice>.json (run record) and <slice>/ (outputs).
Run-specific fields are removed as in compare_bundles.py. Prints one JSON line: per slice whether both
runs succeeded and whether the normalized outputs match, plus the peak memory of each.
"""
import json
import sys
from pathlib import Path

from compare_bundles import digest, norm


def outputs(d):
    return {p.name: digest(norm(json.loads(p.read_text()))) for p in sorted(d.glob("*.json"))} if d.is_dir() else {}


def main():
    a, b = Path(sys.argv[1]), Path(sys.argv[2])
    res = {"a": str(a), "b": str(b), "slices": {}, "all_ok": True, "identical": True}
    for rec in sorted(a.glob("*.json")):
        sid = rec.stem
        ra = json.loads(rec.read_text())
        rb_p = b / rec.name
        rb = json.loads(rb_p.read_text()) if rb_p.exists() else {"ok": False}
        oa, ob = outputs(a / sid), outputs(b / sid)
        same = bool(oa) and oa == ob
        res["slices"][sid] = {"ok_a": ra.get("ok"), "ok_b": rb.get("ok"), "match": same, "files": len(oa),
                              "peak_mib_a": round(ra.get("memory_peak_bytes", 0) / 2**20),
                              "peak_mib_b": round(rb.get("memory_peak_bytes", 0) / 2**20)}
        res["all_ok"] &= bool(ra.get("ok") and rb.get("ok"))
        res["identical"] &= same
    res["count"] = len(res["slices"])
    print(json.dumps(res))


if __name__ == "__main__":
    main()
