# SPDX-License-Identifier: AGPL-3.0-only
"""Exports of a bundle (2026-12-02, pviz_slicer/tools/exports.py): DOT, GraphML, Mermaid and SARIF 2.1.0, through the
real command line (`pviz_slice.py export --format F --to PATH`)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

SLICER = Path("/app/pviz_engine/slicer/pviz_slice.py")
FILES = {
    "app/__init__.py": "",
    "app/a.py": "from app.b import helper\n\n\ndef run():\n    return helper()\n",
    "app/b.py": "from app import a\n\n\ndef helper():\n    return 1\n\n\ndef back():\n    return a.run()\n",
    "app/c.py": "from app.a import run\n\n\ndef main():\n    return run()\n\n\ndef _never_called():\n    return 2\n",
    "lib/util.py": "def tool():\n    return 3\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("ex01")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="ex01-exports")
    return Path(result.standard_json), tmp


def _export(bundle, fmt, *extra):
    path, tmp = bundle
    to = tmp / f"out-{fmt}-{len(extra)}.{fmt}"
    env = tmp / f"env-{fmt}-{len(extra)}.json"
    p = subprocess.run([sys.executable, str(SLICER), str(path), "export", "--format", fmt, "--to", str(to),
                        "-o", str(env), "--quiet", *extra], cwd=str(SLICER.parent), capture_output=True, text=True,
                       timeout=300)
    assert p.returncode == 0, p.stderr[-2000:]
    return to.read_text(encoding="utf-8"), json.loads(env.read_text(encoding="utf-8"))["result"]


def test_dot_lists_files_and_structural_edges(bundle):
    text, summary = _export(bundle, "dot")
    assert text.startswith("digraph ") and text.rstrip().endswith("}")
    assert '"app/a.py" -> "app/b.py"' in text and '"app/b.py" -> "app/a.py"' in text
    assert summary["nodes"] >= 4 and summary["edges"] >= 3 and summary["truncated"] is False


def test_graphml_is_well_formed(bundle):
    text, summary = _export(bundle, "graphml")
    root = ET.fromstring(text)
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}
    nodes = root.findall(".//g:node", ns)
    edges = root.findall(".//g:edge", ns)
    assert len(nodes) == summary["nodes"] and len(edges) == summary["edges"]
    assert {e.get("source") for e in edges} >= {"app/a.py", "app/b.py"}


def test_mermaid_and_the_node_cap(bundle):
    text, summary = _export(bundle, "mermaid")
    assert text.startswith("flowchart LR") and "-->" in text and summary["max_nodes"] == 150
    capped, s2 = _export(bundle, "mermaid", "--max-nodes", "2")
    assert s2["nodes"] == 2 and s2["truncated"] is True
    only_lib, s3 = _export(bundle, "dot", "--path-prefix", "lib")
    assert s3["nodes"] == 1 and "app/" not in only_lib


def test_sarif_has_the_cycle_and_the_dead_code(bundle):
    text, summary = _export(bundle, "sarif", "--min-confidence", "0.5")
    doc = json.loads(text)
    assert doc["version"] == "2.1.0" and doc["runs"][0]["tool"]["driver"]["name"] == "PViz"
    results = doc["runs"][0]["results"]
    cyc = {r["locations"][0]["physicalLocation"]["artifactLocation"]["uri"] for r in results
           if r["ruleId"] == "pviz/import-cycle"}
    assert cyc == {"app/a.py", "app/b.py"}, cyc
    dead = [r for r in results if r["ruleId"] == "pviz/dead-code"]
    assert any("_never_called" in r["message"]["text"] for r in dead), dead
    assert summary["results"] == len(results)


def test_exports_are_deterministic(bundle):
    for fmt in ("dot", "graphml", "mermaid", "sarif"):
        assert _export(bundle, fmt)[0] == _export(bundle, fmt, "--min-confidence", "0.7")[0], fmt


# --- 2026-12-03 (review): file names with characters a format gives meaning to -----------------------------------

class _Node:
    def __init__(self, file, scc_id=None, scc_size=1):
        self.file, self.language, self.sloc, self.scc_id, self.scc_size = file, "python", 3, scc_id, scc_size


class _Edge:
    def __init__(self, src, dst):
        self.src, self.dst, self.kind, self._raw = src, dst, "py:import", {}


def _odd_graph():
    names = ['src/my file.py', 'src/a#b.py', 'src/50%off.py', 'src/<img src=x onerror=alert(1)>.py',
             'src/quote"and&amp.py', 'src/ctl\x01\x1b[0m.py', 'src/lone\udc80.py', 'src/back`tick[1].py']
    g = type("G", (), {})()
    g.repo_name = 'odd "repo" <x>'
    g.nodes = {n: _Node(n, "scc-1", 2) for n in names}
    g.edges = [_Edge(names[i], names[(i + 1) % len(names)]) for i in range(len(names))]
    g.code_quality = {"dead_code": {"top_candidates": [
        {"file": names[0], "line": 3, "symbol": "f", "confidence": 0.9, "finding_type": "unused_function", "reason": "x"},
        {"file": None, "symbol": "g", "confidence": 0.9, "finding_type": "unused_function", "reason": "x"}]}}
    g.architecture = {"violations": [{"rule": "r", "kind": "forbid", "file": names[1], "target": names[2], "message": "m"}],
                      "violations_truncated": True, "rules": {"violations_total": 2500}}
    g.meta = {}
    return g, names


def _tools():
    sys.path.insert(0, str(SLICER.parent))
    from pviz_slicer.tools import exports
    return exports


@pytest.mark.parametrize("fmt", ["dot", "graphml", "mermaid", "sarif"])
def test_every_format_is_written_for_any_file_name(fmt, tmp_path):
    exports = _tools()
    g, _names = _odd_graph()
    text, _summary = exports.build_export(g, fmt=fmt)
    (tmp_path / "out").write_text(text, encoding="utf-8")        # a lone surrogate used to fail here
    assert "\x01" not in text and "\x1b" not in text


def test_graphml_is_well_formed_for_any_file_name():
    import xml.etree.ElementTree as ET
    exports = _tools()
    g, names = _odd_graph()
    text, _ = exports.build_export(g, fmt="graphml")
    root = ET.fromstring(text.encode("utf-8"))
    ns = {"g": "http://graphml.graphdrawing.org/xmlns"}
    ids = {n.get("id") for n in root.findall(".//g:node", ns)}
    assert len(ids) == len(names) and 'src/quote"and&amp.py' in ids
    assert all(e.get("source") in ids and e.get("target") in ids for e in root.findall(".//g:edge", ns))


def test_mermaid_labels_carry_no_markup():
    exports = _tools()
    g, _names = _odd_graph()
    text, _ = exports.build_export(g, fmt="mermaid")
    labels = [ln.split('["', 1)[1].rsplit('"]', 1)[0] for ln in text.splitlines() if '["' in ln]
    assert labels and not any(ch in lab for lab in labels for ch in '<>"`[]')
    assert any("#lt;img src=x onerror=alert#40;1#41;#gt;" in lab for lab in labels)


def test_sarif_uris_are_encoded_and_a_finding_without_a_file_has_no_location():
    exports = _tools()
    g, _names = _odd_graph()
    doc = json.loads(exports.build_export(g, fmt="sarif")[0])
    run = doc["runs"][0]
    uris = [loc["physicalLocation"]["artifactLocation"]["uri"] for r in run["results"] for loc in r["locations"]]
    assert "src/my%20file.py" in uris and "src/a%23b.py" in uris and "src/50%25off.py" in uris
    assert all(" " not in u and "#" not in u and u != "None" for u in uris)
    dead = [r for r in run["results"] if r["ruleId"] == "pviz/dead-code"]
    assert [len(r["locations"]) for r in dead] == [0, 1] or [len(r["locations"]) for r in dead] == [1, 0]
    assert run["properties"]["architecture_violations_truncated"] is True
    assert run["properties"]["architecture_violations_total"] == 2500
