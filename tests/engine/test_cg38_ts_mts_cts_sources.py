# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gap: `.mts` / `.cts` files are TypeScript sources.

They were not source files at all: no node, no edge, no call, and not counted as left out. A `.mts` file is
TypeScript compiled to an ES module (`.mjs`), a `.cts` file to CommonJS (`.cjs`); an import names the OUTPUT
(`./util.mjs`), as `./x.js` names `x.ts`. Declaration files (`.d.mts`, `.d.cts`) stay out, like `.d.ts`.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "package.json": '{"name": "mts-fixture", "type": "module"}\n',
    "src/main.mts":
        'import { helper } from "./util.mjs";\n'
        'import { legacy } from "./legacy.cjs";\n'
        'import { plain } from "./plain";\n'
        'import { extensionless } from "./bare";\n\n'
        "export function main(): number {\n"
        "  return helper(1) + legacy() + plain() + extensionless();\n"
        "}\n",
    "src/util.mts": "export function helper(x: number): number {\n  return x + 1;\n}\n",
    "src/legacy.cts": "export function legacy(): number {\n  return 2;\n}\n",
    "src/plain.ts": "export function plain(): number {\n  return 3;\n}\n",
    "src/bare.mts": "export function extensionless(): number {\n  return 4;\n}\n",
    "src/types.d.mts": "export declare function declared(): number;\n",
    # a real .mjs file is still the target of its own import
    "src/real.mjs": "export function real() {\n  return 5;\n}\n",
    "src/uses_real.mts": 'import { real } from "./real.mjs";\n\nexport const value = real();\n',
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("mts-cts")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg38-mts-cts")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _node_ids(bundle):
    nodes = bundle["nodes"]
    return set(nodes) if isinstance(nodes, dict) else {n.get("id") for n in nodes}


def test_mts_and_cts_files_are_nodes(bundle):
    assert bundle["meta"]["analysis_health"] == "complete"
    assert _node_ids(bundle) == {"src/main.mts", "src/util.mts", "src/legacy.cts", "src/plain.ts", "src/bare.mts",
                                 "src/real.mjs", "src/uses_real.mts"}                  # no declaration file


def test_imports_of_the_compiled_name_reach_the_source(bundle):
    edges = {(e["src"], e["dst"]) for e in bundle["edges"]}
    assert {("src/main.mts", "src/util.mts"),            # "./util.mjs"
            ("src/main.mts", "src/legacy.cts"),          # "./legacy.cjs"
            ("src/main.mts", "src/plain.ts"),
            ("src/main.mts", "src/bare.mts"),            # "./bare"
            ("src/uses_real.mts", "src/real.mjs")} <= edges


def test_calls_between_them_resolve(bundle):
    counts = bundle["call_graph"]["summary"]["by_language"]["typescript_javascript"]
    assert counts["call_sites_total"] == 5 and counts["RESOLVED_INTERNAL"] == 5, counts
