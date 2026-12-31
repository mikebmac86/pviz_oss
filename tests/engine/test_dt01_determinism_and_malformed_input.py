# SPDX-License-Identifier: AGPL-3.0-only
"""Two checks the review of 2026-12-03 found missing from the engine suite.

Determinism: one repository analysed in two processes with different hash seeds gives the same bundle digest (the
corpus digest, tests/accuracy/bundle_digest.py). Set and dict iteration order is the usual way an analysis stops
being reproducible, and nothing in the per-change gate ran an analysis twice.

Malformed input: the syntax-mode analyzer (C / C++, Swift, Scala) reads whatever the repository holds. Every fixture
file of its own tests is cut and corrupted at seeded positions; each run must finish and report every file with a
parse status, never raise, and never take longer than a bound.
"""
from __future__ import annotations

import importlib.util
import json
import os
import random
import subprocess
import sys
import time
from pathlib import Path

import pytest

POLYGLOT = {
    "web/package.json": '{"name": "web", "version": "1.0.0"}\n',
    "web/src/util.ts": "export function twice(n: number) {\n  return n * 2;\n}\n\nexport function thrice(n: number) {\n  return n * 3;\n}\n",
    "web/src/main.ts": "import { twice, thrice } from './util';\n\nexport function run() {\n  return twice(2) + thrice(1);\n}\n",
    "svc/go.mod": "module example.com/svc\n\ngo 1.22\n",
    "svc/main.go": "package main\n\nfunc helper() int { return 1 }\n\nfunc other() int { return helper() }\n\nfunc main() { _ = helper() + other() }\n",
    "rb/lib/tool.rb": "class Tool\n  def go\n    helper + other\n  end\n\n  def helper\n    1\n  end\n\n  def other\n    2\n  end\nend\n",
    "py/app.py": "import os\nimport sys\n\n\ndef a():\n    return b() + c()\n\n\ndef b():\n    return 1\n\n\ndef c():\n    return len(sys.argv) + len(os.sep)\n",
    "py/web.py": "from flask import Flask\n\napp = Flask(__name__)\n\n\n@app.route('/a')\ndef a():\n    return 'a'\n\n\n@app.route('/b')\ndef b():\n    return 'b'\n",
    "py/requirements.txt": "flask==3.0.0\n",
    "native/calc.h": "struct Point { int x; int y; };\nint add(int a, int b);\nint twice(int a);\n",
    "native/calc.c": '#include "calc.h"\nint add(int a, int b) { return a + b; }\nint twice(int a) { return add(a, a); }\n',
    "cpp/shape.h": "namespace geo {\nclass Shape {\n public:\n  virtual double Area() const = 0;\n  double Twice() const { return Area() * 2; }\n};\nclass Square : public Shape {\n public:\n  double Area() const override { return 1.0; }\n};\n}\n",
    "cpp/use.cc": '#include "shape.h"\nnamespace geo {\ndouble Total(const Square& s, const Shape* p) { return s.Area() + p->Twice(); }\n}\n',
    "ios/Model.swift": "protocol Named {\n  func name() -> String\n}\n\nstruct User: Named {\n  func name() -> String { return \"u\" }\n  func greet() -> String { return name() }\n}\n",
    "jvm/Service.scala": "package app\n\ntrait Greeter {\n  def greet(): String = \"hi\"\n}\n\nclass Service extends Greeter {\n  def run(): String = greet()\n}\n",
}

_RUN = """
import json, os, sys
sys.path.insert(0, "/app")
from services.analyzer import run_pviz_analyzer
r = run_pviz_analyzer(repo_path=sys.argv[1], job_id="dt01-" + sys.argv[3])
print(r.standard_json)
"""


def _digest(path: Path) -> str:
    spec = importlib.util.spec_from_file_location("bundle_digest", "/tests/accuracy/bundle_digest.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.digest(json.loads(path.read_text(encoding="utf-8")))


def test_two_processes_with_different_hash_seeds_give_the_same_bundle(tmp_path):
    root = tmp_path / "repo"
    for rel, text in POLYGLOT.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    digests = {}
    bundles = {}
    for seed in ("1", "2", "4711"):
        env = dict(os.environ, PYTHONHASHSEED=seed, PVIZ_WORK_DIR=str(tmp_path / f"work-{seed}"))
        p = subprocess.run([sys.executable, "-c", _RUN, str(root), str(tmp_path), seed], cwd="/app", env=env,
                           capture_output=True, text=True, timeout=600)
        assert p.returncode == 0, p.stderr[-3000:]
        bundle = Path(p.stdout.strip().splitlines()[-1])
        digests[seed] = _digest(bundle)
        bundles[seed] = json.loads(bundle.read_text(encoding="utf-8"))
    assert len(set(digests.values())) == 1, digests
    # the parts a reader sees first, compared as written (the digest normalizes some of them)
    first = bundles["1"]
    for seed, other in bundles.items():
        assert other["call_graph"]["edges"] == first["call_graph"]["edges"], seed
        assert other.get("node_order") == first.get("node_order"), seed
        assert list(other["nodes"]) == list(first["nodes"]), seed
    assert {"cpp", "swift", "scala"} <= set(first["call_graph"]["summary"]["by_language"]), "the syntax languages ran"


def _syntax_fixtures():
    sys.path.insert(0, "/tests/engine")
    import test_le03_syntax_coverage as le03
    import test_le04_syntax_review as le04
    out = {}
    for rel, text in le03.FILES.items():
        out["le03/" + rel] = text.encode("utf-8")
    for rel, data in le04.FILES.items():
        out["le04/" + rel] = data
    return out


def _language(rel: str):
    if rel.endswith(".swift"):
        return "swift"
    if rel.endswith((".scala", ".sc")):
        return "scala"
    if rel.endswith((".c", ".h", ".cc", ".cpp", ".hpp")):
        return "cpp"
    return None


def _mutations(data: bytes, rng: random.Random):
    if len(data) < 4:
        yield data
        return
    yield data[:rng.randrange(1, len(data))]                                    # cut anywhere (also inside a token)
    cut = rng.randrange(1, len(data))
    yield data[:cut] + bytes(rng.randrange(256) for _ in range(12)) + data[cut:]   # arbitrary bytes, not UTF-8
    a = rng.randrange(0, len(data) - 1)
    b = rng.randrange(a + 1, len(data))
    yield data[:a] + data[b:]                                                   # a span removed
    yield data.replace(b"}", b"", rng.randrange(1, 4)).replace(b")", b"(", 1)      # unbalanced brackets
    yield data + data[::-1]                                                     # doubled, the copy reversed


def test_the_syntax_analyzer_finishes_on_cut_and_corrupted_files(tmp_path):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.treesitter_structural import extract

    rng = random.Random(20261203)
    fixtures = {rel: data for rel, data in _syntax_fixtures().items() if _language(rel)}
    assert len(fixtures) >= 20
    started = time.monotonic()
    runs = 0
    for round_no in range(3):
        by_language = {}
        for rel in sorted(fixtures):
            variants = list(_mutations(fixtures[rel], rng))
            data = variants[rng.randrange(len(variants))]
            path = tmp_path / f"r{round_no}" / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            by_language.setdefault(_language(rel), {})[rel] = path
        for language, sources in sorted(by_language.items()):
            facts = extract.build_facts(language, sources)           # must not raise
            runs += 1
            assert set(facts["files"]) == set(sources), (language, set(sources) - set(facts["files"]))
            for rel, f in facts["files"].items():
                assert f.get("parse_status") in ("ok", "recovered", "error"), (rel, f.get("parse_status"))
                if f["parse_status"] != "error":
                    for call in f.get("calls") or ():
                        assert isinstance(call.get("line"), int) and call["line"] >= 1, (rel, call)
            json.dumps(facts)                                        # the facts document is plain JSON
    assert runs == 9 and time.monotonic() - started < 120
