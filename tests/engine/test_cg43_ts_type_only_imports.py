# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gap: TypeScript type-only imports are tagged.

`import type { B } from "./b"` is erased by the compiler: it is a compile-time dependency only. It was
indistinguishable from a run-time import, so two files that only exchange types looked like a run-time import
cycle. Such an edge now carries `type_only: true`. The edge is still an edge (still in SCCs and degree
counts); a reader can now tell the two kinds apart.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "package.json": '{"name": "t", "type": "module"}\n',
    "src/a.ts":
        'import type { B } from "./b";\n'
        'import { type Opt, helper } from "./c";\n'
        'import type Def from "./d";\n'
        'export type { Re } from "./e";\n'
        'import { value } from "./f";\n'
        'import { type G1, type G2 as G } from "./g";\n'
        'import type * as NS from "./h";\n'
        'import type { T1 } from "./both";\n'
        'import { run1 } from "./both";\n'
        'import type from "./deftype";\n'
        'import "./side";\n\n'
        "export interface A { b: B; o: Opt; d: Def; g: G1 | G; n: NS.H; t: T1 }\n"
        "export function run(): number { return helper() + value + run1() + type; }\n",
    "src/b.ts": 'import type { A } from "./a";\nexport interface B { a: A }\n',
    "src/c.ts": "export type Opt = string;\nexport function helper(): number { return 1; }\n",
    "src/d.ts": "export default interface Def { x: number }\n",
    "src/e.ts": "export type Re = number;\n",
    "src/f.ts": "export const value = 2;\n",
    "src/g.ts": "export type G1 = number;\nexport type G2 = string;\n",
    "src/h.ts": "export type H = boolean;\n",
    "src/both.ts": "export type T1 = number;\nexport function run1(): number { return 3; }\n",
    "src/deftype.ts": "const type = 4;\nexport default type;\n",
    "src/side.ts": "console.log('side effect');\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def result(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("ts-type-only")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    res = run_pviz_analyzer(repo_path=str(root), job_id="cg43-ts-type-only")
    bundle = json.loads(Path(res.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    return bundle


def _edges(bundle):
    return {(e["src"], e["dst"]): e for e in bundle["edges"]}


def test_statements_the_compiler_erases_are_tagged(result):
    edges = _edges(result)
    for dst in ("src/b.ts",        # import type { B }
                "src/d.ts",        # import type Def
                "src/e.ts",        # export type { Re } from
                "src/g.ts",        # every specifier is `type X`
                "src/h.ts"):       # import type * as NS
        assert edges[("src/a.ts", dst)].get("type_only") is True, dst
    assert edges[("src/b.ts", "src/a.ts")].get("type_only") is True


def test_run_time_imports_are_not_tagged(result):
    edges = _edges(result)
    for dst in ("src/c.ts",        # one specifier is a value
                "src/f.ts",        # a plain import
                "src/deftype.ts",  # `import type from` binds a default named `type`
                "src/side.ts"):    # a side-effect import always runs
        assert "type_only" not in edges[("src/a.ts", dst)], dst


def test_a_run_time_import_beside_a_type_only_one_is_a_run_time_dependency(result):
    edge = _edges(result)[("src/a.ts", "src/both.ts")]         # the two statements are one edge
    assert "type_only" not in edge


def test_the_field_is_documented(result):
    assert "type_only" in result["guide"]["schema_reference"]["edge_fields"]


def test_statement_classification():
    from analyzer.ts.extract_imports import _statement_is_type_only as t
    assert t('import type { A } from "./a"', "import")
    assert t('import type D from "./d"', "import")
    assert t('import type D, { A } from "./d"', "import")
    assert t('import type * as N from "./n"', "import")
    assert t('import { type A, type B as C } from "./a"', "import")
    assert t('export type { A } from "./a"', "export")
    assert t('export type * from "./a"', "export")
    assert t('export { type A } from "./a"', "export")
    assert not t('import type from "./x"', "import")
    assert not t('import { type as T } from "./x"', "import")
    assert not t('import { type A, b } from "./a"', "import")
    assert not t('import D, { type A } from "./a"', "import")
    assert not t('import "./side"', "import")
    assert not t('import { a } from "./a"', "import")
    assert not t('export { a } from "./a"', "export")
    assert not t('export * from "./a"', "export")
