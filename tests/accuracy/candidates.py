#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""tests/accuracy/candidates.py - measure the precision of CANDIDATE edges (REMEDIATION Phase 4, finding M18).

A candidate is what the engine offers for a call it could not resolve: the one declaration of the repository
that carries the called name (`call_graph.candidate_edges`; backend/pviz_engine/.../analyzer_store/
candidate_edges.py). Candidates are not edges and are not part of the resolved-edge precision that
`accuracy.py` measures. This tool measures them on their own, so their quality is a number and not a hope.

    candidates.py sample OUT_DIR/<name> --repo NAME --n 40 --out SHEET.jsonl
        Draw N candidate call sites from OUT_DIR/<name>/bundle.call_diagnostics.json (the full population of
        unresolved calls), in a fixed pseudo-random order (sha256 of the site), and write one row per site with
        an empty verdict. Rows already labelled in SHEET.jsonl keep their label while the engine's candidate
        for that site is the same.

    candidates.py score SHEET.jsonl [SHEET.jsonl ...]
        Per sheet: labelled, correct, wrong, unknowable, precision = correct / (correct + wrong).

Labelling (a person, or an independent reader that has NOT seen the engine's reasoning): open the call site
in the pinned commit of the repository, decide what the call actually reaches at run time, and set
    "verdict": "correct"     the candidate declaration is what runs (or one of the things that can run),
               "wrong"       something else runs (a library method of the same name, another object),
               "unknowable"  the source does not decide it,
with "labeller" and a one-line "truth". Standard library only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

VERDICTS = ("correct", "wrong", "unknowable")


def site_id(row: Dict[str, Any]) -> str:
    key = "|".join(str(row.get(k) or "") for k in ("language", "caller_symbol", "callee_name", "receiver", "line"))
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def candidate_sites(out_dir: Path) -> List[Dict[str, Any]]:
    side = out_dir / "bundle.call_diagnostics.json"
    if side.exists():  # a bundle of an earlier engine version
        doc = json.loads(side.read_text(encoding="utf-8"))
    else:  # self-contained bundle: the complete rows are in call_graph.diagnostics
        diag = json.loads((out_dir / "bundle.json").read_text(encoding="utf-8"))["call_graph"]["diagnostics"]
        if diag.get("rows_complete") is not True:
            raise SystemExit(f"{out_dir}: the bundle's call diagnostics are not complete")
        doc = {"rows": {s: diag.get(s.lower()) or [] for s in ("AMBIGUOUS", "EXTERNAL", "UNRESOLVED", "DYNAMIC")}}
    rows: List[Dict[str, Any]] = []
    for status in sorted(doc.get("rows") or {}):
        for r in doc["rows"][status] or []:
            if isinstance(r, dict) and r.get("candidate_callee_symbol"):
                rows.append({**r, "status": status})
    return rows


def read_sheet(path: Path) -> List[Dict[str, Any]]:
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("verdict") is not None:
            if row["verdict"] not in VERDICTS:
                raise SystemExit(f"{path}:{n}: verdict {row['verdict']!r} is not one of {VERDICTS}")
            if not row.get("labeller") or not row.get("truth"):
                raise SystemExit(f"{path}:{n}: a labelled row needs 'labeller' and 'truth'")
        rows.append(row)
    return rows


def cmd_sample(a: argparse.Namespace) -> int:
    sites = candidate_sites(a.out_dir)
    old = {r["id"]: r for r in read_sheet(a.out)} if a.out.exists() else {}
    picked = sorted(sites, key=lambda r: hashlib.sha256(("order|" + site_id(r)).encode()).hexdigest())[: a.n]
    lines, kept = [], 0
    for r in sorted(picked, key=lambda r: (str(r.get("caller_file")), int(r.get("line") or 0), site_id(r))):
        row = {
            "id": site_id(r), "repo": a.repo, "language": r.get("language"), "caller_file": r.get("caller_file"),
            "line": r.get("line"), "caller_symbol": r.get("caller_symbol"), "receiver": r.get("receiver"),
            "callee_name": r.get("callee_name"), "status": r.get("status"), "reason": r.get("reason"),
            "candidate_callee_symbol": r.get("candidate_callee_symbol"), "candidate_basis": r.get("candidate_basis"),
            "verdict": None, "truth": None, "labeller": None,
        }
        prev = old.get(row["id"])
        if prev and prev.get("candidate_callee_symbol") == row["candidate_callee_symbol"] and prev.get("verdict"):
            row.update({k: prev.get(k) for k in ("verdict", "truth", "labeller")})
            kept += 1
        lines.append(json.dumps(row, sort_keys=True))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8", newline="\n")
    print(f"CANDIDATE_SAMPLE repo={a.repo} population={len(sites)} sampled={len(lines)} labels_kept={kept} -> {a.out}")
    return 0


def score(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    counts = {v: sum(1 for r in rows if r.get("verdict") == v) for v in VERDICTS}
    decided = counts["correct"] + counts["wrong"]
    return {"sampled": len(rows), "labelled": sum(counts.values()), **counts,
            "precision": round(counts["correct"] / decided, 3) if decided else None}


def cmd_score(a: argparse.Namespace) -> int:
    out = {}
    for path in a.sheets:
        rows = read_sheet(path)
        out[rows[0]["repo"] if rows else path.stem] = score(rows)
    print(json.dumps(out, indent=1, sort_keys=True))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("out_dir", type=Path)
    s.add_argument("--repo", required=True)
    s.add_argument("--n", type=int, default=40)
    s.add_argument("--out", type=Path, required=True)
    s.set_defaults(fn=cmd_sample)
    c = sub.add_parser("score")
    c.add_argument("sheets", type=Path, nargs="+")
    c.set_defaults(fn=cmd_score)
    a = ap.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
