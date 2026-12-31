# SPDX-License-Identifier: AGPL-3.0-only
"""The clang pass of the C / C++ bucket (analyzer/treesitter_structural/clang_refine.py, 2026-12-03): include
directories inferred from the repository, worker processes under limits, and clang's bindings applied to the
syntax-mode call rows. The first part needs no libclang; the second runs the real front end and must not be
skipped in the engine image."""
from __future__ import annotations

import json
import os
import sys
import textwrap
import time
from pathlib import Path

import pytest

IN_IMAGE = os.path.isfile("/app/pviz_engine/ENGINE_DIGEST")


def _refine():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.treesitter_structural import clang_refine
    return clang_refine


def _tree(root: Path, files: dict) -> dict:
    out = {}
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(textwrap.dedent(text), encoding="utf-8")
        out[rel] = p
    return out


# --- include directories --------------------------------------------------------------------------------------------

def test_an_include_that_is_not_beside_the_file_votes_for_the_directory_that_holds_it(tmp_path):
    R = _refine()
    src = _tree(tmp_path, {
        "src/a.c": '#include "proj/x.h"\n#include "local.h"\n#include <stdio.h>\n',
        "src/local.h": "", "include/proj/x.h": "", "vendor/lib/y.h": "",
        "src/b.c": '#  include <lib/y.h>\n#include "../include/proj/x.h"\n',
    })
    assert R.infer_include_dirs(tmp_path, src) == ["include", "vendor"]


def test_the_root_is_an_include_directory_when_paths_are_written_from_it(tmp_path):
    R = _refine()
    src = _tree(tmp_path, {"db/a.cc": '#include "db/b.h"\n#include "util/c.h"\n', "db/b.h": "", "util/c.h": ""})
    assert R.infer_include_dirs(tmp_path, src) == [""]


def test_an_ambiguous_include_takes_a_directory_already_chosen(tmp_path):
    R = _refine()
    src = _tree(tmp_path, {
        "a.c": '#include "only.h"\n#include "both.h"\n', "one/only.h": "", "one/both.h": "", "two/both.h": "",
    })
    assert R.infer_include_dirs(tmp_path, src) == ["one"]


def test_includes_that_leave_the_repository_or_name_absolute_paths_choose_nothing(tmp_path):
    R = _refine()
    src = _tree(tmp_path, {"a.c": '#include "/etc/passwd"\n#include "../../x.h"\n#include "C:/x.h"\n', "x.h": ""})
    assert R.infer_include_dirs(tmp_path, src) == []


def test_a_linked_directory_is_not_indexed(tmp_path):
    R = _refine()
    outside = tmp_path / "outside"
    _tree(outside, {"inc/secret.h": ""})
    repo = tmp_path / "repo"
    src = _tree(repo, {"a.c": '#include "secret.h"\n'})
    os.symlink(outside / "inc", repo / "linked", target_is_directory=True)
    assert R.infer_include_dirs(repo, src) == []


# --- worker processes -----------------------------------------------------------------------------------------------

_FAKE = '''
import json, os, sys, time
req = json.load(open(sys.argv[1]))
for u in req["units"]:
    name = u["file"]
    if name.startswith("crash"): os._exit(3)
    if name.startswith("hang"): time.sleep(600)
    if name.startswith("slow"): time.sleep(1.5)
    if name.startswith("garbage"): print("not json", flush=True)
    print(json.dumps({"file": name, "seconds": 0, "errors": 0, "fatal": 0, "calls": [], "defs": [],
                      "env": sorted(os.environ), "cwd": os.getcwd()}), flush=True)
'''


def _fake_worker(tmp_path):
    p = tmp_path / "fake_worker.py"
    p.write_text(_FAKE, encoding="utf-8")
    return [sys.executable, str(p)]


def _units(*names):
    return [{"file": n, "language": "c"} for n in names]


def test_a_worker_that_dies_loses_only_the_unit_it_was_on(tmp_path):
    R = _refine()
    done, failed = R.run_units(tmp_path, _units("a.c", "crash1.c", "b.c", "crash2.c", "garbage.c", "c.c"), [], [],
                               budget_s=60, jobs=1, unit_s=5, memory_mb=512, worker=_fake_worker(tmp_path))
    assert sorted(done) == ["a.c", "b.c", "c.c", "garbage.c"]
    assert failed == {"crash1.c": "crashed", "crash2.c": "crashed"}


def test_a_worker_that_goes_silent_is_stopped_and_the_rest_goes_on(tmp_path, monkeypatch):
    R = _refine()
    monkeypatch.setattr(R, "_GRACE_S", 0)
    started = time.monotonic()
    done, failed = R.run_units(tmp_path, _units("a.c", "hang.c", "b.c"), [], [], budget_s=60, jobs=1, unit_s=1,
                               memory_mb=512, worker=_fake_worker(tmp_path))
    assert sorted(done) == ["a.c", "b.c"] and failed == {"hang.c": "timeout"}
    assert time.monotonic() - started < 30


def test_units_left_when_the_budget_ends_are_reported(tmp_path):
    R = _refine()
    started = time.monotonic()
    # twelve units of 1.5 s each against a budget of 8 s: some are answered, the rest are not started. The margins
    # are wide on purpose (a loaded CI runner can take seconds to start the worker).
    names = [f"slow{i:02d}.c" for i in range(12)]
    done, failed = R.run_units(tmp_path, _units(*names), [], [], budget_s=8, jobs=1, unit_s=5, memory_mb=512,
                               worker=_fake_worker(tmp_path))
    assert done and failed and set(failed.values()) == {"budget"}
    assert len(done) + len(failed) == 12 and time.monotonic() - started < 60


def test_the_worker_gets_none_of_the_service_environment(tmp_path, monkeypatch):
    R = _refine()
    monkeypatch.setenv("JWT_SECRET_KEY", "x")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "x")
    done, _ = R.run_units(tmp_path, _units("a.c"), [], [], budget_s=30, jobs=1, unit_s=5, memory_mb=512,
                          worker=_fake_worker(tmp_path))
    env = set(done["a.c"]["env"])
    assert not {"JWT_SECRET_KEY", "AWS_SECRET_ACCESS_KEY", "DATABASE_URL"} & env
    assert Path(done["a.c"]["cwd"]) != tmp_path


def test_units_are_split_over_the_jobs_and_all_answered(tmp_path):
    R = _refine()
    names = [f"u{i:02d}.c" for i in range(23)]
    done, failed = R.run_units(tmp_path, _units(*names), [], [], budget_s=60, jobs=4, unit_s=5, memory_mb=512,
                               worker=_fake_worker(tmp_path))
    assert sorted(done) == names and not failed


# --- clang's answers on the syntax rows ------------------------------------------------------------------------------

def _facts():
    def m(mid, name, line, end):
        return {"id": mid, "name": name, "owner": None, "kind": "function", "line": line, "end_line": end}

    def c(caller, name, line, **more):
        return {"caller": caller, "name": name, "line": line, "receiver": None, "receiver_kind": "function",
                "receiver_type": None, "candidates": [], **more}

    return {"analysis": {"mode": "syntax"}, "files": {
        "a.c": {"methods": [m("main", "main", 10, 40), m("helper", "helper", 50, 60)],
                "calls": [c("main", "helper", 11, candidates=["wrong::helper"]), c("main", "printf", 12),
                          c("main", "cb", 13, external="cb"), c("main", "other", 14), c("main", "twice", 15),
                          c("main", "ghost", 16), c("main", "WRAP", 17), c("main", "vendored", 18, external="vendored"),
                          c("main", "inactive", 30)]},
        "b.c": {"methods": [m("other", "other", 5, 9), m("inner", "inner", 20, 22), m("twice", "twice", 30, 31),
                            m("twice_b", "twice", 40, 41)], "calls": []},
        "b.h": {"methods": [], "calls": []},
    }}


def _row(f, line, name, kind, decl=None, definition=None, qualified=None, col=0):
    return [f, line, name, kind, qualified or (name if kind in ("repo", "system") else None),
            decl[0] if decl else None, decl[1] if decl else None,
            definition[0] if definition else None, definition[1] if definition else None, col]


def _answers():
    return {
        "a.c": {"calls": [
            _row("a.c", 11, "helper", "repo", ("a.c", 3), ("a.c", 50)),
            _row("a.c", 12, "printf", "system", qualified="printf"),
            _row("a.c", 13, "cb", "indirect"),
            _row("a.c", 14, "other", "repo", ("b.h", 2)),                 # a prototype; b.c defines it
            _row("a.c", 15, "twice", "repo", ("b.h", 3), ("b.c", 30)),
            _row("a.c", 15, "twice", "repo", ("b.h", 4), ("b.c", 40)),    # two overloads on one line
            _row("a.c", 16, "ghost", "unbound"),
            _row("a.c", 17, "inner", "repo", ("b.h", 5), ("b.c", 20)),    # what WRAP(..) expands to
            _row("a.c", 18, "vendored", "repo", ("vendor/v.h", 1)),       # declared in a file the facts do not hold
            _row("a.c", 19, "inner", "repo", ("b.h", 5), ("b.c", 20)),    # no syntax row: an implicit call
            _row("a.c", 99, "inner", "repo", ("b.h", 5), ("b.c", 20)),    # outside every declared function
        ], "defs": []},
        "b.c": {"calls": [], "defs": [["b.h", 2, "b.c", 5, "other"]]},
    }


def _by(facts, rel="a.c"):
    out = {}
    for r in facts["files"][rel]["calls"]:
        out.setdefault((r["line"], r["name"]), []).append(r)
    return out


def test_bindings_are_applied_to_the_rows_of_their_site():
    R = _refine()
    facts = _facts()
    stats = R.apply(facts, _answers(), {"WRAP"})
    rows = _by(facts)
    assert rows[(11, "helper")][0]["target"] == "helper" and rows[(11, "helper")][0]["candidates"] == []
    assert rows[(12, "printf")][0]["external"] == "printf"
    cb = rows[(13, "cb")][0]
    assert cb["hint"] == "dynamic" and "external" not in cb and cb["receiver_kind"] == "variable"
    # joined across units: the caller's unit saw the prototype, another unit the definition
    assert rows[(14, "other")][0]["target"] == "other"
    assert stats["sites_bound"] == 2 and stats["sites_external"] == 1 and stats["sites_dynamic"] == 1


def test_a_site_clang_cannot_answer_alone_keeps_its_syntax_row():
    R = _refine()
    facts = _facts()
    before = {k: [dict(r) for r in v] for k, v in _by(_facts()).items()}
    stats = R.apply(facts, _answers(), {"WRAP"})
    rows = _by(facts)
    for key in [(15, "twice"), (16, "ghost"), (18, "vendored"), (30, "inactive")]:
        assert rows[key] == before[key], key
    assert stats["sites_conflicting"] == 1 and stats["sites_unanswered"] == 3


def test_a_macro_row_is_replaced_by_the_calls_of_its_expansion():
    R = _refine()
    facts = _facts()
    stats = R.apply(facts, _answers(), {"WRAP"})
    rows = _by(facts)
    assert (17, "WRAP") not in rows
    assert [(r["caller"], r["target"]) for r in rows[(17, "inner")]] == [("main", "inner")]
    assert stats["macro_rows_expanded"] == 1


def test_a_call_without_a_syntax_row_is_added_inside_a_declared_function_only():
    R = _refine()
    facts = _facts()
    stats = R.apply(facts, _answers(), {"WRAP"})
    rows = _by(facts)
    assert [(r["caller"], r["target"]) for r in rows[(19, "inner")]] == [("main", "inner")]
    assert (99, "inner") not in rows and stats["calls_added"] == 1


def test_two_calls_of_one_name_on_a_line_are_told_apart_by_column():
    R = _refine()
    facts = _facts()
    calls = facts["files"]["a.c"]["calls"]
    calls[:] = [dict(calls[4], col=7), dict(calls[4], col=20), dict(calls[4], col=0)]
    answers = {"a.c": {"calls": [_row("a.c", 15, "twice", "repo", ("b.h", 3), ("b.c", 30), col=7),
                                 _row("a.c", 15, "twice", "repo", ("b.h", 4), ("b.c", 40), col=20)], "defs": []}}
    R.apply(facts, answers, set())
    assert [r.get("target") for r in facts["files"]["a.c"]["calls"]] == ["twice", "twice_b", None]


def test_a_name_that_is_no_repository_macro_is_not_treated_as_one():
    R = _refine()
    facts = _facts()
    R.apply(facts, _answers(), set())
    rows = _by(facts)
    assert (17, "WRAP") in rows and "target" not in rows[(17, "WRAP")][0]


def test_the_pass_can_be_turned_off_and_then_changes_nothing(tmp_path, monkeypatch):
    R = _refine()
    monkeypatch.setenv("PVIZ_CLANG", "0")
    facts = _facts()
    report = R.refine(facts, tmp_path, {"a.c": tmp_path / "a.c"}, {"WRAP"})
    assert report == {"clang": "off (PVIZ_CLANG=0)"}
    assert facts["files"] == _facts()["files"] and facts["analysis"]["mode"] == "syntax"


def test_without_toolchain_headers_the_analysis_stays_the_syntax_one(tmp_path, monkeypatch):
    R = _refine()
    monkeypatch.delenv("PVIZ_CLANG", raising=False)
    monkeypatch.setattr(R, "system_include_dirs", lambda: [])
    facts = _facts()
    report = R.refine(facts, tmp_path, {"a.c": tmp_path / "a.c"}, set())
    assert facts["analysis"]["mode"] == "syntax" and facts["files"] == _facts()["files"]
    assert "clang" in report and "sites_bound" not in json.dumps(report)


# --- the real front end ----------------------------------------------------------------------------------------------

def _available():
    try:
        return _refine().availability() is None
    except Exception:
        return False


needs_clang = pytest.mark.skipif(not IN_IMAGE and not _available(), reason="libclang not on this machine")


def _analyze(tmp_path, files, monkeypatch, **env):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.treesitter_structural.run import analyze_files_cpp

    monkeypatch.delenv("PVIZ_CLANG", raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    repo = tmp_path / "repo"
    src = _tree(repo, files)
    out = tmp_path / "out"
    meta = analyze_files_cpp(scan_root=repo, artifact_dir=out, files=list(src.values()))["meta"]
    graph = json.loads((out / "call_graph_cpp.json").read_text(encoding="utf-8"))
    return meta, graph


def _edges(graph):
    """(caller, callee) -> {reason, lines} of the resolved calls of the bucket's call graph."""
    out = {}
    for c in graph["calls"]:
        if c["status"] != "RESOLVED_INTERNAL" or not c.get("caller_symbol"):
            continue
        key = (c["caller_symbol"].split("#", 1)[1], c["callee_symbol"].split("#", 1)[1])
        e = out.setdefault(key, {"reason": c["reason"], "lines": []})
        e["lines"].append(c["line"])
    return out


_PLATFORM_PROJECT = {
    "include/lib.h": "void lib_close(int h);\n#define CHECK(x) ((void)(x))\n",
    "src/unix/core.c": "void lib_close(int h) { (void)h; }\nstatic int helper(int x) { return x; }\n",
    "src/win/core.c": "void lib_close(int h) { (void)h; }\nstatic int helper(int x) { return x + 1; }\n",
    "src/unix/stream.c": "void lib_close(int h);\nvoid stream_end(int h) { lib_close(h); }\n",
    "src/common.c": "void lib_close(int h);\nvoid common_end(int h) {\n  lib_close(h);\n  CHECK(h);\n}\n",
    "test/t.c": "int helper(int x);\nint t(void) { return helper(1); }\n",
}


_MACRO_PROJECT = {
    "include/m.h": "\n".join([
        "void log_it(int x);",
        "#define PLAIN(x) ((int)(x))",
        "#define HIDING(x) do { log_it(x); } while (0)",
        "#define WRAPPED(x) \\",
        "  log_it(x)",
        "#define SIZED(x) (sizeof(x) + (x))", ""]),
    "src/a.c": "\n".join([
        '#include "../include/m.h"', "void go(int h) {", "  PLAIN(h);", "  HIDING(h);", "  WRAPPED(h);", "  SIZED(h);", "}", ""]),
}


def test_a_macro_invocation_says_whether_the_macro_calls_functions(tmp_path, monkeypatch):
    """2026-12-12: MACRO, never an edge. `macro_kind` is `hides_calls` when the `#define` body (line continuations
    included) calls a function and `plain` when it holds only constants, casts, `sizeof` and control flow."""
    _meta, graph = _analyze(tmp_path, _MACRO_PROJECT, monkeypatch, PVIZ_CLANG="0")
    got = {c["callee_name"]: (c["status"], c.get("macro_kind")) for c in graph["calls"] if c["callee_name"] in
           ("PLAIN", "HIDING", "WRAPPED", "SIZED")}
    assert got == {"PLAIN": ("MACRO", "plain"), "HIDING": ("MACRO", "hides_calls"),
                   "WRAPPED": ("MACRO", "hides_calls"), "SIZED": ("MACRO", "plain")}, got


def test_a_function_defined_once_per_platform(tmp_path, monkeypatch):
    """2026-12-11 (libuv): a function defined in several source files, one per platform, was "not in the repository" for
    every caller in another file. From inside one platform's directory the nearest definition is taken (lower confidence:
    the build picks the platform); from a neutral file every definition is a possible callee (AMBIGUOUS); `static`
    definitions are never reachable from another file; a repository macro is named as one, not "not in the repository"."""
    _meta, graph = _analyze(tmp_path, _PLATFORM_PROJECT, monkeypatch, PVIZ_CLANG="0")

    def row(caller, name):
        hits = [c for c in graph["calls"] if c.get("caller_symbol", "").endswith("#" + caller) and c.get("callee_name") == name]
        assert len(hits) == 1, (caller, name, [c for c in graph["calls"] if c.get("callee_name") == name])
        return hits[0]

    r = row("stream_end", "lib_close")
    assert (r["status"], r["reason"], r["callee_file"], r["confidence"]) == (
        "RESOLVED_INTERNAL", "cpp_platform_variant_function_call", "src/unix/core.c", 0.75), r
    r = row("common_end", "lib_close")
    assert (r["status"], r["reason"]) == ("AMBIGUOUS", "cpp_platform_variant_definitions"), r
    assert sorted(f.split("#")[0] for f in r["possible_callee_symbols"]) == ["src/unix/core.c", "src/win/core.c"], r
    # 2026-12-12 (owner decision): a repository macro invocation is MACRO, not UNRESOLVED; this one's body calls nothing
    r = row("common_end", "CHECK")
    assert (r["status"], r["reason"], r.get("macro_kind")) == ("MACRO", "cpp_repository_macro_call", "plain"), r
    r = row("t", "helper")  # both definitions are `static` in other files
    assert r["status"] != "RESOLVED_INTERNAL" and not r.get("possible_callee_symbols"), r


_C_PROJECT = {
    "include/proj/api.h": """\
        #ifndef API_H
        #define API_H
        int api_add(int a, int b);
        int api_twice(int a);
        typedef int (*api_fn)(int);
        #define API_CHECKED(x) api_twice(x)
        #endif
        """,
    "src/api.c": """\
        #include "proj/api.h"
        int api_add(int a, int b) { return a + b; }
        int api_twice(int a) { return api_add(a, a); }
        """,
    "src/main.c": """\
        #include <stdio.h>
        #include <string.h>
        #include "proj/api.h"
        static int local(int x) { return x; }
        int run(api_fn fn, const char *s) {
          int n = (int)strlen(s);
          n += fn(n);
          n += API_CHECKED(n);
          n += local(api_add(n,
                             api_twice(n)));
          printf("%d", n);
        #ifdef NEVER_DEFINED
          n += api_twice(1);
        #endif
          return n;
        }
        """,
}


@needs_clang
def test_c_calls_are_bound_through_an_inferred_include_directory(tmp_path, monkeypatch):
    meta, graph = _analyze(tmp_path, _C_PROJECT, monkeypatch)
    cov = meta["coverage"]
    assert cov["analysis_mode"] == "clang_no_build" and cov["clang_units"] == 2 == cov["clang_units_parsed"]
    assert cov["clang_errors"] == 0 and cov["clang_include_dirs"] == 1
    edges = _edges(graph)
    for callee in ("local", "api_add", "api_twice"):
        assert edges[("run", callee)]["reason"] == "cpp_semantic_target", callee
    assert edges[("api_twice", "api_add")]["reason"] == "cpp_semantic_target"
    # API_CHECKED(n) on line 8 is the macro's call of api_twice; line 10 is written in an argument list; line 13
    # is in a region this configuration does not compile and keeps its syntax row
    assert sorted(edges[("run", "api_twice")]["lines"]) == [8, 10, 13]
    assert ("run", "API_CHECKED") not in edges


@needs_clang
def test_c_calls_outside_the_repository_and_through_values_are_told_apart(tmp_path, monkeypatch):
    meta, _graph = _analyze(tmp_path, _C_PROJECT, monkeypatch)
    cov = meta["coverage"]
    assert cov["clang_sites_external"] == 2            # strlen, printf
    assert cov["clang_sites_dynamic"] == 1             # fn(n)
    assert cov["clang_macro_rows_expanded"] == 1
    status = meta["counts"]["call_status"]
    # accuracy overhaul: a call through a function pointer (`fn(n)`) is decided at run time -- DYNAMIC
    assert status.get("EXTERNAL") == 2 and status.get("DYNAMIC") == 1 and not status.get("UNRESOLVED")


_CPP_PROJECT = {
    "lib/shape.h": """\
        #pragma once
        #include <string>
        namespace geo {
        class Shape {
         public:
          virtual ~Shape() = default;
          virtual double Area() const = 0;
          std::string Name() const;
        };
        class Square : public Shape {
         public:
          explicit Square(double s);
          double Area() const override;
         private:
          double s_;
        };
        double Scale(double v);
        double Scale(const Shape& s);
        }  // namespace geo
        namespace other { double Scale(double v); }
        """,
    "lib/shape.cc": """\
        #include "lib/shape.h"
        namespace geo {
        std::string Shape::Name() const { return "shape"; }
        Square::Square(double s) : s_(s) {}
        double Square::Area() const { return Scale(s_) * s_; }
        double Scale(double v) { return v; }
        double Scale(const Shape& s) { return s.Area(); }
        }
        namespace other { double Scale(double v) { return v * 2; } }
        """,
    "app/main.cc": """\
        #include <functional>
        #include <memory>
        #include <vector>
        #include "lib/shape.h"
        using namespace geo;
        static double Total(const std::vector<std::unique_ptr<Shape>>& all, std::function<double(double)> fix) {
          double t = 0;
          for (const auto& s : all) t += fix(s->Area());
          return t;
        }
        int main() {
          std::vector<std::unique_ptr<Shape>> all;
          all.push_back(std::make_unique<Square>(2.0));
          Square direct(3.0);
          double x = other::Scale(direct.Area()) + Scale(direct);
          return static_cast<int>(Total(all, [](double v) { return v; }) + x + all.front()->Name().size());
        }
        """,
}


@needs_clang
def test_cpp_calls_are_bound_by_type_and_overload(tmp_path, monkeypatch):
    meta, graph = _analyze(tmp_path, _CPP_PROJECT, monkeypatch)
    cov = meta["coverage"]
    assert cov["analysis_mode"] == "clang_no_build" and cov["clang_units_parsed"] == 2, cov
    assert cov["clang_errors"] == 0, cov
    edges = _edges(graph)
    semantic = {k for k, e in edges.items() if e["reason"] == "cpp_semantic_target"}
    assert ("main", "geo::Shape::Name") in semantic              # through unique_ptr<Shape> in a vector
    assert ("main", "geo::Square::Area") in semantic             # a local of the type
    assert ("main", "other::Scale") in semantic
    assert ("main", "geo::Scale") in semantic                    # `using namespace geo`
    assert ("main", "Total") in semantic
    assert ("Total", "geo::Shape::Area") in semantic             # the declared (pure virtual) member
    assert ("main", "geo::Square::Square") in semantic           # `Square direct(3.0);` has no syntax row
    assert ("geo::Square::Area", "geo::Scale") in semantic and ("geo::Scale", "geo::Shape::Area") in semantic


@needs_clang
def test_a_call_through_a_std_function_is_dynamic_not_a_same_named_function(tmp_path, monkeypatch):
    files = dict(_CPP_PROJECT)
    files["app/fix.cc"] = "double fix(double v) { return v; }\n"
    _meta, graph = _analyze(tmp_path, files, monkeypatch)
    assert ("Total", "fix") not in _edges(graph)


@needs_clang
def test_a_missing_header_leaves_the_unit_parsed_and_its_calls_unbound_not_external(tmp_path, monkeypatch):
    files = {
        "a.c": """\
            #include "generated/config.h"
            #include "dep/missing.h"
            int own(int x) { return x; }
            int use(int x) { return own(x) + missing_fn(x); }
            """,
    }
    meta, graph = _analyze(tmp_path, files, monkeypatch)
    cov = meta["coverage"]
    assert cov["clang_units_parsed"] == 1 and cov["clang_units_with_errors"] == 1
    assert _edges(graph)[("use", "own")]["reason"] == "cpp_semantic_target"
    # missing_fn has only the implicit declaration clang made up: the row is the syntax analysis's
    assert cov["clang_sites_external"] == 0 and cov["clang_sites_unanswered"] == 1


_GTEST_PROJECT = {
    "db/store.h": """\
        #pragma once
        #include <string>
        namespace kv {
        class Store {
         public:
          bool Put(const std::string& k, const std::string& v);
          std::string Get(const std::string& k) const;
        };
        }
        """,
    "db/store.cc": """\
        #include "db/store.h"
        namespace kv {
        bool Store::Put(const std::string& k, const std::string& v) { return !k.empty() && !v.empty(); }
        std::string Store::Get(const std::string& k) const { return k; }
        }
        """,
    "db/store_test.cc": """\
        #include "db/store.h"
        #include "gtest/gtest.h"
        namespace kv {
        class StoreTest : public testing::Test {
         protected:
          void Fill() { ASSERT_TRUE(store_.Put("a", "b")) << "put"; }
          Store store_;
        };
        TEST_F(StoreTest, ReadsBack) {
          Fill();
          EXPECT_EQ("a", store_.Get("a"));
        }
        TEST(StoreFree, Empty) {
          Store s;
          EXPECT_FALSE(s.Put("", ""));
        }
        }
        int main(int argc, char** argv) {
          testing::InitGoogleTest(&argc, argv);
          return RUN_ALL_TESTS();
        }
        """,
}


@needs_clang
def test_a_repository_without_its_googletest_is_parsed_against_stand_in_declarations(tmp_path, monkeypatch):
    meta, graph = _analyze(tmp_path, _GTEST_PROJECT, monkeypatch)
    cov = meta["coverage"]
    assert cov["clang_stub_headers"] == "gtest/gtest.h" and cov["clang_errors"] == 0, cov
    edges = _edges(graph)
    semantic = {k for k, e in edges.items() if e["reason"] == "cpp_semantic_target"}
    assert ("kv::StoreTest::ReadsBack_Test", "kv::StoreTest::Fill") in semantic
    assert ("kv::StoreTest::ReadsBack_Test", "kv::Store::Get") in semantic
    assert ("kv::StoreTest::Fill", "kv::Store::Put") in semantic
    # nothing of the stand-in is repository code
    assert not any("testing" in callee or "Check" in callee for _caller, callee in edges)


@needs_clang
def test_a_googletest_the_repository_holds_is_the_one_used(tmp_path, monkeypatch):
    files = dict(_GTEST_PROJECT)
    files["third_party/googletest/include/gtest/gtest.h"] = """\
        #pragma once
        namespace testing { class Test { public: virtual ~Test() {} }; void InitGoogleTest(int*, char**); }
        int RUN_ALL_TESTS();
        #define ASSERT_TRUE(x) (void)(x); own_stream()
        #define EXPECT_EQ(a, b) (void)(a), (void)(b)
        #define EXPECT_FALSE(x) (void)(x)
        #define TEST_F(f, n) class f##_##n : public f { void Body(); }; void f##_##n::Body()
        #define TEST(s, n) void s##_##n()
        struct OwnStream { template <class T> OwnStream& operator<<(const T&) { return *this; } };
        inline OwnStream own_stream() { return OwnStream(); }
        """
    meta, _graph = _analyze(tmp_path, files, monkeypatch)
    assert "clang_stub_headers" not in meta["coverage"]


@needs_clang
def test_hostile_units_cost_their_own_bindings_only(tmp_path, monkeypatch):
    files = {
        "good.c": "int g(int x) { return x; }\nint h(int x) { return g(x); }\n",
        "loop.c": '#include "loop.c"\nint l(void) { return 0; }\n',
        "stdin.c": '#include "/dev/stdin"\nint s(void) { return 0; }\n',
        "deep.c": "int d(void) { return " + "(" * 5000 + "1" + ")" * 5000 + "; }\n",
        "big.c": "#define A(x) x x x x x x x x x x\n#define B(x) A(A(A(A(A(A(x))))))\nint b(void) { return 0 B(B(+1)); }\n",
    }
    started = time.monotonic()
    meta, graph = _analyze(tmp_path, files, monkeypatch, PVIZ_CLANG_UNIT_S="5", PVIZ_CLANG_BUDGET_S="60",
                           PVIZ_CLANG_MEMORY_MB="1024")
    assert time.monotonic() - started < 120
    cov = meta["coverage"]
    assert cov["files_requested"] == 5 and "error" not in meta
    assert cov["clang_units"] == 5
    assert cov["clang_units_parsed"] + cov["clang_units_crashed"] + cov["clang_units_timeout"] \
        + cov["clang_units_over_budget"] == 5
    assert _edges(graph)[("h", "g")]["reason"] == "cpp_semantic_target"


@needs_clang
def test_a_header_reached_through_a_link_out_of_the_repository_is_not_repository_code(tmp_path, monkeypatch):
    outside = tmp_path / "outside"
    _tree(outside, {"secret.h": "static inline int leaked(int x) { return x; }\n"})
    repo_files = {"a.c": '#include "linked.h"\nint use(int x) { return leaked(x); }\n'}
    repo = tmp_path / "repo"
    repo.mkdir()
    os.symlink(outside / "secret.h", repo / "linked.h")
    meta, graph = _analyze(tmp_path, repo_files, monkeypatch)
    assert not any(k[1] == "leaked" for k in _edges(graph))
    assert meta["counts"]["call_status"].get("RESOLVED_INTERNAL", 0) == 0


@needs_clang
def test_the_result_does_not_depend_on_the_number_of_workers(tmp_path, monkeypatch):
    one = _analyze(tmp_path / "one", _CPP_PROJECT, monkeypatch, PVIZ_CLANG_JOBS="1")[1]
    four = _analyze(tmp_path / "four", _CPP_PROJECT, monkeypatch, PVIZ_CLANG_JOBS="4")[1]
    assert one["calls"] == four["calls"] and one["calls"]


@needs_clang
def test_the_engine_status_says_whether_clang_binds_the_calls(monkeypatch):
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from analyzer.treesitter_structural.run import probe_cpp

    monkeypatch.delenv("PVIZ_CLANG", raising=False)
    assert "clang-no-build" in probe_cpp().reason
    monkeypatch.setenv("PVIZ_CLANG", "0")
    status = probe_cpp()
    assert "syntax-mode" in status.reason and status.engine_used == "tree-sitter"


def test_the_bundle_says_how_the_c_calls_were_bound():
    sys.path.insert(0, "/app/pviz_engine/saas_analyzer")
    from core.language_engine_status import apply_runtime_status

    entries = [{"language": "cpp", "fidelity": "full"}, {"language": "swift", "fidelity": "full"}]
    apply_runtime_status(entries, [], {"cpp": {"files_requested": 3, "analysis_mode": "clang_no_build",
                                               "clang": "libclang, no build", "clang_units": 2},
                                       "swift": {"files_requested": 1, "analysis_mode": "syntax"}})
    assert entries[0]["coverage"]["clang_units"] == 2 and entries[0]["fidelity"] == "full"
    assert "coverage" not in entries[1]
