# SPDX-License-Identifier: AGPL-3.0-only
"""Unit tests of tests/accuracy/bundle_digest.py (standard library + pytest; no engine, no Docker).

    python -m pytest tests/accuracy -q -p no:cacheprovider
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import bundle_digest  # noqa: E402


def _bundle():
    return {
        "meta": {"generated_at": "2026-11-12T10:00:00Z", "repo_root": "/tmp/a/repo", "analysis_health": "complete"},
        "nodes": {
            "a.py": {"node_id": "a.py", "lang": "python", "parse_status": "ok", "file": "/tmp/a/repo/a.py"},
            "b.py": {"node_id": "b.py", "lang": "python", "parse_status": "ok", "file": "/tmp/a/repo/b.py"},
        },
        "edges": [
            {"src": "a.py", "dst": "b.py", "kind": "import", "evidence": {"confidence": 0.8}},
            {"src": "b.py", "dst": "a.py", "kind": "import", "evidence": {"confidence": 0.7}},
        ],
        "call_graph": {
            "edges": [
                {"caller_symbol": "a.py#f", "callee_symbol": "b.py#g", "reason": "r1", "call_site_count": 2,
                 "confidence": 0.9, "sample_lines": [3, 9]},
                {"caller_symbol": "b.py#g", "callee_symbol": "a.py#f", "reason": "r2", "call_site_count": 1,
                 "confidence": 0.8, "sample_lines": [1]},
            ],
            "summary": {"by_language": {"python": {"call_sites_total": 7, "RESOLVED_INTERNAL": 3}}},
        },
    }


def test_the_digest_ignores_when_where_and_in_which_order_the_analysis_ran():
    a = _bundle()
    b = copy.deepcopy(a)
    b["meta"]["generated_at"] = "2026-11-13T02:00:00Z"
    b["meta"]["repo_root"] = "/tmp/other/repo"
    b["nodes"] = dict(reversed(list(b["nodes"].items())))
    b["nodes"]["a.py"]["file"] = "/tmp/other/repo/a.py"
    b["edges"].reverse()
    b["call_graph"]["edges"].reverse()
    b["call_graph"]["edges"][0]["sample_lines"] = [1, 2]
    b["call_graph"]["edges"][0]["confidence"] = 0.5
    assert bundle_digest.digest(a) == bundle_digest.digest(b)


def test_every_part_of_the_result_changes_the_digest():
    base = bundle_digest.digest(_bundle())
    changes = [
        lambda b: b["edges"].pop(),                                                   # a file edge disappears
        lambda b: b["edges"][0].update(kind="reexport"),                              # a file edge changes kind
        lambda b: b["call_graph"]["edges"][0].update(callee_symbol="b.py#h"),         # a call edge is retargeted
        lambda b: b["call_graph"]["edges"][0].update(call_site_count=3),              # a call site is added
        lambda b: b["call_graph"]["edges"][0].update(reason="r9"),                    # resolved by another rule
        lambda b: b["call_graph"]["summary"]["by_language"]["python"].update(RESOLVED_INTERNAL=4),
        lambda b: b["nodes"]["a.py"].update(parse_status="partial"),                  # a file parses differently
        lambda b: b["nodes"].pop("b.py"),                                             # a file is not discovered
        lambda b: b["meta"].update(analysis_health="degraded"),
    ]
    for change in changes:
        b = _bundle()
        change(b)
        assert bundle_digest.digest(b) != base, change


def test_nodes_may_be_a_list():
    b = _bundle()
    as_list = copy.deepcopy(b)
    as_list["nodes"] = list(b["nodes"].values())
    assert bundle_digest.digest(as_list) == bundle_digest.digest(b)
