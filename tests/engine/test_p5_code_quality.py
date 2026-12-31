# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 5, items 1 and 2: dead code and duplicate code.

Item 1
  - a file that is imported, but only by files no entry point or test reaches, is a dead-module candidate
    (the reachability set was computed and never used: only files with NO importer were reported);
  - an exported function nothing in the repository uses is listed as an unused export (not a dead-code
    candidate);
  - confidence is graded by evidence instead of 0.6 everywhere;
  - the lists in the bundle are COMPLETE (self-contained bundle, 2026-11-12; first they were a file beside it).
Item 2
  - a clone with a changed line is found (near-miss); it used to split into pieces too short to report;
  - a repository without clones reports none (the 3-line fallback is gone).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

BLOCK = [
    "def process_{n}(items, limit):",
    "    total = 0",
    "    seen = []",
    "    for item in items:",
    "        if item in seen:",
    "            continue",
    "        seen.append(item)",
    "        value = item * limit",
    "        if value > 100:",
    "            value = 100",
    "        total = total + value",
    "    result = total / max(1, len(seen))",
    "    return round(result, 2)",
]


OTHER = [
    "class Report:",
    "    def render(self, rows, title):",
    "        out = [title, '=' * len(title)]",
    "        width = max(len(str(r)) for r in rows)",
    "        for index, row in enumerate(rows):",
    "            label = str(index).rjust(3)",
    "            text = str(row).ljust(width)",
    "            out.append(label + ' | ' + text)",
    "        out.append('-' * (width + 6))",
    "        out.append('rows: ' + str(len(rows)))",
    "        footer = ' '.join(sorted(set(title.split())))",
    "        out.append(footer.upper())",
    "        return chr(10).join(out)",
]


def other(changed=None):
    lines = list(OTHER)
    if changed is not None:
        lines[changed] = "            text = str(row).upper().strip()"
    return chr(10).join(lines) + chr(10)


def block(n, changed=None):
    lines = [ln.replace("{n}", str(n)) for ln in BLOCK]
    if changed is not None:
        lines[changed] = "        value = item + limit + 7"
    return "\n".join(lines) + "\n"


FILES = {
    "main.py": "from app.used import helper\n\n\ndef run():\n    return helper()\n\n\nif __name__ == '__main__':\n    run()\n",
    "app/__init__.py": "",
    "app/used.py":
        "__all__ = ['helper', 'api_only']\n\n\n"
        "def helper():\n    return 1\n\n\n"
        "def api_only():\n    return 2\n\n\n"
        "def _private_unused():\n    return 3\n\n\n"
        "def plain_unused():\n    return 4\n",
    # a dead island: a imports b, nobody imports a
    "island/__init__.py": "",
    "island/a.py": "from island.b import leaf\n\n\ndef top():\n    return leaf()\n",
    "island/b.py": "def leaf():\n    return 5\n",
    # duplicates
    "dup/__init__.py": "",
    "dup/exact_one.py": block(1),
    "dup/exact_two.py": block(1),
    "dup/near_one.py": other(),
    "dup/near_two.py": other(changed=6),
}
NO_CLONES = {
    "main.py": "import other\n\n\ndef run():\n    x = 1\n    y = 2\n    return other.go(x, y)\n",
    "other.py": "def go(a, b):\n    x = 1\n    y = 2\n    return a + b + x + y\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp, name, tree):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    root = tmp / name / "repo"
    for rel, text in tree.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / name / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id=f"p5-{name}")
    return result, json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def run(tmp_path_factory):
    return _analyze(tmp_path_factory.mktemp("p5-code-quality"), "main", FILES)


@pytest.fixture(scope="module")
def population(run):
    _result, bundle = run
    cq = bundle["code_quality"]
    return {"dead_code_candidates": cq["dead_code"]["top_candidates"],
            "dead_modules": cq["dead_code"]["dead_module_candidates"],
            "unused_exports": cq["dead_code"]["unused_exports"],
            "duplicate_groups": cq["duplicate_code"]["top_groups"]}


# ------------------------------------------------------------------------------ item 1: dead code

def test_a_dead_island_is_reported_with_its_own_basis(run):
    _result, bundle = run
    dead = {d["file"]: d for d in bundle["code_quality"]["dead_code"]["dead_module_candidates"]}
    assert dead["island/a.py"]["basis"].startswith("zero-incoming")
    assert dead["island/b.py"]["basis"].startswith("imported-only-by-files-unreachable")      # imported by a, which is dead
    assert dead["island/b.py"]["confidence"] < dead["island/a.py"]["confidence"]
    assert "app/used.py" not in dead and "main.py" not in dead
    counts = bundle["code_quality"]["dead_code"]["counts"]
    assert counts["dead_module_candidates_unreachable_from_roots"] >= 1


def test_an_export_nothing_uses_is_an_unused_export_not_a_dead_code_candidate(run):
    _result, bundle = run
    dc = bundle["code_quality"]["dead_code"]
    exports = {(e["file"], e["symbol"]): e for e in dc["unused_exports"]}
    assert ("app/used.py", "api_only") in exports
    e = exports[("app/used.py", "api_only")]
    assert e["finding_type"] == "unused_export" and e["evidence_category"] == "EXTERNAL_API_UNCERTAINTY"
    assert e["confidence"] == 0.2 and "occurs twice" in e["reason"]            # listed in __all__
    assert ("app/used.py", "helper") not in exports                               # exported AND called
    assert ("app/used.py", "api_only") not in {(c["file"], c["symbol"]) for c in dc["top_candidates"]}
    assert dc["counts"]["unused_exports"] == len(dc["unused_exports"])
    assert dc["counts"]["unused_symbol_candidates"] == sum(
        dc["counts"][k] for k in ("unused_functions", "unused_classes", "unused_methods", "unused_vars", "unused_imports"))


def test_confidence_is_graded_by_evidence(run):
    _result, bundle = run
    cands = {(c["file"], c["symbol"]): c for c in bundle["code_quality"]["dead_code"]["top_candidates"]}
    private, plain = cands[("app/used.py", "_private_unused")], cands[("app/used.py", "plain_unused")]
    assert plain["confidence"] == 0.6
    assert private["confidence"] == 0.75 and "private name" in private["reason"]
    island = cands[("island/a.py", "top")]
    assert island["confidence"] == 0.7 and "dead-module candidate" in island["reason"]


def test_graded_confidence_function():
    from analyzer.dead_code import graded_confidence
    assert graded_confidence(0.6) == (0.6, "")
    assert graded_confidence(0.6, private_name=True)[0] == 0.75
    assert graded_confidence(0.6, candidate_callers=2)[0] == 0.3
    assert graded_confidence(0.4, parse_ok=False, candidate_callers=1)[0] == 0.1          # floor
    assert graded_confidence(0.6, private_name=True, in_dead_module=True)[0] == 0.85
    assert graded_confidence(0.9, private_name=True, in_dead_module=True)[0] == 0.9        # ceiling


def test_the_complete_lists_are_in_the_bundle(run, population):
    result, bundle = run
    cq = bundle["code_quality"]
    dc = cq["dead_code"]
    assert result.side_files == {} and "population" not in cq          # nothing beside the bundle
    assert len(population["dead_code_candidates"]) == dc["counts"]["unused_symbol_candidates"]
    assert len(population["dead_modules"]) == dc["counts"]["dead_module_candidates"]
    assert len(population["unused_exports"]) == dc["counts"]["unused_exports"]
    assert not (dc["top_candidates_truncated"] or dc["dead_module_candidates_truncated"]
                or dc["unused_exports_truncated"] or cq["duplicate_code"]["top_groups_truncated"])


# ------------------------------------------------------------------------------ item 2: duplicates

def _pair(group):
    return tuple(sorted(m["file"] for m in group["members"]))


def test_an_exact_clone_and_a_near_miss_clone_are_both_found(run):
    _result, bundle = run
    dup = bundle["code_quality"]["duplicate_code"]
    by_pair = {}
    for g in dup["top_groups"]:
        by_pair.setdefault(_pair(g), []).append(g)
    exact = [g for g in by_pair[("dup/exact_one.py", "dup/exact_two.py")] if g["match"] == "exact_normalized"]
    assert exact and exact[0]["similarity"] == 1.0 and exact[0]["window_lines"] >= 10
    near = [g for g in by_pair[("dup/near_one.py", "dup/near_two.py")] if g["match"] == "near_miss"]
    assert len(near) == 1, by_pair[("dup/near_one.py", "dup/near_two.py")]
    n = near[0]
    assert 0.7 <= n["similarity"] < 1.0 and n["window_lines"] >= 12
    assert n["members"][0]["start_line"] == 1 and n["members"][0]["end_line"] == 13
    assert dup["counts"]["groups_by_match"].get("near_miss", 0) >= 1
    assert dup["counts"]["params"]["near_miss"] is True and "fallback_used" not in dup["counts"]["params"]
    # the exact pair is not ALSO reported as a near miss
    assert not [g for g in by_pair[("dup/exact_one.py", "dup/exact_two.py")] if g["match"] == "near_miss"]


def test_a_repository_without_clones_reports_none(tmp_path_factory):
    _result, bundle = _analyze(tmp_path_factory.mktemp("p5-no-clones"), "none", NO_CLONES)
    dup = bundle["code_quality"]["duplicate_code"]
    assert dup["top_groups"] == [] and dup["counts"]["total_groups"] == 0, dup["top_groups"]
    assert "fallback" not in dup["counts"]["diagnostics"]


def test_near_miss_unit():
    from analyzer.duplicate_code import analyze_duplicate_code
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "a.py").write_text(block(3))
        (root / "b.py").write_text(block(3, changed=4))
        (root / "c.py").write_text("x = 1\ny = 2\nz = 3\n")
        graph = {"nodes": {n: {"path": n} for n in ("a.py", "b.py", "c.py")}, "edges": []}
        rep = analyze_duplicate_code(graph=graph, scan_root=root)
        near = [g for g in rep.groups if g.match == "near_miss"]
        assert len(near) == 1 and {m.file_id for m in near[0].members} == {"a.py", "b.py"}
        assert near[0].score == round(12 / 13, 3)
        off = analyze_duplicate_code(graph=graph, scan_root=root, cfg={"dup_near_miss": False})
        assert not [g for g in off.groups if g.match == "near_miss"]
