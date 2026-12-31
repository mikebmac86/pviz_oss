#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""tests/accuracy/bundle_digest.py - one hash for what an analysis found, independent of when and where it ran.

    bundle_digest.py BUNDLE.json [--show]

The digest covers the analysis RESULT only:
  - every node id with its language and parse status,
  - every file edge (src, dst, kind),
  - every resolved call edge (caller symbol, callee symbol, reason, number of call sites),
  - every candidate edge (caller symbol, callee symbol, basis, number of call sites), when there are any,
  - the call-graph totals per language and the analysis health.
It leaves out timestamps, absolute paths, the job id, confidences and sample lines, so two analyses of the same
commit by the same engine give the same digest. `run_corpus.py --determinism` analyzes twice and compares;
`--digests FILE` compares with the last accepted run. Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List


def normalized(bundle: Dict[str, Any]) -> Dict[str, Any]:
    nodes = bundle.get("nodes") or {}
    node_rows: List[List[str]] = []
    items = nodes.items() if isinstance(nodes, dict) else ((str(n.get("node_id") or ""), n) for n in nodes)
    for nid, n in items:
        n = n if isinstance(n, dict) else {}
        node_rows.append([str(nid), str(n.get("lang") or ""), str(n.get("parse_status") or "")])
    cg = bundle.get("call_graph") or {}
    # Candidate edges (finding M18) are part of the result when there are any; a bundle without them
    # digests exactly as before they existed.
    candidates = sorted(
        [str(e.get("caller_symbol") or ""), str(e.get("callee_symbol") or ""), str(e.get("basis") or ""),
         int(e.get("call_site_count") or 0)]
        for e in cg.get("candidate_edges") or () if isinstance(e, dict)
    )
    return {
        **({"candidate_edges": candidates} if candidates else {}),
        "nodes": sorted(node_rows),
        "file_edges": sorted(
            [str(e.get("src") or ""), str(e.get("dst") or ""), str(e.get("kind") or "")]
            for e in bundle.get("edges") or () if isinstance(e, dict)
        ),
        "call_edges": sorted(
            [str(e.get("caller_symbol") or ""), str(e.get("callee_symbol") or ""), str(e.get("reason") or ""),
             int(e.get("call_site_count") or 0)]
            for e in cg.get("edges") or () if isinstance(e, dict)
        ),
        "call_totals": (cg.get("summary") or {}).get("by_language") or {},
        "analysis_health": (bundle.get("meta") or {}).get("analysis_health"),
    }


def digest(bundle: Dict[str, Any]) -> str:
    blob = json.dumps(normalized(bundle), sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(blob.encode("ascii")).hexdigest()


def digest_file(path: Path) -> str:
    return digest(json.loads(Path(path).read_text(encoding="utf-8")))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bundle", type=Path)
    ap.add_argument("--show", action="store_true", help="print the sizes of the normalized parts too")
    a = ap.parse_args()
    bundle = json.loads(a.bundle.read_text(encoding="utf-8"))
    print(digest(bundle))
    if a.show:
        n = normalized(bundle)
        print(f"nodes={len(n['nodes'])} file_edges={len(n['file_edges'])} call_edges={len(n['call_edges'])} "
              f"health={n['analysis_health']}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
