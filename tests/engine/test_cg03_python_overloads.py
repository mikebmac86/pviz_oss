# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4 (measured by tests/accuracy): engine patch 0121.

A function with typing.overload stubs has several module-scope `def` statements of one name. The Python call
graph counted each as a binding, so the name looked multiply bound and a call through a package re-export
(`click.command(..)`, `from .decorators import command as command` in `__init__.py`) was never followed:
UNRESOLVED `python_module_qualified_symbol_not_found`. On pallets/click that was 475 call sites, a third of
the unresolved ones; the labelled sample marks all of them as internal.
"""
from __future__ import annotations

import sys
from types import SimpleNamespace

ANALYZER = "/app/pviz_engine/saas_analyzer"

DECO = '''import typing as t
from typing import overload


@t.overload
def command(name: None = None) -> int: ...


@t.overload
def command(name: str) -> int: ...


def command(name=None):
    return 1


@overload
def group(name: str) -> int: ...


def group(name=None):
    return 2


def twice():
    return 1


def twice():  # a real rebinding, not an overload
    return 2
'''
TREE = {
    "pkg/__init__.py": ("from .deco import command as command\nfrom .deco import group as group\n"
                        "from .deco import twice as twice\n"),
    "pkg/deco.py": DECO,
    "app.py": ("import pkg\n\n\ndef main():\n    pkg.command('x')\n    pkg.group('y')\n    pkg.twice()\n"),
}


def _calls(tmp_path):
    sys.path.insert(0, ANALYZER)
    try:
        from analyzer_store.call_graph_python import build_python_call_graph
        for rel, text in TREE.items():
            p = tmp_path / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        nodefacts = SimpleNamespace(nodes={rel: {"id": rel, "file": rel, "lang": "python"} for rel in TREE})
        payload = build_python_call_graph(scan_root=tmp_path, nodefacts=nodefacts, out_path=tmp_path / "cg.json")
    finally:
        sys.path.remove(ANALYZER)
    return {c["callee_name"]: c for c in payload["calls"] if c.get("caller_file") == "app.py"}


def test_a_call_to_an_overloaded_function_through_a_reexport_is_resolved(tmp_path):
    calls = _calls(tmp_path)
    for name in ("command", "group"):                       # @t.overload and @overload
        c = calls[name]
        assert c["status"] == "RESOLVED_INTERNAL", c
        assert c["callee_symbol"] == f"pkg/deco.py#{name}"
        assert c["reason"] == "python_reexported_symbol_call"


def test_a_really_rebound_name_is_still_not_followed(tmp_path):
    c = _calls(tmp_path)["twice"]
    assert c["status"] != "RESOLVED_INTERNAL", c            # two real definitions: not a unique binding
