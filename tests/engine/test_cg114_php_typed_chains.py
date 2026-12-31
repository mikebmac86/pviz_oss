# SPDX-License-Identifier: AGPL-3.0-only
"""PHP call chains are typed through the declared return types of the repository's own methods and functions (accuracy overhaul).

`user()->roles()->active()->first()`: the function `user()` returns User, `roles()` returns RoleQuery, `active(): static` keeps RoleQuery, `first(): ?Role`
gives Role; every call resolves to the method of the class the chain has reached. A chain that reaches a class outside the repository is that
library's; a link with no declared class, or no such method, leaves the rest of the chain open.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

CODE = (
    "<?php\nnamespace App;\n\n"
    "use Illuminate\Support\Collection;\n\n"
    "class User {\n    public function roles(): RoleQuery { return new RoleQuery(); }\n    public function plain() { return 1; }\n"
    "    public function items(): Collection { return new Collection(); }\n}\n\n"
    "class RoleQuery {\n    public function active(): static { return $this; }\n    public function first(): ?Role { return null; }\n"
    "    public function untyped() { return 1; }\n}\n\n"
    "class Role {\n    public function label(): string { return ''; }\n}\n\n"
    "function user(): User { return new User(); }\n\n"
    "class Svc {\n"
    "    private User $u;\n\n"
    "    public function make(): Role { return new Role(); }\n\n"
    "    public function go(User $user) {\n"
    "        user()->roles()->active()->first(); // C-func\n"
    "        $this->make()->label(); // C-this\n"
    "        $user->roles()->active(); // C-typed\n"
    "        $this->u->roles()->first()->label(); // C-prop\n"
    "        (new Svc)->make()->label(); // C-new\n"
    "        $user->roles()->bogus(); // C-unknown-name\n"
    "        $user->plain()->roles(); // C-undeclared-return\n"
    "        $user->roles()->untyped()->label(); // C-untyped-link\n"
    "        $user->items()->map(fn ($x) => $x); // C-external\n"
    "        $q = $user->roles(); // C-assigned\n"
    "        $q->active()->first(); // C-assigned-use\n"
    "    }\n}\n\n"
    "abstract class BaseCase {\n    protected User $users;\n\n    public function rq() { return $this->users->roles(); }\n}\n\n"
    "class ChildCase extends BaseCase {\n"
    "    public function go() {\n"
    "        $this->users->roles(); // C-inherited-prop\n"
    "        $this->users->roles()->first()->label(); // C-inherited-prop-chain\n"
    "        $r = $this->users->roles()->first(); // C-inherited-prop-var\n"
    "        $r->label(); // C-inherited-prop-var-use\n"
    "        $this->other->roles(); // C-undeclared-prop\n"
    "        $this->rq()->first(); // C-inferred-return\n"
    "    }\n}\n\n"
    "class Queries {\n    public User $users;\n}\n\n"
    "class Holder {\n    protected Queries $queries;\n\n"
    "    public function go() {\n"
    "        $this->queries->users->roles(); // C-nested-prop\n"
    "        $q = $this->queries->users; // C-prop-var\n"
    "        $q->roles()->first(); // C-prop-var-use\n"
    "    }\n}\n"
)


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "phpapp"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.php").write_text(CODE, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg114-php")
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


def _at(rows, marker, name):
    line = next(i for i, ln in enumerate(CODE.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line and r.get("callee_name") == name or (r.get("line") == line and str(r.get("callee_symbol", "")).endswith("::" + name))]


def _resolved_to(rows, marker, name, target):
    hits = _at(rows, marker, name)
    return any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith(target) for r in hits), hits


@pytest.mark.parametrize("marker,name,target", [
    ("C-func", "roles", "User::roles"), ("C-func", "active", "RoleQuery::active"), ("C-func", "first", "RoleQuery::first"),
    ("C-this", "label", "Role::label"), ("C-typed", "active", "RoleQuery::active"),
    ("C-prop", "first", "RoleQuery::first"), ("C-prop", "label", "Role::label"),
    ("C-new", "label", "Role::label"), ("C-assigned-use", "active", "RoleQuery::active"), ("C-assigned-use", "first", "RoleQuery::first"),
])
def test_a_call_resolves_to_the_method_of_the_class_its_chain_reached(rows, marker, name, target):
    ok, hits = _resolved_to(rows, marker, name, target)
    assert ok, hits


def test_a_chain_reaching_a_class_outside_the_repository_is_external(rows):
    hits = _at(rows, "C-external", "map")
    assert any(r["status"] == "EXTERNAL" and r.get("reason") == "php_chain_external_type" for r in hits), hits


@pytest.mark.parametrize("marker,name", [("C-unknown-name", "bogus"), ("C-undeclared-return", "roles"), ("C-untyped-link", "label")])
def test_a_link_without_a_declared_class_or_method_leaves_the_call_open(rows, marker, name):
    hits = _at(rows, marker, name)
    assert hits and not any(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits


@pytest.mark.parametrize("marker,name,target", [
    ("C-inherited-prop", "roles", "User::roles"), ("C-inherited-prop-chain", "first", "RoleQuery::first"),
    ("C-inherited-prop-chain", "label", "Role::label"), ("C-inherited-prop-var-use", "label", "Role::label"),
    ("C-inferred-return", "first", "RoleQuery::first"),
    ("C-nested-prop", "roles", "User::roles"), ("C-prop-var-use", "roles", "User::roles"), ("C-prop-var-use", "first", "RoleQuery::first"),
])
def test_a_typed_property_a_repository_base_declares_types_the_subclass_chain(rows, marker, name, target):
    ok, hits = _resolved_to(rows, marker, name, target)
    assert ok, hits


def test_a_property_no_class_of_the_lineage_types_leaves_the_call_open(rows):
    hits = _at(rows, "C-undeclared-prop", "roles")
    assert hits and not any(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits
