# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 5, item 4: slices for dead code, duplicates, shortest path and external dependencies;
the slicer reads the standard bundle only (a compressed one is refused).

Every command is run through the real command line (`pviz_slice.py`, as the slice worker runs it).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
SLICER = Path("/app/pviz_engine/slicer/pviz_slice.py")

BLOCK = [
    "def process(items, limit):",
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
FILES = {
    "main.py": "import requests\nimport os\nfrom app.used import helper\n\n\ndef run():\n    return helper()\n",
    "app/__init__.py": "",
    "app/used.py":
        "import json\nimport yaml.parser\nfrom app.deep import leaf\n\n\n"
        "def helper():\n    return leaf()\n\n\ndef _private_unused():\n    return 3\n\n\ndef plain_unused():\n    return 4\n",
    "app/deep.py": "from app.deeper import bottom\n\n\ndef leaf():\n    return bottom()\n",
    "app/deeper.py": "def bottom():\n    return 1\n",
    "island/__init__.py": "",
    "island/a.py": "from island.b import leaf2\n\n\ndef top():\n    return leaf2()\n",
    "island/b.py": "def leaf2():\n    return 5\n",
    "dup/__init__.py": "",
    "dup/one.py": "\n".join(BLOCK) + "\n",
    "dup/two.py": "\n".join(BLOCK) + "\n",
    "tests/test_main.py": "import pytest\nfrom main import run\n\n\ndef test_run():\n    assert run() == 1\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def bundles(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("p5-slices")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="p5-slices")
    return Path(result.standard_json), tmp


def _slice(bundle: Path, out_dir: Path, command: str, *args: str, expect_ok: bool = True):
    out = out_dir / f"{command}-{abs(hash((str(bundle), args))) % 10**8}.json"
    p = subprocess.run([sys.executable, str(SLICER), str(bundle), command, "-o", str(out), "--quiet", *args],
                       cwd=str(SLICER.parent), capture_output=True, text=True, timeout=300)
    if not expect_ok:
        assert p.returncode != 0, p.stdout
        return p.stderr
    assert p.returncode == 0, p.stderr[-2000:]
    return json.loads(out.read_text(encoding="utf-8"))


# ------------------------------------------------------------------------------ dead-code

def test_dead_code_reads_the_complete_bundle_lists_and_filters(bundles):
    standard, tmp = bundles
    env = _slice(standard, tmp, "dead-code")
    r = env["result"]
    assert env["tool"] == "dead_code" and r["schema"] == "pviz.slice.dead_code.v1"
    # self-contained bundle: the bundle's own lists are complete, nothing is read from beside it
    assert r["coverage"]["rows_source"] == "bundle_lists" and r["coverage"]["rows_complete"] is True
    assert r["coverage"]["population"]["state"] == "not_referenced" and r["warnings"] == []
    found = {(x["finding_type"], x["file"], x.get("symbol")) for x in r["rows"]}
    assert ("unused_function", "app/used.py", "_private_unused") in found
    assert ("unused_function", "app/used.py", "plain_unused") in found
    assert ("dead_module", "island/a.py", None) in found and ("dead_module", "island/b.py", None) in found
    assert r["summary"]["rows_matched"] == len(r["rows"]) and not r["summary"]["rows_truncated"]
    confs = [x["confidence"] for x in r["rows"]]
    assert confs == sorted(confs, reverse=True)                                   # most confident first

    high = _slice(standard, tmp, "dead-code", "--min-confidence", "0.7", "--finding-type", "unused_function")["result"]
    assert {x["symbol"] for x in high["rows"]} >= {"_private_unused"}
    assert all(x["confidence"] >= 0.7 and x["finding_type"] == "unused_function" for x in high["rows"])
    assert "plain_unused" not in {x["symbol"] for x in high["rows"]}              # 0.6

    scoped = _slice(standard, tmp, "dead-code", "--path-prefix", "island")["result"]
    assert scoped["rows"] and all(x["file"].startswith("island/") for x in scoped["rows"])

    one = _slice(standard, tmp, "dead-code", "--max-rows", "1")["result"]
    assert len(one["rows"]) == 1 and one["summary"]["rows_truncated"] is True


def test_a_bundle_of_an_earlier_engine_version_is_still_read_with_its_sidecar(bundles, tmp_path):
    """Before the self-contained bundle, the bundle held the first rows of each list and the complete
    lists were a file beside it, referenced by sha256. The slicer still reads such a pair."""
    standard, tmp = bundles
    from i_o.export_llm_json.builders_code_quality import (
        code_quality_population_reference, encode_code_quality_population)
    doc = json.loads(standard.read_text(encoding="utf-8"))
    cq = doc["code_quality"]
    population = {"dead_code_candidates": cq["dead_code"]["top_candidates"],
                  "dead_modules": cq["dead_code"]["dead_module_candidates"],
                  "unused_exports": cq["dead_code"]["unused_exports"],
                  "duplicate_groups": cq["duplicate_code"]["top_groups"]}
    total = len(population["dead_code_candidates"])
    assert total >= 2
    payload = encode_code_quality_population(population)
    cq["population"] = code_quality_population_reference(population, payload, "bundle.code_quality.json")
    cq["dead_code"]["top_candidates"] = population["dead_code_candidates"][:1]      # the old, cut list
    cq["dead_code"]["top_candidates_truncated"] = True
    old = tmp_path / "bundle.json"
    old.write_text(json.dumps(doc), encoding="utf-8")

    # without its sidecar: the cut list, and it says so
    r = _slice(old, tmp_path, "dead-code", "--finding-type", "unused_function,unused_method,unused_class,unused_variable")["result"]
    assert r["coverage"]["rows_source"] == "bundle_lists" and r["coverage"]["rows_complete"] is False
    assert r["coverage"]["population"]["state"] == "missing" and any("bounded lists" in w for w in r["warnings"])
    assert "unavailable" in _slice(old, tmp_path, "dead-code", "--source", "sidecar", expect_ok=False)

    # a file that is not the referenced one is not used
    (tmp_path / "bundle.code_quality.json").write_text('{"schema": "pviz.code_quality_population.v1"}')
    r = _slice(old, tmp_path, "dead-code")["result"]
    assert r["coverage"]["population"]["state"] == "sha256_mismatch" and r["coverage"]["rows_source"] == "bundle_lists"

    # with it: every row
    (tmp_path / "bundle.code_quality.json").write_bytes(payload)
    r = _slice(old, tmp_path, "dead-code", "--max-rows", "100000")["result"]
    assert r["coverage"]["rows_source"] == "sidecar" and r["coverage"]["rows_complete"] is True
    assert sum(1 for x in r["rows"] if x["finding_type"].startswith("unused_") and x["finding_type"] != "unused_export") == total


# ------------------------------------------------------------------------------ duplicates

def test_duplicates(bundles):
    standard, tmp = bundles
    r = _slice(standard, tmp, "duplicates")["result"]
    assert r["schema"] == "pviz.slice.duplicates.v1" and r["coverage"]["rows_source"] == "bundle_lists"
    assert r["coverage"]["rows_complete"] is True
    pairs = {tuple(sorted(m["file"] for m in g["members"])) for g in r["groups"]}
    assert ("dup/one.py", "dup/two.py") in pairs
    assert r["summary"]["by_match"].get("exact_normalized", 0) >= 1
    assert r["summary"]["duplicated_lines_beyond_first_copy"] >= 10
    none = _slice(standard, tmp, "duplicates", "--min-lines", "500")["result"]
    assert none["groups"] == [] and none["summary"]["groups_matched"] == 0
    near_only = _slice(standard, tmp, "duplicates", "--match", "near_miss")["result"]
    assert all(g["match"] == "near_miss" for g in near_only["groups"])
    scoped = _slice(standard, tmp, "duplicates", "--path-prefix", "app")["result"]
    assert all(any(m["file"].startswith("app/") for m in g["members"]) for g in scoped["groups"])


# ------------------------------------------------------------------------------ shortest-path

def test_shortest_path(bundles):
    standard, tmp = bundles
    r = _slice(standard, tmp, "shortest-path", "--from", "main.py", "--to", "app/deeper.py")["result"]
    assert r["summary"]["path_found"] is True and r["summary"]["length"] == 3
    assert r["paths"][0]["nodes"] == ["main.py", "app/used.py", "app/deep.py", "app/deeper.py"]
    assert all(s["follows_recorded_direction"] and s["evidence"] for s in r["paths"][0]["steps"])

    # a unique suffix names the node
    r = _slice(standard, tmp, "shortest-path", "--from", "main.py", "--to", "deeper.py")["result"]
    assert r["summary"]["target"] == "app/deeper.py"

    # the dependency runs one way only
    back = _slice(standard, tmp, "shortest-path", "--from", "app/deeper.py", "--to", "main.py")["result"]
    assert back["summary"]["path_found"] is False and back["paths"] == []
    assert back["no_path"]["path_in_direction"] == {"reverse": 3}
    assert back["no_path"]["connected_ignoring_direction"] is True

    rev = _slice(standard, tmp, "shortest-path", "--from", "app/deeper.py", "--to", "main.py", "--direction", "reverse")["result"]
    assert rev["summary"]["path_found"] is True and rev["paths"][0]["nodes"][0] == "app/deeper.py"
    assert not any(s["follows_recorded_direction"] for s in rev["paths"][0]["steps"])

    # the island is not connected to the application at all
    apart = _slice(standard, tmp, "shortest-path", "--from", "main.py", "--to", "island/b.py", "--direction", "undirected")["result"]
    assert apart["summary"]["path_found"] is False

    assert "no node matches" in _slice(standard, tmp, "shortest-path", "--from", "main.py", "--to", "nope.py", expect_ok=False)
    assert "matches" in _slice(standard, tmp, "shortest-path", "--from", "main.py", "--to", "__init__.py", expect_ok=False)


# ------------------------------------------------------------------------------ external-deps

def test_external_deps(bundles):
    standard, tmp = bundles
    r = _slice(standard, tmp, "external-deps")["result"]
    assert r["schema"] == "pviz.slice.external_deps.v1"
    packages = {p["package"]: p for p in r["packages"]}
    assert {"requests", "yaml", "pytest"} <= set(packages), sorted(packages)
    assert "os" not in packages and "json" not in packages                       # standard library
    assert packages["yaml"]["files"] == ["app/used.py"]
    assert packages["yaml"]["imports_as_written"][0]["import"].startswith("yaml")
    std = _slice(standard, tmp, "external-deps", "--kind", "stdlib")["result"]
    assert {"os", "json"} <= {p["package"] for p in std["packages"]}
    one = _slice(standard, tmp, "external-deps", "--package", "pytest")["result"]
    assert [p["package"] for p in one["packages"]] == ["pytest"] and one["packages"][0]["files"] == ["tests/test_main.py"]
    scoped = _slice(standard, tmp, "external-deps", "--path-prefix", "tests")["result"]
    assert {p["package"] for p in scoped["packages"]} == {"pytest"}


def test_package_names_follow_the_ecosystem():
    sys.path.insert(0, str(SLICER.parent))
    try:
        from pviz_slicer.tools.external_deps import package_of
    finally:
        sys.path.remove(str(SLICER.parent))
    assert package_of("@scope/name/sub/path", "typescript") == "@scope/name"
    assert package_of("lodash/fp", "js") == "lodash" and package_of("node:fs/promises", "js") == "node:fs"
    assert package_of("java.util.List", "java") == "java.util"
    assert package_of("com.google.gson.Gson", "java") == "com.google.gson"
    assert package_of("github.com/spf13/pflag/internal", "go") == "github.com/spf13/pflag"
    assert package_of("net/http", "go") == "net"
    assert package_of("serde::de::Deserialize", "rust") == "serde"
    assert package_of("System.Collections.Generic", "csharp") == "System.Collections"
    assert package_of("yaml.parser", "python") == "yaml"


# ------------------------------------------------------------------------------ compressed bundles are refused

def test_a_compressed_bundle_is_refused_with_a_clear_message(bundles):
    """2026-12-12: the schema-encoded format is retired; a file in that form is refused, not misread."""
    standard, tmp = bundles
    fake = tmp / "old.compressed.json"
    fake.write_text(json.dumps({"_format": {"compression": "schema", "lossless": True}, "nodes": {"schema": [], "rows": []}}),
                    encoding="utf-8")
    err = _slice(fake, tmp, "node-summary", expect_ok=False)
    assert "compressed" in err and "standard bundle" in err, err
