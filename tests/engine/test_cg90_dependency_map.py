# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul phase 1 (L1): the dependency map -- what a repository declares (manifests) and what its lock
files resolve (exact versions), per ecosystem and scope, read as text only (analyzer/dependency_map.py). Covers the
ecosystems the framework readers lacked (composer, nuget) and every lock file; a workspace member's dependencies
are resolved by the lock file at the workspace root."""
from __future__ import annotations

import json
import sys

import pytest

sys.path.insert(0, "/app/pviz_engine/saas_analyzer")

FILES = {
    "Cargo.toml": '[workspace]\nmembers = ["crates/app"]\n',
    "Cargo.lock": (
        'version = 3\n\n[[package]]\nname = "app"\nversion = "0.1.0"\n\n'
        '[[package]]\nname = "serde"\nversion = "1.0.210"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n\n'
        '[[package]]\nname = "tokio"\nversion = "1.41.0"\nsource = "registry+https://github.com/rust-lang/crates.io-index"\n'
    ),
    "crates/app/Cargo.toml": '[package]\nname = "app"\nversion = "0.1.0"\n\n[dependencies]\nserde = "1"\ntokio = { version = "1", features = ["rt"] }\n',
    "package.json": json.dumps({"name": "web", "dependencies": {"express": "^4.18.0"}, "devDependencies": {"jest": "^29"}}),
    "package-lock.json": json.dumps({
        "lockfileVersion": 3,
        "packages": {"": {"name": "web"}, "node_modules/express": {"version": "4.19.2"},
                     "node_modules/jest": {"version": "29.7.0"}, "node_modules/a/node_modules/qs": {"version": "6.11.0"}},
    }),
    "web2/package.json": json.dumps({"name": "web2", "dependencies": {"zod": "^3.23.0", "@scope/pkg": "^1.0.0"}}),
    "web2/pnpm-lock.yaml": (
        "lockfileVersion: '9.0'\n\nimporters:\n  .:\n    dependencies:\n      zod:\n        specifier: ^3.23.0\n"
        "        version: 3.23.8\n\npackages:\n\n  '@scope/pkg@1.2.0':\n    resolution: {integrity: sha512-x}\n\n"
        "  zod@3.23.8:\n    resolution: {integrity: sha512-y}\n\nsnapshots:\n\n  zod@3.23.8: {}\n"
    ),
    "tools/pyproject.toml": '[project]\nname = "tools"\ndependencies = ["colorama; sys_platform == \'win32\'"]\n\n[dependency-groups]\ndev = ["ruff", {include-group = "lint"}]\nlint = ["flake8>=7"]\n',
    "go.mod": "module example.com/svc\n\ngo 1.22\n\nrequire github.com/gorilla/mux v1.8.1\n",
    "go.sum": "github.com/gorilla/mux v1.8.1 h1:abc=\ngithub.com/gorilla/mux v1.8.1/go.mod h1:def=\n",
    "py/requirements.txt": "flask==3.0.3\nrequests>=2.31\n",
    "py/poetry.lock": '[[package]]\nname = "Flask"\nversion = "3.0.3"\n\n[[package]]\nname = "requests"\nversion = "2.32.3"\n',
    "Gemfile": 'source "https://rubygems.org"\ngem "rails", "~> 7.1"\n',
    "Gemfile.lock": "GEM\n  remote: https://rubygems.org/\n  specs:\n    rails (7.1.3)\n    rack (3.0.9)\n\nPLATFORMS\n  ruby\n",
    "composer.json": json.dumps({"require": {"php": ">=8.1", "monolog/monolog": "^3.0"}, "require-dev": {"phpunit/phpunit": "^10"}}),
    "composer.lock": json.dumps({"packages": [{"name": "monolog/monolog", "version": "3.5.0"}],
                                 "packages-dev": [{"name": "phpunit/phpunit", "version": "10.5.9"}]}),
    "src/App/App.csproj": (
        '<Project Sdk="Microsoft.NET.Sdk"><ItemGroup>'
        '<PackageReference Include="Serilog" Version="3.1.1" />'
        '<PackageReference Include="Dapper"><Version>2.1.35</Version></PackageReference>'
        '</ItemGroup></Project>'
    ),
    "src/App/packages.lock.json": json.dumps({"version": 1, "dependencies": {"net8.0": {
        "Serilog": {"type": "Direct", "requested": "[3.1.1, )", "resolved": "3.1.1"}}}}),
}


@pytest.fixture(scope="module")
def dep_map(tmp_path_factory):
    root = tmp_path_factory.mktemp("repo")
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from analyzer.dependency_map import build_dependency_map
    return build_dependency_map(root)


def _direct(dep_map, ecosystem, scope):
    return {d["name"]: d for d in dep_map["ecosystems"][ecosystem]["scopes"][scope]["direct"]}


def test_every_ecosystem_is_present(dep_map):
    assert set(dep_map["ecosystems"]) == {"cargo", "npm", "go", "pypi", "gem", "composer", "nuget"}
    assert dep_map["schema"] == "dependency_map@v1"


def test_a_workspace_members_dependencies_are_locked_by_the_root_lock_file(dep_map):
    # `crates/app` declares serde / tokio; the lock file is the workspace root's
    d = _direct(dep_map, "cargo", "crates/app")
    assert d["serde"]["locked"] == "1.0.210" and d["tokio"]["locked"] == "1.41.0", d
    assert dep_map["ecosystems"]["cargo"]["scopes"]["crates/app"]["lock"] == "Cargo.lock"


def test_npm_locked_versions_include_the_resolved_not_the_range(dep_map):
    d = _direct(dep_map, "npm", ".")
    assert d["express"]["locked"] == "4.19.2" and d["jest"]["locked"] == "29.7.0", d
    assert dep_map["ecosystems"]["npm"]["scopes"]["."]["locked_total"] == 3  # nested node_modules/a/node_modules/qs too
    assert dep_map["ecosystems"]["npm"]["scopes"]["web2"]["locked_total"] == 2  # zod (packages + snapshots), @scope/pkg


def test_pnpm_lock_packages_and_scoped_names(dep_map):
    d = _direct(dep_map, "npm", "web2")
    assert d["zod"]["locked"] == "3.23.8" and d["@scope/pkg"]["locked"] == "1.2.0", d


def test_pep_735_dependency_groups_are_declared_dependencies(dep_map):
    names = set(_direct(dep_map, "pypi", "tools"))
    assert {"colorama", "ruff", "flake8"} <= names, names  # the include-group table is skipped, its group is read


def test_go_sum_gives_the_module_version_once(dep_map):
    assert _direct(dep_map, "go", ".")["github.com/gorilla/mux"]["locked"] == "1.8.1"


def test_python_poetry_lock_names_are_normalised(dep_map):
    d = _direct(dep_map, "pypi", "py")
    assert d["flask"]["locked"] == "3.0.3" and d["requests"]["locked"] == "2.32.3", d


def test_gem_lock_specs(dep_map):
    assert _direct(dep_map, "gem", ".")["rails"]["locked"] == "7.1.3"


def test_composer_platform_requirements_are_not_packages(dep_map):
    d = _direct(dep_map, "composer", ".")
    assert "php" not in d and d["monolog/monolog"]["locked"] == "3.5.0" and d["phpunit/phpunit"]["locked"] == "10.5.9", d


def test_csproj_package_references_in_both_spellings(dep_map):
    d = _direct(dep_map, "nuget", "src/App")
    assert d["Serilog"]["locked"] == "3.1.1" and d["Dapper"]["spec"] == "2.1.35", d


def test_the_map_is_deterministic(dep_map, tmp_path_factory):
    from analyzer.dependency_map import build_dependency_map
    root = tmp_path_factory.mktemp("again")
    for rel, text in FILES.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    assert json.dumps(build_dependency_map(root), sort_keys=True) == json.dumps(dep_map, sort_keys=True)
