# SPDX-License-Identifier: AGPL-3.0-only
"""C / C++, Swift and Scala as registered bucket languages (2026-12-02, analyzer/treesitter_structural): files become
nodes, includes / bases become file edges, and calls resolve through declared types (syntax mode)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    # C / C++
    "native/util.h": "#pragma once\nint helper(int a);\n",
    "native/util.c": '#include "util.h"\nint helper(int a) { return a; }\n',
    "native/main.c": '#include "util.h"\n#include <stdio.h>\nint main(void) { return helper(1); } // C-FREE\n',
    "cpp/base.hpp": "#pragma once\nnamespace shop {\nclass Base {\npublic:\n  virtual void log() {}\n};\n}\n",
    "cpp/order.hpp": '#pragma once\n#include "base.hpp"\nnamespace shop {\nclass Order : public Base {\npublic:\n  void place();\n  static int count() { return 1; }\n};\n}\n',
    "cpp/order.cpp": '#include "order.hpp"\nnamespace shop {\nvoid Order::place() {\n  this->count(); // CPP-THIS\n  Order::count(); // CPP-CLASS\n  Order* o = new Order(); // CPP-NEW\n  repo.save(1); // CPP-UNKNOWN\n}\n}\n',
    # Swift
    "ios/Base.swift": "class Base {\n  func log() {}\n}\n",
    "ios/Order.swift": "class Order: Base {\n  func place() {\n    self.save() // SWIFT-SELF\n    helper() // SWIFT-FREE\n    _ = Order.make() // SWIFT-CLASS\n  }\n  static func make() -> Order { return Order() }\n}\nextension Order {\n  func save() {}\n}\nfunc helper() {}\n",
    # Scala
    "jvm/src/Base.scala": "package shop\nclass Base { def log(): Unit = () }\n",
    "jvm/src/Order.scala": "package shop\nclass Order extends Base {\n  def place(): Unit = {\n    this.save() // SCALA-THIS\n    Order.make() // SCALA-COMPANION\n    val r = new Base() // SCALA-NEW\n  }\n  def save(): Unit = ()\n}\nobject Order { def make(): Order = new Order() }\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("le02")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="le02-cpp-swift-scala")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _edges(bundle):
    return {(e["src"], e["dst"]) for e in bundle["edges"]}


def _calls(bundle, file, marker):
    line = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if ln.rstrip().endswith(marker))
    resolved = [e for e in bundle["call_graph"]["edges"] if e["caller_symbol"].startswith(file + "#") and line in e["lines"]]
    other = [r for st in ("unresolved", "ambiguous", "external") for r in bundle["call_graph"]["diagnostics"][st]
             if r["caller_symbol"].startswith(file + "#") and r["line"] == line]
    return resolved, other


def test_every_file_is_a_node_of_its_language(bundle):
    langs = {f: (bundle["nodes"].get(f) or {}).get("language") for f in FILES}
    assert {langs[f] for f in FILES if f.startswith(("native/", "cpp/"))} == {"cpp"}, langs
    assert langs["ios/Order.swift"] == "swift" and langs["jvm/src/Order.scala"] == "scala", langs
    health = bundle["meta"]["analysis_health"]
    assert health == "complete", health


def test_includes_and_bases_are_file_edges(bundle):
    e = _edges(bundle)
    assert ("native/main.c", "native/util.h") in e and ("cpp/order.hpp", "cpp/base.hpp") in e
    assert ("cpp/order.cpp", "cpp/order.hpp") in e
    assert ("ios/Order.swift", "ios/Base.swift") in e
    assert ("jvm/src/Order.scala", "jvm/src/Base.scala") in e


@pytest.mark.parametrize("file, marker, callee", [
    ("native/main.c", "// C-FREE", "native/util.c#helper"),
    ("cpp/order.cpp", "// CPP-THIS", "cpp/order.hpp#shop::Order::count"),
    ("cpp/order.cpp", "// CPP-CLASS", "cpp/order.hpp#shop::Order::count"),
    ("ios/Order.swift", "// SWIFT-SELF", "ios/Order.swift#Order.save"),
    ("ios/Order.swift", "// SWIFT-FREE", "ios/Order.swift#helper"),
    ("ios/Order.swift", "// SWIFT-CLASS", "ios/Order.swift#Order.make"),
    ("jvm/src/Order.scala", "// SCALA-THIS", "jvm/src/Order.scala#shop.Order.save"),
    ("jvm/src/Order.scala", "// SCALA-COMPANION", "jvm/src/Order.scala#shop.Order.make"),
])
def test_calls_resolve_through_declarations(bundle, file, marker, callee):
    resolved, other = _calls(bundle, file, marker)
    assert callee in {e["callee_symbol"] for e in resolved}, (resolved, other)


def test_a_call_on_an_unknown_receiver_is_not_guessed(bundle):
    resolved, other = _calls(bundle, "cpp/order.cpp", "// CPP-UNKNOWN")
    assert not [e for e in resolved if e["callee_symbol"].endswith("save")], resolved
