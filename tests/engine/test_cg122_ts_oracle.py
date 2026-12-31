# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul (2026-12-11, owner decision): the TypeScript type-checker oracle (analyzer/ts/ts_oracle.py,
tools/ts_oracle/oracle.js).

Our own pinned TypeScript compiler type-checks the repository (nothing of it is run) and names the declaration each
call binds to. The engine asks only about the calls it left UNRESOLVED / AMBIGUOUS: a repository function or method the
engine also knows becomes an edge (`ts_js_type_checker_call`, 0.75), TypeScript's lib or a package's declaration
EXTERNAL (`ts_js_type_checker_external_call`, 0.75); a decided row, an unknown symbol, an interface member, or two
same-named calls on one line stay as they are. Off unless PVIZ_TS_ORACLE=1.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
NODE = Path("/opt/pviz-ref/ts-oracle/node/bin/node")


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


def _row(status, line, name, **kw):
    from analyzer_store.call_graph_types import ResolvedCall
    return ResolvedCall(language="typescript_javascript", caller_file="src/b.ts", caller_symbol="src/b.ts#<file>",
                        status=status, confidence=0.15, reason="ts_js_unknown_receiver_or_local_variable", line=line,
                        callee_name=name, **kw)


def test_the_oracle_answers_only_open_calls_with_known_targets(monkeypatch):
    from analyzer.ts import ts_oracle
    answers = [
        ["src/b.ts", 3, 3, "save", "MethodDeclaration", "repo", "src/a.ts", "Repo.save", 2],
        ["src/b.ts", 4, 8, "map", "MethodSignature", "lib", "", "", 1468],
        ["src/b.ts", 5, 3, "ghost", "MethodDeclaration", "repo", "src/a.ts", "Repo.ghost", 9],     # no engine symbol
        ["src/b.ts", 6, 3, "run", "MethodSignature", "repo", "src/a.ts", "Runner.run", 12],        # interface member
        ["src/b.ts", 7, 3, "save", "MethodDeclaration", "repo", "src/a.ts", "Repo.save", 2],       # the row is decided
        ["src/b.ts", 8, 3, "save", "MethodDeclaration", "repo", "src/a.ts", "Repo.save", 2],       # two on one line
        ["src/b.ts", 8, 20, "save", "MethodDeclaration", "repo", "src/a.ts", "Repo.save", 2],
    ]
    monkeypatch.setattr(ts_oracle, "enabled", lambda: True)
    monkeypatch.setattr(ts_oracle, "run_oracle", lambda root, files: (answers, {"enabled": True, "status": "ok"}))
    rows = [_row("UNRESOLVED", 3, "save"), _row("UNRESOLVED", 4, "map"), _row("UNRESOLVED", 5, "ghost"),
            _row("AMBIGUOUS", 6, "run"), _row("EXTERNAL", 7, "save"), _row("UNRESOLVED", 8, "save")]
    meta = ts_oracle.apply_oracle(rows, repo_root=Path("/x"), files=["src/b.ts"],
                                  decls_by_file={"src/a.ts": [{"name": "save", "path": "Repo.save"}]})
    got = [(r.status, r.reason, r.callee_symbol) for r in rows]
    assert got[0] == ("RESOLVED_INTERNAL", "ts_js_type_checker_call", "src/a.ts#Repo.save")
    assert got[1] == ("EXTERNAL", "ts_js_type_checker_external_call", None)
    assert [g[0] for g in got[2:]] == ["UNRESOLVED", "AMBIGUOUS", "EXTERNAL", "UNRESOLVED"], got
    assert rows[0].confidence == 0.75 and (meta["resolved"], meta["external"]) == (1, 1)


def test_the_heap_follows_what_the_container_has_left(monkeypatch):
    """2026-12-11: the hosted sandbox is one 1,792 MB container shared by the engine and Node; the oracle's heap is what
    is left of it (less a reserve), and with too little left it is skipped rather than risking the whole analysis."""
    from analyzer.ts import ts_oracle
    monkeypatch.setattr(ts_oracle, "_own_rss_mb", lambda: 500)
    monkeypatch.setenv("PVIZ_ANALYZER_MEM_LIMIT_MB", "1792")
    budget, facts = ts_oracle.heap_budget_mb(1536)
    assert budget == 1792 - 500 - ts_oracle._RESERVE_MB and facts["container_limit_mb"] == 1792
    assert ts_oracle.heap_budget_mb(600)[0] == 600                      # the configured cap still applies
    monkeypatch.setattr(ts_oracle, "_own_rss_mb", lambda: 1400)         # a big repository's engine: ~70 MB left
    assert ts_oracle.heap_budget_mb(1536)[0] == 0
    monkeypatch.delenv("PVIZ_ANALYZER_MEM_LIMIT_MB")
    monkeypatch.setattr(ts_oracle, "_container_limit_mb", lambda: None)  # unlimited / unknown: the configured cap
    assert ts_oracle.heap_budget_mb(1536)[0] == 1536


def test_a_skipped_oracle_changes_nothing_and_says_so(monkeypatch, tmp_path):
    from analyzer.ts import ts_oracle
    monkeypatch.setattr(ts_oracle, "enabled", lambda: True)
    monkeypatch.setattr(ts_oracle, "heap_budget_mb", lambda configured: (0, {"container_limit_mb": 1792, "engine_rss_mb": 1500}))
    rows = [_row("UNRESOLVED", 3, "save")]
    meta = ts_oracle.apply_oracle(rows, repo_root=tmp_path, files=["src/b.ts"], decls_by_file={})
    assert meta["status"] == "skipped_low_memory" and rows[0].status == "UNRESOLVED"


def test_the_oracle_is_off_unless_asked(monkeypatch):
    from analyzer.ts import ts_oracle
    monkeypatch.delenv("PVIZ_TS_ORACLE", raising=False)
    assert ts_oracle.enabled() is False
    assert ts_oracle.apply_oracle([], repo_root=Path("/x"), files=[], decls_by_file={}) == {"enabled": False}


FILES = {
    "package.json": '{"name": "o", "version": "1.0.0"}',
    "src/a.ts": "export class Repo {\n  save(x: number): number { return x; }\n}\n"
                "export function load(): Repo { return new Repo(); }\n",
    "src/b.ts": "import { load } from './a';\n"
                "const r = load();\n"
                "export function go(): number[] {\n"
                "  r.save(1); // O-typed-by-return\n"
                "  return [1, 2].map((v) => v + 1); // O-lib\n"
                "}\n",
}


@pytest.mark.skipif(not NODE.is_file(), reason="the oracle runtime ships in the engine image")
def test_the_oracle_in_the_image_types_a_local_by_a_return_type(tmp_path, monkeypatch):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    monkeypatch.setenv("PVIZ_TS_ORACLE", "1")
    root = tmp_path / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    monkeypatch.setenv("PVIZ_WORK_DIR", str(tmp_path / "work"))
    run_pviz_analyzer(repo_path=str(root), job_id="cg122")
    art = json.loads(next((tmp_path / "work").rglob("call_graph_ts_js.json")).read_text())
    assert art["meta"]["type_checker_oracle"]["status"] == "ok", art["meta"]

    def at(marker, name):
        line = next(i for i, ln in enumerate(FILES["src/b.ts"].splitlines(), 1) if marker in ln)
        return [c for c in art["calls"] if c["caller_file"] == "src/b.ts" and c.get("line") == line
                and str(c.get("callee_name") or "").endswith(name)]

    assert [(c["status"], c.get("callee_symbol")) for c in at("O-typed-by-return", "save")] == [
        ("RESOLVED_INTERNAL", "src/a.ts#Repo.save")]
    assert all(c["status"] == "EXTERNAL" for c in at("O-lib", "map"))
