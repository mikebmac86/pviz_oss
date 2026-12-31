# SPDX-License-Identifier: AGPL-3.0-only
"""Coverage of the syntax-mode languages (C / C++, Swift, Scala; 2026-12-03), measured on the new-language demos
(jq, leveldb, Alamofire, gitbucket): declarations the extractor used to drop and calls it could resolve from what the
source declares, without a compiler. Each case names the demo pattern it comes from."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    # C: types inside typedef / declarations (jq's `typedef struct {..} jv;`, `typedef struct block {..} block;`)
    "native/jv.h": (
        "typedef struct { int kind; } jv;\n"
        "typedef struct block { int n; } block;\n"
        "static const struct builtin { const char* name; } builtins[] = {{0}};\n"
    ),
    # C++: types nested in a class (leveldb's DBImpl::CompactionStats, DBIter::Direction)
    "cpp/db.h": (
        "namespace db {\n"
        "class DBImpl {\n"
        " public:\n"
        "  struct CompactionStats { void Add(int n) {} };\n"
        "  enum Direction { kForward, kReverse };\n"
        "};\n"
        "}\n"
    ),
    "cpp/db.cc": '#include "db.h"\n',
    # C++: `#if` in an initializer list and thread-safety annotation macros (leveldb's util/env_posix.cc)
    "cpp/env_posix.cc": (
        "namespace db {\n"
        "namespace {\n"
        "class Limiter {\n"
        " public:\n"
        "  Limiter(int max)\n"
        "      :\n"
        "#if !defined(NDEBUG)\n"
        "        max_(max),\n"
        "#endif\n"
        "        allowed_(max) {}\n"
        "  bool Acquire() LOCKS_EXCLUDED(mu_) { return true; }\n"
        " private:\n"
        "  int max_;\n"
        "  int allowed_ GUARDED_BY(mu_);\n"
        "  int queue_\n"
        "      GUARDED_BY(mu_);\n"
        "};\n"
        "class PosixEnv {\n"
        " public:\n"
        "  void Schedule() { limiter_.Acquire(); } // CPP-ANNOTATED\n"
        " private:\n"
        "  Limiter limiter_;\n"
        "};\n"
        "}  // namespace\n"
        "}\n"
    ),
    # C++: an export macro between `class` and the name (leveldb's `class LEVELDB_EXPORT DB {`)
    "cpp/api.h": (
        "namespace db {\n"
        "class DB_EXPORT Store {\n"
        " public:\n"
        "  void Put() {}\n"
        "  void Write() { Put(); } // CPP-EXPORT-SELF\n"
        "};\n"
        "struct DB_EXPORT Range : public Store {};\n"
        "}\n"
    ),
    # C++: receivers typed by their declaration (leveldb: `VersionSet* const versions_;`, `const Options& o`, locals)
    "cpp/versions.h": (
        "#include <memory>\n"
        "#include <string>\n"
        "namespace db {\n"
        "class Table { public: void Find() {} };\n"
        "class Slice { public: Slice(const char* d) {} };\n"
        "inline void UseSlice() { Slice(\"k\"); } // CPP-CTOR-CALL\n"
        "class VersionSet {\n"
        " public:\n"
        "  int LogNumber() { return 1; }\n"
        "};\n"
        "class Engine {\n"
        " public:\n"
        "  void Run(const VersionSet& vs, VersionSet* p);\n"
        " private:\n"
        "  VersionSet* const versions_;\n"
        "};\n"
        "void Engine::Run(const VersionSet& vs, VersionSet* p) {\n"
        "  vs.LogNumber(); // CPP-PARAM-REF\n"
        "  p->LogNumber(); // CPP-PARAM-PTR\n"
        "  versions_->LogNumber(); // CPP-FIELD\n"
        "  this->versions_->LogNumber(); // CPP-THIS-FIELD\n"
        "  VersionSet local;\n"
        "  local.LogNumber(); // CPP-LOCAL\n"
        "  std::unique_ptr<Table> t;\n"
        "  t->Find(); // CPP-SMART\n"
        "  std::string s;\n"
        "  s.size(); // CPP-STD\n"
        "  std::snprintf(nullptr, 0, \"x\"); // CPP-STD-FUNCTION\n"
        "}\n"
        "}\n"
    ),
    # C++: a call result typed by the callee's declared return type (leveldb: versions_->current()->Ref())
    "cpp/chain.h": (
        "namespace db {\n"
        "class Version { public: void Ref() {} };\n"
        "class Set {\n"
        " public:\n"
        "  Version* current() const { return v_; }\n"
        "  int count() const { return 0; }\n"
        " private:\n"
        "  Version* v_;\n"
        "};\n"
        "inline Set* MakeSet() { return nullptr; }\n"
        "inline void Use(Set* s) {\n"
        "  s->current()->Ref(); // CPP-CHAIN\n"
        "  s->current()\n"
        "    ->Ref(); // CPP-CHAIN-LINE\n"
        "  auto v = s->current();\n"
        "  v->Ref(); // CPP-AUTO-FROM-CALL\n"
        "  MakeSet()->count(); // CPP-FREE-FUNCTION-RESULT\n"
        "}\n"
        "}\n"
    ),
    # C++: a pure virtual interface (leveldb's Iterator) and a method declared in a header and defined in a .cc
    "cpp/iter.h": (
        "namespace db {\n"
        "class Iterator {\n"
        " public:\n"
        "  virtual ~Iterator();\n"
        "  virtual bool Valid() const = 0;\n"
        "  virtual void Next() = 0;\n"
        "};\n"
        "class Cursor {\n"
        " public:\n"
        "  void Step();\n"
        "};\n"
        "}\n"
    ),
    # C++: an unqualified call to a member of a base class (leveldb's test fixtures and Env wrappers)
    "cpp/derived.h": (
        "namespace db {\n"
        "class Fixture {\n"
        " public:\n"
        "  void Reopen() {}\n"
        "};\n"
        "class Other { public: void Unrelated() {} };\n"
        "class Derived : public Fixture {\n"
        " public:\n"
        "  void Run() {\n"
        "    Reopen(); // CPP-INHERITED\n"
        "    Unrelated(); // CPP-NOT-A-BASE\n"
        "  }\n"
        "};\n"
        "}\n"
    ),
    # C++: the body of a gtest TEST_F calls the fixture's members (leveldb's db_test.cc: Put, Get, Reopen)
    "cpp/derived_test.cc": (
        '#include "derived.h"\n'
        "namespace db {\n"
        "TEST_F(Fixture, ReopensTwice) {\n"
        "  Reopen(); // CPP-GTEST-FIXTURE\n"
        "}\n"
        "}\n"
    ),
    # C++: separate programs each define their own class of one name (leveldb's benchmark binaries)
    "cpp/bench_a.cc": (
        "namespace db {\n"
        "class Benchmark {\n"
        " public:\n"
        "  void Open() {}\n"
        "  void Run() { Open(); } // CPP-BENCH-A\n"
        "};\n"
        "static int Trim(int n) { return n; }\n"
        "int Main() { return Trim(1); } // CPP-BENCH-A-STATIC\n"
        "}\n"
    ),
    "cpp/bench_b.cc": (
        "namespace db {\n"
        "class Benchmark {\n"
        " public:\n"
        "  void Open();\n"
        "  void Run() { Open(); } // CPP-BENCH-B\n"
        "};\n"
        "void Benchmark::Open() {}\n"
        "static int Trim(int n) { return n; }\n"
        "int Main2() { return Trim(2); } // CPP-BENCH-B-STATIC\n"
        "}\n"
    ),
    "cpp/iter.cc": (
        '#include "iter.h"\n'
        "namespace db {\n"
        "void Cursor::Step() {}\n"
        "void Scan(Iterator* it, Cursor* c) {\n"
        "  it->Next(); // CPP-PURE-VIRTUAL\n"
        "  c->Step(); // CPP-DECLARED-AND-DEFINED\n"
        "}\n"
        "}\n"
    ),
    # C: a call to a name the repository declares nowhere (jq: libc's fprintf) is external; a repository macro is not
    "native/log.c": (
        "#include <stdio.h>\n"
        "#define LOG_OK(x) (x)\n"
        "void report(int n) {\n"
        "  fprintf(stderr, \"%d\", n); // C-LIBC\n"
        "  LOG_OK(n); // C-REPO-MACRO\n"
        "}\n"
        "void each(int (*visit)(int), int n) {\n"
        "  visit(n); // C-FUNCTION-POINTER-PARAM\n"
        "  int (*local)(int) = visit;\n"
        "  local(n); // C-FUNCTION-POINTER-LOCAL\n"
        "}\n"
    ),
    # Scala: gitbucket's controllers (mixed-in and self-type service traits, wildcard-imported utility objects)
    "jvm/src/util/StringUtil.scala": (
        "package app.util\n"
        "object StringUtil {\n"
        "  def urlEncode(s: String): String = s\n"
        "}\n"
    ),
    "jvm/src/service/Services.scala": (
        "package app.service\n"
        "trait RepositoryService { def getRepository(name: String): Repo = new Repo(name) }\n"
        "trait AccountService { def getAccount(name: String): Option[String] = None }\n"
        "class Repo(val name: String) { def owner(): String = name }\n"
        "trait ControllerBase { def html(s: String): String = s }\n"
        "case class ApiUser(login: String)\n"
        "object ApiUser { def apply(r: Repo): ApiUser = ApiUser(r.name) }\n"
        "class Tokens(tag: String) { def filter(): Unit = () }\n"
        "trait Profile { val Tokens = TableQuery[Tokens] }\n"
        "trait TokenComponent { lazy val Keys = TableQuery[Tokens]; def keyCount(): Int = 0 }\n"
        "object Db extends Profile with TokenComponent\n"
    ),
    "jvm/src/controller/RepoController.scala": (
        "package app.controller\n"
        "import app.service._\n"
        "import app.util.StringUtil._\n"
        "import app.service.Db._\n"
        "trait RepoControllerBase extends ControllerBase with RepositoryService with Profile {\n"
        "  self: AccountService =>\n"
        "  val cache: Repo = new Repo(\"c\")\n"
        "  def show(name: String, other: Repo): String = {\n"
        "    getRepository(name) // SCALA-MIXIN\n"
        "    getAccount(name) // SCALA-SELF-TYPE\n"
        "    html(name) // SCALA-BASE\n"
        "    urlEncode(name) // SCALA-WILDCARD-IMPORT\n"
        "    other.owner() // SCALA-PARAM\n"
        "    cache.owner() // SCALA-FIELD\n"
        "    val r = new Repo(name)\n"
        "    r.owner() // SCALA-LOCAL-NEW\n"
        "    val f = (x: String) => x\n"
        "    f(name) // SCALA-LOCAL-FUNCTION\n"
        "    println(name) // SCALA-LIBRARY\n"
        "    ApiUser(other) // SCALA-APPLY\n"
        "    val found = getRepository(name)\n"
        "    found.owner() // SCALA-LOCAL-FROM-CALL\n"
        "    getRepository(name).owner() // SCALA-CHAIN\n"
        "    getRepository(name)\n"
        "      .owner() // SCALA-CHAIN-LINE\n"
        "    Git.open(name) // SCALA-LIBRARY-OBJECT\n"
        "    Keys.filter() // SCALA-TABLE-QUERY\n"
        "    Tokens.filter() // SCALA-VAL-NAMED-LIKE-CLASS\n"
        "    keyCount() // SCALA-IMPORTED-OBJECT-LINEAGE\n"
        "    name\n"
        "  }\n"
        "}\n"
    ),
    # Swift: `#if` between the members of a type (Alamofire's Session / ServerTrustManager / Instant)
    "ios/Session.swift": (
        "import Foundation\n"
        "open class Session: @unchecked Sendable {\n"
        "    let label: String\n"
        "    init(label: String) { self.label = label }\n"
        "    #if canImport(Darwin)\n"
        "    func start() { self.log() } // SWIFT-IFDEF-SELF\n"
        "    #else\n"
        "    func start() {}\n"
        "    #endif\n"
        "    func log() {}\n"
        "}\n"
        "func boot() { _ = Session(label: \"x\") } // SWIFT-IFDEF-NEW\n"
    ),
    # Swift: a freestanding macro as a default argument turns the whole file into one parse error (swift-argument-parser's
    # test helpers); its helper is then "declared nowhere" for every caller (2026-12-12)
    "ios/Helpers.swift": (
        "public func expectParse(_ arguments: [String],\n"
        "                        sourceLocation: SourceLocation = #_sourceLocation) {\n"
        "    #expect(arguments.isEmpty == false, sourceLocation: sourceLocation)\n"
        "}\n"
    ),
    "ios/UsesHelpers.swift": (
        "func runIt() {\n"
        "    expectParse([\"a\"]) // SWIFT-MACRO-HELPER\n"
        "}\n"
    ),
    # Swift: call results typed by declared return types (Alamofire: AF.request(..).validate().response(..))
    "ios/Chain.swift": (
        "public let AF = Pool.shared\n"
        "class Task {\n"
        "    func validate() -> Self { return self }\n"
        "    func response() {}\n"
        "    func receive(subscriber: Int, at index: Int = 0) {}\n"
        "    func check() {\n"
        "        receive(subscriber: 1) // SWIFT-LABELS-FIT\n"
        "        self.receive(subscriber: 1, at: 2) // SWIFT-LABELS-FIT-DEFAULTED\n"
        "        receive(on: 1) // SWIFT-LABELS-DO-NOT-FIT\n"
        "    }\n"
        "}\n"
        "class Pool {\n"
        "    static let shared = Pool()\n"
        "    func request(_ url: String) -> Task { return Task() }\n"
        "    func run() {\n"
        "        let t = request(\"a\")\n"
        "        t.response() // SWIFT-LOCAL-FROM-CALL\n"
        "        AF.request(\"b\").validate().response() // SWIFT-GLOBAL-CHAIN-SELF\n"
        "        Pool.shared.request(\"c\").response() // SWIFT-STATIC-PROPERTY-CHAIN\n"
        "        request(\"d\")\n"
        "            .validate()\n"
        "            .response() // SWIFT-CHAIN-LINE\n"
        "        let kept = stored(Pool())\n"
        "        kept.run() // SWIFT-GENERIC-PASSTHROUGH\n"
        "        make().response() // SWIFT-GENERIC-RESULT\n"
        "    }\n"
        "    func make<R>() -> R { fatalError() }\n"
        "}\n"
        "class Sub: Pool {\n"
        "    override func run() { super.run() } // SWIFT-SUPER\n"
        "}\n"
        "func stored<T: AnyObject>(_ object: T) -> T { object }\n"
    ),
    # Swift: receivers typed by declarations, inherited and protocol-extension members, names declared nowhere
    "ios/Request.swift": (
        "import Foundation\n"
        "protocol Retrier { func retry() }\n"
        "extension Retrier { func backoff() {} }\n"
        "class Request {\n"
        "    func resume() {}\n"
        "}\n"
        "final class DataRequest: Request, Retrier {\n"
        "    let session: Session\n"
        "    var delegate: Session?\n"
        "    init(session: Session) { self.session = session }\n"
        "    func retry() {}\n"
        "    func run(_ other: Request, label: String) {\n"
        "        other.resume() // SWIFT-PARAM\n"
        "        session.log() // SWIFT-PROPERTY\n"
        "        self.session.log() // SWIFT-SELF-PROPERTY\n"
        "        delegate?.log() // SWIFT-OPTIONAL\n"
        "        let local = Session(label: label)\n"
        "        local.log() // SWIFT-LOCAL-INIT\n"
        "        let typed: Request = other\n"
        "        typed.resume() // SWIFT-LOCAL-TYPED\n"
        "        resume() // SWIFT-INHERITED\n"
        "        backoff() // SWIFT-PROTOCOL-EXTENSION\n"
        "        print(label) // SWIFT-STDLIB\n"
        "    }\n"
        "    func finish(completion: @escaping () -> Void) {\n"
        "        completion() // SWIFT-CLOSURE-PARAM\n"
        "        let done = { completion() }\n"
        "        done() // SWIFT-CLOSURE-LOCAL\n"
        "        [1].forEach { item in item.advanced(by: 1); handler() } // SWIFT-CLOSURE-ARG\n"
        "    }\n"
        "}\n"
    ),
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("le03")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="le03-syntax-coverage")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _calls(bundle, file, marker):
    line = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if ln.rstrip().endswith(marker))
    resolved = [e for e in bundle["call_graph"]["edges"] if e["caller_symbol"].startswith(file + "#") and line in e["lines"]]
    other = [r for st in ("unresolved", "ambiguous", "external", "dynamic", "macro") for r in bundle["call_graph"]["diagnostics"][st]
             if r["caller_symbol"].startswith(file + "#") and r["line"] == line]
    return resolved, other


def _types(bundle, file):
    return set(bundle["nodes"][file].get("declared_types") or [])


def test_c_typedef_and_declaration_types_are_declared(bundle):
    assert {"jv", "block", "builtin"} <= _types(bundle, "native/jv.h")


def test_cpp_nested_types_are_declared(bundle):
    fq = set(bundle["nodes"]["cpp/db.h"].get("declared_types_fq") or [])
    assert {"db::DBImpl", "db::DBImpl::CompactionStats", "db::DBImpl::Direction"} <= fq, fq


def test_cpp_types_after_an_ifdef_initializer_and_annotations_are_declared(bundle):
    fq = set(bundle["nodes"]["cpp/env_posix.cc"].get("declared_types_fq") or [])
    assert {"db::Limiter", "db::PosixEnv"} <= fq, fq


def test_cpp_exported_types_are_declared(bundle):
    fq = set(bundle["nodes"]["cpp/api.h"].get("declared_types_fq") or [])
    assert {"db::Store", "db::Range"} <= fq, fq


def test_a_swift_file_with_a_freestanding_macro_keeps_its_declarations(bundle):
    """2026-12-12: `sourceLocation: SourceLocation = #_sourceLocation` made the whole file one ERROR; the helper it
    declares is found, and its caller reaches it instead of calling a library."""
    assert bundle["nodes"]["ios/Helpers.swift"]["parse_status"] != "error"
    resolved, other = _calls(bundle, "ios/UsesHelpers.swift", "// SWIFT-MACRO-HELPER")
    assert [e["callee_symbol"] for e in resolved] == ["ios/Helpers.swift#expectParse"], (resolved, other)


def test_swift_type_with_conditional_members_is_declared(bundle):
    assert "Session" in _types(bundle, "ios/Session.swift")


@pytest.mark.parametrize("file, marker, callee", [
    ("cpp/api.h", "// CPP-EXPORT-SELF", "cpp/api.h#db::Store::Put"),
    ("cpp/env_posix.cc", "// CPP-ANNOTATED", "cpp/env_posix.cc#db::Limiter::Acquire"),
    ("cpp/versions.h", "// CPP-PARAM-REF", "cpp/versions.h#db::VersionSet::LogNumber"),
    ("cpp/versions.h", "// CPP-PARAM-PTR", "cpp/versions.h#db::VersionSet::LogNumber"),
    ("cpp/versions.h", "// CPP-FIELD", "cpp/versions.h#db::VersionSet::LogNumber"),
    ("cpp/versions.h", "// CPP-THIS-FIELD", "cpp/versions.h#db::VersionSet::LogNumber"),
    ("cpp/versions.h", "// CPP-LOCAL", "cpp/versions.h#db::VersionSet::LogNumber"),
    ("cpp/versions.h", "// CPP-SMART", "cpp/versions.h#db::Table::Find"),
    ("cpp/versions.h", "// CPP-CTOR-CALL", "cpp/versions.h#db::Slice::Slice"),
    ("cpp/derived.h", "// CPP-INHERITED", "cpp/derived.h#db::Fixture::Reopen"),
    ("cpp/derived_test.cc", "// CPP-GTEST-FIXTURE", "cpp/derived.h#db::Fixture::Reopen"),
    ("cpp/chain.h", "// CPP-CHAIN", "cpp/chain.h#db::Version::Ref"),
    ("cpp/chain.h", "// CPP-AUTO-FROM-CALL", "cpp/chain.h#db::Version::Ref"),
    ("cpp/chain.h", "// CPP-FREE-FUNCTION-RESULT", "cpp/chain.h#db::Set::count"),
    ("cpp/iter.cc", "// CPP-PURE-VIRTUAL", "cpp/iter.h#db::Iterator::Next"),
    ("cpp/iter.cc", "// CPP-DECLARED-AND-DEFINED", "cpp/iter.cc#db::Cursor::Step"),
    ("ios/Session.swift", "// SWIFT-IFDEF-SELF", "ios/Session.swift#Session.log"),
    ("ios/Session.swift", "// SWIFT-IFDEF-NEW", "ios/Session.swift#Session.init"),
    ("ios/Chain.swift", "// SWIFT-LOCAL-FROM-CALL", "ios/Chain.swift#Task.response"),
    ("ios/Chain.swift", "// SWIFT-GLOBAL-CHAIN-SELF", "ios/Chain.swift#Task.response"),
    ("ios/Chain.swift", "// SWIFT-STATIC-PROPERTY-CHAIN", "ios/Chain.swift#Task.response"),
    ("ios/Chain.swift", "// SWIFT-GENERIC-PASSTHROUGH", "ios/Chain.swift#Pool.run"),
    ("ios/Chain.swift", "// SWIFT-SUPER", "ios/Chain.swift#Pool.run"),
    ("ios/Chain.swift", "// SWIFT-LABELS-FIT", "ios/Chain.swift#Task.receive"),
    ("ios/Chain.swift", "// SWIFT-LABELS-FIT-DEFAULTED", "ios/Chain.swift#Task.receive"),
    ("ios/Request.swift", "// SWIFT-PARAM", "ios/Request.swift#Request.resume"),
    ("ios/Request.swift", "// SWIFT-PROPERTY", "ios/Session.swift#Session.log"),
    ("ios/Request.swift", "// SWIFT-SELF-PROPERTY", "ios/Session.swift#Session.log"),
    ("ios/Request.swift", "// SWIFT-OPTIONAL", "ios/Session.swift#Session.log"),
    ("ios/Request.swift", "// SWIFT-LOCAL-INIT", "ios/Session.swift#Session.log"),
    ("ios/Request.swift", "// SWIFT-LOCAL-TYPED", "ios/Request.swift#Request.resume"),
    ("ios/Request.swift", "// SWIFT-INHERITED", "ios/Request.swift#Request.resume"),
    ("ios/Request.swift", "// SWIFT-PROTOCOL-EXTENSION", "ios/Request.swift#Retrier.backoff"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-MIXIN", "jvm/src/service/Services.scala#app.service.RepositoryService.getRepository"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-SELF-TYPE", "jvm/src/service/Services.scala#app.service.AccountService.getAccount"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-BASE", "jvm/src/service/Services.scala#app.service.ControllerBase.html"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-WILDCARD-IMPORT", "jvm/src/util/StringUtil.scala#app.util.StringUtil.urlEncode"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-PARAM", "jvm/src/service/Services.scala#app.service.Repo.owner"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-FIELD", "jvm/src/service/Services.scala#app.service.Repo.owner"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-LOCAL-NEW", "jvm/src/service/Services.scala#app.service.Repo.owner"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-APPLY", "jvm/src/service/Services.scala#app.service.ApiUser.apply"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-IMPORTED-OBJECT-LINEAGE", "jvm/src/service/Services.scala#app.service.TokenComponent.keyCount"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-LOCAL-FROM-CALL", "jvm/src/service/Services.scala#app.service.Repo.owner"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-CHAIN", "jvm/src/service/Services.scala#app.service.Repo.owner"),
])
def test_calls_resolve(bundle, file, marker, callee):
    resolved, other = _calls(bundle, file, marker)
    assert callee in {e["callee_symbol"] for e in resolved}, (resolved, other)


@pytest.mark.parametrize("file, marker", [
    ("cpp/versions.h", "// CPP-STD"),
    ("native/log.c", "// C-LIBC"),
    ("cpp/versions.h", "// CPP-STD-FUNCTION"),
    ("ios/Request.swift", "// SWIFT-STDLIB"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-LIBRARY"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-LIBRARY-OBJECT"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-TABLE-QUERY"),
])
def test_a_receiver_typed_outside_the_repository_is_external(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert not resolved and other, (resolved, other)
    assert all(r in bundle["call_graph"]["diagnostics"]["external"] for r in other), other


@pytest.mark.parametrize("file, marker", [
    ("cpp/derived.h", "// CPP-NOT-A-BASE"),
    ("ios/Chain.swift", "// SWIFT-LABELS-DO-NOT-FIT"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-VAL-NAMED-LIKE-CLASS"),
])
def test_a_member_of_an_unrelated_type_is_not_guessed(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert not resolved and other, (resolved, other)


@pytest.mark.parametrize("file, marker", [
    ("ios/Request.swift", "// SWIFT-CLOSURE-PARAM"),
    ("ios/Request.swift", "// SWIFT-CLOSURE-LOCAL"),
    ("native/log.c", "// C-FUNCTION-POINTER-PARAM"),
    ("native/log.c", "// C-FUNCTION-POINTER-LOCAL"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-LOCAL-FUNCTION"),
])
def test_a_call_to_a_local_closure_is_not_called_external(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    ext = bundle["call_graph"]["diagnostics"]["external"]
    assert not resolved and other and not [r for r in other if r in ext], (resolved, other)


@pytest.mark.parametrize("file, marker, callee, first_line_marker", [
    ("ios/Chain.swift", "// SWIFT-CHAIN-LINE", "ios/Chain.swift#Task.response", '        request("d")'),
    ("cpp/chain.h", "// CPP-CHAIN-LINE", "cpp/chain.h#db::Version::Ref", "  s->current()"),
    ("jvm/src/controller/RepoController.scala", "// SCALA-CHAIN-LINE", "jvm/src/service/Services.scala#app.service.Repo.owner",
     "    getRepository(name)"),
])
def test_a_chained_call_is_recorded_on_its_own_line(bundle, file, marker, callee, first_line_marker):
    # the chain starts on an earlier line; the member call belongs to the line that names it
    resolved, other = _calls(bundle, file, marker)
    assert callee in {e["callee_symbol"] for e in resolved}, (resolved, other)
    first = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if ln.rstrip() == first_line_marker)
    on_first = [e for e in bundle["call_graph"]["edges"] if e["caller_file"] == file and first in e["lines"]
                and e["callee_symbol"] == callee]
    assert not on_first, on_first


@pytest.mark.parametrize("file, marker", [
    ("cpp/bench_a.cc", "// CPP-BENCH-A"),
    ("cpp/bench_b.cc", "// CPP-BENCH-B"),
    ("cpp/bench_a.cc", "// CPP-BENCH-A-STATIC"),
    ("cpp/bench_b.cc", "// CPP-BENCH-B-STATIC"),
])
def test_same_named_classes_of_separate_programs_stay_in_their_file(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert resolved and {e["callee_file"] for e in resolved} == {file}, (resolved, other)


def test_a_generic_result_is_not_a_type_outside_the_repository(bundle):
    # `make<R>() -> R`: R is a type parameter, so `.response()` on the result is unknown, not external
    resolved, other = _calls(bundle, "ios/Chain.swift", "// SWIFT-GENERIC-RESULT")
    go = [r for r in other if r["callee_name"] == "response"]
    assert go and not [r for r in go if r in bundle["call_graph"]["diagnostics"]["external"]], other


def test_a_call_to_a_repository_macro_is_not_called_external(bundle):
    resolved, other = _calls(bundle, "native/log.c", "// C-REPO-MACRO")
    assert other and not [r for r in other if r in bundle["call_graph"]["diagnostics"]["external"]], other
    assert [r["callee_name"] for r in bundle["call_graph"]["diagnostics"]["macro"] if r in other] == ["LOG_OK"], other  # 2026-12-12: MACRO
