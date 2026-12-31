# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul phase 2 (L2, dependency packs): a directory of per-crate signature packs
(`<crate>@<version>.json.gz`, built from a fetched crate's SOURCE by the engine's own parser: analyzer/rust/std_pack.py
build-deps) extends the std pack, so a value of a dependency crate's type keeps its type through calls. Calls to a
dependency's method are EXTERNAL `rust_dependency_method_call`, and a dependency's method that returns a repository
type does not exist -- a dependency cannot name the repository's types -- so what changes is attribution and the
chain's result type (`Widget::new().sized().len()`).

Built here from a synthetic vendored crate (no network): the fetch sandbox itself (deploy/fetch, proxy allowlist,
cargo vendor) is covered by dev/overhaul/fetch_probe.sh.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CRATE = {
    "widgetry-1.2.0/src/lib.rs": (
        "pub struct Widget {\n    n: usize,\n}\n\n"
        "pub struct Sized {\n    n: usize,\n}\n\n"
        "impl Widget {\n    pub fn new() -> Widget {\n        Widget { n: 0 }\n    }\n"
        "    pub fn sized(&self) -> Sized {\n        Sized { n: self.n }\n    }\n"
        "    pub fn grow(&mut self) {}\n}\n\n"
        "impl Sized {\n    pub fn measure(&self) -> usize {\n        self.n\n    }\n}\n"
    ),
}

RUST = {
    "Cargo.toml": '[package]\nname = "usesdep"\nversion = "0.1.0"\nedition = "2021"\n\n[dependencies]\nwidgetry = "1.2.0"\n',
    "src/lib.rs": (
        "use widgetry::Widget;\n\n"
        "pub struct Local {\n    pub n: usize,\n}\n\n"
        "impl Local {\n    pub fn grow(&mut self) {}\n    pub fn measure(&self) -> usize {\n        self.n\n    }\n}\n\n"
        "pub fn go() -> usize {\n"
        "    let mut w = Widget::new();\n"
        "    w.grow(); // D-local\n"
        "    w.sized().measure() // D-chain\n"
        "}\n"
    ),
}

_ROWS: list = []


@pytest.fixture(scope="module")
def find(tmp_path_factory):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.rust.std_pack import _read_pack_data, build_crate_packs, DEFAULT_PACK_PATH
    vendor = tmp_path_factory.mktemp("vendor")
    for rel, text in CRATE.items():
        p = vendor / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    cli = "/app/pviz_engine/tools/rustparser_cli/target/release/rustparser_cli"
    std = _read_pack_data(DEFAULT_PACK_PATH)
    assert std is not None
    packs = build_crate_packs(vendor, cli, std)
    assert set(packs) == {"widgetry@1.2.0"}
    deps = tmp_path_factory.mktemp("deps")
    import gzip
    with gzip.open(deps / "widgetry@1.2.0.json.gz", "wt", encoding="utf-8") as fh:
        json.dump(packs["widgetry@1.2.0"], fh)
    os.environ["PVIZ_RUST_DEP_PACKS"] = str(deps)
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-dep-packs"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg92-rust-dep-packs")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    rows = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    rows += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    _ROWS.extend(rows)
    lines = RUST["src/lib.rs"].splitlines()

    def _find(marker, callee):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == "src/lib.rs" and r.get("line") == line
                and str(r.get("callee_name") or r.get("callee_symbol", "")).endswith(callee)]
        assert len(hits) == 1, (marker, callee, [r for r in rows if r.get("line") == line])
        return hits[0]
    yield _find
    os.environ.pop("PVIZ_RUST_DEP_PACKS", None)


@pytest.mark.parametrize("marker,callee", [("D-local", "grow"), ("D-chain", "sized"), ("D-chain", "measure")])
def test_a_dependency_crates_method_is_attributed_to_the_dependency(find, marker, callee):
    # the repository declares `grow` / `measure` too; the value is a dependency's `Widget`, so they are the crate's
    row = find(marker, callee)
    assert row["status"] == "EXTERNAL", row
    assert row["reason"] in ("rust_dependency_method_call", "rust_typed_receiver_external_method",
                             "rust_external_value_method_call"), row


def test_the_chain_through_the_dependency_is_typed(find):
    # `.measure()` is reached only because `.sized()` is known to return the crate's `Sized`
    assert find("D-chain", "measure")["reason"] == "rust_dependency_method_call"
