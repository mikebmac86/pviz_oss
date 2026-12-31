# SPDX-License-Identifier: AGPL-3.0-only
"""Syntax-mode languages (C / C++, Swift, Scala): the defects found by the review of 2026-12-03. Each case is an
input that produced a wrong declaration, a wrong resolved call, a wrong "outside the repository" label or an
unbounded run before its fix."""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest


def _extract():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.treesitter_structural import extract
    return extract


# --- source rewriting before the parse -------------------------------------------------------------------------------

@pytest.mark.parametrize("line", [b"class URL final {", b"struct RGB final : Base {", b"struct POINT p{1, 2};"])
def test_a_type_named_in_capitals_is_not_taken_for_an_export_macro(line):
    x = _extract()
    assert x._CPP_TYPE_MACRO.search(line) is None


@pytest.mark.parametrize("line, kept", [
    (b"class LEVELDB_EXPORT DB {", b"DB {"), (b"struct XYZ_API Range : Base {", b"Range : Base {"),
    (b"class DLLEXPORT Foo final {", b"Foo final {"),
])
def test_an_export_macro_is_blanked(line, kept):
    out = _extract()._cpp_without_type_macros(line)
    assert len(out) == len(line) and out.endswith(kept) and b"EXPORT" not in out and b"API" not in out


@pytest.mark.parametrize("text", [
    b"  return MAX(a, b);", b"  if (ok) CHECK(x);", b"  else\n    FAIL(msg);", b"  do STEP(i); while (0);",
    b"// a comment word\n  TEST_F(Fix, Name) {", b"  while (more(it)) ADVANCE(it);",
])
def test_a_macro_call_statement_is_not_blanked(text):
    assert _extract()._cpp_relaxed(text) == text


@pytest.mark.parametrize("text", [
    b"  bool Acquire() LOCKS_EXCLUDED(mu_) { return true; }", b"  int allowed_ GUARDED_BY(mu_);",
    b"  std::set<int> files_\n      GUARDED_BY(mu_);", b"  void f()\n      LOCKS_EXCLUDED(mu_) {",
])
def test_an_annotation_macro_after_a_declarator_is_blanked(text):
    out = _extract()._cpp_relaxed(text)
    assert out != text and len(out) == len(text) and out.count(b"\n") == text.count(b"\n") and b"mu_)" not in out


def test_blanking_is_linear_in_a_long_run_of_blanks():
    x = _extract()
    started = time.monotonic()
    x._cpp_relaxed(b"a" + b" " * 2_000_000 + b"\nb")
    x._cpp_relaxed(b"f(a) AAA(x);\n" * 150_000)
    assert time.monotonic() - started < 5


# --- whole analyses ----------------------------------------------------------------------------------------------------

FILES = {
    # a Latin-1 byte in a comment (0xFC) must not shift the names read after it
    "legacy/conv.c": b"/* (c) M\xfcller */\nint convert_value(int x) { return x + 1; }\n"
                     b"int run_all(int x) { return convert_value(x); } // LATIN1-CALL\n",
    "legacy/empty.c": b"",
    # `final` after a type named in capitals
    "cppx/url.h": b"class URL final {\n public:\n  int Port() const { return 80; }\n};\n",
    "cppx/url.cc": b'#include "url.h"\nint port_of(const URL& u) { return u.Port(); } // FINAL-TYPE\n',
    # gtest: the fixture's header sorts after the test file; a test named like a fixture helper; a test named like
    # a free function another test calls
    "gt/zz_fixture.h": b"void Sleep(int ms);\nclass CacheTest {\n public:\n  bool Erase(int k) { return k > 0; }\n"
                       b"  void Insert(int k) {}\n};\n",
    "gt/sleep.cc": b'#include "zz_fixture.h"\nvoid Sleep(int ms) {}\n',
    "gt/cache_test.cc": b'#include "zz_fixture.h"\n'
                        b"TEST_F(CacheTest, Erase) {\n"
                        b"  Insert(1); // GTEST-HELPER\n"
                        b"  Erase(1); // GTEST-SAME-NAME\n"
                        b"}\n"
                        b"TEST_F(CacheTest, Sleep) {\n  Insert(2);\n}\n"
                        b"TEST_F(CacheTest, Other) {\n"
                        b"  Sleep(1); // GTEST-FREE-FUNCTION\n"
                        b"}\n",
    # a parameter or local that is called shadows a member, a type and a function of the same name
    "shadow/worker.h": b"#include <functional>\n"
                       b"void notify();\n"
                       b"class Worker {\n public:\n  void done() {}\n"
                       b"  void Run(std::function<void()> done) {\n"
                       b"    done(); // CPP-SHADOW-MEMBER\n"
                       b"  }\n"
                       b"  void Tell(void (*notify)()) {\n"
                       b"    notify(); // CPP-SHADOW-FUNCTION\n"
                       b"  }\n"
                       b"  void Finish() {\n"
                       b"    done(); // CPP-MEMBER\n"
                       b"  }\n};\n",
    "shadow/worker.cc": b'#include "worker.h"\nvoid notify() {}\n',
    "shadow/Loader.swift": b"class Loader {\n"
                           b"  func completion() {}\n"
                           b"  func load(completion: () -> Void) {\n"
                           b"    completion() // SWIFT-SHADOW-MEMBER\n"
                           b"  }\n"
                           b"  func finish() {\n"
                           b"    completion() // SWIFT-MEMBER\n"
                           b"  }\n}\n",
    # a template / type parameter named like a repository type; a qualified name of another library's type
    "gen/iter.h": b"namespace kv {\nclass Iterator {\n public:\n  void Next() {}\n};\n"
                  b"class Status {\n public:\n  bool ok() const { return true; }\n};\n}\n",
    "gen/algo.h": b'#include "iter.h"\n'
                  b"template <typename Iterator>\nvoid Advance(Iterator it) {\n"
                  b"  it.Next(); // CPP-GENERIC-NAMED-LIKE-A-TYPE\n"
                  b"}\n",
    "gen/use.cc": b'#include "iter.h"\nnamespace kv {\n'
                  b"void Walk(Iterator* it) {\n"
                  b"  it->Next(); // CPP-REAL-TYPE\n"
                  b"}\n"
                  b"bool Rpc(grpc::Status s, kv::Status t) {\n"
                  b"  s.ok(); // CPP-OTHER-QUALIFIER\n"
                  b"  return t.ok(); // CPP-OWN-QUALIFIER\n"
                  b"}\n}\n",
    "gen/Response.swift": b"struct Response {\n  func validate() {}\n}\n"
                          b"func handle<Response: Decodable>(r: Response) {\n"
                          b"  r.validate() // SWIFT-GENERIC-NAMED-LIKE-A-TYPE\n"
                          b"}\n",
    "gen/Date.scala": b"package gen\n\nclass Date {\n  def getTime(): Long = 0L\n}\n"
                      b"object Clock {\n"
                      b"  def now(): Long = {\n"
                      b"    val d = new java.util.Date()\n"
                      b"    d.getTime() // SCALA-OTHER-QUALIFIER\n"
                      b"  }\n"
                      b"  def own(d: gen.Date): Long = {\n"
                      b"    d.getTime() // SCALA-OWN-QUALIFIER\n"
                      b"  }\n}\n",
    # names the repository declares that are not functions: they are not "declared nowhere"
    "val/conn.h": b"typedef struct conn_s conn_t;\n"
                  b"struct ops { int (*read)(int); };\n"
                  b"struct conn_s { struct ops* ops; int fd; };\n"
                  b"int conn_fd(conn_t* c);\n"
                  b"int missing_body(int x);\n",
    "val/conn.c": b'#include "conn.h"\n'
                  b"static int (*handler)(int);\n"
                  b"int conn_fd(conn_t* c) { return c->fd; }\n"
                  b"int conn_read(conn_t* self, int n) {\n"
                  b"  return self->ops->read(n); // C-FUNCTION-TABLE\n"
                  b"}\n"
                  b"int run(int x) {\n"
                  b"  handler(x); // C-FILE-SCOPE-POINTER\n"
                  b"  missing_body(x); // C-PROTOTYPE-ONLY\n"
                  b"  return puts(\"x\"); // C-LIBC\n"
                  b"}\n",
    "val/table.h": b"class HashTable {\n public:\n  void Insert(int k) {}\n};\n"
                   b"using Table = HashTable;\ntypedef HashTable OldTable;\n",
    "val/table.cc": b'#include "table.h"\n#include <vector>\n#include <functional>\n'
                    b"void Fill(Table* t, OldTable& o, std::vector<std::function<void()>>& cbs) {\n"
                    b"  t->Insert(1); // CPP-USING-ALIAS\n"
                    b"  o.Insert(2); // CPP-TYPEDEF-ALIAS\n"
                    b"  for (auto& cb : cbs) cb(); // CPP-RANGE-FOR\n"
                    b"  auto g = [](std::function<void()> q) {\n"
                    b"    q(); // CPP-LAMBDA-PARAM\n"
                    b"  };\n"
                    b"}\n",
    "val/Curl.swift": b"import Foundation\n\n"
                      b"extension URLRequest {\n  func asCurl() -> String { return \"\" }\n}\n"
                      b"typealias Handle = Session\n"
                      b"class Session {\n"
                      b"  let handler: (Int) -> Void = { _ in }\n"
                      b"  func open() {}\n"
                      b"  func go(r: URLRequest, h: Handle) {\n"
                      b"    handler(1) // SWIFT-FUNCTION-PROPERTY\n"
                      b"    _ = r.asCurl() // SWIFT-EXTENSION-MEMBER\n"
                      b"    r.setValue(\"a\", forHTTPHeaderField: \"b\") // SWIFT-EXTENDED-TYPE-OWN-MEMBER\n"
                      b"    h.open() // SWIFT-TYPEALIAS\n"
                      b"  }\n}\n",
    # a macro defined inside code the C grammar cannot read (a generated parser) is still the repository's own
    "val/parser.c": b"int yyparse(int n) {\n"
                    b"  @@ generated code the grammar cannot read @@ {{{\n"
                    b"#define YYFAIL(msg) do { n = 0; } while (0)\n"
                    b"  return n;\n"
                    b"}\n",
    "val/uses_macro.c": b"int after(int n) {\n"
                        b"  YYFAIL(\"x\"); // C-MACRO-IN-UNPARSED-CODE\n"
                        b"  return n;\n"
                        b"}\n",
    # a file that imports another library's type of the same simple name as a repository type
    "gen/Repository.scala": b"package gen.model\n\nclass Repository {\n  def close(): Unit = ()\n}\n",
    "gen/GitUse.scala": b"package gen.git\n\nimport org.eclipse.jgit.lib.Repository\n\nobject GitUse {\n"
                        b"  def shut(r: Repository): Unit = {\n"
                        b"    r.close() // SCALA-IMPORTED-FOREIGN-TYPE\n"
                        b"  }\n}\n",
    "gen/OwnUse.scala": b"package gen.app\n\nimport gen.model.Repository\n\nobject OwnUse {\n"
                        b"  def shut(r: Repository): Unit = {\n"
                        b"    r.close() // SCALA-IMPORTED-OWN-TYPE\n"
                        b"  }\n}\n",
    "shadow/C.scala": b"package shadow\n\nclass C {\n"
                      b"  def handler(i: Int): Unit = ()\n"
                      b"  def f(handler: Int => Unit): Unit = {\n"
                      b"    handler(1) // SCALA-SHADOW-MEMBER\n"
                      b"  }\n"
                      b"  def g(): Unit = {\n"
                      b"    handler(2) // SCALA-MEMBER\n"
                      b"  }\n}\n",
}


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("le04")
    root = tmp / "repo"
    for rel, data in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_bytes(data)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="le04-syntax-review")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _calls(bundle, file, marker):
    text = FILES[file].decode("utf-8", errors="replace")
    line = next(i for i, ln in enumerate(text.splitlines(), 1) if ln.rstrip().endswith(marker))
    resolved = [e for e in bundle["call_graph"]["edges"] if e["caller_symbol"].startswith(file + "#") and line in e["lines"]]
    other = [r for st in ("unresolved", "ambiguous", "external", "dynamic", "macro")
             for r in bundle["call_graph"]["diagnostics"].get(st, [])
             if r["caller_symbol"].startswith(file + "#") and r["line"] == line]
    return resolved, other


def _callees(bundle, file, marker):
    return {e["callee_symbol"] for e in _calls(bundle, file, marker)[0]}


def _external(bundle, file, marker):
    ext = bundle["call_graph"]["diagnostics"]["external"]
    return [r for r in _calls(bundle, file, marker)[1] if r in ext]


def test_a_file_that_is_not_utf8_keeps_its_names(bundle):
    assert _callees(bundle, "legacy/conv.c", "// LATIN1-CALL") == {"legacy/conv.c#convert_value"}
    assert "legacy/empty.c" in bundle["nodes"]


def test_a_final_class_named_in_capitals_keeps_its_name(bundle):
    assert set(bundle["nodes"]["cppx/url.h"].get("declared_types") or []) == {"URL"}
    assert _callees(bundle, "cppx/url.cc", "// FINAL-TYPE") == {"cppx/url.h#URL::Port"}


def test_a_gtest_body_is_not_a_fixture_member_named_after_the_test(bundle):
    file = "gt/cache_test.cc"
    # the fixture is declared in a header that sorts after the test file
    assert _callees(bundle, file, "// GTEST-HELPER") == {"gt/zz_fixture.h#CacheTest::Insert"}
    resolved, _other = _calls(bundle, file, "// GTEST-SAME-NAME")
    assert [(e["caller_symbol"], e["callee_symbol"]) for e in resolved] == [
        (file + "#CacheTest::Erase_Test", "gt/zz_fixture.h#CacheTest::Erase")]
    # a free function named like another test of the fixture is the free function
    assert _callees(bundle, file, "// GTEST-FREE-FUNCTION") == {"gt/sleep.cc#Sleep"}


@pytest.mark.parametrize("file, marker", [
    ("shadow/worker.h", "// CPP-SHADOW-MEMBER"), ("shadow/worker.h", "// CPP-SHADOW-FUNCTION"),
    ("shadow/Loader.swift", "// SWIFT-SHADOW-MEMBER"), ("shadow/C.scala", "// SCALA-SHADOW-MEMBER"),
])
def test_a_called_parameter_shadows_a_member_or_function_of_its_name(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert not resolved and other and not _external(bundle, file, marker), (resolved, other)


@pytest.mark.parametrize("file, marker, callee", [
    ("shadow/worker.h", "// CPP-MEMBER", "shadow/worker.h#Worker::done"),
    ("shadow/Loader.swift", "// SWIFT-MEMBER", "shadow/Loader.swift#Loader.completion"),
    ("shadow/C.scala", "// SCALA-MEMBER", "shadow/C.scala#shadow.C.handler"),
])
def test_the_member_is_still_called_where_nothing_shadows_it(bundle, file, marker, callee):
    assert _callees(bundle, file, marker) == {callee}


@pytest.mark.parametrize("file, marker", [
    ("gen/algo.h", "// CPP-GENERIC-NAMED-LIKE-A-TYPE"), ("gen/Response.swift", "// SWIFT-GENERIC-NAMED-LIKE-A-TYPE"),
    ("gen/use.cc", "// CPP-OTHER-QUALIFIER"), ("gen/Date.scala", "// SCALA-OTHER-QUALIFIER"),
    ("gen/GitUse.scala", "// SCALA-IMPORTED-FOREIGN-TYPE"),
])
def test_a_name_that_is_not_the_repository_type_is_not_bound_to_it(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert not resolved and other, (resolved, other)


@pytest.mark.parametrize("file, marker, callee", [
    ("gen/use.cc", "// CPP-REAL-TYPE", "gen/iter.h#kv::Iterator::Next"),
    ("gen/use.cc", "// CPP-OWN-QUALIFIER", "gen/iter.h#kv::Status::ok"),
    ("gen/Date.scala", "// SCALA-OWN-QUALIFIER", "gen/Date.scala#gen.Date.getTime"),
    ("gen/OwnUse.scala", "// SCALA-IMPORTED-OWN-TYPE", "gen/Repository.scala#gen.model.Repository.close"),
])
def test_the_repository_type_is_still_bound_by_its_own_name(bundle, file, marker, callee):
    assert _callees(bundle, file, marker) == {callee}


@pytest.mark.parametrize("file, marker", [
    ("val/conn.c", "// C-FUNCTION-TABLE"), ("val/conn.c", "// C-FILE-SCOPE-POINTER"),
    ("val/conn.c", "// C-PROTOTYPE-ONLY"), ("val/table.cc", "// CPP-RANGE-FOR"),
    ("val/table.cc", "// CPP-LAMBDA-PARAM"), ("val/Curl.swift", "// SWIFT-FUNCTION-PROPERTY"),
    ("val/uses_macro.c", "// C-MACRO-IN-UNPARSED-CODE"),
])
def test_a_call_of_a_value_the_repository_declares_is_not_called_external(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert not resolved and other and not _external(bundle, file, marker), (resolved, other)


@pytest.mark.parametrize("file, marker", [
    ("val/conn.c", "// C-LIBC"), ("val/Curl.swift", "// SWIFT-EXTENDED-TYPE-OWN-MEMBER"),
])
def test_a_name_declared_nowhere_is_still_external(bundle, file, marker):
    resolved, other = _calls(bundle, file, marker)
    assert not resolved and _external(bundle, file, marker), (resolved, other)


@pytest.mark.parametrize("file, marker, callee", [
    ("val/table.cc", "// CPP-USING-ALIAS", "val/table.h#HashTable::Insert"),
    ("val/table.cc", "// CPP-TYPEDEF-ALIAS", "val/table.h#HashTable::Insert"),
    ("val/Curl.swift", "// SWIFT-TYPEALIAS", "val/Curl.swift#Session.open"),
    ("val/Curl.swift", "// SWIFT-EXTENSION-MEMBER", "val/Curl.swift#URLRequest.asCurl"),
])
def test_an_alias_or_an_extended_type_reaches_the_repository_declaration(bundle, file, marker, callee):
    assert _callees(bundle, file, marker) == {callee}
