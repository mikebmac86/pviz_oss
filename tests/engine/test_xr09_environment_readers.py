# SPDX-License-Identifier: AGPL-3.0-only
"""Cross-talk: every language's readers of an environment variable are in `shared_configuration`
(REMEDIATION_PLAN Phase 7, step 3).

Readers were known for Python and TypeScript / JavaScript only, so a variable shared by a Go service and a
Rails app, or read by nine programs of one repository, was a row with two readers or none. Each language now
records the reads whose name is a literal:

  Go `os.Getenv`, Java / Kotlin `System.getenv`, Rust `std::env::var`, C# `Environment.GetEnvironmentVariable`,
  PHP `getenv` / `env`, Ruby `ENV[..]` / `ENV.fetch`.

One repository, nine programs, one variable they all read (`SHARED_URL`); each also reads a variable of its own
and makes one read that must NOT count (a computed name, or a look-alike of the repository).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    # ---- Python and TypeScript (node candidates, as before)
    "py/app.py": 'import os\n\nSHARED = os.environ["SHARED_URL"]\nOWN = os.getenv("PY_ONLY")\n',
    "ts/package.json": '{"name": "ts", "version": "1.0.0"}\n',
    "ts/app.ts": "export const shared = process.env.SHARED_URL;\nexport const own = process.env.TS_ONLY;\n",
    # ---- Go
    "go/go.mod": "module example.com/svc\n\ngo 1.22\n",
    "go/main.go": """\
package main

import "os"

func name() string { return "COMPUTED" }

func main() {
	_ = os.Getenv("SHARED_URL")
	_, _ = os.LookupEnv("GO_ONLY")
	_ = os.Getenv(name())
}
""",
    # ---- Java
    "java/pom.xml": '<project xmlns="http://maven.apache.org/POM/4.0.0"><modelVersion>4.0.0</modelVersion>'
                    "<groupId>com.acme</groupId><artifactId>j</artifactId><version>1</version></project>\n",
    "java/src/main/java/com/acme/Config.java": """\
package com.acme;

public class Config {
    static final String NAME = "JAVA_ONLY";

    public String shared() { return System.getenv("SHARED_URL"); }

    public String own() { return System.getenv(NAME); }

    public String computed(String n) { return System.getenv(n); }
}
""",
    # ---- Kotlin
    "kotlin/build.gradle.kts": 'plugins { kotlin("jvm") version "1.9.22" }\n',
    "kotlin/src/main/kotlin/com/acme/Settings.kt": """\
package com.acme

class Settings {
    fun shared(): String? = System.getenv("SHARED_URL")

    fun own(): String? = System.getenv("KOTLIN_ONLY")

    fun computed(n: String): String? = System.getenv(n)
}
""",
    # ---- Rust
    "rust/Cargo.toml": '[package]\nname = "svc"\nversion = "0.1.0"\nedition = "2021"\n',
    "rust/src/main.rs": """\
use std::env;

fn main() {
    let _shared = env::var("SHARED_URL");
    let _own = std::env::var_os("RUST_ONLY");
    let name = String::from("COMPUTED");
    let _computed = env::var(&name);
}
""",
    # ---- C#
    "cs/Svc.csproj": '<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net8.0</TargetFramework>'
                     "</PropertyGroup></Project>\n",
    "cs/Config.cs": """\
using System;

namespace Svc;

public class Config
{
    private const string Own = "CSHARP_ONLY";

    public string? Shared() => Environment.GetEnvironmentVariable("SHARED_URL");

    public string? Mine() => Environment.GetEnvironmentVariable(Own);

    public string? Computed(string name) => Environment.GetEnvironmentVariable(name);
}
""",
    # ---- PHP
    "php/composer.json": json.dumps({"require": {"laravel/framework": "^11.0"}, "autoload": {"psr-4": {"App\\": "app/"}}}) + "\n",
    "php/app/Config.php": """\
<?php
namespace App;

class Config
{
    public function shared() { return getenv('SHARED_URL'); }

    public function own() { return env('PHP_ONLY'); }

    public function computed(string $name) { return getenv($name); }
}
""",
    # ---- Ruby
    "ruby/Gemfile": 'source "https://rubygems.org"\n',
    "ruby/lib/config.rb": """\
class Config
  def shared
    ENV["SHARED_URL"]
  end

  def own
    ENV.fetch("RUBY_ONLY")
  end

  def computed(name)
    ENV[name]
  end
end
""",
}
READERS = {
    "cs/Config.cs": "csharp", "go/main.go": "go", "java/src/main/java/com/acme/Config.java": "java",
    "kotlin/src/main/kotlin/com/acme/Settings.kt": "kotlin", "php/app/Config.php": "php", "py/app.py": "python",
    "ruby/lib/config.rb": "ruby", "rust/src/main.rs": "rust", "ts/app.ts": "typescript_javascript",
}


def _line(rel, text):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if text in ln)


@pytest.fixture(scope="module")
def bundle(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr09")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr09-environment-readers")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def test_one_variable_read_by_nine_programs_is_one_row_with_nine_readers(bundle):
    rows = bundle["shared_configuration"]["variables"]
    assert [r["name"] for r in rows] == ["SHARED_URL"]
    got = {r["file"]: r["language"] for r in rows[0]["readers"]}
    assert got == READERS
    assert rows[0]["files"] == 9 and rows[0]["languages"] == sorted(set(READERS.values()))


def test_each_reader_carries_the_line_of_the_read(bundle):
    readers = {r["file"]: r["lines"] for r in bundle["shared_configuration"]["variables"][0]["readers"]}
    for rel in READERS:
        assert readers[rel] == [_line(rel, "SHARED_URL")], rel


def test_a_variable_of_one_program_and_a_computed_name_are_not_rows(bundle):
    """Nine variables with one reader each are counted; a name that is a value (`os.Getenv(name())`,
    `System.getenv(n)`, `ENV[name]`) is not a read of any known variable."""
    summary = bundle["shared_configuration"]["summary"]
    assert summary["variables_read"] == 10 and summary["shared_variables"] == 1
    assert summary["cross_language_variables"] == 1
    text = json.dumps(bundle["shared_configuration"])
    assert "COMPUTED" not in text


def test_the_reads_make_no_edge_between_the_programs(bundle):
    assert bundle["edges"] == []
