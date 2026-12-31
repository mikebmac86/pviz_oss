# SPDX-License-Identifier: AGPL-3.0-only
"""KOTLIN-SEMANTIC-01: compiler-assisted Kotlin call resolution (kotlinparser_cli --semantic + kotlin_semantic.py).

Each test pins a relationship the compiler evidence recovers AND the conservative behaviour next to it (dispatch kept
ambiguous, function values never edges, an unresolvable library never replaced by a same-named repository
declaration, source sets a platform cannot see never used)."""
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
    yield
    sys.path.remove(ANALYZER)


def _analyze(tmp_path, files, name, env=None):
    from services.analyzer import run_pviz_analyzer

    root = tmp_path / name
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp_path / f"work-{name}"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    old = {k: os.environ.get(k) for k in (env or {})}
    os.environ.update(env or {})
    try:
        res = run_pviz_analyzer(repo_path=str(root), job_id=f"ks01-{name}")
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return json.loads(Path(res.standard_json).read_text()), work


def _rows(work):
    return json.loads(next(work.rglob("call_graph_kotlin.json")).read_text())


def _line(files, file, marker):
    return next(i for i, ln in enumerate(files[file].splitlines(), 1) if marker in ln)


def _at(cg, files, file, marker, name):
    line = _line(files, file, marker)
    hits = [r for r in cg["calls"] if r["caller_file"] == file and r.get("line") == line and r.get("callee_name") == name]
    assert hits, f"no row {name} at {file}:{line}: {[r for r in cg['calls'] if r.get('line') == line]}"
    return hits[0]


K = "src/main/kotlin/com/acme/"
KT_SEM = {
    K + "Model.kt": "package com.acme\n\n"
                    "class User(val name: String) {\n    fun hello(): String = name\n}\n\n"
                    "class Repository<T>(private val items: List<T>) {\n    fun findById(i: Int): T = items[i]\n}\n\n"
                    "class Service {\n    fun getRepository(): Repository<User> = Repository(listOf(User(\"a\")))\n}\n\n"
                    "class Box<T>(val value: T)\n\n"
                    "interface Shape {\n    fun area(): Int\n}\n\n"
                    "class Square : Shape {\n    override fun area(): Int = 4\n}\n\n"
                    "class Circle : Shape {\n    override fun area(): Int = 3\n}\n\n"
                    "class Cookies {\n    fun add(url: Int, v: String): Int = url\n}\n\n"
                    "fun Cookies.add(url: String, v: String): Int = v.length\n\n"
                    "fun response(block: () -> Unit): Int = 1\n",
    K + "Use.kt": "package com.acme\n\n"
                  "fun chain(service: Service): String {\n"
                  "    val repo = service.getRepository()\n"
                  "    val user = repo.findById(0) // S-findById\n"
                  "    return user.hello() // S-generic-hello\n"
                  "}\n\n"
                  "fun direct(service: Service): String = service.getRepository().findById(0).hello() // S-chain\n\n"
                  "fun boxed(): String = Box(User(\"b\")).value.hello() // S-box\n\n"
                  "fun dispatch(s: Shape): Int = s.area() // S-dispatch\n\n"
                  "fun concrete(s: Square): Int = s.area() // S-final\n\n"
                  "fun ext(c: Cookies): Int = c.add(\"u\", \"v\") // S-ext\n\n"
                  "fun mem(c: Cookies): Int = c.add(1, \"v\") // S-mem\n\n"
                  "fun callback(onClick: () -> Unit) {\n    onClick() // S-fv\n}\n\n"
                  "fun library(): Int = listOf(1, 2).first() // S-lib\n\n"
                  "fun builder(): String = buildString { append(helperName()) } // S-builder\n\n"
                  "fun helperName(): String = \"h\"\n\n"
                  "fun own(): Int {\n    val response = response { } // S-own-init\n    return response\n}\n",
}


def test_kotlin_semantic_return_types_chains_generics_and_dispatch(tmp_path):
    _, work = _analyze(tmp_path, KT_SEM, "ksem")
    cg = _rows(work)
    assert cg["meta"]["semantic_resolution"]["ok"] is True, cg["meta"]
    use, model = K + "Use.kt", K + "Model.kt"

    def internal(marker, name, target):
        r = _at(cg, KT_SEM, use, marker, name)
        assert r["status"] == "RESOLVED_INTERNAL" and r["callee_symbol"].endswith(target), (marker, r)

    internal("S-findById", "findById", "Model.kt#com.acme.Repository.findById")
    internal("S-generic-hello", "hello", "Model.kt#com.acme.User.hello")      # Repository<User>.findById(): User
    internal("S-chain", "hello", "Model.kt#com.acme.User.hello")
    internal("S-chain", "findById", "Model.kt#com.acme.Repository.findById")
    internal("S-box", "hello", "Model.kt#com.acme.User.hello")                 # Box<User>.value: User
    internal("S-final", "area", "Model.kt#com.acme.Square.area")
    internal("S-own-init", "response", "Model.kt#com.acme.response")          # `val response = response {}`
    # interface dispatch. Fork patch 0124 (owner decision 2026-11-11): the declared member is the edge, marked
    # as virtual dispatch; the other members of the former three-symbol dispatch set are the possible callees.
    r = _at(cg, KT_SEM, use, "S-dispatch", "area")
    # (the structural and the compiler-backed resolver agree on the target; the structural row is kept)
    assert r["status"] == "RESOLVED_INTERNAL" and r["confidence"] == 0.7, r
    assert r["reason"].endswith("_declared_member_virtual_dispatch"), r
    assert r["callee_symbol"].endswith("Model.kt#com.acme.Shape.area"), r
    r = _at(cg, KT_SEM, use, "S-fv", "onClick")                                  # a function-typed value
    # accuracy overhaul: a function-typed PARAMETER invoked is decided at run time
    assert (r["status"], r.get("dynamic_kind")) == ("DYNAMIC", "parameter"), r
    r = _at(cg, KT_SEM, use, "S-lib", "first")
    assert r["status"] == "EXTERNAL", r
    # inside buildString { }: StringBuilder (with the full stdlib in view) has no member / extension `helperName`, so
    # the call binds to the package function; `append` is the StringBuilder member
    internal("S-builder", "helperName", "Use.kt#com.acme.helperName")
    assert _at(cg, KT_SEM, use, "S-builder", "append")["status"] == "EXTERNAL"
    internal("S-ext", "add", "Model.kt#com.acme.Cookies::add")    # String arguments: the member is not applicable
    internal("S-mem", "add", "Model.kt#com.acme.Cookies.add")     # Int argument: the member wins


KT_MPP = {
    "lib/common/src/com/acme/Platform.kt": "package com.acme\n\nexpect fun platformName(): String\n",
    "lib/jvm/src/com/acme/Platform.jvm.kt": "package com.acme\n\nactual fun platformName(): String = \"jvm\"\n\n"
                                            "internal fun jvmOnly(): Int = 1\n",
    "lib/js/src/com/acme/Platform.js.kt": "package com.acme\n\nactual fun platformName(): String = \"js\"\n\n"
                                          "internal fun jvmOnly(): Int = 2\n",
    "lib/common/src/com/acme/Use.kt": "package com.acme\n\nfun describe(): String = platformName() // M-common\n",
    "lib/jvm/src/com/acme/UseJvm.kt": "package com.acme\n\nfun jvmDescribe(): String = platformName() + jvmOnly() // M-jvm\n",
}


def test_kotlin_semantic_expect_actual_and_source_sets(tmp_path):
    _, work = _analyze(tmp_path, KT_MPP, "kmpp")
    cg = _rows(work)
    for f, marker in (("lib/common/src/com/acme/Use.kt", "M-common"), ("lib/jvm/src/com/acme/UseJvm.kt", "M-jvm")):
        r = _at(cg, KT_MPP, f, marker, "platformName")
        # the static target of every source set is the expect declaration -- never another platform's actual
        assert r["status"] != "RESOLVED_INTERNAL" or r["callee_symbol"].startswith("lib/common/"), (marker, r)
    r = _at(cg, KT_MPP, "lib/jvm/src/com/acme/UseJvm.kt", "M-jvm", "jvmOnly")
    assert r["status"] != "RESOLVED_INTERNAL" or r["callee_symbol"].startswith("lib/jvm/"), r   # never the js copy


KT_SHADOW = {
    K + "Local.kt": "package com.acme\n\nfun readUtf8(): String = \"\"\n",
    K + "Shadow.kt": "package com.acme\n\nimport okio.readUtf8\n\nfun s(): String = readUtf8() // X-shadow\n",
}


def test_kotlin_semantic_never_replaces_an_unresolvable_library_import(tmp_path):
    _, work = _analyze(tmp_path, KT_SHADOW, "kshadow")
    cg = _rows(work)
    r = _at(cg, KT_SHADOW, K + "Shadow.kt", "X-shadow", "readUtf8")
    assert r["status"] != "RESOLVED_INTERNAL", r     # the explicit (unresolvable) okio import outranks the same package


def test_kotlin_deep_nesting_is_extracted_and_semantic_failure_is_reported(tmp_path):
    deep = {K + "Deep.kt": "package com.acme\n\nfun helper(): Int = 1\n\nclass H {\n    fun go() {\n        "
                           + "apply { run { " * 150 + "helper()" + " } }" * 150 + "\n    }\n}\n"}
    bundle, work = _analyze(tmp_path, deep, "kdeep")
    cg = _rows(work)
    assert any(r.get("callee_name") == "helper" for r in cg["calls"]), "deep file produced no call rows"
    assert bundle["meta"]["analysis_health"] == "complete"
    bundle, work = _analyze(tmp_path, KT_SEM, "kfail", env={"PVIZ_KOTLIN_SEMANTIC_XMX": "16m"})
    assert bundle["meta"]["analysis_health"] == "degraded"
    reasons = " ".join(d.get("reason", "") for d in bundle["meta"]["pipeline_degradations"])
    assert "semantic_resolution" in reasons, bundle["meta"]["pipeline_degradations"]


def test_kotlin_semantic_selector_off_keeps_the_psi_rules(tmp_path):
    _, work = _analyze(tmp_path, KT_SEM, "koff", env={"PVIZ_KOTLIN_SEMANTIC": "off"})
    cg = _rows(work)
    assert cg["meta"]["semantic_resolution"]["enabled"] is False
    assert not any(str(r.get("reason", "")).startswith("kotlin_semantic") for r in cg["calls"])


def test_kotlin_semantic_helper_failure_leaves_no_temp_files(tmp_path, monkeypatch):
    import tempfile

    # 2026-12-04: the check looked at the machine's shared temp directory, where the Kotlin tests of the other
    # parallel workers create and remove the same kind of directory: on the main run of 2026-12-04 one of theirs
    # was there at the wrong moment and this test failed. The analysis gets a temp directory of its own.
    private = tmp_path / "tmp"
    private.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(private))
    bundle, work = _analyze(tmp_path, KT_SHADOW, "kleak", env={"PVIZ_KOTLIN_SEMANTIC_XMX": "2m"})   # the JVM cannot start
    assert _rows(work)["meta"]["semantic_resolution"]["ok"] is False
    assert bundle["meta"]["analysis_health"] == "degraded"
    left = sorted(str(p) for p in tmp_path.rglob("pviz-kotlin-semantic-*"))
    assert left == [], "a failed semantic helper left its temp directory behind"


def test_kotlin_string_literal_line_separators_do_not_lose_the_file(tmp_path):
    # "\u0085" / "\u2028" literals are decoded into the extractor's JSON record; Python's str.splitlines() treated them
    # as record separators, the record failed to decode and the whole file was lost
    files = {K + "Sep.kt": "package com.acme\n\nfun target(s: String): Int = s.length\n\n"
                           "fun nel(): Int = target(\"a\\u0085b\") // X-nel\n\n"
                           "fun ls(): Int = target(\"a\\u2028b\\u2029c\\u001cd\") // X-ls\n"}
    bundle, work = _analyze(tmp_path, files, "ksep")
    cg = _rows(work)
    for marker in ("X-nel", "X-ls"):
        r = _at(cg, files, K + "Sep.kt", marker, "target")
        assert r["status"] == "RESOLVED_INTERNAL", r
    assert bundle["meta"]["analysis_health"] == "complete", bundle["meta"]["pipeline_degradations"]
