# SPDX-License-Identifier: AGPL-3.0-only
"""CALL-RESOLUTION-02: targeted semantic patches (0073+). Each test pins a recovered call AND the conservative
behaviour next to it (barrier kept, no edge without signature / type evidence)."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    # KOTLIN-SEMANTIC-01: these tests pin the PSI resolution rules (the fallback of the compiler-assisted Kotlin
    # layer, tests/engine/test_ks01_kotlin_semantic.py), so they run with that layer switched off.
    old = os.environ.get("PVIZ_KOTLIN_SEMANTIC")
    os.environ["PVIZ_KOTLIN_SEMANTIC"] = "off"
    yield
    if old is None:
        os.environ.pop("PVIZ_KOTLIN_SEMANTIC", None)
    else:
        os.environ["PVIZ_KOTLIN_SEMANTIC"] = old
    sys.path.remove(ANALYZER)


def _analyze(tmp_path, files, name):
    from services.analyzer import run_pviz_analyzer

    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp_path / f"work-{name}"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    res = run_pviz_analyzer(repo_path=str(root), job_id=f"cr02-{name}")
    return json.loads(Path(res.standard_json).read_text()), work


def _rows(work, rel):
    p = next(work.rglob(rel))
    return json.loads(p.read_text())["calls"]


def _line(files, file, marker):
    return next(i for i, ln in enumerate(files[file].splitlines(), 1) if marker in ln)


def _named(rows, file, line, name):
    hits = [r for r in rows if r.get("caller_file") == file and r.get("line") == line
            and (r.get("callee_name") == name or str(r.get("callee_symbol") or "").endswith("." + name)
                 or str(r.get("callee_text") or "").split("(")[0].endswith(name))]
    assert hits, f"no call row {name} at {file}:{line}: {[r for r in rows if r.get('line') == line]}"
    return hits[0]


# ------------------------------------------------------------------------------ 0073 (Kotlin K2 receiver lambdas)

KT = "src/main/kotlin/com/acme/"
KT_K2 = {
    KT + "Repo.kt": "package com.acme\n\n"
                    "class Repo {\n    fun save(): Int = 1\n    fun load(): Int = 2\n}\n\n"
                    "open class Base {\n    open fun area(): Int = 0\n}\n\n"
                    "class Sq : Base() {\n    override fun area(): Int = 4\n}\n\n"
                    "fun helper(): Int = 1\n",
    KT + "Svc.kt": "package com.acme\n\n"
                   "import kotlinx.coroutines.runBlocking\n"
                   "import kotlinx.coroutines.flow.flow\n\n"
                   "class Svc {\n"
                   "    fun work(): Int = 3\n"
                   "    fun go(repo: Repo, b: Base) {\n"
                   "        repo.apply { save() } // K-apply-typed\n"
                   "        repo.run { load() } // K-run-typed\n"
                   "        repo.apply { work() } // K-apply-lacks\n"
                   "        apply { work() } // K-apply-unqual\n"
                   "        b.run { area() } // K-run-virtual\n"
                   "        runBlocking {\n"
                   "            launch { } // K-launch\n"
                   "            helper() // K-rb-helper\n"
                   "            work() // K-rb-work\n"
                   "        }\n"
                   "        val s = buildString { append(\"x\") } // K-append\n"
                   "        val t = buildString { helper() } // K-bs-helper\n"
                   "        mystery { save() } // K-mystery\n"
                   "    }\n"
                   "    fun f() = flow { emit(1) } // K-emit\n"
                   "}\n",
    # an untrusted external wildcard could supply another `runBlocking` / an extension on the receiver
    KT + "Wild.kt": "package com.acme\n\n"
                    "import kotlinx.coroutines.runBlocking\n"
                    "import org.thirdparty.dsl.*\n\n"
                    "fun wild() {\n"
                    "    runBlocking {\n"
                    "        helper() // K-wild-helper\n"
                    "    }\n"
                    "}\n",
    # internal top-level function named like a catalogue member: never EXTERNAL
    KT + "Own.kt": "package com.acme.own\n\n"
                   "import kotlinx.coroutines.*\n\n"
                   "fun launch(): Int = 0\n\n"
                   "fun own() {\n"
                   "    runBlocking {\n"
                   "        launch() // K-own-launch\n"
                   "    }\n"
                   "}\n",
}


def test_kotlin_receiver_lambdas_from_known_signatures(tmp_path):
    """0073 (K2): `x.apply {}` / `x.run {}` take the parser-proven static type of `x` as the lambda receiver;
    unqualified `apply {}` re-binds the same implicit receiver; library builders with a signature-defined
    receiver (`runBlocking` -> CoroutineScope, `flow` -> FlowCollector, `buildString` -> StringBuilder)
    classify that receiver's members as EXTERNAL and, for closed receivers, let other names resolve as if the
    lambda were absent. Unknown hosts, virtual dispatch and untrusted wildcards keep the barrier."""
    _, work = _analyze(tmp_path, KT_K2, "ktk2")
    rows = _rows(work, "call_graph_kotlin.json")
    svc = KT + "Svc.kt"

    def at(marker, name, f=svc):
        return _named(rows, f, _line(KT_K2, f, marker), name)

    r = at("K-apply-typed", "save")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith("Repo.kt#com.acme.Repo.save"), r
    r = at("K-run-typed", "load")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith("Repo.kt#com.acme.Repo.load"), r
    for marker in ("K-apply-lacks", "K-apply-unqual", "K-rb-work"):
        r = at(marker, "work")
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith("Svc.kt#com.acme.Svc.work"), (marker, r)
    r = at("K-run-virtual", "area")
    assert r["status"] == "AMBIGUOUS", r
    r = at("K-launch", "launch")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "kotlin_library_receiver_member_call"), r
    r = at("K-rb-helper", "helper")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith("Repo.kt#com.acme.helper"), r
    r = at("K-append", "append")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "kotlin_library_receiver_member_call"), r
    r = at("K-emit", "emit")
    assert (r["status"], r["reason"]) == ("EXTERNAL", "kotlin_library_receiver_member_call"), r
    # StringBuilder is classify-only: CharSequence extensions cannot be excluded
    r = at("K-bs-helper", "helper")
    assert r["status"] != "RESOLVED_INTERNAL", r
    # no provable receiver: unchanged barrier
    r = at("K-mystery", "save")
    assert r["status"] != "RESOLVED_INTERNAL", r
    r = at("K-wild-helper", "helper", KT + "Wild.kt")
    assert r["status"] != "RESOLVED_INTERNAL", r
    r = at("K-own-launch", "launch", KT + "Own.kt")
    assert r["status"] != "EXTERNAL", r


# ------------------------------------------------------------------------------ 0074 (Kotlin K3 local-value scope)

KT_K3 = {
    KT + "Fns.kt": "package com.acme\n\n"
                   "fun response(block: () -> Unit): Int = 1\n"
                   "fun helper(): Int = 1\n"
                   "fun other(): Int = 2\n"
                   "fun compute(): () -> Int = { 3 }\n\n"
                   "class Plain\n"
                   "class Inv {\n    operator fun invoke(): Int = 4\n}\n",
    KT + "Use.kt": "package com.acme\n\n"
                   "class Use {\n"
                   "    fun m(): Int = 5\n"
                   "    fun go() {\n"
                   "        val response = response { } // L-init\n"
                   "        helper() // L-before\n"
                   "        val helper = { 1 }\n"
                   "        helper() // L-lambda\n"
                   "    }\n"
                   "    fun typedFn() {\n"
                   "        val other: () -> Int = ::helper\n"
                   "        other() // L-typed-fn\n"
                   "    }\n"
                   "    fun ref() {\n"
                   "        val other = ::helper\n"
                   "        other() // L-ref\n"
                   "    }\n"
                   "    fun lit() {\n"
                   "        val helper = 5\n"
                   "        helper() // L-literal\n"
                   "    }\n"
                   "    fun plain() {\n"
                   "        val helper: Plain = Plain()\n"
                   "        helper() // L-plain\n"
                   "        val other: String = \"x\"\n"
                   "        other() // L-string\n"
                   "    }\n"
                   "    fun inv() {\n"
                   "        val helper: Inv = Inv()\n"
                   "        helper() // L-invoke\n"
                   "    }\n"
                   "    fun unknown() {\n"
                   "        val helper = compute()\n"
                   "        helper() // L-unknown\n"
                   "    }\n"
                   "    fun nested() {\n"
                   "        run {\n"
                   "            val helper = { 2 }\n"
                   "            helper() // L-inner\n"
                   "        }\n"
                   "        helper() // L-outer\n"
                   "    }\n"
                   "    fun member() {\n"
                   "        val m = { 6 }\n"
                   "        m() // L-member\n"
                   "    }\n"
                   "    fun memberPlain() = m() // L-member-plain\n"
                   "}\n",
}


def test_kotlin_local_values_shadow_only_after_their_declaration(tmp_path):
    """0074 (K3): a local value is in scope only AFTER its declaration ends (never in its own initializer, never
    outside its block). A visible invocable local (lambda, callable reference, written function type, FunctionN, a type
    with an internal `invoke`) is the callee -- UNRESOLVED `kotlin_local_callable_value_call`; any other local
    (literal, plain class, kotlin / java type, unknown type) leaves the previous answer. Parameter shadowing (0060)
    is unchanged."""
    _, work = _analyze(tmp_path, KT_K3, "ktk3")
    rows = _rows(work, "call_graph_kotlin.json")
    use = KT + "Use.kt"

    def at(marker, name):
        return _named(rows, use, _line(KT_K3, use, marker), name)

    def internal(marker, name, target):
        r = at(marker, name)
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith(target), (marker, r)

    internal("L-init", "response", "Fns.kt#com.acme.response")
    internal("L-before", "helper", "Fns.kt#com.acme.helper")
    internal("L-outer", "helper", "Fns.kt#com.acme.helper")
    internal("L-literal", "helper", "Fns.kt#com.acme.helper")
    internal("L-plain", "helper", "Fns.kt#com.acme.helper")
    internal("L-string", "other", "Fns.kt#com.acme.other")
    internal("L-member-plain", "m", "Use.kt#com.acme.Use.m")
    for marker, name in (("L-lambda", "helper"), ("L-typed-fn", "other"), ("L-ref", "other"),
                         ("L-inner", "helper"), ("L-member", "m"), ("L-invoke", "helper")):
        r = at(marker, name)
        assert (r["status"], r["reason"]) == ("UNRESOLVED", "kotlin_local_callable_value_call"), (marker, r)
    # unknown local type: the e1aed36 answer is kept (a downgrade lost valid edges on ktor)
    internal("L-unknown", "helper", "Fns.kt#com.acme.helper")


# ------------------------------------------------------------------------------ 0075 (Rust typed receivers)

RS_TYPED = {
    "Cargo.toml": '[package]\nname = "typed"\nversion = "0.1.0"\nedition = "2021"\n',
    "src/lib.rs": "pub mod repo;\npub mod svc;\n",
    "src/repo.rs": "pub struct Repo { pub n: u32 }\n\n"
                   "impl Repo {\n    pub fn save(&self) -> u32 { self.n }\n"
                   "    pub fn same(&self, other: &Self) -> u32 {\n        other.save() // R-self-type\n    }\n}\n\n"
                   "pub struct Other;\n\nimpl Other {\n    pub fn save(&self) -> u32 { 0 }\n}\n\n"
                   "pub fn make() -> Other { Other }\n\n"
                   "pub trait Store {\n    fn put(&self) -> u32;\n}\n\n"
                   "impl Store for Repo {\n    fn put(&self) -> u32 { 1 }\n}\n\n"
                   "impl Store for Other {\n    fn put(&self) -> u32 { 2 }\n}\n\n"
                   "pub trait Shout {\n    fn shout(&self) -> usize;\n}\n\n"
                   "impl Shout for String {\n    fn shout(&self) -> usize { self.len() }\n}\n\n"
                   "pub struct Builder { pub n: u32 }\n\n"
                   "impl Builder {\n    pub fn new() -> Self { Builder { n: 0 } }\n"
                   "    pub fn step(&mut self) -> &mut Self { self.n += 1; self }\n"
                   "    pub fn build(&self) -> Repo { Repo { n: self.n } }\n}\n",
    "src/svc.rs": "use crate::repo::{Builder, Repo, Shout, Store};\n\n"
                  "pub struct Svc { pub repo: Repo, pub items: Vec<Repo>, pub boxed: Box<dyn Store> }\n\n"
                  "impl Svc {\n"
                  "    pub fn run(&self) -> usize {\n"
                  "        self.repo.save(); // R-field\n"
                  "        self.boxed.put(); // R-field-dyn\n"
                  "        self.items.len() // R-field-ext\n"
                  "    }\n"
                  "}\n\n"
                  "pub fn param(r: &Repo) -> u32 {\n    r.save() // R-param\n}\n\n"
                  "pub fn param_trait(r: &mut Repo) -> u32 {\n    r.put() // R-param-trait\n}\n\n"
                  "pub fn rebound(r: &Repo) -> u32 {\n    let r = crate::repo::make();\n    r.save() // R-rebound\n}\n\n"
                  "pub fn closure(r: &Repo) -> u32 {\n    let f = |r: &Repo| r.n;\n    f(r) + r.save() // R-closure\n}\n\n"
                  "pub fn generic<T: Store>(t: &T) -> u32 {\n    t.put() // R-generic\n}\n\n"
                  "pub fn dynamic(s: &dyn Store) -> u32 {\n    s.put() // R-dyn\n}\n\n"
                  "pub fn boxed(r: Box<Repo>) -> u32 {\n    let _c = r.clone_box(); // R-ptr-std\n    r.save() // R-box\n}\n\n"
                  "pub fn ext(s: &String) -> usize {\n    s.shout() + // R-shout\n    s.len() // R-ext\n}\n\n"
                  "pub fn chain() -> u32 {\n    Builder::new().step().step().build().n // R-chain\n}\n",
}


def test_rust_typed_receivers_resolve_through_the_type_path(tmp_path):
    """0075 (D-RS1): a method call on a never-rebound parameter with a written concrete type, on `self.field`
    (the struct's own field type) or on a `Self`-returning builder link resolves as `<Type>::<method>` through the
    `Type::f()` cascade. Type parameters, `dyn` traits, rebound or closure-shadowed names, smart-pointer std trait
    methods and internal traits implemented for external types never produce an edge or an EXTERNAL label."""
    _, work = _analyze(tmp_path, RS_TYPED, "rstyped")
    rows = _rows(work, "call_graph_rust.json")
    svc, repo = "src/svc.rs", "src/repo.rs"

    def at(marker, name, f=svc):
        return _named(rows, f, _line(RS_TYPED, f, marker), name)

    def internal(marker, name, target, f=svc):
        r = at(marker, name, f)
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith(target), (marker, r)
        return r

    internal("R-field", "save", "repo.rs#Repo.save")
    internal("R-param", "save", "repo.rs#Repo.save")
    internal("R-param-trait", "put", "repo.rs#Repo.put")
    internal("R-box", "save", "repo.rs#Repo.save")
    internal("R-self-type", "save", "repo.rs#Repo.save", repo)
    rows_chain = [r for r in rows if r["caller_file"] == svc and r["line"] == _line(RS_TYPED, svc, "R-chain")]
    by = {r.get("callee_name"): r for r in rows_chain}
    assert by["step"]["status"] == "RESOLVED_INTERNAL" and by["step"]["callee_symbol"].endswith("repo.rs#Builder.step"), rows_chain
    assert by["build"]["status"] == "RESOLVED_INTERNAL" and by["build"]["callee_symbol"].endswith("repo.rs#Builder.build"), rows_chain
    for marker, name in (("R-field-ext", "len"), ("R-ext", "len")):
        r = at(marker, name)
        assert (r["status"], r["reason"]) == ("EXTERNAL", "rust_typed_receiver_external_method"), (marker, r)
    for marker, name in (("R-rebound", "save"), ("R-closure", "save"), ("R-shout", "shout"),
                         ("R-field-dyn", "put"), ("R-generic", "put"), ("R-dyn", "put")):
        r = at(marker, name)
        assert r["status"] != "RESOLVED_INTERNAL" or not r["callee_symbol"].endswith("repo.rs#Repo." + name), (marker, r)
        assert r["status"] != "EXTERNAL", (marker, r)
    # `clone_box` is declared nowhere in the repository (CALLGRAPH-01, 0104): never an edge, and not a std claim; the only
    # EXTERNAL label it may carry is the declared-nowhere one.
    r = at("R-ptr-std", "clone_box")
    assert r["status"] != "RESOLVED_INTERNAL", r
    assert r["status"] != "EXTERNAL" or r["reason"] == "rust_method_not_declared_in_repository", r


# ------------------------------------------------------------------------------ 0076 (Python annotations / super)

PY_ANN = {
    "pkg/__init__.py": "",
    "pkg/models.py": "from typing import Protocol\nfrom abc import ABC, abstractmethod\n\n\n"
                     "class Cache:\n    def save(self, x):\n        return x\n\n    def load(self):\n        return 1\n\n\n"
                     "class FastCache(Cache):\n    def load(self):\n        return 2\n\n\n"
                     "class Store(Protocol):\n    def put(self) -> int: ...\n\n\n"
                     "class Base(ABC):\n    @abstractmethod\n    def run(self) -> int: ...\n\n\n"
                     "class Parent:\n    def hello(self):\n        return 0\n\n\n"
                     "class Child(Parent):\n    def hello(self):\n        return super().hello() + 1  # P-super\n\n\n"
                     "class Left(Parent):\n    def hello(self):\n        return super().hello()  # P-super-diamond\n\n\n"
                     "class Right(Parent):\n    pass\n\n\n"
                     "class Both(Left, Right):\n    pass\n\n\n"
                     "class Multi(Parent, Cache):\n    def load(self):\n        return super().load()  # P-super-multi\n",
    "pkg/use.py": "from typing import Optional\n\nfrom pkg.models import Base, Cache, FastCache, Store\n\n\n"
                  "def typed(c: Cache):\n    return c.save(1)  # P-ann\n\n\n"
                  "def overridden(c: Cache):\n    return c.load()  # P-ann-override\n\n\n"
                  "def optional(c: Optional[Cache]):\n    return c.save(2)  # P-ann-optional\n\n\n"
                  "def string(c: \"FastCache\"):\n    return c.save(3)  # P-ann-string\n\n\n"
                  "def proto(s: Store):\n    return s.put()  # P-ann-protocol\n\n\n"
                  "def abstract(b: Base):\n    return b.run()  # P-ann-abstract\n\n\n"
                  "def rebound(c: Cache, other):\n    c = other\n    return c.save(4)  # P-ann-rebound\n\n\n"
                  "class Svc:\n    def go(self, c: Cache):\n        return c.save(5)  # P-ann-method\n",
}


def test_python_annotated_receivers_and_super_calls(tmp_path):
    """0076 (D-PY1): a parameter annotated with an internal class resolves `p.m()` on that class when no
    structurally-proven internal subclass overrides `m` (else, since patch 0130, the declared target with the overrides listed); Protocol types
    and rebound parameters never get an edge. `super().m()` resolves along a single internal base
    unless an internal descendant has several bases (cooperative MRO)."""
    _, work = _analyze(tmp_path, PY_ANN, "pyann")
    rows = _rows(work, "call_graph_python.json")
    use, models = "pkg/use.py", "pkg/models.py"

    def at(marker, name, f=use):
        return _named(rows, f, _line(PY_ANN, f, marker), name)

    for marker in ("P-ann", "P-ann-optional", "P-ann-method"):
        r = at(marker, "save")
        assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_annotated_receiver_call"), (marker, r)
        assert r["callee_symbol"].endswith("models.py#Cache.save"), (marker, r)
    r = at("P-ann-string", "save")
    assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith("models.py#Cache.save"), r
    r = at("P-ann-override", "load")
    # Patch 0130 (owner decision 2026-11-11): the declared target is the edge; the overrides stay listed.
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_annotated_receiver_declared_method_dispatch"), r
    assert r["callee_symbol"].endswith("models.py#Cache.load"), r
    assert sorted(x.rsplit("#", 1)[1] for x in r["possible_callee_symbols"]) == ["FastCache.load", "Multi.load"], r
    r = at("P-ann-abstract", "run")
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_annotated_receiver_declared_method_dispatch"), r
    assert r["callee_symbol"].endswith("models.py#Base.run"), r
    for marker, name in (("P-ann-protocol", "put"), ("P-ann-rebound", "save")):
        r = at(marker, name)
        assert r["status"] != "RESOLVED_INTERNAL", (marker, r)
    r = at("P-super", "hello", models)
    assert (r["status"], r["reason"]) == ("RESOLVED_INTERNAL", "python_super_method_call"), r
    assert r["callee_symbol"].endswith("models.py#Parent.hello"), r
    for marker, name in (("P-super-diamond", "hello"), ("P-super-multi", "load")):
        r = at(marker, name, models)
        assert r["status"] != "RESOLVED_INTERNAL", (marker, r)


def test_python_hostile_string_annotations_are_plain_misses(tmp_path):
    """0078: a string annotation is untrusted text -- a huge / deeply nested one (RecursionError in ast.parse) is
    ignored; the file's other calls still resolve."""
    files = {
        "pkg/__init__.py": "",
        "pkg/m.py": "class Cache:\n    def save(self):\n        return 1\n\n\n"
                    "def deep(c: \"" + "a+" * 50000 + "a\"):\n    return c.save()  # H-deep\n\n\n"
                    "def nested(c: \"" + "(" * 150 + "Cache" + ")" * 150 + "\"):\n    return c.save()  # H-nested\n\n\n"
                    "def fine(c: Cache):\n    return c.save()  # H-fine\n",
    }
    _, work = _analyze(tmp_path, files, "pyhostile")
    rows = _rows(work, "call_graph_python.json")
    f = "pkg/m.py"
    r = _named(rows, f, _line(files, f, "H-fine"), "save")
    assert r["status"] == "RESOLVED_INTERNAL", r
    for marker in ("H-deep", "H-nested"):
        r = _named(rows, f, _line(files, f, marker), "save")
        assert r["status"] != "RESOLVED_INTERNAL", (marker, r)


def test_kotlin_call_reference_keeps_inline_attribute_values():
    """0079: CPython 3.12 keeps up to 29 instance attributes inline (321 bytes per frozen-dataclass instance); a 30th
    field moves every instance to a full dict (1,641 bytes) -- +150 MiB on ktor's call references. Per-reference
    facts that are rare belong in a per-file map (KotlinParsedFile.local_value_shadow_types)."""
    import dataclasses
    from analyzer.kotlin.parse_kotlin.models import KotlinCallReference, KotlinParsedFile

    assert len(dataclasses.fields(KotlinCallReference)) <= 29
    assert "local_value_shadow_types" in {f.name for f in dataclasses.fields(KotlinParsedFile)}
