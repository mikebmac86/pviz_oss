# SPDX-License-Identifier: AGPL-3.0-only
"""Decorated plugin values of a fastify app (measured on fastify/demo).

    declare module 'fastify' { interface FastifyInstance {
      tasksRepository: ReturnType<typeof createRepository>; passwordManager: typeof passwordManager } }
    function createRepository () { return { async findById (id) {..} } }
    const passwordManager = { hash: scryptHash, compare }
    export default fp(async (fastify) => { fastify.decorate('tasksRepository', createRepository()) })

    const plugin: FastifyPluginAsync = async (fastify) => {
      const { tasksRepository } = fastify
      fastify.get('/', async (request, reply) => { await tasksRepository.findById(1); request.isAdmin(reply) })
    }

- A method of the object literal a function returns is a callable of its own (`createRepository.findById`), visible
  under no bare name.
- The first parameter of the plugin wrapper's function (`fp` of 'fastify-plugin') or of a function held by a
  `FastifyPlugin*`-typed constant is an instance; handler params of its routes are request / reply.
- A member the package does not document is what the app's augmentation of the role's interface names
  (`request.isAdmin` -> `typeof isAdmin`); a member VALUE taken from an instance (destructured, or `fastify.x.m()`) is
  the module object / factory result the augmentation names.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "src/plugins/repo.ts": (
        "import fp from 'fastify-plugin'\n"
        "declare module 'fastify' {\n"
        "  export interface FastifyInstance {\n"
        "    tasksRepository: ReturnType<typeof createRepository>;\n"
        "  }\n"
        "}\n"
        "function createRepository () {\n"
        "  return {\n"
        "    async findById (id: number) { return id },\n"
        "    get size () { return 1 },\n"
        "  }\n"
        "}\n"
        "export default fp(async (fastify) => {\n"
        "  fastify.decorate('tasksRepository', createRepository()) // E-fp-instance-api\n"
        "})\n"
    ),
    "src/plugins/password.ts": (
        "import fp from 'fastify-plugin'\n"
        "declare module 'fastify' {\n"
        "  export interface FastifyInstance { passwordManager: typeof passwordManager }\n"
        "  export interface FastifyRequest { isAdmin: typeof isAdmin }\n"
        "}\n"
        "async function scryptHash (v: string) { return v }\n"
        "async function compare (a: string, b: string) { return a === b }\n"
        "async function isAdmin (reply: unknown) { return reply }\n"
        "const passwordManager = { hash: scryptHash, compare }\n"
        "export default fp(async (fastify) => { fastify.decorate('passwordManager', passwordManager) })\n"
    ),
    "src/routes/tasks.ts": (
        "import { FastifyPluginAsync } from 'fastify'\n"
        "function findById () { return 0 }\n"
        "const plugin: FastifyPluginAsync = async (fastify) => {\n"
        "  const { tasksRepository } = fastify\n"
        "  fastify.get('/', async (request, reply) => {\n"
        "    await tasksRepository.findById(1) // R-destructured-factory-method\n"
        "    await fastify.passwordManager.hash('x') // R-path-object-member\n"
        "    await request.isAdmin(reply) // R-request-augmented\n"
        "    reply.send('ok') // E-reply-api\n"
        "    tasksRepository.size() // N-getter\n"
        "  })\n"
        "  function inner () { findById() } // N-bare-name\n"
        "}\n"
        "export default plugin\n"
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
    tmp = tmp_path_factory.mktemp("cg82")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg82")
    calls = json.loads(next(work.rglob("call_graph_ts_js.json")).read_text())["calls"]

    def _find(path, marker, callee):
        line = next(i for i, ln in enumerate(FILES[path].splitlines(), 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == path and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == path and r.get("line") == line])
        return hits[0]
    return _find


@pytest.mark.parametrize("marker,callee,symbol,reason", [
    ("R-destructured-factory-method", "findById", "src/plugins/repo.ts#createRepository.findById",
     "ts_js_augmented_module_value_member_call"),
    ("R-path-object-member", "hash", "src/plugins/password.ts#scryptHash", "ts_js_augmented_module_value_member_call"),
    ("R-request-augmented", "isAdmin", "src/plugins/password.ts#isAdmin", "ts_js_augmented_module_member_call"),
])
def test_decorated_values_of_a_proven_instance_resolve(find, marker, callee, symbol, reason):
    r = find("src/routes/tasks.ts", marker, callee)
    assert (r["status"], r["callee_symbol"], r["reason"]) == ("RESOLVED_INTERNAL", symbol, reason), r


@pytest.mark.parametrize("path,marker,callee", [
    ("src/routes/tasks.ts", "E-reply-api", "send"),            # a reply of a route of a plugin-typed instance
    ("src/plugins/repo.ts", "E-fp-instance-api", "decorate"),  # the first parameter of `fp(..)`'s function
])
def test_documented_members_of_proven_app_values_are_external(find, path, marker, callee):
    r = find(path, marker, callee)  # (patch 0108 may answer first here: the fixture declares neither name)
    assert r["status"] == "EXTERNAL", r


def test_a_getter_of_the_returned_literal_is_not_a_method(find):
    r = find("src/routes/tasks.ts", "N-getter", "size")
    assert r["status"] != "RESOLVED_INTERNAL", r


def test_a_returned_literal_method_is_not_a_bare_name(find):
    r = find("src/routes/tasks.ts", "N-bare-name", "findById")
    assert r["callee_symbol"] == "src/routes/tasks.ts#findById", r
