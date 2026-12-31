#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""tests/accuracy/run_corpus.py - analyze the pinned corpus with one backend image and report what changed.

    run_corpus.py --image pviz-local/backend-test:TAG --work DIR [--only click,zod] [--resample] [--baseline FILE]
                  [--determinism] [--digests FILE] [--write-digests FILE]

For every repository of corpus.json:
  1. clone it at its pinned commit into WORK/src/<name> (network; skipped when the clone is already there),
  2. analyze it offline in the image (`analyze_repo.py`, --network none) into WORK/out/<name>/,
  3. print the engine's own totals per language (call sites, resolved, external, ambiguous, unresolved),
  4. with --resample: draw the same stratified sample from the new analysis and carry the existing labels
     over while the engine's answer for a unit is unchanged (`accuracy.py merge`); new units are unlabelled.

It then writes WORK/totals.json and, with --baseline, compares it to an earlier totals.json: a language whose
resolved count went DOWN is a regression candidate and makes the exit code 1.

The nightly gate (REMEDIATION Phase 1, item 5) adds two checks on the result digest of `bundle_digest.py` (nodes, file
edges, resolved call edges, totals; no timestamps or paths):
  --determinism       analyze every repository a second time (WORK/out2) and fail when the two digests differ;
  --digests FILE      fail when a digest differs from the accepted one in FILE (`baseline_digests.json`): an
                      UNEXPLAINED change. An engine change that is meant to change results is accepted by
                      committing the new file, which `--write-digests FILE` writes (merged over the existing one).

The image is the backend test image (backend image + pytest); the test env file supplies placeholders only.
Standard library only. On Windows run it with a native Python; Docker receives Windows-style paths.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CALL_GRAPH_LANGUAGE = {"javascript": "typescript_javascript", "typescript": "typescript_javascript"}
STATUSES = ("RESOLVED_INTERNAL", "EXTERNAL", "AMBIGUOUS", "UNRESOLVED", "DYNAMIC", "MACRO")


def _rates(c: Dict[str, Any]) -> str:
    """resolution rate (resolved / resolved+ambiguous+unresolved: of the calls the source could settle) and coverage
    (the same with DYNAMIC and MACRO calls in the denominator: of the calls that may reach repository code, those with a
    known target), as two 6-wide percentage columns."""
    r, a, u, d = (int(c.get(k, 0) or 0) for k in ("RESOLVED_INTERNAL", "AMBIGUOUS", "UNRESOLVED", "DYNAMIC"))
    d += int(c.get("MACRO", 0) or 0)
    def pct(n: int, m: int) -> str:
        return f"{100 * n / m:5.1f}%" if m else "   n/a"

    return f"{pct(r, r + a + u)} {pct(r, r + a + u + d)}"


def _run(cmd: List[str], **kw: Any) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, text=True, capture_output=True, **kw)


def _docker_path(p: Path) -> str:
    return p.resolve().as_posix()


def clone(repo: Dict[str, str], dest: Path) -> None:
    if not (dest / ".git").is_dir():
        dest.parent.mkdir(parents=True, exist_ok=True)
        r = _run(["git", "-c", "core.autocrlf=false", "clone", "-q", "--depth", "1", repo["url"], str(dest)])
        if r.returncode != 0:
            raise SystemExit(f"clone of {repo['name']} failed: {r.stderr.strip()[-300:]}")
    head = _run(["git", "-C", str(dest), "rev-parse", "HEAD"]).stdout.strip()
    if head != repo["commit"]:
        _run(["git", "-C", str(dest), "fetch", "-q", "--depth", "1", "origin", repo["commit"]])
        _run(["git", "-C", str(dest), "checkout", "-q", repo["commit"]])
        head = _run(["git", "-C", str(dest), "rev-parse", "HEAD"]).stdout.strip()
    if head != repo["commit"]:
        raise SystemExit(f"{repo['name']}: checkout is at {head}, corpus.json pins {repo['commit']}")


def analyze(name: str, image: str, work: Path, out_dir: str = "out") -> Dict[str, Any]:
    (work / out_dir).mkdir(parents=True, exist_ok=True)
    r = _run(["docker", "run", "--rm", "--network", "none",
              "--env-file", str(REPO / "tests" / "backend-test.envfile"), "-e", "PYTHONDONTWRITEBYTECODE=1",
              # the lab measures with the TypeScript type-checker oracle on (owner decision 2026-12-11; off by default)
              "-e", "PVIZ_TS_ORACLE=1",
              "-v", f"{_docker_path(HERE)}:/accuracy:ro", "-v", f"{_docker_path(work / 'src')}:/src:ro",
              "-v", f"{_docker_path(work / out_dir)}:/out", "-w", "/app", "--entrypoint", "python",
              image, "/accuracy/analyze_repo.py", name])
    line = next((ln for ln in r.stdout.splitlines() if ln.startswith("ANALYZED ")), None)
    if r.returncode != 0 or line is None:
        raise SystemExit(f"analysis of {name} failed (rc={r.returncode}): {(r.stdout + r.stderr)[-600:]}")
    _tag, _name, health, engine, by_lang = line.split(" ", 4)
    return {"analysis_health": health, "engine": engine, "by_language": json.loads(by_lang)}


def resample(repo: Dict[str, str], work: Path) -> str:
    name = repo["name"]
    sheet = HERE / "sheets" / f"{name}.jsonl"
    lang = CALL_GRAPH_LANGUAGE.get(repo["language"], repo["language"])
    per = "25"
    if sheet.exists():
        meta = json.loads(sheet.read_text(encoding="utf-8").splitlines()[0]).get("_meta") or {}
        per = str(meta.get("per_stratum") or per)
    out = work / "out" / name
    engine = (out / "engine_version.txt").read_text(encoding="utf-8").strip().split("@")[-1]
    owner_repo = repo["url"].split("github.com/")[1].removesuffix(".git")
    new = work / f"{name}.resample.jsonl"
    r = _run([sys.executable, str(HERE / "accuracy.py"), "sample", str(out / "bundle.json"), "--per-stratum", per,
              "--repo", owner_repo, "--commit", repo["commit"], "--engine-version", engine, "--language", lang,
              "-o", str(new)])
    if r.returncode != 0:
        raise SystemExit(f"sample of {name} failed: {r.stderr[-300:]}")
    if not sheet.exists():
        sheet.parent.mkdir(parents=True, exist_ok=True)
        sheet.write_text(new.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        return "new sheet (unlabelled)"
    r = _run([sys.executable, str(HERE / "accuracy.py"), "merge", str(sheet), str(new), "-o", str(sheet)])
    if r.returncode != 0:
        raise SystemExit(f"merge of {name} failed: {r.stderr[-300:]}")
    return r.stdout.strip()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image", required=True)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--only", default="")
    ap.add_argument("--resample", action="store_true")
    ap.add_argument("--baseline", type=Path)
    ap.add_argument("--determinism", action="store_true")
    ap.add_argument("--digests", type=Path)
    ap.add_argument("--write-digests", type=Path)
    a = ap.parse_args()
    sys.path.insert(0, str(HERE))
    from bundle_digest import digest_file

    corpus = json.loads((HERE / "corpus.json").read_text(encoding="utf-8"))["repositories"]
    only = {x for x in a.only.split(",") if x}
    totals: Dict[str, Any] = {}
    digests: Dict[str, Dict[str, str]] = {}
    unstable: List[str] = []
    print(f"{'repo':<10} {'language':<22} {'sites':>7} {'resolved':>9} {'external':>9} {'ambig':>7} {'unres':>7} {'dynamic':>7} {'macro':>6} {'resol%':>6} {'cover%':>6}  health")
    for repo in corpus:
        name = repo["name"]
        if only and name not in only:
            continue
        clone(repo, a.work / "src" / name)
        res = analyze(name, a.image, a.work)
        totals[name] = res
        for lang, c in sorted(res["by_language"].items()):
            print(f"{name:<10} {lang:<22} {c.get('call_sites_total', 0):>7} {c.get('RESOLVED_INTERNAL', 0):>9} "
                  f"{c.get('EXTERNAL', 0):>9} {c.get('AMBIGUOUS', 0):>7} {c.get('UNRESOLVED', 0):>7} {c.get('DYNAMIC', 0):>7} {c.get('MACRO', 0):>6} "
                  f"{_rates(c)}  "
                  f"{res['analysis_health']}")
        if a.resample:
            print(f"{'':<10} {resample(repo, a.work)}")
        digests[name] = {"commit": repo["commit"], "engine": res["engine"],
                         "digest": digest_file(a.work / "out" / name / "bundle.json")}
        if a.determinism:
            analyze(name, a.image, a.work, "out2")
            second = digest_file(a.work / "out2" / name / "bundle.json")
            same = second == digests[name]["digest"]
            print(f"{'':<10} DETERMINISM {'same' if same else 'DIFFERENT'} {digests[name]['digest'][:16]} "
                  f"{'' if same else second[:16]}".rstrip())
            if not same:
                unstable.append(name)
    (a.work / "digests.json").write_text(json.dumps(digests, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                                         newline="\n")
    (a.work / "totals.json").write_text(json.dumps(totals, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                                        newline="\n")

    rc = 0
    if unstable:
        print(f"\nNOT DETERMINISTIC (two analyses of one commit differ): {', '.join(unstable)}")
        rc = 1
    if a.digests:
        accepted = json.loads(a.digests.read_text(encoding="utf-8"))
        print("\nagainst the accepted digests (any difference is an unexplained change):")
        for name, d in sorted(digests.items()):
            want = accepted.get(name)
            if want is None:
                print(f"  {name:<10} no accepted digest  <-- not accepted yet")
                rc = 1
            elif want.get("commit") != d["commit"]:
                print(f"  {name:<10} accepted for commit {str(want.get('commit'))[:12]}, corpus pins {d['commit'][:12]}"
                      f"  <-- corpus changed")
                rc = 1
            elif want.get("digest") != d["digest"]:
                print(f"  {name:<10} {str(want.get('digest'))[:16]} (engine {want.get('engine')}) -> "
                      f"{d['digest'][:16]} (engine {d['engine']})  <-- result changed")
                rc = 1
            else:
                print(f"  {name:<10} unchanged")
    if a.write_digests:
        merged = json.loads(a.write_digests.read_text(encoding="utf-8")) if a.write_digests.exists() else {}
        merged.update(digests)
        a.write_digests.write_text(json.dumps(merged, indent=1, sort_keys=True) + "\n", encoding="utf-8",
                                   newline="\n")
        print(f"\nwrote {len(digests)} digest(s) to {a.write_digests}")
    if a.baseline:
        base = json.loads(a.baseline.read_text(encoding="utf-8"))
        print("\nagainst the baseline (resolved call sites; a drop is a regression candidate):")
        for name, res in sorted(totals.items()):
            for lang, c in sorted(res["by_language"].items()):
                before = ((base.get(name) or {}).get("by_language") or {}).get(lang)
                if before is None:
                    continue
                b, n = int(before.get("RESOLVED_INTERNAL", 0)), int(c.get("RESOLVED_INTERNAL", 0))
                mark = ""
                if n < b:
                    mark, rc = "  <-- fewer resolved", 1
                if n != b or c.get("call_sites_total") != before.get("call_sites_total"):
                    print(f"  {name:<10} {lang:<22} resolved {b:>6} -> {n:<6} sites "
                          f"{before.get('call_sites_total', 0)} -> {c.get('call_sites_total', 0)}{mark}")
            if res["analysis_health"] != (base.get(name) or {}).get("analysis_health", res["analysis_health"]):
                print(f"  {name:<10} analysis_health {(base.get(name) or {}).get('analysis_health')} -> "
                      f"{res['analysis_health']}  <-- health changed")
                rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
