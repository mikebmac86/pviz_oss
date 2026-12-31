# SPDX-License-Identifier: AGPL-3.0-only
"""meta.files_not_analysed.discovered_without_a_node names the code files no node covers, by path.

It used to subtract the bundled language counts from the discovered ones: `.tsx` (a `tsx` node, a `ts` family), `.mjs` (an `mjs` node, a `js`
family) and every file of a Go package (one package node) were reported as discovered but not analysed - 146 phantom files on PViz itself.
"""
from __future__ import annotations

import sys

sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

from i_o.export_llm_json.builders_discovery import build_discovery  # noqa: E402

FILES = [
    {"rel_posix": "web/a.ts", "lang": "ts"}, {"rel_posix": "web/b.tsx", "lang": "ts"}, {"rel_posix": "web/c.mjs", "lang": "js"},
    {"rel_posix": "web/types.d.ts", "lang": "ts"},                       # discovered, no node: really not analysed
    {"rel_posix": "svc/x.go", "lang": "go"}, {"rel_posix": "svc/y.go", "lang": "go"},   # one package node
    {"rel_posix": "other/z.go", "lang": "go"},                           # a package with no node
    {"rel_posix": "README.md", "lang": "markdown"},
]
NODES = {
    "web/a.ts": {"file": "web/a.ts", "lang": "ts"}, "web/b.tsx": {"file": "web/b.tsx", "lang": "tsx"}, "web/c.mjs": {"file": "web/c.mjs", "lang": "mjs"},
    "example.org/svc": {"file": "svc/x.go", "lang": "go"},
}


def _counts():
    return build_discovery({"files": FILES, "meta": {"total_files": len(FILES)}}, nodes=NODES)["counts"]


def test_tsx_mjs_and_go_package_members_are_not_reported_missing():
    got = _counts()["code_files_without_a_node_by_lang"]
    assert "tsx" not in got and got.get("js", 0) == 0, got
    assert got.get("go") == 1, got           # only other/z.go: svc/y.go is covered by the package node


def test_a_discovered_code_file_without_a_node_is_reported():
    assert _counts()["code_files_without_a_node_by_lang"].get("ts") == 1   # types.d.ts


def test_documents_are_not_code_files():
    assert "markdown" not in _counts()["code_files_without_a_node_by_lang"]
