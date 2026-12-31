#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""dev/trace/trace_matrix.py - the test trace matrix: which tests execute which code.

The matrix is generated, never edited: `docs/TRACE_MATRIX.md` is the output of this script.

    # 1. run the two suites with a per-test coverage context (about three times slower than a plain run)
    PVIZ_TEST_COVERAGE=1 PVIZ_TEST_COVERAGE_CONTEXTS=1 bash tests/run_engine_tests.sh  <image> <out>/engine 1
    PVIZ_TEST_COVERAGE=1 PVIZ_TEST_COVERAGE_CONTEXTS=1 bash tests/run_backend_tests.sh <image> <out>/backend

    # 2. inside the backend test image (it has the sources at /app and the coverage library)
    python trace_matrix.py extract <out>/engine/run1/.coverage <out>/engine.json
    python trace_matrix.py extract <out>/backend/.coverage      <out>/backend.json

    # 3. on the host
    python dev/trace/trace_matrix.py build --engine <out>/engine.json --backend <out>/backend.json \\
        --junit-engine <out>/engine/run1/engine-junit.xml --junit-backend <out>/backend/backend-junit.xml \\
        --commit <sha> --markdown docs/TRACE_MATRIX.md [--html <out>/trace-matrix.html] [--check]

What it measures, and what it does not. A line is EXECUTED when it ran during a test. That is not the same
as checked: a test can run a line and never look at what it produced. An unexecuted line is a certain gap;
an executed line is only possibly protected. "Only here" counts the lines a single test file executes.

The Markdown has no timings (they change from run to run, and the file should change only when coverage
does); the HTML page has them. `--check` compares the Markdown that would be written with the committed
one and exits 1 when they differ, without writing.

Standard library only for `build`; `extract` needs the `coverage` package (the test image has it).
"""
from __future__ import annotations

import argparse
import html
import json
import os
import sys
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Tuple

NO_TEST = "<no test>"
LANGUAGE_DIRS = ("py", "ts", "java", "kotlin", "go", "rust", "ruby", "csharp", "php", "framework", "structural")

# Parts of the product the Python coverage run cannot see. Maintained by hand: update a row when the way a
# part is tested changes.
OUTSIDE_LINE_COVERAGE: List[Tuple[str, str, Tuple[str, ...], str]] = [
    ("Java extractor (javaparser_cli)", "backend/pviz_engine/tools/javaparser_cli", (".java",),
     "Engine tests, through the facts it emits"),
    ("Kotlin extractor and semantic resolver (kotlinparser_cli)", "backend/pviz_engine/tools/kotlinparser_cli", (".kt",),
     "Engine tests, through the facts it emits, and its own JUnit fixture tests (src/test/kotlin; `gradle test`, "
     "not in CI yet)"),
    ("Go extractor (goextract)", "backend/pviz_engine/tools/goextract", (".go",),
     "Engine tests, through the facts it emits. Its own line coverage under them can be measured with "
     "`dev/trace/go_helper_coverage.sh`: 74.7% of 2,541 statements on 2026-11-13, at commit 91f0f27"),
    ("Rust extractor (rustparser_cli)", "backend/pviz_engine/tools/rustparser_cli", (".rs",),
     "Engine tests through its output, and its own cargo tests (CI job helper-tests)"),
    ("C# extractor (csharpextract)", "backend/pviz_engine/tools/csharpextract", (".cs",),
     "Engine tests, through the facts it emits, and its own xUnit fixture tests (tests/helpers/csharpextract.Tests; "
     "not in CI yet)"),
    ("PHP extractor (phpextract)", "backend/pviz_engine/tools/phpextract", (".php",),
     "Engine tests, through the facts it emits, and its own fixture tests (tests/helpers/phpextract; CI job "
     "backend-image)"),
    ("Ruby extractor (rubyextract)", "backend/pviz_engine/tools/rubyextract", (".rb",),
     "Engine tests through its output, its own Minitest fixture tests (tests/helpers/rubyextract; CI job "
     "backend-image); an offline check verifies its packaging"),
    ("Frontend (Next.js)", "frontend", (".ts", ".tsx"),
     "Vitest unit, component and API-contract tests (frontend/tests, no line coverage yet); ESLint, the TypeScript "
     "compiler, the build, and the visual harness's technical gate"),
]
# Suites that are not part of the coverage run. Maintained by hand.
OTHER_SUITES: List[Tuple[str, str]] = [
    ("S0 schema and migration suite (tests/s0)", "Migrations up and down, schema parity with the models, identity, tokens, usage, admission"),
    ("Edge suite (tests/edge)", "Simulated Cloudflare to Caddy to API: client identity, body limits, closed paths"),
    ("Start-up fault suites (dev/phase2..4)", "Grammar, engine and slicer faults: a worker must refuse to start"),
    ("Analyzer sandbox probe (dev/phase2)", "One container per analysis, no Docker socket in the worker, memory limit reported"),
    ("Offline checks in the image (release-gates.yml)", "compileall, pip check, backend fixes, exclusion probe, queue isolation, redaction, Ruby extractor packaging"),
    ("Accuracy corpus (tests/accuracy)", "Call-resolution totals and digests of ten pinned repositories against accepted baselines"),
    ("Visual harness (e2e/visual)", "Technical rendering gate; design differences are report-only"),
    ("Frontend tests (frontend/tests)", "Vitest: API client, sign-in, slice form, demo data and pages, and the slice parameter contract with the API"),
    ("Extractor fixture tests (tests/helpers, kotlinparser_cli/src/test)", "What the Kotlin, C#, Ruby and PHP extractors emit for small sources, in their own languages"),
    ("End-to-end browser flows (e2e/flows)", "A real browser on the real frontend, API and data services: sign-up and verification, sign-in, a new analysis, sign-out. Run locally, not in CI"),
]


# ------------------------------------------------------------------------------------------- extract

def extract(data_file: str, out_file: str) -> int:
    from coverage import Coverage
    from coverage.data import CoverageData

    data = CoverageData(basename=data_file)
    data.read()
    cov = Coverage(data_file=data_file)
    cov.load()

    def test_file_of(context: str) -> str:
        if not context:
            return NO_TEST
        module = context.split("|", 1)[0].split("::", 1)[0].replace("\\", "/")
        return module.rsplit("/", 1)[-1] or NO_TEST

    files: Dict[str, Any] = {}
    tests: Dict[str, Dict[str, Any]] = defaultdict(lambda: {"lines": 0, "unique_lines": 0, "files": 0, "tests": set()})
    for ctx in data.measured_contexts():
        if ctx:
            tests[test_file_of(ctx)]["tests"].add(ctx.split("|", 1)[0])
    for path in sorted(data.measured_files()):
        norm = path.replace("\\", "/")
        if not norm.startswith("/app/") or "/site-packages/" in norm:
            continue
        by_line = data.contexts_by_lineno(path)
        try:
            statements = set(cov.analysis2(path)[1])
        except Exception:
            statements = set(by_line)
        per_test: Dict[str, set] = defaultdict(set)
        for line, ctxs in by_line.items():
            if statements and line not in statements:
                continue
            for tf in {test_file_of(c) for c in ctxs}:
                per_test[tf].add(line)
        executed = set().union(*per_test.values()) if per_test else set()
        owners: Dict[int, set] = defaultdict(set)
        for tf, lines in per_test.items():
            if tf != NO_TEST:
                for line in lines:
                    owners[line].add(tf)
        by_test = {}
        for tf, lines in per_test.items():
            unique = sum(1 for line in lines if owners.get(line) == {tf})
            by_test[tf] = [len(lines), unique]
            if tf != NO_TEST:
                tests[tf]["lines"] += len(lines)
                tests[tf]["unique_lines"] += unique
                tests[tf]["files"] += 1
        files[norm[len("/app/"):]] = {
            "statements": len(statements), "executed": len(executed),
            "test_files": len([t for t in by_test if t != NO_TEST]), "by_test": by_test,
        }
    out = {"files": files, "tests": {k: {"lines": v["lines"], "unique_lines": v["unique_lines"], "files": v["files"],
                                         "test_count": len(v["tests"])} for k, v in sorted(tests.items())}}
    Path(out_file).write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"TRACE_EXTRACT files={len(files)} test_files={len(tests)}")
    return 0


# --------------------------------------------------------------------------------------------- build

def area_of(path: str) -> str:
    p = path.split("/")
    if p[0] == "pviz_engine":
        if len(p) > 1 and p[1] == "slicer":
            return "slicer"
        if len(p) > 2 and p[1] == "saas_analyzer":
            if p[2] == "analyzer":
                return "engine/analyzer/" + p[3] if len(p) > 4 and p[3] in LANGUAGE_DIRS else "engine/analyzer (shared)"
            return "engine/export" if p[2] == "i_o" else "engine/" + p[2]
        return "engine/other"
    return "backend/" + p[0] if len(p) > 1 else "backend/(top level)"


# Directories that hold dependencies, build outputs or tests, never the part's own code. `bin` is a .NET build
# output, except in the PHP extractor, whose one source file lives in bin/ (its dependencies are in vendor/).
_SKIP_DIRS = frozenset({"node_modules", "target", "build", ".next", "bin", "obj", "vendor", "tests", "test"})


def code_lines(root: Path, exts: Tuple[str, ...]) -> int:
    n = 0
    if not root.is_dir():
        return 0
    skip = _SKIP_DIRS - {"bin"} if root.name == "phpextract" else _SKIP_DIRS
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in skip)  # never enter them (build outputs may hold links)
        for name in sorted(filenames):
            if Path(name).suffix in exts:
                try:
                    text = (Path(dirpath) / name).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                n += sum(1 for line in text.splitlines() if line.strip())
    return n


def load(args: argparse.Namespace) -> Dict[str, Any]:
    suites = {"engine": json.loads(Path(args.engine).read_text(encoding="utf-8")),
              "backend": json.loads(Path(args.backend).read_text(encoding="utf-8"))}
    files: Dict[str, Any] = {}
    for suite, d in suites.items():
        for path, f in d["files"].items():
            rec = files.setdefault(path, {"statements": 0, "executed": {}, "tests": {}, "by_test": {}})
            rec["statements"] = max(rec["statements"], f["statements"])
            rec["executed"][suite] = f["executed"]
            rec["tests"][suite] = f["test_files"]
            rec["by_test"][suite] = f["by_test"]
    timing: Dict[Tuple[str, str], Dict[str, Any]] = defaultdict(lambda: {"tests": 0, "seconds": 0.0, "slowest": (0.0, "")})
    for suite, path in (("engine", args.junit_engine), ("backend", args.junit_backend)):
        if not path or not Path(path).is_file():
            continue
        for case in ET.parse(path).getroot().iter("testcase"):
            rec = timing[(suite, (case.get("classname") or "").split(".")[-1] + ".py")]
            took = float(case.get("time") or 0)
            rec["tests"] += 1
            rec["seconds"] += took
            rec["slowest"] = max(rec["slowest"], (took, case.get("name") or ""))
    tests: List[Dict[str, Any]] = []
    seen = set()
    for suite, d in suites.items():
        for tf, t in d["tests"].items():
            if tf == NO_TEST:
                continue
            tm = timing.get((suite, tf))
            seen.add((suite, tf))
            tests.append({"suite": suite, "file": tf, "tests": (tm or {}).get("tests") or t["test_count"],
                          "seconds": (tm or {}).get("seconds", 0.0), "slowest": (tm or {}).get("slowest"),
                          "lines": t["lines"], "unique_lines": t["unique_lines"]})
    for (suite, tf), tm in timing.items():
        if (suite, tf) not in seen:
            tests.append({"suite": suite, "file": tf, "tests": tm["tests"], "seconds": tm["seconds"],
                          "slowest": tm["slowest"], "lines": 0, "unique_lines": 0})
    tests.sort(key=lambda t: (t["suite"], t["file"]))
    return {"files": files, "tests": tests}


def either(f: Dict[str, Any]) -> int:
    return max(f["executed"].get("engine", 0), f["executed"].get("backend", 0))


def pct(n: int, m: int) -> str:
    return f"{100 * n / m:.0f}%" if m else "n/a"


def build_markdown(d: Dict[str, Any], commit: str, repo: Path) -> str:
    files, tests = d["files"], d["tests"]
    areas: Dict[str, Dict[str, int]] = defaultdict(lambda: {"files": 0, "statements": 0, "engine": 0, "backend": 0, "either": 0, "zero": 0})
    for path, f in files.items():
        a = areas[area_of(path)]
        a["files"] += 1
        a["statements"] += f["statements"]
        a["engine"] += f["executed"].get("engine", 0)
        a["backend"] += f["executed"].get("backend", 0)
        a["either"] += either(f)
        a["zero"] += 1 if either(f) == 0 and f["statements"] else 0
    total = sum(f["statements"] for f in files.values())
    done = sum(either(f) for f in files.values())
    o: List[str] = []
    w = o.append
    w("# Test trace matrix")
    w("")
    w("Generated by `dev/trace/trace_matrix.py`. Do not edit: regenerate it (the script's docstring has the commands).")
    w("")
    w(f"Measured at commit `{commit}` from the engine and backend suites with a per-test coverage context.")
    w("")
    w("How to read it:")
    w("")
    w("- **Executed** means a line ran during a test, not that a test would fail if the line were wrong. An")
    w("  unexecuted line is a certain gap; an executed line is only possibly protected.")
    w("- **Only here** counts lines that a single test file executes: that file is the sole guard of that code.")
    w("- Both suites run the analyzer in-process, so the backend suite also executes much of the engine.")
    w("- The interactive page (the area by test-file matrix, with timings) is the `trace-matrix` build artifact of")
    w("  the `trace-matrix` workflow. This file has no timings, so it changes only when coverage does.")
    w("")
    w(f"**{len(files)} Python source files, {total:,} statements, {pct(done, total)} executed by at least one suite; "
      f"{len(tests)} test files, {sum(t['tests'] for t in tests):,} tests.**")
    w("")
    w("## Coverage by code area")
    w("")
    w("| Area | Files | Statements | Engine suite | Backend suite | Either | Not executed | Files with no executed line |")
    w("|---|---:|---:|---:|---:|---:|---:|---:|")
    for name in sorted(areas, key=lambda k: (-areas[k]["statements"], k)):
        v = areas[name]
        w(f"| {name} | {v['files']} | {v['statements']:,} | {pct(v['engine'], v['statements'])} | {pct(v['backend'], v['statements'])} | "
          f"{pct(v['either'], v['statements'])} | {v['statements'] - v['either']:,} | {v['zero'] or ''} |")
    w("")
    w("## Gaps: files with the most unexecuted code")
    w("")
    w("| File | Statements | Executed | Not executed | Test files reaching it |")
    w("|---|---:|---:|---:|---:|")
    for miss, path, f in sorted(((f["statements"] - either(f), p, f) for p, f in files.items()), key=lambda x: (-x[0], x[1]))[:30]:
        w(f"| `{path}` | {f['statements']:,} | {pct(either(f), f['statements'])} | {miss:,} | "
          f"{f['tests'].get('engine', 0) + f['tests'].get('backend', 0)} |")
    w("")
    w("## Gaps: files no test executes")
    w("")
    measured = set(files)
    never = []
    base = repo / "backend"
    if base.is_dir():
        for p in sorted(base.rglob("*.py")):
            rel = p.relative_to(base).as_posix()
            if rel.startswith(("pviz_engine/tools/", "migrations/versions/")) or "__pycache__" in rel or p.name == "__init__.py":
                continue
            if rel not in measured:
                n = sum(1 for line in p.read_text(encoding="utf-8", errors="replace").splitlines()
                        if line.strip() and not line.strip().startswith("#"))
                if n > 5:
                    never.append((n, rel))
    zero = [(f["statements"], p) for p, f in files.items() if either(f) == 0 and f["statements"] > 5]
    w("| File | Code lines | State |")
    w("|---|---:|---|")
    for n, rel in sorted(never, key=lambda x: (-x[0], x[1])):
        w(f"| `{rel}` | {n:,} | never imported by a suite |")
    for n, rel in sorted(zero, key=lambda x: (-x[0], x[1])):
        w(f"| `{rel}` | {n:,} | imported, no line executed by a test |")
    w("")
    w("## Gaps: code outside line coverage")
    w("")
    w("The coverage run measures Python only. These parts have no line-level measurement. (Maintained by hand in")
    w("`OUTSIDE_LINE_COVERAGE`; the line counts are measured.)")
    w("")
    w("| Part | Code lines | How it is tested today |")
    w("|---|---:|---|")
    for name, rel, exts, how in OUTSIDE_LINE_COVERAGE:
        w(f"| {name} | {code_lines(repo / rel, exts):,} | {how} |")
    w("")
    w("## Executed but possibly not checked")
    w("")
    w("Files of 150 statements or more that at least 20 test files of one suite pass through. Heavy shared traffic")
    w("with few focused tests is where \"executed\" most overstates protection.")
    w("")
    w("| File | Statements | Executed | Test files (engine) | Test files (backend) |")
    w("|---|---:|---:|---:|---:|")
    thin = [(f["statements"], p, f) for p, f in files.items()
            if f["statements"] >= 150 and max(f["tests"].get("engine", 0), f["tests"].get("backend", 0)) >= 20]
    for s, p, f in sorted(thin, key=lambda x: (-x[0], x[1]))[:25]:
        w(f"| `{p}` | {s:,} | {pct(either(f), s)} | {f['tests'].get('engine', 0)} | {f['tests'].get('backend', 0)} |")
    w("")
    w("## Redundancy candidates")
    w("")
    w("Test files whose executed lines are almost all executed by other tests too (under 0.2% only here). They may")
    w("still assert different things: candidates to review for consolidation, not proven duplicates.")
    w("")
    w("| Suite | Test file | Tests | Lines executed | Only here |")
    w("|---|---|---:|---:|---:|")
    for t in sorted((t for t in tests if t["lines"] and t["unique_lines"] / t["lines"] < 0.002), key=lambda t: (t["suite"], t["file"])):
        w(f"| {t['suite']} | `{t['file']}` | {t['tests']} | {t['lines']:,} | {t['unique_lines']:,} |")
    w("")
    w("## Sole guards")
    w("")
    w("The test files that are the only ones to execute the most code. Losing or weakening one of these removes")
    w("the only execution of that code.")
    w("")
    w("| Suite | Test file | Tests | Lines executed | Only here |")
    w("|---|---|---:|---:|---:|")
    for t in sorted(tests, key=lambda t: (-t["unique_lines"], t["file"]))[:20]:
        w(f"| {t['suite']} | `{t['file']}` | {t['tests']} | {t['lines']:,} | {t['unique_lines']:,} |")
    w("")
    w("## Suites not in the coverage run")
    w("")
    w("(Maintained by hand in `OTHER_SUITES`.)")
    w("")
    w("| Suite | What it covers |")
    w("|---|---|")
    for name, what in OTHER_SUITES:
        w(f"| {name} | {what} |")
    w("")
    return "\n".join(o)


def build_html(d: Dict[str, Any], commit: str) -> str:
    """The interactive page: the area by test-file matrix and the timings the Markdown leaves out."""
    files, tests = d["files"], d["tests"]
    e = html.escape
    area_stmt: Dict[str, int] = defaultdict(int)
    matrix: Dict[str, Dict[Tuple[str, str], List[int]]] = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    for path, f in files.items():
        a = area_of(path)
        area_stmt[a] += f["statements"]
        for suite, by in f["by_test"].items():
            for tf, (n, u) in by.items():
                if tf != NO_TEST:
                    cell = matrix[a][(suite, tf)]
                    cell[0] += n
                    cell[1] += u
    cols = sorted({k for cells in matrix.values() for k in cells}, key=lambda k: (k[0] != "engine", k[1]))
    head = "".join(f"<th class='rot'><div><span>{e(tf.replace('test_', '').replace('.py', ''))}</span></div></th>" for _s, tf in cols)
    rows = []
    for a in sorted(matrix, key=lambda k: -area_stmt[k]):
        st = area_stmt[a] or 1
        tds = []
        for c in cols:
            n, u = matrix[a].get(c, [0, 0])
            if not n:
                tds.append("<td></td>")
                continue
            level = min(5, 1 + int(n / st / 0.12))
            tds.append(f"<td class='h{level}' title='{e(a)} / {e(c[1])}: {n:,} lines executed, {u:,} only here'>{'<b></b>' if u else ''}</td>")
        rows.append(f"<tr><th scope='row'>{e(a)}</th>{''.join(tds)}</tr>")
    trows = "".join(
        f"<tr><td>{t['suite']}</td><td class='p'>{e(t['file'])}</td><td class='n'>{t['tests']}</td><td class='n'>{t['seconds']:.1f}</td>"
        f"<td class='n'>{t['lines']:,}</td><td class='n'>{t['unique_lines']:,}</td>"
        f"<td class='n'>{'' if not t['unique_lines'] else format(t['seconds'] / t['unique_lines'], '.2f')}</td>"
        f"<td class='p'>{e(str((t.get('slowest') or (0, ''))[1])[:60])}</td></tr>"
        for t in sorted(tests, key=lambda t: -t["seconds"]))
    return f"""<title>PViz Test Trace Matrix</title>
<meta name="claude:viewport-fit-sides" content="cover">
<style>
:root {{ --bg:#f6f7f9; --panel:#fff; --fg:#18212b; --muted:#5b6876; --line:#dbe1e8; --warn:#b4571f;
  --h1:#dcecf0; --h2:#b4d6df; --h3:#7fb7c7; --h4:#4592a8; --h5:#1f6f8b }}
@media (prefers-color-scheme: dark) {{ :root:not([data-theme="light"]) {{ --bg:#11161c; --panel:#18202a; --fg:#e4eaf0; --muted:#98a6b5;
  --line:#2a3542; --warn:#e89a62; --h1:#1d3640; --h2:#205163; --h3:#257089; --h4:#3597b6; --h5:#6cc0d8; color-scheme:dark }} }}
:root[data-theme="dark"] {{ --bg:#11161c; --panel:#18202a; --fg:#e4eaf0; --muted:#98a6b5; --line:#2a3542; --warn:#e89a62;
  --h1:#1d3640; --h2:#205163; --h3:#257089; --h4:#3597b6; --h5:#6cc0d8; color-scheme:dark }}
body {{ background:var(--bg); color:var(--fg); font:14px/1.5 system-ui,sans-serif; padding-block:24px 48px;
  padding-left:max(16px, env(safe-area-inset-left, 0px)); padding-right:max(16px, env(safe-area-inset-right, 0px)) }}
main {{ max-width:1180px; margin:0 auto; display:grid; gap:24px }} h1 {{ font-size:26px; margin:0 }} h2 {{ font-size:18px; margin:0 }}
p {{ margin:0; color:var(--muted); max-width:72ch }} section {{ display:grid; gap:10px; min-width:0 }}
.scroll {{ overflow-x:auto; border:1px solid var(--line); background:var(--panel) }} table {{ border-collapse:collapse; font-size:13px }}
th,td {{ padding:5px 9px; border-bottom:1px solid var(--line); text-align:left }} .n {{ text-align:right; font-variant-numeric:tabular-nums }}
.p {{ font-family:ui-monospace,Menlo,Consolas,monospace; font-size:12px; white-space:nowrap }}
.m td {{ padding:0; width:15px; min-width:15px; height:20px; border:1px solid var(--panel); text-align:center }}
.m th[scope=row] {{ position:sticky; left:0; background:var(--panel); font-size:12px; font-weight:500; white-space:nowrap }}
.m .rot {{ height:170px; padding:0; vertical-align:bottom }} .m .rot div {{ width:15px }}
.m .rot span {{ display:inline-block; writing-mode:vertical-rl; transform:rotate(180deg); font:10px ui-monospace,Menlo,monospace; color:var(--muted); white-space:nowrap }}
.h1 {{ background:var(--h1) }} .h2 {{ background:var(--h2) }} .h3 {{ background:var(--h3) }} .h4 {{ background:var(--h4) }} .h5 {{ background:var(--h5) }}
.m td b {{ display:inline-block; width:5px; height:5px; border-radius:50%; background:var(--warn) }}
</style>
<main>
<header><h1>PViz Test Trace Matrix</h1><p>Which tests execute which code, at commit {e(commit)}. The summary tables are in docs/TRACE_MATRIX.md; this page adds the full matrix and the timings. Executed is not the same as checked.</p></header>
<section><h2>Code area by test file</h2><p>Engine suite columns first, then backend. Shade: share of the area's statements the file executes (steps of 12%). Dot: lines only that file executes. Hover a cell for the numbers.</p>
<div class="scroll"><table class="m"><thead><tr><th></th>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table></div></section>
<section><h2>Test files by time</h2><p>Measured with coverage recording on, about three times a normal run: compare the rows with each other.</p>
<div class="scroll"><table><thead><tr><th>Suite</th><th>Test file</th><th class="n">Tests</th><th class="n">Seconds</th><th class="n">Lines executed</th><th class="n">Only here</th><th class="n">Seconds per unique line</th><th>Slowest test</th></tr></thead><tbody>{trows}</tbody></table></div></section>
</main>
"""


def build(args: argparse.Namespace) -> int:
    d = load(args)
    repo = Path(args.repo).resolve()
    md = build_markdown(d, args.commit, repo)
    target = Path(args.markdown)
    if args.check:
        current = target.read_text(encoding="utf-8").replace("\r\n", "\n") if target.is_file() else ""
        # the commit line always differs between runs: compare without it
        strip = lambda s: "\n".join(line for line in s.splitlines() if not line.startswith("Measured at commit"))  # noqa: E731
        same = strip(current).rstrip("\n") == strip(md).rstrip("\n")
        print("TRACE_MATRIX=CURRENT" if same else "TRACE_MATRIX=CHANGED (regenerate docs/TRACE_MATRIX.md)")
        if args.html:
            Path(args.html).write_text(build_html(d, args.commit), encoding="utf-8")
        if not same and args.write_candidate:
            Path(args.write_candidate).write_text(md + "\n", encoding="utf-8", newline="\n")
        return 0 if same else 1
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(md + "\n", encoding="utf-8", newline="\n")
    if args.html:
        Path(args.html).write_text(build_html(d, args.commit), encoding="utf-8")
    print(f"TRACE_MATRIX=WRITTEN {target} files={len(d['files'])} test_files={len(d['tests'])}")
    return 0


def main(argv: List[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("extract", help="per-test coverage of one suite as JSON (run inside the test image)")
    ex.add_argument("data_file")
    ex.add_argument("out_file")
    b = sub.add_parser("build", help="write docs/TRACE_MATRIX.md (and the interactive page) from the extracted data")
    b.add_argument("--engine", required=True)
    b.add_argument("--backend", required=True)
    b.add_argument("--junit-engine", default=None)
    b.add_argument("--junit-backend", default=None)
    b.add_argument("--commit", default="unknown")
    # `extract` runs with this file mounted alone in the test image (/trace/trace_matrix.py): the repository is
    # not above it there, and these defaults must not be computed from a path that short.
    here = Path(__file__).resolve()
    repo_default = here.parents[2] if len(here.parents) > 2 else Path.cwd()
    b.add_argument("--repo", default=str(repo_default))
    b.add_argument("--markdown", default=str(repo_default / "docs" / "TRACE_MATRIX.md"))
    b.add_argument("--html", default=None)
    b.add_argument("--check", action="store_true", help="compare with the committed Markdown instead of writing it")
    b.add_argument("--write-candidate", default=None, help="with --check: where to write the new Markdown when it differs")
    args = ap.parse_args(argv)
    return extract(args.data_file, args.out_file) if args.cmd == "extract" else build(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
