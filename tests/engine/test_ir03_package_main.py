# SPDX-License-Identifier: AGPL-3.0-only
"""Import resolution (measured on fastify/fastify): a relative import of a DIRECTORY loads that directory's package.json
"main" before its index file, as Node's LOAD_AS_DIRECTORY does.

Patch 0128 made `require("..")` name the parent directory, but only its index file was tried. fastify has no index.js
(`"main": "fastify.js"`), so every test's `const Fastify = require('..')` was an external package: 135 test files had
no module edge to fastify.js and 1,188 `Fastify()` calls were EXTERNAL. Now: +135 module edges, those calls resolve.
A "main" that names no file in the repository (an unbuilt `dist/`) falls back to the index file as before.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

TREE = {
    "package.json": json.dumps({"name": "demo", "main": "app.js"}),
    "app.js": "'use strict'\nfunction create () { return 1 }\nmodule.exports = create\n",
    "test/root.js": "'use strict'\nconst lib = require('..')\nfunction t () { return lib() }\nmodule.exports = t\n",
    # a sub-package whose main has no extension
    "packages/util/package.json": json.dumps({"name": "util", "main": "src/util"}),
    "packages/util/src/util.js": "'use strict'\nmodule.exports = function util () { return 2 }\n",
    "use_util.js": "'use strict'\nconst util = require('./packages/util')\nmodule.exports = () => util()\n",
    # main names a build output that is not in the repository: the index file, as before
    "packages/built/package.json": json.dumps({"name": "built", "main": "dist/index.js"}),
    "packages/built/index.js": "'use strict'\nmodule.exports = function built () { return 3 }\n",
    "use_built.js": "'use strict'\nconst built = require('./packages/built')\nmodule.exports = () => built()\n",
    # both: main wins
    "packages/both/package.json": json.dumps({"name": "both", "main": "main.js"}),
    "packages/both/main.js": "'use strict'\nmodule.exports = function main () { return 4 }\n",
    "packages/both/index.js": "'use strict'\nmodule.exports = function index () { return 5 }\n",
    "use_both.js": "'use strict'\nconst both = require('./packages/both')\nmodule.exports = () => both()\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "package-main"
    for rel, text in TREE.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="ir03-package-main")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _imports(b, src):
    return {e["dst"] for e in b["edges"] if e["src"] == src and e["dst"] in b["nodes"]}


@pytest.mark.parametrize("src,dst", [
    ("test/root.js", "app.js"),                          # the repository root's main, no index file
    ("use_util.js", "packages/util/src/util.js"),       # a sub-package main without extension
    ("use_built.js", "packages/built/index.js"),        # main not in the repository: the index file
    ("use_both.js", "packages/both/main.js"),           # main before index
])
def test_a_directory_import_loads_the_package_main(bundle, src, dst):
    assert dst in _imports(bundle, src), (src, sorted(_imports(bundle, src)))


def test_both_main_and_index_link_only_the_main(bundle):
    assert "packages/both/index.js" not in _imports(bundle, "use_both.js")


def test_a_call_of_the_root_main_resolves(bundle):
    edges = [e for e in bundle["call_graph"]["edges"] if e["caller_file"] == "test/root.js"]
    assert any(e["callee_file"] == "app.js" for e in edges), edges
