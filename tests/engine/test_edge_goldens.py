# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 1 (item 4): edge-identity goldens for the fixture repositories.

golden/invariants.json pins COUNTS (19 nodes / 19 edges, edge-kind histograms). A change that swaps one edge for
another, or resolves a call to a different symbol, keeps every count and passed the suite. golden/edge_identities.json pins
the identities: every file edge (src, dst, kind) and every resolved call edge (caller symbol -> callee symbol).

Regenerate deliberately, like the invariants: run with PVIZ_ENGINE_GOLDEN_WRITE=1, review
<OUT>/edge_goldens.json, copy it to tests/engine/golden/edge_identities.json and commit it with the reason.
(Not `edges.json`: the repository's .gitignore ignores that name, and an ignored golden is a silently skipped test.)
"""
from __future__ import annotations

import json
import os

import pytest

from conftest import HERE, write_out

GOLDEN_PATH = HERE / "golden" / "edge_identities.json"
GOLDEN = json.loads(GOLDEN_PATH.read_text(encoding="utf-8")) if GOLDEN_PATH.exists() else None
WRITE = os.environ.get("PVIZ_ENGINE_GOLDEN_WRITE") == "1"
CANDIDATE: dict = {}


def _file_edges(bundle):
    return sorted([e["src"], e["dst"], e.get("kind") or ""] for e in bundle["edges"])


def _call_edges(bundle):
    rows = (bundle.get("call_graph") or {}).get("edges") or []
    out = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        out.append([str(r.get("caller_symbol") or r.get("caller") or ""),
                    str(r.get("callee_symbol") or r.get("callee") or ""),
                    str(r.get("language") or r.get("lang") or "")])
    return sorted(out)


def _record(name, key, value):
    CANDIDATE.setdefault(name, {})[key] = value
    write_out("edge_goldens.json", CANDIDATE)       # under xdist, this worker's part; merged at the end


def _expect(name, key):
    if WRITE:
        pytest.skip("golden write mode (candidate recorded in <OUT>/edge_goldens.json)")
    # a missing golden is a failure, never a skip: a skipped comparison protects nothing
    assert GOLDEN is not None, f"{GOLDEN_PATH} is missing"
    return GOLDEN[name][key]


def _diff(got, want):
    got_s, want_s = {tuple(x) for x in got}, {tuple(x) for x in want}
    return {"added": sorted(got_s - want_s), "removed": sorted(want_s - got_s)}


def test_file_edges_match_golden(analyzed):
    got = _file_edges(analyzed["bundle"])
    _record(analyzed["name"], "file_edges", got)
    want = _expect(analyzed["name"], "file_edges")
    assert got == want, _diff(got, want)


def test_resolved_call_edges_match_golden(analyzed):
    got = _call_edges(analyzed["bundle"])
    _record(analyzed["name"], "call_edges", got)
    want = _expect(analyzed["name"], "call_edges")
    assert got == want, _diff(got, want)


def test_edge_identities_are_not_all_empty(analyzed):
    """Guards the golden itself: a key rename in the bundle must not turn every identity into ''."""
    calls = _call_edges(analyzed["bundle"])
    assert all(c[0] and c[1] for c in calls), calls[:3]
    assert all(e[0] and e[1] and e[2] for e in _file_edges(analyzed["bundle"]))
