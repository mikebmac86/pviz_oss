# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M7 (measured by tests/accuracy, BurntSushi/ripgrep): engine patch 0147.

A local bound to a repository type lost its type in the helper's receiver-binding walk as soon as it was

    builder.a(1).b(2);                 // used at the START of a statement-level chain
    let b2 = builder.clone();          // cloned or borrowed
    let ws = Workspace { .. };         // built from a struct literal
    let x: Foo = make();               // declared with a written type
    for .. { let b = Foo::new(); b.m() }   // declared inside a loop body or a match arm
    let e = Errs::default();           // made by a derived `Default`

About 400 call sites in ripgrep (`let mut builder = SearcherBuilder::new(); builder.heap_limit(..)`).
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "Cargo.toml": '[package]\nname = "demo"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod build;\npub mod uses;\n",
    "src/build.rs":
        "#[derive(Clone, Default)]\n"
        "pub struct Builder { n: usize }\n"
        "pub struct Searcher { n: usize }\n"
        "#[derive(Default)]\n"
        "pub struct Errs { n: usize }\n"
        "pub struct Workspace { pub n: usize }\n"
        "impl Builder {\n"
        "    pub fn new() -> Builder { Builder { n: 0 } }\n"
        "    pub fn limit(&mut self, n: usize) -> &mut Builder { self.n = n; self }\n"
        "    pub fn lines(&mut self, yes: bool) -> &mut Builder { self }\n"
        "    pub fn build(&self) -> Searcher { Searcher { n: self.n } }\n"
        "}\n"
        "impl Searcher { pub fn run(&self) -> usize { self.n } }\n"
        "impl Errs { pub fn push(&mut self, n: usize) { self.n = n; } }\n"
        "impl Workspace { pub fn write(&mut self, n: usize) { self.n = n; } }\n"
        "pub fn make() -> Option<Workspace> { None }\n",
    "src/uses.rs":
        "use crate::build::{Builder, Errs, Searcher, Workspace, make};\n"
        "pub fn chain() {\n"
        "    let mut builder = Builder::new();\n"
        "    builder.limit(1).lines(true); // T-statement-chain\n"
        "    let mut second = builder.clone();\n"
        "    second.limit(2); // T-clone\n"
        "    let third = &mut second;\n"
        "    third.limit(3); // T-reference\n"
        "    let mut ws = Workspace { n: 0 };\n"
        "    ws.write(1); // T-struct-literal\n"
        "    let mut errs = Errs::default();\n"
        "    errs.push(1); // T-derived-default\n"
        "    let typed: Builder = Default::default();\n"
        "    typed.build(); // T-written-type\n"
        "    if builder.build().run() > 0 { // T-if-condition\n"
        "        return;\n"
        "    }\n"
        "}\n"
        "pub fn scopes(items: &[usize], pick: Option<usize>) {\n"
        "    for n in items {\n"
        "        let mut b = Builder::new();\n"
        "        b.limit(*n); // T-for-body\n"
        "    }\n"
        "    match pick {\n"
        "        Some(n) => {\n"
        "            let mut b = Builder::new();\n"
        "            b.limit(n); // T-match-arm\n"
        "        }\n"
        "        None => {}\n"
        "    }\n"
        "    while items.len() > 9 {\n"
        "        let s = Builder::new().build();\n"
        "        s.run(); // T-while-body\n"
        "    }\n"
        "}\n"
        "pub fn shadows(items: &[(usize, usize)], other: Option<Vec<usize>>) {\n"
        "    let mut b = Builder::new();\n"
        "    for b in items {\n"
        "        b.clone(); // N-for-pattern-shadows\n"
        "    }\n"
        "    let (b, _rest) = (vec![1usize], 2);\n"
        "    b.len(); // N-tuple-pattern-rebinds\n"
        "    let mut w = Workspace { n: 0 };\n"
        "    if let Some(w) = other {\n"
        "        w.len(); // N-if-let-shadows\n"
        "    }\n"
        "    let w = make();\n"
        "    w.is_some(); // N-option-is-not-the-type\n"
        "}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def at(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("rust-local-binds")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg28-rust-local-binds")
    calls = json.loads(next(work.rglob("call_graph_rust.json")).read_text())["calls"]
    f = "src/uses.rs"
    lines = FILES[f].splitlines()

    def find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == callee]
        assert len(hits) == 1, (marker, [r for r in calls if r.get("caller_file") == f and r.get("line") == line])
        return hits[0]
    return find


B = "src/build.rs#"


@pytest.mark.parametrize("marker,callee,target", [
    ("T-statement-chain", "limit", B + "Builder.limit"),
    ("T-statement-chain", "lines", B + "Builder.lines"),      # the next link, on `limit`'s declared return type
    ("T-clone", "limit", B + "Builder.limit"),
    ("T-reference", "limit", B + "Builder.limit"),
    ("T-struct-literal", "write", B + "Workspace.write"),
    ("T-derived-default", "push", B + "Errs.push"),
    ("T-written-type", "build", B + "Builder.build"),
    ("T-if-condition", "build", B + "Builder.build"),
    ("T-if-condition", "run", B + "Searcher.run"),
    ("T-for-body", "limit", B + "Builder.limit"),
    ("T-match-arm", "limit", B + "Builder.limit"),
    ("T-while-body", "run", B + "Searcher.run"),
])
def test_a_local_keeps_its_repository_type_through_these_shapes(at, marker, callee, target):
    r = at(marker, callee)
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"] == target, r


@pytest.mark.parametrize("marker,callee", [
    ("N-for-pattern-shadows", "clone"),
    ("N-tuple-pattern-rebinds", "len"),
    ("N-if-let-shadows", "len"),
    ("N-option-is-not-the-type", "is_some"),
])
def test_a_rebound_name_or_a_wrapped_value_gets_no_repository_edge(at, marker, callee):
    r = at(marker, callee)
    assert r["status"] != "RESOLVED_INTERNAL", r
