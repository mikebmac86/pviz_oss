# SPDX-License-Identifier: AGPL-3.0-only
"""Recorded gap: Lombok. And a general one it exposed: a class's own member types in its body.

Lombok. The annotation processor adds accessors, constructors and a builder that are in no source file, so
`user.getName()` on a `@Data` class was UNRESOLVED (`java_typed_receiver_method_not_found`), `new Account(id)`
on a `@RequiredArgsConstructor` class looked like a call of a missing constructor, and a builder chain
resolved nothing. The members are derived from the class's fields and Lombok annotations (Lombok's by
import), with Lombok's own rules: nothing over a declared method, nothing for `AccessLevel.NONE`. A call
resolved to one says so: `java_lombok_generated_member`.

Own member types. A type name written inside a class (a return type) may name that class's own nested type.
Only enclosing classes' member types were considered, so a method returning its own nested type
(`Builder builder()`, hand-written) had an unknown result type and its chain was unresolved.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
D = "src/main/java/demo/"
APP = D + "App.java"

FILES = {
    D + "User.java":
        "package demo;\n\nimport lombok.Builder;\nimport lombok.Data;\n\n"
        "@Data\n@Builder\npublic class User {\n"
        "    private String name;\n    private boolean active;\n    private final int age;\n"
        "    private static int count;\n\n"
        "    public String display() {\n        return name;\n    }\n}\n",
    D + "Account.java":
        "package demo;\n\nimport lombok.AccessLevel;\nimport lombok.Getter;\n"
        "import lombok.RequiredArgsConstructor;\nimport lombok.Setter;\n\n"
        "@RequiredArgsConstructor\npublic class Account {\n"
        "    @Getter private final String id;\n"
        "    @Getter @Setter private long balance;\n"
        "    private String secret;\n"
        "    @Getter(AccessLevel.NONE) private String hidden;\n\n"
        "    public long getBalance() {\n        return balance + 1;\n    }\n}\n",
    # an annotation named like Lombok's, from somewhere else: nothing is generated
    D + "Getter.java": "package demo;\n\npublic @interface Getter {\n}\n",
    D + "NotLombok.java": "package demo;\n\n@Getter\npublic class NotLombok {\n    private String name;\n}\n",
    # a hand-written builder: a method returning the class's own nested type
    D + "Manual.java":
        "package demo;\n\npublic class Manual {\n"
        "    public static Builder builder() {\n        return new Builder();\n    }\n\n"
        "    public static class Builder {\n"
        "        public Builder size(int s) {\n            return this;\n        }\n\n"
        "        public Manual build() {\n            return new Manual();\n        }\n"
        "    }\n}\n",
    APP:
        "package demo;\n\npublic class App {\n"
        "    String run(User user, Account account, NotLombok other) {\n"
        "        String n = user.getName(); // DATA-GETTER\n"
        "        user.setName(\"x\"); // DATA-SETTER\n"
        "        boolean a = user.isActive(); // DATA-BOOLEAN-GETTER\n"
        "        int age = user.getAge(); // DATA-FINAL-GETTER\n"
        "        user.setAge(4); // FINAL-HAS-NO-SETTER\n"
        "        String d = user.display(); // DECLARED\n"
        "        User built = User.builder().name(\"y\").age(3).build(); // BUILDER\n"
        "        Account acc = new Account(\"id\"); // REQUIRED-ARGS-CTOR\n"
        "        String id = account.getId(); // FIELD-GETTER\n"
        "        account.setBalance(5); // FIELD-SETTER\n"
        "        long b = account.getBalance(); // EXPLICIT-WINS\n"
        "        String s = account.getSecret(); // NOT-ANNOTATED\n"
        "        String h = account.getHidden(); // ACCESS-NONE\n"
        "        String o = other.getName(); // NOT-LOMBOK\n"
        "        Manual m = Manual.builder().size(1).build(); // MANUAL-BUILDER\n"
        "        return n + d + id + b + a + age + s + built + acc + h + o + m;\n"
        "    }\n}\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("java-lombok")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="cg44-java-lombok")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    rows = []
    for p in sorted(work.rglob("call_graph_*.json")):
        rows.extend(r for r in (json.loads(p.read_text()).get("calls") or []) if r.get("language") == "java")

    def at(marker, name):
        line = next(i for i, ln in enumerate(FILES[APP].splitlines(), 1) if marker in ln)
        hits = [r for r in rows if r.get("caller_file") == APP and r.get("line") == line and r.get("callee_name") == name]
        assert len(hits) == 1, (marker, name, [r for r in rows if r.get("line") == line])
        return hits[0]

    return at


def _generated(row, symbol):
    assert (row["status"], row["callee_symbol"], row["reason"]) == \
        ("RESOLVED_INTERNAL", symbol, "java_lombok_generated_member"), row


def _open(row):
    assert row["status"] != "RESOLVED_INTERNAL" and not row.get("callee_symbol"), row


U, A = D + "User.java#demo.User", D + "Account.java#demo.Account"


def test_data_generates_accessors(calls):
    _generated(calls("DATA-GETTER", "getName"), U + ".getName")
    _generated(calls("DATA-SETTER", "setName"), U + ".setName")
    _generated(calls("DATA-BOOLEAN-GETTER", "isActive"), U + ".isActive")
    _generated(calls("DATA-FINAL-GETTER", "getAge"), U + ".getAge")
    _open(calls("FINAL-HAS-NO-SETTER", "setAge"))


def test_field_level_annotations(calls):
    _generated(calls("FIELD-GETTER", "getId"), A + ".getId")
    _generated(calls("FIELD-SETTER", "setBalance"), A + ".setBalance")
    _open(calls("NOT-ANNOTATED", "getSecret"))
    _open(calls("ACCESS-NONE", "getHidden"))


def test_a_declared_method_is_not_replaced(calls):
    for marker, name, symbol in (("EXPLICIT-WINS", "getBalance", A + ".getBalance"),
                                 ("DECLARED", "display", U + ".display")):
        row = calls(marker, name)
        assert (row["status"], row["callee_symbol"]) == ("RESOLVED_INTERNAL", symbol), row
        assert row["reason"] != "java_lombok_generated_member", row


def test_generated_constructor(calls):
    _generated(calls("REQUIRED-ARGS-CTOR", "<init>"), A + ".<init>")


def test_builder_chain(calls):
    _generated(calls("BUILDER", "builder"), U + ".builder")
    _generated(calls("BUILDER", "name"), U + ".UserBuilder.name")
    _generated(calls("BUILDER", "age"), U + ".UserBuilder.age")
    _generated(calls("BUILDER", "build"), U + ".UserBuilder.build")


def test_an_annotation_of_the_same_name_from_elsewhere_generates_nothing(calls):
    _open(calls("NOT-LOMBOK", "getName"))


def test_a_method_returning_its_own_nested_type_keeps_the_chain(calls):
    m = D + "Manual.java#demo.Manual"
    for name, symbol in (("builder", m + ".builder"), ("size", m + ".Builder.size"), ("build", m + ".Builder.build")):
        row = calls("MANUAL-BUILDER", name)
        assert (row["status"], row["callee_symbol"]) == ("RESOLVED_INTERNAL", symbol), row
        assert row["reason"] != "java_lombok_generated_member", row
