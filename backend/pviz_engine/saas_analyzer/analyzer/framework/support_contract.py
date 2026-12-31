# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/support_contract.py
"""
Framework support contract (FW-30, pass F01): machine-checked support
levels per framework.

`framework_support_contract.json` (next to this module) lists, per
framework, its CLAIMED support level and, for every surface that level
requires (cumulative, FRAMEWORK_SUPPORT_MATRIX level_surfaces), at least one
evidence pointer:

  catalog                       the framework has a detection catalog row
  model:<name>                  a framework_facts@v1 contract element exists
                                (status_encoding, relations, ...)
  module:<dotted>               the module exists
  adapter:<dotted>              the module exists AND names the framework key
                                (`"<key>"`) -- the adapter emits its facts
  liveness:<projection>         a known dead-code liveness projection
  test:<file>::<test name>      the test exists in saas_analyzer/tests
  slicer:<dotted>               pass F09: the slicer module exists (backend/slicer)
  slicer_test:<file>::<name>    pass F09: the test exists in backend/slicer/tests
  not_applicable:<reason>       pass F09: only for `entry_points` ("entries as
                                applicable", FRAMEWORK_SUPPORT_MATRIX), and only
                                beside a test pointer asserting the framework
                                creates no runtime entry

`check_contract` returns one problem string per claimed level whose surface
lacks valid evidence; the test suite fails on any problem, so a claim can
never run ahead of its evidence.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import importlib.util
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

CONTRACT_PATH = Path(__file__).with_name("framework_support_contract.json")
SCHEMA = "pviz.framework_support_contract.v1"

LEVELS = ("NONE", "DETECTED", "STRUCTURAL", "REGISTRATION_AWARE", "RUNTIME_AWARE", "INTEGRATED")
_SURFACES_BY_LEVEL = {
    "NONE": (),
    "DETECTED": ("detection_record",),
    "STRUCTURAL": ("declarations_or_roles",),
    "REGISTRATION_AWARE": ("registration_records", "status_encoding", "dead_code_projection", "diagnostics_rows"),
    "RUNTIME_AWARE": ("runtime_semantics", "entry_points"),
    "INTEGRATED": (
        "framework_relations", "slicer_inventory_detail_path", "blast_radius_overlay", "method_symbols_rows",
        "affected_test_mapping", "guide_entry", "fixtures_miniapp_negative_controls", "determinism",
        "support_contract_check",
    ),
}
_MODEL_ELEMENTS = {"status_encoding", "relations", "diagnostics", "coverage", "sidecar"}
_TESTS_DIR = Path(__file__).resolve().parents[2] / "tests"
_PACKAGE_ROOT = Path(__file__).resolve().parents[2]
_SLICER_ROOT = Path(__file__).resolve().parents[3] / "slicer"
# pass F09: surfaces whose level definition says "as applicable"
_NOT_APPLICABLE_SURFACES = frozenset({"entry_points"})


def required_surfaces(level: str) -> List[str]:
    if level not in LEVELS:
        raise ValueError(f"unknown level {level!r}")
    out: List[str] = []
    for lvl in LEVELS[: LEVELS.index(level) + 1]:
        out.extend(_SURFACES_BY_LEVEL[lvl])
    return out


def load_contract(path: Optional[Path] = None) -> Dict[str, Any]:
    return json.loads(Path(path or CONTRACT_PATH).read_text(encoding="utf-8"))


def _module_source(dotted: str) -> Optional[str]:
    rel = Path(*dotted.split("."))
    for cand in (_PACKAGE_ROOT / rel.with_suffix(".py"), _PACKAGE_ROOT / rel / "__init__.py"):
        if cand.is_file():
            return cand.read_text(encoding="utf-8", errors="replace")
    try:
        spec = importlib.util.find_spec(dotted)
    except Exception as _exc:
        swallowed("analyzer/framework/support_contract:_module_source", _exc)
        spec = None
    if spec is not None and spec.origin and Path(spec.origin).is_file():
        return Path(spec.origin).read_text(encoding="utf-8", errors="replace")
    return None


def _pointer_ok(pointer: str, framework: str) -> Optional[str]:
    """None when valid, else the reason."""
    kind, _, arg = pointer.partition(":")
    if kind == "catalog":
        from analyzer.framework.catalog import BY_KEY

        return None if framework in BY_KEY else f"{framework} has no catalog row"
    if kind == "model":
        return None if arg in _MODEL_ELEMENTS else f"unknown model element {arg!r}"
    if kind in ("module", "adapter"):
        src = _module_source(arg)
        if src is None:
            return f"module {arg} not found"
        if kind == "adapter" and f'"{framework}"' not in src:
            return f"adapter {arg} does not name {framework!r}"
        return None
    if kind == "liveness":
        from analyzer_store.framework_facts import LIVENESS_PROJECTIONS

        return None if arg in LIVENESS_PROJECTIONS else f"unknown liveness projection {arg!r}"
    if kind == "slicer":
        rel = Path(*arg.split("."))
        ok = any(c.is_file() for c in (_SLICER_ROOT / rel.with_suffix(".py"), _SLICER_ROOT / rel / "__init__.py"))
        return None if ok else f"slicer module {arg} not found"
    if kind in ("test", "slicer_test"):
        file, _, name = arg.partition("::")
        path = (_TESTS_DIR if kind == "test" else _SLICER_ROOT / "tests") / file
        if not path.is_file():
            return f"test file {file} not found"
        if name and not re.search(rf"\bdef {re.escape(name)}\b", path.read_text(encoding="utf-8", errors="replace")):
            return f"test {file}::{name} not found"
        return None
    return f"unknown pointer kind {pointer!r}"


def check_contract(contract: Optional[Mapping[str, Any]] = None) -> List[str]:
    c = contract if contract is not None else load_contract()
    problems: List[str] = []
    if c.get("schema") != SCHEMA:
        problems.append(f"schema {c.get('schema')!r} != {SCHEMA}")
    seen = set()
    for row in c.get("frameworks") or ():
        fw = str(row.get("framework") or "")
        if not fw or fw in seen:
            problems.append(f"missing or duplicate framework key {fw!r}")
            continue
        seen.add(fw)
        level = str(row.get("claimed_level") or "")
        if level not in LEVELS:
            problems.append(f"{fw}: unknown claimed level {level!r}")
            continue
        surfaces = row.get("surfaces") or {}
        for surface in required_surfaces(level):
            pointers = surfaces.get(surface) or []
            if not pointers:
                problems.append(f"{fw}: claimed {level} lacks surface {surface}")
                continue
            for p in pointers:
                if str(p).startswith("not_applicable:"):
                    if surface not in _NOT_APPLICABLE_SURFACES:
                        problems.append(f"{fw}: surface {surface} cannot be not_applicable")
                    elif not any(str(q).startswith(("test:", "slicer_test:")) for q in pointers):
                        problems.append(f"{fw}: not_applicable {surface} needs a test pointer")
                    continue
                why = _pointer_ok(str(p), fw)
                if why:
                    problems.append(f"{fw}: surface {surface} pointer {p!r} invalid: {why}")
    return problems
