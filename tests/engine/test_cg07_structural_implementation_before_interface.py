# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M4 (measured by tests/accuracy): engine patch 0125.

The only wrong edges in the accuracy baseline: on Seldaek/monolog 3 of 25 sampled resolved PHP calls named an
INTERFACE's declaration although the receiver was a concrete class whose method body comes from a trait
(`$handler->setFormatter(..)` -> FormattableHandlerInterface::setFormatter; defined in FormattableHandlerTrait).
The shared PHP / C# resolver walked the lineage breadth-first, so an interface the class lists directly answered
before the trait it uses or a base class further up. Implementations are now asked first (84 edges in monolog).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

PHP = {
    "composer.json": json.dumps({"name": "acme/demo", "autoload": {"psr-4": {"App\\": "src/"}}}),
    "src/Fmt.php": "<?php\nnamespace App;\n\ninterface Fmt\n{\n    public function set(): void;\n}\n",
    "src/FmtTrait.php": "<?php\nnamespace App;\n\ntrait FmtTrait\n{\n    public function set(): void\n    {\n    }\n}\n",
    "src/Base.php": "<?php\nnamespace App;\n\nabstract class Base implements Fmt\n{\n    use FmtTrait;\n}\n",
    # the interface is listed directly; the body is one level further up (Base uses the trait)
    "src/Handler.php": "<?php\nnamespace App;\n\nclass Handler extends Base implements Fmt\n{\n}\n",
    "src/Client.php":
        "<?php\nnamespace App;\n\nclass Client\n{\n"
        "    public function concrete(): void\n    {\n        $h = new Handler();\n        $h->set();\n    }\n\n"
        "    public function viaInterface(Fmt $f): void\n    {\n        $f->set();\n    }\n"
        "}\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "php-impl-first"
    for rel, text in PHP.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg07-php-impl-first")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _callees(bundle, caller_suffix):
    return sorted(e["callee_symbol"] for e in bundle["call_graph"]["edges"]
                  if e["caller_symbol"].endswith(caller_suffix) and e["callee_symbol"].endswith("::set"))


def test_a_concrete_receiver_binds_to_the_trait_that_defines_the_method(bundle):
    assert _callees(bundle, "Client::concrete") == ["src/FmtTrait.php#App\\FmtTrait::set"]


def test_an_interface_typed_receiver_still_binds_to_the_interface_declaration(bundle):
    assert _callees(bundle, "Client::viaInterface") == ["src/Fmt.php#App\\Fmt::set"]


def test_the_run_stays_complete(bundle):
    assert bundle["meta"]["analysis_health"] == "complete"
