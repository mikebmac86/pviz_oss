# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 3, item 3: the helper binaries at their process boundary.

The engine's suites reach the helpers only through the Python drivers and on well-formed repositories. These
tests run each helper binary of the image directly (Go, Java, C#, PHP, Ruby, Rust; the Rust helper also has its
own `cargo test`, run by CI) on the inputs a real repository contains and the goldens do not: a file with a
syntax error, an empty file, a file that is not UTF-8, a file that does not exist, and a malformed request.

The contract they pin: a bad FILE is an error RECORD for that file and never a failed process (the other files
of the request keep their facts); only a bad REQUEST is a failed process or a `fatal` answer. Patch 0148's
isolation is for what is left: a crash or a hang.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")
ANALYZER = "/app/pviz_engine/saas_analyzer"
BINARY = b"\xff\xfe\x00"

SOURCES = {
    "go": {"ok.go": "package a\n\nfunc F() int { return G() }\nfunc G() int { return 1 }\n",
           "bad.go": "package a\n\nfunc Broken( {\n", "empty.go": "", "bin.go": b"package a\n" + BINARY + b"func\n"},
    "cs": {"Ok.cs": "namespace A { public class C { public int F() { return G(); } int G() { return 1; } } }\n",
           "Bad.cs": "namespace A { public class C { public int F( { }\n", "Empty.cs": "",
           "Bin.cs": b"class " + BINARY + b" {}\n"},
    "php": {"Ok.php": "<?php\nnamespace A;\nclass C { function f() { return $this->g(); } function g() { return 1; } }\n",
            "Bad.php": "<?php\nclass C { function f( { }\n", "Empty.php": "", "Bin.php": b"<?php\n" + BINARY + b" class\n"},
    "rb": {"ok.rb": "class C\n  def f\n    g\n  end\n  def g\n    1\n  end\nend\n",
           "bad.rb": "class C\n  def f(\n", "empty.rb": "", "bin.rb": b"class " + BINARY + b"\nend\n"},
    "java": {"Ok.java": "package a;\npublic class Ok { int f() { return g(); } int g() { return 1; } }\n",
             "Bad.java": "package a;\npublic class Bad { int f( { }\n", "Empty.java": "",
             "Bin.java": b"class " + BINARY + b" {}\n"},
    "rs": {"ok.rs": "pub fn f() -> i32 { g() }\nfn g() -> i32 { 1 }\n", "bad.rs": "pub fn f( {\n", "empty.rs": "",
           "bin.rs": b"fn " + BINARY + b"() {}\n"},
}


@pytest.fixture(autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture
def tree(tmp_path):
    def make(lang):
        root = tmp_path / lang
        root.mkdir()
        for name, data in SOURCES[lang].items():
            (root / name).write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return root
    return make


def _helper(key):
    from analyzer.helper_resolution import HELPER_SPECS, resolve_helper
    res = resolve_helper(HELPER_SPECS[key], None)
    assert res.available and res.path, res.reason
    return Path(res.path)


# ------------------------------------------------------------------------------ Go: goextract (JSON on stdin)

def _goextract(payload: bytes):
    p = subprocess.run([str(_helper("goextract"))], input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       timeout=60)
    return p.returncode, json.loads(p.stdout)


def test_goextract_reports_bad_files_as_records(tree):
    root = tree("go")
    files = [str(root / n) for n in SOURCES["go"]] + [str(root / "missing.go")]
    rc, out = _goextract(json.dumps({"files": files, "include_docs": True, "include_imports": True,
                                     "include_build": True}).encode())
    assert rc == 0 and "fatal" not in out
    got = {Path(k).name: v for k, v in out["results"].items()}
    assert set(got) == {"ok.go", "bad.go", "empty.go", "bin.go", "missing.go"}          # one record per requested file
    assert got["ok.go"]["parse_status"] == "ok" and got["ok.go"]["package"] == "a"
    assert {f["name"] if isinstance(f, dict) else f for f in got["ok.go"]["functions"]} >= {"F", "G"}
    for name in ("bad.go", "empty.go", "bin.go", "missing.go"):
        assert got[name]["parse_status"] == "error" and got[name]["error_snippet"], name


def test_goextract_answers_a_malformed_request_with_fatal():
    for payload in (b"{not json", b""):
        rc, out = _goextract(payload)
        assert rc == 0 and str(out["fatal"]).startswith("json_unmarshal_error"), out
    rc, out = _goextract(b'{"files": []}')
    assert rc == 0 and out["results"] == {}


# ------------------------------------------------------------------------------ C#, PHP: request file -> fact document

def _structural(lang, tmp_path, request_text):
    if lang == "cs":
        from analyzer.csharp import csharp_run
        prefix = [str(_helper("pviz-csharp-extract"))]
        extra = csharp_run.helper_env()
    else:
        from analyzer.php import php_run
        prefix = php_run.php_command(_helper("pviz-php-extract"))
        extra = {}
    req, out = tmp_path / f"{lang}-request.json", tmp_path / f"{lang}-facts.json"
    req.write_text(request_text, encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(tmp_path), "LANG": "C.UTF-8", "TMPDIR": str(tmp_path), **extra}
    p = subprocess.run([*prefix, "--request", str(req), "--out", str(out)], cwd=str(tmp_path), env=env,
                       stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180)
    return p.returncode, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None), p.stderr.decode()


@pytest.mark.parametrize("lang,language,recovers", [("cs", "csharp", True), ("php", "php", False)])
def test_structural_helpers_report_bad_files_as_records(tree, tmp_path, lang, language, recovers):
    root = tree(lang)
    ext = "cs" if lang == "cs" else "php"
    names = list(SOURCES[lang]) + [f"Missing.{ext}", "../outside.txt"]
    rc, doc, err = _structural(lang, tmp_path, json.dumps({"repo_root": str(root), "files": names, "options": {}}))
    assert rc == 0, err
    assert doc["schema"] == "pviz.lang_facts@v1" and doc["language"] == language
    files = doc["files"]
    assert set(files) == set(names)                                                     # one record per requested file
    ok = files[f"Ok.{ext}"]
    assert ok["parse_status"] == "ok" and len(ok["methods"]) == 2 and len(ok["calls"]) == 1
    assert files[f"Empty.{ext}"]["parse_status"] == "ok"
    # a syntax error: C# (Roslyn) recovers a tree, PHP has none
    assert files[f"Bad.{ext}"]["parse_status"] == ("recovered" if recovers else "error")
    assert files[f"Bin.{ext}"]["parse_status"] == "recovered"
    for name in (f"Missing.{ext}", "../outside.txt"):                                   # never read outside the root
        assert files[name]["parse_status"] == "error" and "outside the repository" in files[name]["error"]


@pytest.mark.parametrize("lang", ["cs", "php"])
def test_structural_helpers_fail_on_a_malformed_request_without_a_document(tree, tmp_path, lang):
    rc, doc, err = _structural(lang, tmp_path, "{not json")
    assert rc != 0 and doc is None and err.strip()
    rc, doc, err = _structural(lang, tmp_path, json.dumps({"repo_root": str(tree(lang)), "files": [], "options": {}}))
    assert rc == 0 and doc["files"] in ({}, []) and doc["schema"] == "pviz.lang_facts@v1"


# ------------------------------------------------------------------------------ Ruby: pviz-ruby-extract

def _ruby(root, tmp_path, request_text):
    from analyzer.helper_resolution import (RUBY_INTERPRETER, interpreter_dir_env, resolve_interpreter,
                                            ruby_script_command)
    from analyzer.ruby.parse_ruby import engine
    cli = engine.resolve_rubyparser_cli(None).path
    ruby = resolve_interpreter(RUBY_INTERPRETER, None).path
    req, out = tmp_path / "rb-request.json", tmp_path / "rb-result.json"
    req.write_text(request_text, encoding="utf-8")
    p = subprocess.run([*ruby_script_command(cli, ruby), "--repo-root", str(root), "--files-json", str(req),
                        "--out", str(out)], capture_output=True, text=True, timeout=180, env=interpreter_dir_env(ruby))
    return p.returncode, (json.loads(out.read_text(encoding="utf-8")) if out.exists() else None), p.stderr


def test_ruby_extractor_reports_bad_files_as_records(tree, tmp_path):
    from analyzer.ruby.parse_ruby import engine
    root = tree("rb")
    request = engine.build_ruby_analysis_request(repo_root=root, files=[root / n for n in SOURCES["rb"]], cfg=object())
    rc, doc, err = _ruby(root, tmp_path, json.dumps(request.to_json_obj()))
    assert rc == 0, err
    assert doc["schema_version"] == "ruby_analysis@v1"
    files = doc["files"]
    assert set(files) == set(SOURCES["rb"])
    assert files["ok.rb"]["ok"] is True and len(files["ok.rb"]["methods"]) == 2
    assert files["empty.rb"]["ok"] is True
    for name in ("bad.rb", "bin.rb"):                       # prism recovers: facts kept, the file flagged
        assert files[name]["ok"] is False and files[name]["parse_status"] == "warn" and files[name]["problems"], name


def test_ruby_extractor_fails_on_a_malformed_request_without_a_result(tree, tmp_path):
    rc, doc, err = _ruby(tree("rb"), tmp_path, "{not json")
    assert rc != 0 and doc is None and "JSON::ParserError" in err


# ------------------------------------------------------------------------------ Java: javaparser_cli

def _java(args):
    from analyzer.java.java_parse import javaparser_engine as jp
    p = subprocess.run([jp._java_bin(), "-jar", str(jp._jar_path()), *args], capture_output=True, text=True, timeout=180)
    return p.returncode, [json.loads(line) for line in p.stdout.splitlines() if line.strip()], p.stderr


def test_javaparser_reports_bad_files_as_rows(tree, tmp_path):
    root = tree("java")
    listing = tmp_path / "files.txt"
    names = list(SOURCES["java"]) + ["Missing.java"]
    listing.write_text("".join(f"{root / n}\n" for n in names), encoding="utf-8")
    rc, rows, err = _java(["--file-list", str(listing), "--format", "jsonl", "--root", str(root)])
    assert rc == 0, err
    got = {Path(r["file"]).name: r for r in rows}
    assert list(got) == names                                               # one row per file, in request order
    assert got["Ok.java"]["ok"] is True and got["Ok.java"]["parse_status"] == "ok"
    assert got["Ok.java"]["primary_type_fq"] == "a.Ok" and len(got["Ok.java"]["methods"]) == 2
    assert got["Empty.java"]["parse_status"] == "ok"
    assert got["Bad.java"]["parse_status"] == "warn" and got["Bad.java"]["problems"]    # recovered, flagged
    assert got["Bin.java"]["ok"] is False and got["Bin.java"]["parse_status"] == "error"
    assert got["Missing.java"]["ok"] is False and got["Missing.java"]["error"] == "file not found"


def test_javaparser_answers_a_bad_invocation_with_an_error_row(tmp_path):
    rc, rows, _ = _java([])
    assert rc == 0 and rows[0]["ok"] is False and rows[0]["error"].startswith("usage:")
    rc, rows, _ = _java(["--file-list", str(tmp_path / "nope.txt"), "--format", "jsonl"])
    assert rc == 0 and rows[0]["ok"] is False and rows[0]["error"] == "file-list not found"


# ------------------------------------------------------------------------------ Rust: rustparser_cli (one file per run)

def test_rustparser_reports_a_bad_file_as_a_document(tree):
    root = tree("rs")
    cli = str(_helper("rustparser_cli"))

    def run(name):
        p = subprocess.run([cli, str(root / name)], capture_output=True, timeout=60)
        return p.returncode, json.loads(p.stdout)

    rc, ok = run("ok.rs")
    assert rc == 0 and ok["ok"] is True and ok["parse_status"] == "ok" and len(ok["functions"]) == 2
    assert run("empty.rs")[1]["parse_status"] == "ok"
    for name, status in (("bad.rs", "parse_error"), ("bin.rs", "read_error"), ("missing.rs", "read_error")):
        rc, doc = run(name)
        assert rc == 0 and doc["ok"] is False and doc["parse_status"] == status and doc["error"], name
    p = subprocess.run([cli], capture_output=True, timeout=60)
    assert p.returncode == 1 and b"Usage" in p.stderr
