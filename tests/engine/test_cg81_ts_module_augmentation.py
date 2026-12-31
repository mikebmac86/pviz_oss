# SPDX-License-Identifier: AGPL-3.0-only
"""Module augmentation (measured on fastify/demo): an app extends a package's interface

    declare module 'fastify' {
      interface FastifyInstance { login: typeof login; knex: Knex }
    }

and calls the members on a receiver declared with that interface (`let app: FastifyInstance`, the type imported from
'fastify'). `app.login(..)` calls the ONE repository function the augmentations name (`typeof login`); `app.knex(..)`,
a member typed with a type imported from another package, is that package's value (EXTERNAL). Members the
augmentations disagree on, untyped receivers and types the repository declares itself decide nothing here.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "test/helper.ts": (
        "import Fastify, { FastifyInstance } from 'fastify'\n"
        "declare module 'fastify' {\n"
        "  interface FastifyInstance {\n"
        "    login: typeof login;\n"
        "    twice: typeof login;\n"
        "  }\n"
        "}\n"
        "export async function login (this: FastifyInstance, email: string) { return email }\n"
        "export function build () { const app = Fastify(); app.login = login; return app }\n"
    ),
    "src/knex.ts": (
        "import { Knex } from 'knex'\n"
        "declare module 'fastify' {\n"
        "  export interface FastifyInstance {\n"
        "    knex: Knex;\n"
        "    twice: typeof other;\n"
        "  }\n"
        "}\n"
        "export function other () { return 1 }\n"
    ),
    "src/local.ts": (
        "export interface Local { login: typeof helper }\n"
        "function helper () { return 2 }\n"
    ),
    "test/app.test.ts": (
        "import { FastifyInstance } from 'fastify'\n"
        "import { build } from './helper'\n"
        "import { Local } from '../src/local'\n"
        "function login () { return 3 }\n"
        "export async function run (local: Local) {\n"
        "  let app: FastifyInstance\n"
        "  app = build()\n"
        "  await app.login('a') // R-augmented\n"
        "  app.knex('users') // E-library-typed\n"
        "  app.twice() // N-disagree\n"
        "  const plain = build()\n"
        "  plain.login('b') // N-untyped\n"
        "  local.login() // N-repository-interface\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("cg81")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg81")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]
    lines = FILES["test/app.test.ts"].splitlines()

    def _find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == "test/app.test.ts" and r.get("line") == line
                and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("line") == line])
        return hits[0]
    return _find


def test_a_typeof_member_of_an_augmented_package_interface_resolves(find):
    r = find("R-augmented", "login")
    assert (r["status"], r["callee_symbol"], r["reason"]) == (
        "RESOLVED_INTERNAL", "test/helper.ts#login", "ts_js_augmented_module_member_call"), r


def test_a_member_typed_with_another_packages_type_is_external(find):
    r = find("E-library-typed", "knex")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "ts_js_augmented_module_library_member_call"), r


@pytest.mark.parametrize("marker,callee", [
    ("N-disagree", "twice"),             # two augmentations name different functions
    ("N-untyped", "login"),              # no declared type: the receiver is not proven
    ("N-repository-interface", "login"), # the repository's own interface: the existing rules decide
])
def test_calls_the_augmentation_does_not_decide(find, marker, callee):
    r = find(marker, callee)
    assert not r["reason"].startswith("ts_js_augmented_module"), r
