# SPDX-License-Identifier: AGPL-3.0-only
"""Rust (measured on BurntSushi/ripgrep and tokio-rs/tokio): a name bound by an enum variant pattern holds that
variant's payload, typed by the enum's declaration --

    enum MatchStrategy { Suffix(SuffixStrategy), Raw { inner: Raw } }
    match self { Suffix(ref s) => s.matches_all(c), MatchStrategy::Raw { inner } => inner.depth() }
    if let Some(..) .. / if let Self::Suffix(s) = .. / while let ..

The arm's names were dropped (patch 0147), so every method on them was UNRESOLVED. A match arm, `if let` and
`while let` now bind each plain name of a tuple-variant / struct-variant pattern to its payload; the enum is found
as `Self`, by name in the file, through a `use`, or (a bare variant) as the ONE enum of the file with that variant.
A payload typed with one of the enum's type parameters gives nothing. `Some(x)` / `Ok(x)` over a CALL scrutinee
(`if let Some(h) = self.slot.take()`) binds `x` to that call's unwrapped value (its declared `Option<T>` /
`Result<T, _>`).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUST = {
    "Cargo.toml": '[package]\nname = "variants"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod kinds;\npub mod strategy;\npub mod other;\npub mod opt;\n",
    "src/opt.rs": (
        "use crate::kinds::Raw;\n\n"
        "pub struct Slot;\n\nimpl Slot {\n    pub fn take(&mut self) -> Option<Raw> {\n        Some(Raw)\n    }\n\n"
        "    pub fn load(&self) -> Result<Raw, ()> {\n        Ok(Raw)\n    }\n}\n\n"
        "pub fn scrutinee_calls(s: &mut Slot) -> usize {\n    let mut n = 0;\n"
        "    if let Some(r) = s.take() {\n        n += r.depth();\n    }\n"
        "    match s.load() {\n        Ok(r) => n += r.depth(),\n        Err(_) => {}\n    }\n    n\n}\n"
    ),
    "src/kinds.rs": (
        "pub struct Suffix;\n\nimpl Suffix {\n    pub fn matches_all(&self) -> bool {\n        true\n    }\n}\n\n"
        "pub struct Raw;\n\nimpl Raw {\n    pub fn depth(&self) -> usize {\n        1\n    }\n}\n"
    ),
    "src/strategy.rs": (
        "use crate::kinds::{Raw, Suffix};\n\n"
        "pub enum MatchStrategy<T> {\n    Suffix(Suffix),\n    Raw { inner: Raw },\n    Any(T),\n}\n\n"
        "use self::MatchStrategy::*;\n\n"
        "impl<T: Clone> MatchStrategy<T> {\n"
        "    pub fn check(&self) -> bool {\n"
        "        match self {\n"
        "            Suffix(ref s) => s.matches_all(),\n"
        "            MatchStrategy::Raw { inner } => inner.depth() > 0,\n"
        "            Any(t) => t.clone_into_nothing(),\n"
        "        }\n"
        "    }\n\n"
        "    pub fn depth(&self) -> usize {\n"
        "        if let Self::Raw { inner: r } = self {\n            return r.depth();\n        }\n        0\n"
        "    }\n"
        "}\n"
    ),
    "src/other.rs": (
        "use crate::strategy::MatchStrategy;\n\n"
        "pub fn elsewhere(m: &MatchStrategy<u8>) -> bool {\n"
        "    match m {\n            MatchStrategy::Suffix(s) => s.matches_all(),\n            _ => false,\n    }\n}\n"
    ),
}


@pytest.fixture(scope="module")
def edges(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "rust-variants"
    for rel, text in RUST.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg86-rust-variants")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    out = {}
    for e in bundle["call_graph"]["edges"]:
        out.setdefault(e["caller_symbol"].split("#", 1)[1], set()).add(e["callee_symbol"])
    return out


K = "src/kinds.rs#"


def test_match_arms_over_self_bind_tuple_and_struct_variant_payloads(edges):
    # the `Any(t)` payload is the enum's type parameter: no edge for `clone_into_nothing`
    (key,) = [k for k in edges if k.endswith(".check")]
    assert edges[key] == {K + "Suffix.matches_all", K + "Raw.depth"}


def test_if_let_with_self_variant_and_a_renamed_field(edges):
    (key,) = [k for k in edges if k.endswith(".depth") and "MatchStrategy" in k]
    assert edges[key] == {K + "Raw.depth"}


def test_a_variant_of_an_enum_imported_from_another_file(edges):
    assert edges["elsewhere"] == {K + "Suffix.matches_all"}

def test_some_and_ok_over_a_method_call_bind_the_unwrapped_value(edges):
    # `if let Some(r) = s.take()` / `match s.load() { Ok(r) => .. }`: the declared `Option<Raw>` / `Result<Raw, ()>`
    assert edges["scrutinee_calls"] == {"src/opt.rs#Slot.take", "src/opt.rs#Slot.load", K + "Raw.depth"}
