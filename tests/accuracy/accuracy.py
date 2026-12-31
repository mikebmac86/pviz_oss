#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""tests/accuracy/accuracy.py - measure call-resolution accuracy against labelled call sites.

The engine classifies every call site as RESOLVED_INTERNAL, EXTERNAL, AMBIGUOUS, UNRESOLVED or DYNAMIC. Nothing measured
whether those answers are right. This tool draws a reproducible, stratified sample of call sites from one
analysis, has each one labelled against the source, and scores the labels.

    accuracy.py sample BUNDLE.json [--diagnostics FILE] [--per-stratum N] [--repo NAME --commit SHA]
                       [--engine-version SHA256] -o SHEET.jsonl
    accuracy.py score  SHEET.jsonl [SHEET.jsonl ...] [--json OUT.json] [--min-labelled N]
    accuracy.py merge  OLD_SHEET.jsonl NEW_SHEET.jsonl -o SHEET.jsonl     # carry labels over to a new sample
    accuracy.py label  SHEET.jsonl LABELS.json --labeller NAME            # write {id: {verdict, truth, note}} into a sheet

Standard library only. See README.md for the labelling rules.

Sampling. The population is, per language and status:
  RESOLVED_INTERNAL  the resolved call edges of the bundle (caller symbol -> callee symbol; one unit per edge,
                     weighted by its call-site count)
  EXTERNAL / AMBIGUOUS / UNRESOLVED / DYNAMIC
                     the rows of the call-diagnostics side file (one unit per call site)
A unit's rank is the sha256 of its identity, so the sample is the same on every run, independent of order, and
mostly stable when the population changes: a unit that stays in the population keeps its rank.

Scoring. Per language:
  precision   labelled-correct share of the RESOLVED_INTERNAL sample (per edge, and weighted by call sites)
  external    labelled-correct share of the EXTERNAL sample (a wrong one is a missed internal edge)
  dynamic     labelled-correct share of the DYNAMIC sample: the callee really is decided at run time (a wrong one
              is a gap labelled as unresolvable)
  recall      estimated share of the truly internal call sites that the engine resolved correctly:
              resolved-and-correct / (resolved-and-correct + resolved-to-the-wrong-internal-target
              + EXTERNAL that are internal + UNRESOLVED / AMBIGUOUS / DYNAMIC that are internal), each term scaled from
              its sample to its population. An estimate with wide error on small samples; the interval printed
              is for precision only.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA = "pviz.accuracy_sheet/1"
STATUSES = ("RESOLVED_INTERNAL", "EXTERNAL", "AMBIGUOUS", "UNRESOLVED", "DYNAMIC")
# the statuses whose rows come from the call diagnostics (every status but the resolved edges)
DIAGNOSTIC_STATUSES = ("EXTERNAL", "AMBIGUOUS", "UNRESOLVED", "DYNAMIC")
# verdicts a labeller may give, per status (README.md has the definitions)
VERDICTS = {
    "RESOLVED_INTERNAL": ("correct", "wrong_internal", "wrong_external", "unknowable"),
    "EXTERNAL": ("correct", "internal", "unknowable"),
    "AMBIGUOUS": ("internal", "external", "dynamic", "unknowable"),
    "UNRESOLVED": ("internal", "external", "dynamic", "unknowable"),
    # accuracy overhaul: "correct" = the callee is decided at run time, as the engine says
    "DYNAMIC": ("correct", "internal", "external", "unknowable"),
}


# ------------------------------------------------------------------ population

def _rank(identity: Iterable[Any]) -> str:
    return hashlib.sha256(json.dumps(list(identity), sort_keys=True, default=str).encode("utf-8")).hexdigest()


def bundle_diagnostics(bundle: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Every call row that is not a resolved edge, from a self-contained bundle, in the side file's shape.
    None for a bundle of an earlier engine version, whose lists are samples."""
    diag = (bundle.get("call_graph") or {}).get("diagnostics") or {}
    if diag.get("rows_complete") is not True:
        return None
    return {"rows": {status: diag.get(status.lower()) or diag.get(status.lower() + "_sample") or []
                     for status in DIAGNOSTIC_STATUSES}}


def population(bundle: Dict[str, Any], diagnostics: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every sampling unit of one analysis, as sheet rows without labels."""
    units: List[Dict[str, Any]] = []
    cg = bundle.get("call_graph") or {}
    for e in cg.get("edges") or []:
        if not isinstance(e, dict):
            continue
        ident: tuple = ("RESOLVED_INTERNAL", e.get("language"), e.get("caller_symbol"), e.get("callee_symbol"),
                 e.get("container_key"))
        lines = [int(x) for x in ((e.get("lines") if "lines" in e else e.get("sample_lines")) or []) if isinstance(x, int)]
        units.append({
            "id": _rank(ident)[:16], "status": "RESOLVED_INTERNAL", "language": str(e.get("language") or ""),
            "caller_file": e.get("caller_file"), "line": lines[0] if lines else None, "lines": lines,
            "caller_symbol": e.get("caller_symbol"), "callee_name": str(e.get("callee_symbol") or "").rsplit("#", 1)[-1],
            "engine_target": e.get("callee_symbol"), "reason": e.get("reason"), "confidence": e.get("confidence"),
            "call_sites": int(e.get("call_site_count") or 1),
        })
    rows = (diagnostics or {}).get("rows") or {}
    for status in DIAGNOSTIC_STATUSES:
        for r in rows.get(status) or []:
            if not isinstance(r, dict):
                continue
            ident = (status, r.get("language"), r.get("caller_symbol"), r.get("callee_name"), r.get("line"),
                     r.get("receiver"), r.get("reason"))
            units.append({
                "id": _rank(ident)[:16], "status": status, "language": str(r.get("language") or ""),
                "caller_file": r.get("caller_file"), "line": r.get("line"), "lines": [r.get("line")],
                "caller_symbol": r.get("caller_symbol"), "callee_name": r.get("callee_name"),
                "receiver": r.get("receiver"),
                "engine_target": r.get("external_symbol") or r.get("possible_callee_symbols"),
                "reason": r.get("reason"), "call_sites": 1,
            })
    # Several identical call sites on one line (`a.f(x); a.f(y)`) are indistinguishable rows of the side
    # file and would share an id: they are one unit that stands for that many call sites.
    merged: Dict[str, Dict[str, Any]] = {}
    for u in units:
        seen = merged.get(u["id"])
        if seen is None:
            merged[u["id"]] = u
        else:
            seen["call_sites"] += u["call_sites"]
    return list(merged.values())


def draw(units: List[Dict[str, Any]], per_stratum: int) -> Tuple[List[Dict[str, Any]], Dict[str, Dict[str, Dict[str, int]]]]:
    """(sample, strata): the `per_stratum` lowest-ranked units of every (language, status)."""
    by: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for u in units:
        by.setdefault((u["language"], u["status"]), []).append(u)
    sample: List[Dict[str, Any]] = []
    strata: Dict[str, Dict[str, Dict[str, int]]] = {}
    for (lang, status), us in sorted(by.items()):
        us.sort(key=lambda u: u["id"])
        picked = us[:per_stratum]
        sample.extend(picked)
        strata.setdefault(lang, {})[status] = {
            "units": len(us), "call_sites": sum(u["call_sites"] for u in us), "sampled": len(picked)}
    return sample, strata


def cmd_sample(a: argparse.Namespace) -> int:
    bundle_path = Path(a.bundle)
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    diag_path = Path(a.diagnostics) if a.diagnostics else bundle_path.with_name(bundle_path.stem + ".call_diagnostics.json")
    diagnostics = json.loads(diag_path.read_text(encoding="utf-8")) if diag_path.exists() else bundle_diagnostics(bundle)
    if diagnostics is None:
        print("the bundle's call diagnostics are not complete and there is no side file at "
              f"{diag_path}: only resolved edges can be sampled", file=sys.stderr)
    summary = (bundle.get("call_graph") or {}).get("summary") or {}
    units = population(bundle, diagnostics)
    if a.language:  # the repository's own language(s); a stray file of another language is not the subject
        units = [u for u in units if u["language"] in a.language]
    sample, strata = draw(units, a.per_stratum)
    meta = {
        "_meta": {
            "schema": SCHEMA, "repo": a.repo, "commit": a.commit,
            # the worker adds meta.pviz_engine after the analysis; a bundle taken straight from the analyzer
            # has none, so the caller names the engine (services/engine_identity.engine_version)
            "engine_version": a.engine_version or (bundle.get("meta") or {}).get("pviz_engine"),
            "bundle_sha256": hashlib.sha256(bundle_path.read_bytes()).hexdigest(),
            "per_stratum": a.per_stratum, "strata": strata,
            # the engine's own totals; resolved edges in the bundle can be a truncated list
            "engine_by_language": summary.get("by_language"),
            "resolved_edges_truncated": bool(summary.get("truncated")),
        }
    }
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(meta, sort_keys=True) + "\n")
        for u in sorted(sample, key=lambda u: (u["language"], STATUSES.index(u["status"]), u["id"])):
            f.write(json.dumps({**u, "verdict": "", "truth": "", "labeller": "", "note": ""}, sort_keys=True) + "\n")
    print(f"ACCURACY_SAMPLE units={len(sample)} strata={sum(len(v) for v in strata.values())} -> {out}")
    return 0


# ------------------------------------------------------------------ sheets

def read_sheet(path: Path) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    meta: Dict[str, Any] = {}
    rows: List[Dict[str, Any]] = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        obj = json.loads(line)
        if "_meta" in obj:
            meta = obj["_meta"]
            continue
        v = str(obj.get("verdict") or "")
        if v and v not in VERDICTS.get(obj.get("status"), ()):
            raise SystemExit(f"{path}:{n}: verdict {v!r} is not valid for status {obj.get('status')} "
                             f"(one of {', '.join(VERDICTS.get(obj.get('status'), ()))})")
        if v and not str(obj.get("labeller") or "").strip():
            raise SystemExit(f"{path}:{n}: a labelled row needs a labeller")
        if v in ("wrong_internal", "internal") and not str(obj.get("truth") or "").strip():
            raise SystemExit(f"{path}:{n}: verdict {v!r} needs the true target in `truth`")
        rows.append(obj)
    if meta.get("schema") != SCHEMA:
        raise SystemExit(f"{path}: not a {SCHEMA} sheet")
    return meta, rows


def cmd_merge(a: argparse.Namespace) -> int:
    _, old = read_sheet(Path(a.old))
    labels = {r["id"]: r for r in old if r.get("verdict")}
    new_path = Path(a.new)
    lines_out: List[str] = []
    carried = 0
    for line in new_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if "_meta" not in obj and not obj.get("verdict") and obj.get("id") in labels:
            prev = labels[obj["id"]]
            # a label is about one engine answer: carry it only while that answer is unchanged
            if prev.get("status") == obj.get("status") and prev.get("engine_target") == obj.get("engine_target"):
                obj.update({k: prev.get(k, "") for k in ("verdict", "truth", "labeller", "note")})
                carried += 1
        lines_out.append(json.dumps(obj, sort_keys=True))
    Path(a.out).write_text("\n".join(lines_out) + "\n", encoding="utf-8", newline="\n")
    print(f"ACCURACY_MERGE carried={carried} of {len(labels)} labels -> {a.out}")
    return 0


def cmd_label(a: argparse.Namespace) -> int:
    """Write labels from a JSON object {id: {verdict, truth, note}} into a sheet (a labeller's output file)."""
    labels = json.loads(Path(a.labels).read_text(encoding="utf-8"))
    path = Path(a.sheet)
    out_lines: List[str] = []
    applied, skipped = 0, 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        lab = labels.get(obj.get("id")) if "_meta" not in obj else None
        if isinstance(lab, dict) and str(lab.get("verdict") or ""):
            if obj.get("verdict") and not a.overwrite:
                skipped += 1
            else:
                obj.update({"verdict": str(lab["verdict"]), "truth": str(lab.get("truth") or ""),
                            "note": str(lab.get("note") or ""), "labeller": a.labeller})
                applied += 1
        out_lines.append(json.dumps(obj, sort_keys=True))
    path.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")
    read_sheet(path)  # refuses an invalid verdict, a missing labeller or a missing truth
    unknown = sorted(set(labels) - {json.loads(line).get("id") for line in out_lines})
    print(f"ACCURACY_LABEL applied={applied} kept_existing={skipped} ids_not_in_sheet={len(unknown)} -> {path}")
    return 0


# ------------------------------------------------------------------ scoring

def wilson(k: int, n: int, z: float = 1.96) -> Tuple[Optional[float], Optional[float]]:
    if n <= 0:
        return None, None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def _share(k: float, n: float) -> Optional[float]:
    return (k / n) if n else None


def score_language(lang: str, rows: List[Dict[str, Any]], strata: Dict[str, Dict[str, int]]) -> Dict[str, Any]:
    by: Dict[str, List[Dict[str, Any]]] = {s: [] for s in STATUSES}
    for r in rows:
        if r.get("verdict") and r["verdict"] != "unknowable":
            by[r["status"]].append(r)
    unknowable = sum(1 for r in rows if r.get("verdict") == "unknowable")

    res = by["RESOLVED_INTERNAL"]
    res_ok = [r for r in res if r["verdict"] == "correct"]
    res_wrong_internal = [r for r in res if r["verdict"] == "wrong_internal"]
    ext = by["EXTERNAL"]
    ext_ok = [r for r in ext if r["verdict"] == "correct"]
    dyn = by["DYNAMIC"]
    dyn_ok = [r for r in dyn if r["verdict"] == "correct"]
    lo, hi = wilson(len(res_ok), len(res))

    def sites(rs: List[Dict[str, Any]]) -> int:
        return sum(int(r.get("call_sites") or 1) for r in rs)

    pop = {s: int((strata.get(s) or {}).get("call_sites") or 0) for s in STATUSES}
    # recall estimate, in call sites, each term scaled from its sample to its population
    p_ok_sites = _share(sites(res_ok), sites(res))
    p_wrong_internal_sites = _share(sites(res_wrong_internal), sites(res))
    internal_share = {s: _share(sum(1 for r in by[s] if r["verdict"] == "internal"), len(by[s]))
                      for s in DIAGNOSTIC_STATUSES}
    recall = None
    needed = [p_ok_sites] + [internal_share[s] for s in DIAGNOSTIC_STATUSES if pop[s]]
    if pop["RESOLVED_INTERNAL"] and all(x is not None for x in needed):
        assert p_ok_sites is not None
        found = pop["RESOLVED_INTERNAL"] * p_ok_sites
        missed = pop["RESOLVED_INTERNAL"] * (p_wrong_internal_sites or 0.0) + sum(
            pop[s] * (internal_share[s] or 0.0) for s in DIAGNOSTIC_STATUSES)
        recall = _share(found, found + missed)
    return {
        "language": lang,
        "labelled": {s: len(by[s]) for s in STATUSES}, "unknowable": unknowable,
        "population_call_sites": pop,
        "precision_resolved": _share(len(res_ok), len(res)), "precision_ci95": [lo, hi],
        "precision_resolved_site_weighted": p_ok_sites,
        "external_correct": _share(len(ext_ok), len(ext)),
        "dynamic_correct": _share(len(dyn_ok), len(dyn)),
        "unresolved_internal_share": internal_share["UNRESOLVED"],
        "ambiguous_internal_share": internal_share["AMBIGUOUS"],
        "recall_estimate": recall,
        "wrong_edges": sorted({(r["caller_symbol"], str(r.get("engine_target")), str(r.get("truth") or ""))
                               for r in res if r["verdict"] != "correct"})[:20],
    }


def cmd_score(a: argparse.Namespace) -> int:
    results: List[Dict[str, Any]] = []
    for path in a.sheets:
        meta, rows = read_sheet(Path(path))
        langs = sorted({r["language"] for r in rows})
        for lang in langs:
            lr = [r for r in rows if r["language"] == lang]
            res = score_language(lang, lr, (meta.get("strata") or {}).get(lang) or {})
            res.update({"repo": meta.get("repo"), "commit": meta.get("commit"),
                        "engine_version": meta.get("engine_version"), "sampled": len(lr),
                        "labellers": sorted({str(r.get("labeller")) for r in lr if r.get("verdict")})})
            results.append(res)

    def pct(x: Optional[float]) -> str:
        return "   n/a" if x is None else f"{100 * x:5.1f}%"

    print(f"{'repo':<24} {'language':<22} {'lab':>4} {'precision':>9} {'95% CI':>15} {'external':>8} "
          f"{'unres->int':>10} {'dynamic':>8} {'recall~':>8}")
    short = False
    for r in results:
        lab = sum(r["labelled"].values())
        lo, hi = r["precision_ci95"]
        ci = "            n/a" if lo is None else f"[{100 * lo:5.1f},{100 * hi:5.1f}]"
        flag = ""
        if lab < a.min_labelled:
            flag, short = " *", True
        print(f"{str(r['repo'] or '-'):<24} {r['language']:<22} {lab:>4} {pct(r['precision_resolved']):>9} {ci:>15} "
              f"{pct(r['external_correct']):>8} {pct(r['unresolved_internal_share']):>10} {pct(r.get('dynamic_correct')):>8} "
              f"{pct(r['recall_estimate']):>8}{flag}")
    if short:
        print(f"* fewer than {a.min_labelled} labelled units: not a measurement yet")
    if a.json:
        Path(a.json).write_text(json.dumps({"schema": "pviz.accuracy_report/1", "results": results}, indent=1,
                                           sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sample")
    s.add_argument("bundle")
    s.add_argument("--diagnostics")
    s.add_argument("--per-stratum", type=int, default=50)
    s.add_argument("--repo", default=None)
    s.add_argument("--commit", default=None)
    s.add_argument("--engine-version", default=None)
    s.add_argument("--language", action="append", default=[],
                   help="keep only this call-graph language (repeatable), e.g. kotlin, typescript_javascript")
    s.add_argument("-o", "--out", required=True)
    s.set_defaults(fn=cmd_sample)
    m = sub.add_parser("merge")
    m.add_argument("old")
    m.add_argument("new")
    m.add_argument("-o", "--out", required=True)
    m.set_defaults(fn=cmd_merge)
    lb = sub.add_parser("label")
    lb.add_argument("sheet")
    lb.add_argument("labels")
    lb.add_argument("--labeller", required=True)
    lb.add_argument("--overwrite", action="store_true")
    lb.set_defaults(fn=cmd_label)
    c = sub.add_parser("score")
    c.add_argument("sheets", nargs="+")
    c.add_argument("--json")
    c.add_argument("--min-labelled", type=int, default=100)
    c.set_defaults(fn=cmd_score)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
