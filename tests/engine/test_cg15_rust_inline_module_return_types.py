# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 4, finding M6 (measured by tests/accuracy, BurntSushi/ripgrep): engine patch 0133.

    #[cfg(test)]
    mod tests {
        use crate::tests::TempDir;
        fn tmpdir() -> TempDir { TempDir::new().unwrap() }
        #[test] fn t() { let td = tmpdir(); td.path(); }
    }

Patch 0112 resolves `td.path()` on the DECLARED return type of `tmpdir`, but read the type name in the file's
scope, where the `use` of the inline module is not visible: about 380 call sites in ripgrep stayed
`rust_method_call_unknown_receiver_type`. The return type of a free fn declared in one inline module is now read
in that module's scope.
"""
from __future__ import annotations

import json
import os
import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

FILES = {
    "Cargo.toml": '[package]\nname = "ignore"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs":
        "pub mod walk;\n\n"
        "#[cfg(test)]\nmod tests {\n"
        "    use std::path::{Path, PathBuf};\n\n"
        "    pub struct TempDir(PathBuf);\n\n"
        "    impl TempDir {\n"
        "        pub fn new() -> Result<TempDir, String> { Ok(TempDir(PathBuf::new())) }\n"
        "        pub fn path(&self) -> &Path { &self.0 }\n"
        "    }\n"
        "}\n",
    "src/walk.rs":
        "pub fn noop() {}\n\n"
        "#[cfg(test)]\nmod tests {\n"
        "    use crate::tests::TempDir;\n\n"
        "    fn tmpdir() -> TempDir {\n        TempDir::new().unwrap()\n    }\n\n"
        "    fn elsewhere() -> Missing {\n        unimplemented!()\n    }\n\n"
        "    #[test]\n    fn uses() {\n"
        "        let td = tmpdir();\n"
        "        let _p = td.path(); // S-module-fn\n"
        "        let m = elsewhere();\n"
        "        let _q = m.path(); // S-unknown-type\n"
        "        let d = super::other::twice();\n"
        "        let _r = d.path(); // S-two-scopes\n"
        "    }\n"
        "}\n\n"
        "mod other {\n"
        "    use crate::tests::TempDir;\n"
        "    pub fn twice() -> TempDir {\n        unimplemented!()\n    }\n"
        "    pub mod inner {\n"
        "        pub fn twice() -> TempDir {\n            unimplemented!()\n        }\n"
        "    }\n"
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
    tmp = tmp_path_factory.mktemp("rust-inline-module-returns")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    run_pviz_analyzer(repo_path=str(root), job_id="cg15-rust-inline-module-returns")
    calls = json.loads(next(work.rglob("call_graph_rust.json")).read_text())["calls"]
    f = "src/walk.rs"
    lines = FILES[f].splitlines()

    def find(marker):
        line = next(i for i, ln in enumerate(lines, 1) if marker in ln)
        hits = [r for r in calls if r.get("caller_file") == f and r.get("line") == line and r.get("callee_name") == "path"]
        assert len(hits) == 1, (marker, hits)
        return hits[0]
    return find


def test_return_type_of_an_inline_module_fn_is_read_in_that_module(at):
    r = at("S-module-fn")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "rust_declared_return_receiver_call"), r
    assert r["callee_symbol"] == "src/lib.rs#TempDir.path", r


@pytest.mark.parametrize("marker", ["S-unknown-type", "S-two-scopes"])
def test_a_type_the_module_does_not_name_or_a_fn_of_two_scopes_gets_no_edge(at, marker):
    """`Missing` is declared nowhere; `twice` is declared in two inline modules, so its scope is not known."""
    r = at(marker)
    assert r["status"] != "RESOLVED_INTERNAL", r
