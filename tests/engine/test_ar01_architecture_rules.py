# SPDX-License-Identifier: AGPL-3.0-only
"""Architecture rules and coupling metrics (2026-12-02, i_o/export_llm_json/builders_rules.py): the bundle's
`architecture` section gains per-directory coupling and the violations of the repository's `.pviz/rules.yml`."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

RULES = """\
rules:
  - name: ui-not-db
    forbid: {from: "src/ui/**", to: "src/db/**"}
  - name: domain-self-contained
    allow_only: {from: "src/domain/**", to: ["src/domain/**", "src/shared/**"]}
  - name: core-acyclic
    no_cycles: "src/core/**"
  - name: shared-fan-in
    max_fan_in: {path: "src/shared/**", limit: 2}
  - name: broken
    unknown_kind: 1
"""
FILES = {
    ".pviz/rules.yml": RULES,
    "src/__init__.py": "",
    "src/ui/__init__.py": "",
    "src/ui/page.py": "from src.db import store\nfrom src.shared import util\n\n\ndef render():\n    return store.load(), util.x()\n",
    "src/db/__init__.py": "",
    "src/db/store.py": "def load():\n    return 1\n",
    "src/domain/__init__.py": "",
    "src/domain/order.py": "from src.shared import util\nfrom src.db import store\n\n\ndef place():\n    return util.x(), store.load()\n",
    "src/shared/__init__.py": "",
    "src/shared/util.py": "def x():\n    return 2\n",
    "src/core/__init__.py": "",
    "src/core/a.py": "from src.core import b\n\n\ndef fa():\n    return b.fb()\n",
    "src/core/b.py": "from src.core import a\n\n\ndef fb():\n    return a.fa()\n",
    "src/report.py": "from src.shared import util\n\n\ndef rep():\n    return util.x()\n",
}


@pytest.fixture(scope="module")
def analysis(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("ar01")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="ar01-architecture-rules")
    path = Path(result.standard_json)
    return json.loads(path.read_text(encoding="utf-8")), path, tmp


def test_violations_of_each_rule_kind(analysis):
    arch = analysis[0]["architecture"]
    got = {(v["rule"], v["file"], v.get("target")) for v in arch["violations"]}
    assert ("ui-not-db", "src/ui/page.py", "src/db/store.py") in got
    assert ("domain-self-contained", "src/domain/order.py", "src/db/store.py") in got
    assert not any(v[0] == "domain-self-contained" and v[2] == "src/shared/util.py" for v in got)
    assert {v[1] for v in got if v[0] == "core-acyclic"} == {"src/core/a.py", "src/core/b.py"}
    assert ("shared-fan-in", "src/shared/util.py", None) in got
    rules = arch["rules"]
    assert rules["source"] == ".pviz/rules.yml"
    assert [r["name"] for r in rules["declared"]] == ["ui-not-db", "domain-self-contained", "core-acyclic", "shared-fan-in"]
    assert any("broken" in e for e in rules["errors"]), rules["errors"]
    assert rules["violations_total"] == len(arch["violations"])


def test_coupling_per_directory(analysis):
    rows = {r["directory"]: r for r in analysis[0]["architecture"]["coupling"]}
    shared = rows["src/shared"]
    # imported by src/ui/page.py, src/domain/order.py and src/report.py; depends on nothing
    assert (shared["afferent"], shared["efferent"], shared["instability"]) == (3, 0, 0.0), shared
    ui = rows["src/ui"]
    assert ui["afferent"] == 0 and ui["efferent"] >= 2 and ui["instability"] == 1.0, ui


def test_a_repository_without_rules_has_coupling_and_no_violations(tmp_path):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from i_o.export_llm_json.builders_rules import build_rules_and_coupling
    out = build_rules_and_coupling(nodes={"a.py": {}, "b/c.py": {}},
                                   edges=[{"src": "a.py", "dst": "b/c.py", "kind": "py:import"}], repo_root=tmp_path)
    assert out["violations"] == [] and out["rules"]["source"] is None
    assert {r["directory"] for r in out["coupling"]} == {".", "b"}


def test_the_sarif_export_carries_the_violations(analysis):
    _bundle, path, tmp = analysis
    slicer = Path("/app/pviz_engine/slicer/pviz_slice.py")
    to = tmp / "out.sarif"
    p = subprocess.run([sys.executable, str(slicer), str(path), "export", "--format", "sarif", "--to", str(to),
                        "-o", str(tmp / "env.json"), "--quiet"], cwd=str(slicer.parent), capture_output=True,
                       text=True, timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    results = json.loads(to.read_text(encoding="utf-8"))["runs"][0]["results"]
    arch = [r for r in results if r["ruleId"] == "pviz/architecture-rule"]
    assert len(arch) == len(_bundle["architecture"]["violations"]) and arch[0]["level"] == "error"


# 2026-12-03: the rules file is written by the repository's author, so it is untrusted input


def _rules_module():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from i_o.export_llm_json import builders_rules
    return builders_rules


def _build(tmp_path, rules_text, nodes, edges):
    (tmp_path / ".pviz").mkdir(exist_ok=True)
    (tmp_path / ".pviz" / "rules.yml").write_text(rules_text, encoding="utf-8")
    out = _rules_module().build_rules_and_coupling(nodes={n: {} for n in nodes},
                                                   edges=[{"src": s, "dst": d} for s, d in edges], repo_root=tmp_path)
    json.dumps(out, allow_nan=False)        # the section is written into the bundle as strict JSON
    return out


@pytest.mark.parametrize("path, pattern, expected", [
    ("src/ui/a.ts", "src/ui/**", True), ("src/ui/x/b.ts", "src/ui/**", True), ("src/uix/a.ts", "src/ui/**", False),
    (".github/workflows/a.py", ".github/**", True), ("github/x.py", ".github/**", False),
    ("a/b.py", "./a/**", True), ("a/b/c.py", "**/c.py", True), ("c.py", "**/c.py", True),
    ("a/c.py", "a/**/c.py", True), ("a/x/y/c.py", "a/**/c.py", True), ("a/x/b.py", "a/*.py", False),
    ("src/db/s.py", "src/db", True), ("src/dbx/s.py", "src/db", False), ("a/b.py", "a/?.py", True),
])
def test_patterns_match_by_path_segment(path, pattern, expected):
    assert _rules_module().path_matches(path, [pattern]) is expected


def test_a_pattern_with_many_wildcards_is_matched_quickly():
    import time
    m = _rules_module()
    started = time.monotonic()
    assert m.path_matches("a" * 200 + ".py", ["*a" * 100 + "*b"]) is False
    assert m.path_matches("/".join(["d"] * 200) + "/x", ["**/" * 15 + "y"]) is False
    assert time.monotonic() - started < 2


@pytest.mark.parametrize("pattern", ["src**x", "a" * 300, "/".join(["a"] * 40)])
def test_a_pattern_outside_the_limits_is_that_rules_error(tmp_path, pattern):
    out = _build(tmp_path, f"rules:\n  - name: bad\n    no_cycles: \"{pattern}\"\n  - name: good\n    no_cycles: \"**\"\n",
                 ["a.py", "b.py"], [("a.py", "b.py"), ("b.py", "a.py")])
    assert any(e.startswith("rule bad:") for e in out["rules"]["errors"]), out["rules"]["errors"]
    assert out["rules"]["violations_by_rule"] == {"good": 2}


def test_values_json_cannot_hold_are_a_rule_error_not_a_failed_export(tmp_path):
    text = ("rules:\n"
            "  - name: dated\n    max_fan_in: {path: \"**\", limit: 1, since: 2026-01-01}\n"
            "  - name: nan\n    max_fan_in: {path: \"**\", limit: .nan}\n"
            "  - name: [not, a, name]\n    no_cycles: \"**\"\n"
            "  - name: ok\n    forbid: {from: \"a.py\", to: \"b.py\"}\n")
    out = _build(tmp_path, text, ["a.py", "b.py"], [("a.py", "b.py")])
    errors = " | ".join(out["rules"]["errors"])
    assert "rule dated:" in errors and "rule nan:" in errors, errors
    assert [r["name"] for r in out["rules"]["declared"]] == ["rule-3", "ok"]
    assert out["rules"]["violations_by_rule"] == {"ok": 1}


def test_nested_aliases_do_not_expand_into_the_bundle(tmp_path):
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    for i in range(1, 9):
        lines.append(f"a{i}: &a{i} [" + ", ".join([f"*a{i - 1}"] * 10) + "]")
    text = "\n".join(lines) + "\nrules:\n  - name: bomb\n    forbid: {from: *a8, to: \"x\"}\n  - name: *a8\n    no_cycles: *a8\n"
    out = _build(tmp_path, text, ["a.py"], [])
    assert len(json.dumps(out)) < 5000 and out["rules"]["declared"] == []
    assert len(out["rules"]["errors"]) == 2, out["rules"]["errors"]


def test_a_large_or_linked_rules_file_is_not_read(tmp_path):
    m = _rules_module()
    (tmp_path / ".pviz").mkdir()
    (tmp_path / ".pviz" / "rules.yml").write_text("rules: []\n#" + "x" * (300 * 1024), encoding="utf-8")
    assert "larger than" in m.load_rules(tmp_path)[2][0]
    other = tmp_path / "other"
    (other / ".pviz").mkdir(parents=True)
    (tmp_path / "secret.yml").write_text("rules: []\n", encoding="utf-8")
    os.symlink(tmp_path / "secret.yml", other / ".pviz" / "rules.yml")
    assert "symbolic link" in m.load_rules(other)[2][0]


def test_each_rule_keeps_a_bounded_number_of_violations_and_exact_totals(tmp_path):
    files = [f"src/f{i:04d}.py" for i in range(2500)] + ["lib/x.py"]
    edges = [(f, "lib/x.py") for f in files[:-1]]
    text = ("rules:\n  - name: b-no-lib\n    forbid: {from: \"src/**\", to: \"lib/**\"}\n"
            "  - name: a-only-src\n    allow_only: {from: \"src/**\", to: \"src/**\"}\n")
    out = _build(tmp_path, text, files, edges)
    assert out["rules"]["violations_by_rule"] == {"a-only-src": 2500, "b-no-lib": 2500}
    assert out["rules"]["violations_total"] == 5000 and out["violations_truncated"] is True
    assert len(out["violations"]) == 2000 and {v["rule"] for v in out["violations"]} == {"a-only-src"}
    assert out["violations"][0]["file"] == "src/f0000.py" and out["violations"][-1]["file"] == "src/f1999.py"
