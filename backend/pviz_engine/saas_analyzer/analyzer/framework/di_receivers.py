# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/di_receivers.py
"""
Injected-receiver call typing (FW-17, campaign PVIZ-FRAMEWORK-20261020,
pass F03; FRAMEWORK_SEMANTIC_MODEL.md sec. 1 rule 1).

A real language call whose RECEIVER value is proven by an EXACT DI
resolution (the field / constructor-bound member it is called on is an
injection point resolved to exactly one provider) is resolved against the
provider's own declaration with its own reason
`<lang>_di_injected_receiver_call`. Nothing else changes: the call site
already exists in the language's call graph (it was UNRESOLVED or
AMBIGUOUS because the declared receiver type is an interface / token the
language resolver cannot dispatch), and an already RESOLVED_INTERNAL call
is never touched. Registration and injection themselves never become call
rows.

The framework stage runs after the language run wrote its call graph, so
the upgrade rewrites `call_graph_<lang>.json` in place with the writer
settings of that language run (byte-identical when nothing is upgraded:
the file is not rewritten at all).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

# language -> (artifact file, json.dump sort_keys of the language run's writer)
_WRITERS = {
    "java": ("call_graph_java.json", True),
    "typescript_javascript": ("call_graph_ts_js.json", False),
}
REASONS = {
    "java": "java_di_injected_receiver_call",
    "typescript_javascript": "ts_js_di_injected_receiver_call",
    "kotlin": "kotlin_di_injected_receiver_call",
}
CONFIDENCE = 0.85
UPGRADABLE = ("UNRESOLVED", "AMBIGUOUS")


def _key(row: Mapping[str, Any]) -> Tuple[str, int, str, str]:
    return (str(row.get("caller_symbol") or ""), int(row.get("line") or 0), str(row.get("callee_name") or ""),
            str(row.get("receiver") or ""))


def apply_receiver_calls(artifact_dir: Path, language: str, upgrades: Sequence[Mapping[str, Any]]) -> Dict[str, int]:
    """Rewrite matching UNRESOLVED / AMBIGUOUS rows of the language's call
    graph artifact; returns {"matched": n, "upgraded": m}."""
    if not upgrades or language not in _WRITERS:
        return {"matched": 0, "upgraded": 0}
    name, sort_keys = _WRITERS[language]
    path = Path(artifact_dir) / name
    if not path.exists():
        return {"matched": 0, "upgraded": 0}
    want: Dict[Tuple[str, int, str, str], Mapping[str, Any]] = {}
    for u in upgrades:
        k = _key(u)
        prev = want.get(k)
        if prev is not None and prev.get("callee_symbol") != u.get("callee_symbol"):
            want[k] = {}  # two different proofs for one site: drop
        else:
            want[k] = u
    data = json.loads(path.read_text(encoding="utf-8"))
    calls: List[Dict[str, Any]] = data.get("calls") or []
    matched = upgraded = 0
    for row in calls:
        u = want.get(_key(row))
        if not u:
            continue
        matched += 1
        if row.get("status") not in UPGRADABLE:
            continue
        sym = str(u["callee_symbol"])
        row["status"] = "RESOLVED_INTERNAL"
        row["reason"] = REASONS[language]
        row["confidence"] = CONFIDENCE
        row["callee_symbol"] = sym
        row["callee_file"] = str(u.get("callee_file") or sym.split("#", 1)[0])
        for k in ("possible_callee_symbols", "dispatch_owner", "external_symbol", "external_source"):
            row.pop(k, None)
        upgraded += 1
    if not upgraded:
        return {"matched": matched, "upgraded": 0}
    meta = data.get("meta")
    if isinstance(meta, dict) and isinstance(meta.get("status_counts"), dict):
        counts: Dict[str, int] = {}
        for row in calls:
            counts[str(row.get("status"))] = counts.get(str(row.get("status")), 0) + 1
        meta["status_counts"] = {k: counts[k] for k in (sorted(counts) if sort_keys else counts)}
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, sort_keys=sort_keys)
    tmp.replace(path)
    return {"matched": matched, "upgraded": upgraded}


def single_method_symbol(candidates: Sequence[str]) -> Optional[str]:
    c = sorted(set(candidates))
    return c[0] if len(c) == 1 else None
