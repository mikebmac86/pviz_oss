# SPDX-License-Identifier: AGPL-3.0-only
"""Bundles in the development loop (2026-12-03, pviz_slicer/tools/workflow.py and pviz_flow.py): what a change
touches, the tests to run for it, the revision check, the agent map and the compact lookups. The bundles are real
analyses of a small project at two revisions."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

FLOW = Path("/app/pviz_engine/slicer/pviz_flow.py")

V1 = {
    "requirements.txt": "flask==3.0.0\nrequests==2.31.0\n",
    "README.md": "# shop\n",
    "shop/__init__.py": "",
    "shop/api.py": "from flask import Flask\n\nfrom shop.orders import total\n\napp = Flask(__name__)\n\n\n"
                   "@app.route('/orders')\ndef orders():\n    return str(total([1, 2]))\n",
    "shop/client.py": "import requests\n\n\ndef fetch():\n    return requests.get('http://localhost:5000/orders')\n",
    "shop/orders.py": "from shop.pricing import price\n\n\ndef total(items):\n    return sum(price(i) for i in items)\n\n\n"
                      "def count(items):\n    return len(items)\n",
    "shop/pricing.py": "RATE = 2\n\n\ndef price(item):\n    return item * RATE\n\n\ndef discount(item):\n    return item\n",
    "shop/report.py": "from shop.orders import count\n\n\ndef lines(items):\n    return count(items)\n",
    "shop/util.py": "def slug(text):\n    return text.lower()\n",
    "tests/__init__.py": "",
    "tests/test_orders.py": "from shop.orders import total\n\n\ndef test_total():\n    assert total([1]) == 2\n",
    "tests/test_pricing.py": "from shop.pricing import discount\n\n\ndef test_discount():\n    assert discount(1) == 1\n",
    "tests/test_report.py": "from shop import report\n\n\ndef test_lines():\n    assert report.lines([1]) == 1\n",
    "tests/test_util.py": "from shop.util import slug\n\n\ndef test_slug():\n    assert slug('A') == 'a'\n",
}
V2 = dict(V1)
V2.update({
    # the route moves: the client's join breaks; pricing now imports orders: a new cycle orders <-> pricing
    "shop/api.py": V1["shop/api.py"].replace("'/orders'", "'/v2/orders'"),
    "shop/pricing.py": "from shop import orders\n\nRATE = 2\n\n\ndef price(item):\n    return item * RATE\n\n\n"
                       "def discount(item):\n    return item\n\n\ndef bulk(items):\n    return orders.count(items)\n",
})

PRICING_DIFF = """\
diff --git a/shop/pricing.py b/shop/pricing.py
index 111..222 100644
--- a/shop/pricing.py
+++ b/shop/pricing.py
@@ -4,2 +4,2 @@ RATE = 2
 def price(item):
-    return item * RATE
+    return item * RATE * 1
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1 @@
-# shop
+# the shop
"""


def _analyze(tmp, files, name):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    root = tmp / name / "shop-repo"
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / name / "work")
    return Path(run_pviz_analyzer(repo_path=str(root), job_id=f"wf01-{name}").standard_json)


@pytest.fixture(scope="module")
def bundles(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("wf01")
    return _analyze(tmp, V1, "v1"), _analyze(tmp, V2, "v2")


def _W():
    sys.path.insert(0, str(FLOW.parent))
    from pviz_slicer.loader import load_bundle
    from pviz_slicer.tools import workflow
    return workflow, load_bundle


def _flow(*args, stdin=None):
    return subprocess.run([sys.executable, "-I", "-B", str(FLOW), *[str(a) for a in args]], input=stdin,
                          capture_output=True, text=True, timeout=300)


# --- reading a change ------------------------------------------------------------------------------------------------

def test_a_unified_diff_gives_files_statuses_and_new_side_lines():
    W, _ = _W()
    ch = W.parse_changes(
        PRICING_DIFF
        + "diff --git a/old.py b/old.py\ndeleted file mode 100644\n--- a/old.py\n+++ /dev/null\n@@ -1,2 +0,0 @@\n-a\n-b\n"
        + "diff --git a/new.py b/new.py\nnew file mode 100644\n--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,3 @@\n+a\n+b\n+c\n"
        + "diff --git a/a/x.py b/b/y.py\nsimilarity index 90%\nrename from a/x.py\nrename to b/y.py\n"
          "--- a/a/x.py\n+++ b/b/y.py\n@@ -3 +3 @@\n-q\n+r\n"
        + "diff --git a/gone.py b/gone.py\n--- a/gone.py\n+++ b/gone.py\n@@ -5,2 +4,0 @@\n-x\n-y\n")
    assert ch["shop/pricing.py"] == {"status": "modified", "old_path": None, "lines": [[4, 5]]}
    assert ch["old.py"]["status"] == "deleted" and ch["old.py"]["lines"] == []
    assert ch["new.py"] == {"status": "added", "old_path": None, "lines": [[1, 3]]}
    assert ch["b/y.py"] == {"status": "renamed", "old_path": "a/x.py", "lines": [[3, 3]]}
    assert ch["gone.py"]["lines"] == [[4, 5]]          # lines were only removed: the gap they left


def test_name_status_lines_and_plain_paths_are_changes_too():
    W, _ = _W()
    ch = W.parse_changes("M\tshop/api.py\nA\tshop/new.py\nD\tshop/old.py\nR087\tshop/a.py\tshop/b.py\n")
    assert {k: v["status"] for k, v in ch.items()} == {
        "shop/api.py": "modified", "shop/new.py": "added", "shop/old.py": "deleted", "shop/b.py": "renamed"}
    assert ch["shop/b.py"]["old_path"] == "shop/a.py"
    assert list(W.parse_changes("shop\\\\api.py\n\nshop/util.py\n")) == ["shop/api.py", "shop/util.py"] \
        or list(W.parse_changes("shop/api.py\n\nshop/util.py\n")) == ["shop/api.py", "shop/util.py"]


# --- tests to run ----------------------------------------------------------------------------------------------------

def test_tests_are_selected_through_calls_and_imports(bundles):
    W, load = _W()
    r = W.build_test_selection(load(bundles[0]), W.parse_changes(PRICING_DIFF), runner="pytest")
    by = {t["test_file"]: t["basis"] for t in r["tests"]}
    # total() calls price(): a resolved chain; test_pricing imports the file; test_report only imports a file that
    # imports a file that imports it
    assert by["tests/test_orders.py"] == "call_graph"
    assert by["tests/test_pricing.py"] in ("call_graph", "import_binding", "file_import")
    assert "tests/test_util.py" not in by
    assert r["run_all"] is False and r["ignored_files"] == ["README.md"]
    assert r["command"][0] == "pytest" and set(r["command"][1:]) == set(by)


def test_a_test_reached_only_through_imports_is_in_safe_mode_and_not_in_precise(bundles):
    W, load = _W()
    g, ch = load(bundles[0]), W.parse_changes("shop/orders.py\n")
    safe = {t["test_file"]: t["basis"] for t in W.build_test_selection(g, ch)["tests"]}
    precise = {t["test_file"] for t in W.build_test_selection(g, ch, mode="precise")["tests"]}
    assert "tests/test_report.py" in safe and "tests/test_orders.py" in precise
    assert precise <= set(safe)
    assert all(b not in ("imports", "candidate") for f, b in safe.items() if f in precise)


def test_what_precise_mode_leaves_out_for_imports_is_counted_and_the_review_does_not_call_it_untested(tmp_path):
    # tests/test_b.py imports lib/b.py, which imports lib/a.py and calls nothing in it
    files = {"lib/__init__.py": "", "lib/a.py": "def f():\n    return 1\n",
             "lib/b.py": "import lib.a\n\n\ndef g():\n    return 2\n",
             "tests/test_b.py": "import lib.b\n\n\ndef test_g():\n    assert lib.b.g() == 2\n"}
    W, load = _W()
    g, ch = load(_analyze(tmp_path, files, "imp")), W.parse_changes("lib/a.py\n")
    safe = W.build_test_selection(g, ch)
    assert {t["test_file"]: t["basis"] for t in safe["tests"]} == {"tests/test_b.py": "imports"}
    assert safe["import_reach"]["test_files_not_selected_total"] == 0
    precise = W.build_test_selection(g, ch, mode="precise")
    assert precise["tests"] == []
    assert precise["import_reach"] == {"test_files_not_selected": ["tests/test_b.py"],
                                       "test_files_not_selected_total": 1}
    assert "Not selected: 1 test file that reaches the change only through the imports" in W.render_markdown(precise)
    review = W.build_change_review(g, ch)
    assert "no_test_reaches" not in {x["flag"] for x in review["flags"]}


@pytest.mark.parametrize("change, reason", [
    ("M\trequirements.txt\n", "build, dependency or test configuration"),
    ("M\ttests/conftest.py\n", "build, dependency or test configuration"),
    ("D\tshop/legacy.py\n", "deleted"),
    ("A\tshop/schema.graphql\n", "not a file this analysis reads"),
    ("M\t.github/workflows/ci.yml\n", "build, dependency or test configuration"),
])
def test_a_change_the_bundle_cannot_bound_runs_everything(bundles, change, reason):
    W, load = _W()
    r = W.build_test_selection(load(bundles[0]), W.parse_changes(change))
    assert r["run_all"] is True and reason in r["run_all_reasons"][0] and r["command"] is None
    precise = W.build_test_selection(load(bundles[0]), W.parse_changes(change), mode="precise")
    assert precise["run_all"] is False and precise["not_bounded"]


def test_prose_changes_select_nothing_and_a_changed_test_selects_itself(bundles):
    W, load = _W()
    g = load(bundles[0])
    assert W.build_test_selection(g, W.parse_changes("M\tREADME.md\nM\tdocs/guide.rst\nD\tLICENSE\n"))["test_files"] == []
    r = W.build_test_selection(g, W.parse_changes("M\ttests/test_util.py\n"))
    assert r["tests"] == [{"test_file": "tests/test_util.py", "basis": "changed", "depth": 0,
                           "through": "tests/test_util.py"}]


def test_runner_formats():
    W, _ = _W()
    assert W._command("go", ["a/b_test.go", "a/c_test.go", "d_test.go"]) == ["go", "test", "./.", "./a"]
    assert W._command("maven", ["src/test/java/FooTest.java", "x/BarTest.java"]) == ["mvn", "test", "-Dtest=BarTest,FooTest"]
    assert W._command("gradle", ["x/BarTest.kt"]) == ["./gradlew", "test", "--tests", "*BarTest"]
    assert W._command("dotnet", ["t/OrderTests.cs"]) == ["dotnet", "test", "--filter", "FullyQualifiedName~OrderTests"]
    assert W._command("pytest", []) is None


def test_the_command_line_prints_paths_or_ALL(bundles):
    p = _flow("tests", bundles[0], "--diff", "-", stdin="shop/util.py\n")
    assert p.returncode == 0 and p.stdout.split() == ["tests/test_util.py"], p.stderr
    p = _flow("tests", bundles[0], "--diff", "-", stdin="requirements.txt\nshop/util.py\n")
    assert p.returncode == 0 and p.stdout.strip() == "ALL"
    p = _flow("tests", bundles[0], "--diff", "-", "--runner", "pytest", "--format", "command", stdin="shop/util.py\n")
    assert p.stdout.strip() == "pytest tests/test_util.py"
    p = _flow("tests", bundles[0], "--diff", "-", stdin="README.md\n")
    assert p.returncode == 0 and p.stdout.strip() == ""


# --- what a change touches -------------------------------------------------------------------------------------------

def test_the_review_names_callers_outside_the_change_and_the_tests(bundles):
    W, load = _W()
    r = W.build_change_review(load(bundles[0]), W.parse_changes(PRICING_DIFF))
    s = r["summary"]
    assert s["files_changed"] == 2 and s["files_not_in_bundle"] == 1 and s["code_files"] == 1
    f = next(x for x in r["files"] if x["file"] == "shop/pricing.py")
    called = {c["symbol"]: c["callers"] for c in f["called_from_outside_change"]}
    assert called["shop/pricing.py#price"] == ["shop/orders.py#total"]
    assert "shop/orders.py" in f["importers"]
    # the changed lines are inside price(): the bundle records Python start lines
    assert {"symbol": "shop/pricing.py#price", "basis": "start_line"} in f["touched_symbols"]
    assert next(x for x in r["files"] if x["file"] == "README.md")["kind"] == "inert"
    assert {t["test_file"] for t in r["tests"]} >= {"tests/test_orders.py", "tests/test_pricing.py"}


def test_a_caller_inside_the_change_is_not_an_outside_caller(bundles):
    W, load = _W()
    r = W.build_change_review(load(bundles[0]), W.parse_changes("shop/pricing.py\nshop/orders.py\n"))
    f = next(x for x in r["files"] if x["file"] == "shop/pricing.py")
    assert "shop/pricing.py#price" not in {c["symbol"] for c in f["called_from_outside_change"]}


def test_the_review_flags_a_file_in_a_cycle_and_framework_surface(bundles):
    W, load = _W()
    r = W.build_change_review(load(bundles[1]), W.parse_changes("shop/pricing.py\nshop/api.py\n"))
    flags = {(x["flag"], x["file"]) for x in r["flags"]}
    assert ("in_dependency_cycle", "shop/pricing.py") in flags
    assert ("framework_surface", "shop/api.py") in flags
    md = W.render_markdown(r)
    assert "## PViz change review" in md and "in dependency cycle" in md and "`shop/pricing.py`" in md


def test_a_file_no_test_reaches_is_flagged(bundles):
    W, load = _W()
    r = W.build_change_review(load(bundles[0]), W.parse_changes("shop/client.py\n"))
    assert ("no_test_reaches", "shop/client.py") in {(x["flag"], x["file"]) for x in r["flags"]}
    r = W.build_change_review(load(bundles[0]), W.parse_changes("shop/util.py\n"))
    assert "no_test_reaches" not in {x["flag"] for x in r["flags"]}


# --- the revision check ----------------------------------------------------------------------------------------------

def test_a_revision_that_adds_a_cycle_and_breaks_a_service_call_fails(bundles):
    W, load = _W()
    r = W.build_revision_check(load(bundles[0]), load(bundles[1]))
    assert r["status"] == "fail"
    by = {f["title"]: f for f in r["findings"]}
    cyc = by["new dependency cycles"]
    assert cyc["severity"] == "fail" and cyc["rows"][0]["members"] == ["shop/orders.py", "shop/pricing.py"]
    assert by["cross-runtime calls that lost their server"]["rows"][0]["client_file"] == "shop/client.py"
    md = W.render_markdown(r)
    assert "revision check: failed" in md and "FAIL: 1 new dependency cycle\n" in md


def test_the_reverse_revision_passes_and_reports_the_improvement(bundles):
    W, load = _W()
    r = W.build_revision_check(load(bundles[1]), load(bundles[0]))
    assert r["status"] in ("pass", "warn") and not [f for f in r["findings"] if f["severity"] == "fail"]
    assert r["improved"]["cycles_resolved"] == 1


def test_what_fails_a_revision_is_chosen(bundles):
    W, load = _W()
    base, head = load(bundles[0]), load(bundles[1])
    r = W.build_revision_check(base, head, fail_on=["rules"])
    assert r["status"] == "warn" and {f["severity"] for f in r["findings"]} == {"warn"}
    with pytest.raises(ValueError):
        W.build_revision_check(base, head, fail_on=["cycle"])


def test_a_cycle_that_grows_is_reported_as_grown(bundles):
    W, load = _W()
    base, head = load(bundles[1]), load(bundles[1])
    # a third file joins the cycle of the head
    for nid, rec in head.nodes.items():
        if rec.file == "shop/report.py":
            rec.scc_id, rec.scc_size = next(r.scc_id for r in head.nodes.values() if r.file == "shop/pricing.py"), 3
    r = W.build_revision_check(base, head)
    grown = next(f for f in r["findings"] if f["title"] == "dependency cycles that grew")
    assert grown["rows"] == [{"files": 3, "was": 2, "added": ["shop/report.py"], "new_dependencies": []}]


def test_the_check_command_exits_1_on_a_failed_revision(bundles):
    p = _flow("check", bundles[0], bundles[1])
    assert p.returncode == 1 and "revision check: failed" in p.stdout
    p = _flow("check", bundles[0], bundles[0], "--format", "json")
    assert p.returncode == 0 and json.loads(p.stdout)["status"] == "pass"
    p = _flow("check", bundles[0], bundles[1], "--fail-on", "nonsense")
    assert p.returncode not in (0, 1) and "unknown check" in p.stderr


# --- for agents ------------------------------------------------------------------------------------------------------

def test_the_agent_map_fits_its_budget_and_keeps_the_caveats(bundles):
    W, load = _W()
    g = load(bundles[1])
    small = W.build_agent_map(g, budget_tokens=400)
    assert small["markdown_chars"] <= 400 * 4 and small["markdown"].startswith("# Repository map: ")
    big = W.build_agent_map(g, budget_tokens=4000)
    md = big["markdown"]
    for part in ("## Where the code is", "## Tests", "## What the analysis does not see", "## Dependency cycles",
                 "`shop/orders.py`"):
        assert part in md, part
    assert big["cycles_total"] == 1 and big["tests"]["test_files"] >= 4
    assert md.index("## What the analysis does not see") < md.index("## Dependency cycles")


def test_find_callers_callees_and_file(bundles):
    W, load = _W()
    g = load(bundles[0])
    found = W.find_symbols(g, "price")
    assert found["matches"][0]["symbol"] == "shop/pricing.py#price" and found["matches"][0]["callers"] == 1
    callers = W.symbol_neighbors(g, "price", direction="callers", depth=3)
    assert callers["symbol"] == "shop/pricing.py#price"
    assert [(r["symbol"], r["depth"]) for r in callers["rows"]][:2] == [("shop/orders.py#total", 1),
                                                                         ("shop/api.py#orders", 2)]
    assert callers["rows"][0]["lines"] == [5]
    assert any(r["test"] for r in callers["rows"])
    callees = W.symbol_neighbors(g, "shop/orders.py#total", direction="callees")
    assert [r["symbol"] for r in callees["rows"]] == ["shop/pricing.py#price"]
    card = W.file_card(g, "shop/orders.py")
    assert card["imported_by_total"] >= 3 and "shop/pricing.py" in card["imports"]
    assert {t["test_file"] for t in card["tests"]} >= {"tests/test_orders.py"}
    assert W.file_card(g, "orders.py") == {"schema": "pviz.slice.file.v1", "file": "orders.py", "in_bundle": False,
                                           "did_you_mean": ["shop/orders.py"]}


def test_a_name_with_several_symbols_is_listed_not_guessed(bundles):
    W, load = _W()
    g = load(bundles[0])
    # `total` and `test_total` are different names; `count` is one symbol; an unknown name matches nothing
    assert W.symbol_neighbors(g, "nothing_here")["rows"] == []
    both = W.find_symbols(g, "t")           # many
    assert both["matches_total"] > 3


def test_the_lookups_on_the_command_line_are_json(bundles):
    for args in (("find", bundles[0], "price"), ("callers", bundles[0], "price"), ("callees", bundles[0], "total"),
                 ("file", bundles[0], "shop/orders.py"), ("map", bundles[0], "--format", "json")):
        p = _flow(*args)
        assert p.returncode == 0 and json.loads(p.stdout)["schema"].startswith("pviz.slice."), (args, p.stderr)
    p = _flow("review", bundles[0], "--diff", "-", stdin=PRICING_DIFF)
    assert p.returncode == 0 and p.stdout.startswith("## PViz change review")
    assert _flow("map", "/nonexistent/bundle.json").returncode != 0


def test_every_file_of_a_go_package_is_known(tmp_path):
    """A Go node is a package: a change to any of its files is in the analysis, and the package's own tests are
    selected for it."""
    files = {
        "go.mod": "module example.com/shop\n\ngo 1.21\n",
        "store/store.go": "package store\n\nfunc Open() int { return helper() }\n",
        "store/helper.go": "package store\n\nfunc helper() int { return 1 }\n",
        "store/store_test.go": "package store\n\nimport \"testing\"\n\nfunc TestOpen(t *testing.T) { Open() }\n",
        "cmd/main.go": "package main\n\nimport \"example.com/shop/store\"\n\nfunc main() { store.Open() }\n",
    }
    W, load = _W()
    g = load(_analyze(tmp_path, files, "go"))
    for f in ("store/store.go", "store/helper.go"):
        r = W.build_test_selection(g, W.parse_changes(f + "\n"), runner="go")
        assert r["run_all"] is False, (f, r["run_all_reasons"])
        assert "store/store_test.go" in r["test_files"], (f, r["tests"])
        assert r["command"] == ["go", "test", "./store"]
        card = W.file_card(g, f)
        assert card["in_bundle"] is True
        review = W.build_change_review(g, W.parse_changes(f + "\n"))
        assert review["summary"]["files_not_in_bundle"] == 0
    m = W.build_agent_map(g)
    assert {d["language"]: d["files"] for d in m["languages"]}["go"] == 4
    assert not any("pkgvar" in x["symbol"] for x in W.find_symbols(g, "e", limit=200)["matches"])


LAUNCH = {
    "tool/__init__.py": "",
    "tool/engine.py": "def compute(x):\n    return x * 2\n",
    "tool/cli.py": "import sys\n\nfrom tool.engine import compute\n\n\ndef main():\n    print(compute(int(sys.argv[1])))\n",
    "tool/runner.py": "import subprocess\nimport sys\n\n\ndef run_tool(arg):\n"
                      "    return subprocess.run([sys.executable, '-m', 'tool.cli', arg], capture_output=True)\n",
    "tool/plain.py": "def label(x):\n    return str(x)\n",
    "tests/__init__.py": "",
    # reaches the engine only through a child process started by a helper
    "tests/test_through_helper.py": "from tool.runner import run_tool\n\n\ndef test_runs():\n    assert run_tool('2')\n",
    # starts the child process itself
    "tests/test_direct.py": "import subprocess\nimport sys\n\n\ndef test_cli():\n"
                            "    assert subprocess.run([sys.executable, '-m', 'tool.cli', '2'])\n",
    "tests/test_plain.py": "from tool.plain import label\n\n\ndef test_label():\n    assert label(1) == '1'\n",
}


def test_tests_that_launch_code_at_run_time_are_selected_in_safe_mode(tmp_path):
    """2026-12-04: a test that runs the code in a child process reaches it by no call and no import. On this
    repository safe mode selected one test file for an engine file that 166 test files exercise."""
    W, load = _W()
    g = load(_analyze(tmp_path, LAUNCH, "launch"))
    safe = W.build_test_selection(g, W.parse_changes("tool/engine.py\n"), runner="pytest")
    by = {t["test_file"]: t["basis"] for t in safe["tests"]}
    assert by.get("tests/test_through_helper.py") == "runtime_launch", by
    assert by.get("tests/test_direct.py") == "runtime_launch", by
    assert "tests/test_plain.py" not in by
    assert safe["run_all"] is False
    rl = safe["runtime_launch"]
    assert rl["test_files_added"] == 2 and rl["launch_sites_total"] == 2
    assert {s["launches"] for s in rl["launch_sites"]} == {"subprocess.run"}
    assert "at run time" in W.render_markdown(safe)
    # precise mode is a ranking: it does not add them, and says how many it left out
    precise = W.build_test_selection(g, W.parse_changes("tool/engine.py\n"), mode="precise")
    assert not {"tests/test_through_helper.py", "tests/test_direct.py"} & set(precise["test_files"])
    assert precise["runtime_launch"]["test_files_not_selected_total"] == 2
    assert precise["runtime_launch"]["test_files_not_selected"] == ["tests/test_direct.py", "tests/test_through_helper.py"]
    # a test that reaches the change by a call keeps that basis; one launched anyway is not listed twice
    plain = W.build_test_selection(g, W.parse_changes("tool/plain.py\n"))
    by = {t["test_file"]: t["basis"] for t in plain["tests"]}
    assert by["tests/test_plain.py"] != "runtime_launch" and by["tests/test_direct.py"] == "runtime_launch"
    assert len(plain["test_files"]) == len(set(plain["test_files"]))
    # a change to prose or to a test alone launches nothing new
    assert W.build_test_selection(g, W.parse_changes("M\tREADME.md\n"))["test_files"] == []
    assert W.build_test_selection(g, W.parse_changes("tests/test_plain.py\n"))["test_files"] == ["tests/test_plain.py"]


@pytest.mark.parametrize("row, launches", [
    ({"language": "python", "callee_name": "run", "receiver": "subprocess", "reason": "python_external_module"}, True),
    ({"language": "python", "callee_name": "system", "receiver": "os", "reason": "python_external_module"}, True),
    ({"language": "python", "callee_name": "getcwd", "receiver": "os", "reason": "python_external_module"}, False),
    ({"language": "python", "callee_name": "import_module", "receiver": "importlib", "reason": "python_external_module"}, True),
    ({"language": "python", "callee_name": "find_spec", "receiver": None,
      "reason": "python_external_module_attribute_chain"}, True),
    ({"language": "python", "callee_name": "exec_module", "receiver": None,
      "reason": "python_attribute_not_declared_in_repository"}, True),
    ({"language": "python", "callee_name": "__import__", "receiver": None, "reason": "python_builtin"}, True),
    ({"language": "python", "callee_name": "create_subprocess_exec", "receiver": "asyncio",
      "reason": "python_external_module"}, True),
    ({"language": "python", "callee_name": "run", "receiver": None, "reason": "python_external_module"}, False),
    ({"language": "python", "callee_name": "run", "receiver": "asyncio", "reason": "python_external_module"}, False),
    ({"language": "typescript_javascript", "callee_name": "spawn", "receiver": None,
      "reason": "ts_js_external_named_import_call"}, True),
    ({"language": "typescript_javascript", "callee_name": "fork", "receiver": "cp",
      "reason": "ts_js_external_namespace_import_call"}, True),
    ({"language": "typescript_javascript", "callee_name": "exec", "receiver": None,
      "reason": "ts_js_method_not_declared_in_repository"}, False),          # /x/.exec("x")
    ({"language": "go", "callee_name": "Command", "receiver": "exec", "external_symbol": "os/exec.Command"}, True),
    ({"language": "go", "callee_name": "Run", "receiver": "c", "external_symbol": "(*os/exec.Cmd).Run"}, True),
    ({"language": "go", "callee_name": "Println", "receiver": "fmt", "external_symbol": "fmt.Println"}, False),
    ({"language": "ruby", "callee_name": "system", "receiver": None}, True),
    ({"language": "ruby", "callee_name": "capture2", "receiver": "Open3"}, True),
    ({"language": "ruby", "callee_name": "puts", "receiver": None}, False),
    ({"language": "java", "callee_name": "exec", "receiver": "runtime"}, False),      # not recognised: stated limit
])
def test_which_external_calls_count_as_a_run_time_launch(row, launches):
    W, _ = _W()
    assert bool(W._is_launch(row)) is launches, row


def test_a_degraded_analysis_is_in_the_map(bundles):
    W, load = _W()
    g = load(bundles[0])
    g.meta["analysis_health"] = "degraded"
    g.meta["pipeline_degradations"] = [{"stage": "framework", "component": "framework_stage:go:x",
                                        "reason": "RecursionError: maximum recursion depth exceeded"}]
    md = W.build_agent_map(g)["markdown"]
    assert "part of the analysis did not complete (framework: framework_stage:go:x): RecursionError" in md


def test_the_check_names_the_dependency_that_closed_a_new_cycle(bundles):
    W, load = _W()
    r = W.build_revision_check(load(bundles[0]), load(bundles[1]))
    cyc = next(f for f in r["findings"] if f["title"] == "new dependency cycles")
    assert cyc["rows"][0]["new_dependencies"] == ["shop/pricing.py -> shop/orders.py"]
    assert "new in this revision: `shop/pricing.py -> shop/orders.py`" in W.render_markdown(r)


def test_routes_are_found_by_path_handler_or_kind(bundles):
    W, load = _W()
    g = load(bundles[0])
    every = W.find_routes(g)
    assert every["matches_total"] >= 1 and every["by_kind"].get("ROUTE_HANDLER") == 1
    one = W.find_routes(g, "/orders")
    row = one["matches"][0]
    assert row["route"] == "GET /orders" and row["handler"] == "shop/api.py#orders" and row["status"] == "EXACT"
    assert row["site"].startswith("shop/api.py:")
    # a single match: what the handler calls
    assert one["handler_calls"] == ["shop/orders.py#total"]
    assert W.find_routes(g, "shop/api.py#orders")["matches_total"] == 1
    assert W.find_routes(g, "no-such-route")["matches"] == []


def test_a_dependency_path_explains_why_one_file_depends_on_another(bundles):
    W, load = _W()
    g = load(bundles[0])
    r = W.dependency_path(g, "shop/api.py", "shop/pricing.py")
    assert r["depends_on"] == ["shop/api.py", "shop/orders.py", "shop/pricing.py"] and r["is_depended_on_by"] is None
    back = W.dependency_path(g, "shop/pricing.py", "shop/api.py")
    assert back["found"] and back["depends_on"] is None and back["is_depended_on_by"][0] == "shop/api.py"
    assert W.dependency_path(g, "shop/util.py", "shop/api.py")["found"] is False
    assert W.dependency_path(g, "nope.py", "shop/api.py") == {
        "schema": "pviz.slice.path.v1", "source": "nope.py", "target": "shop/api.py", "found": False,
        "not_in_bundle": ["nope.py"]}
    both = W.dependency_path(load(bundles[1]), "shop/orders.py", "shop/pricing.py")
    assert both["depends_on"] and both["is_depended_on_by"] and "cycle" in both["note"]


def test_a_cycle_card_lists_members_and_the_dependencies_that_make_it(bundles):
    W, load = _W()
    card = W.cycle_card(load(bundles[1]), "shop/pricing.py")["cycle"]
    assert card["members"] == ["shop/orders.py", "shop/pricing.py"] and card["files"] == 2
    assert {(d["from"], d["to"]) for d in card["dependencies"]} == {("shop/orders.py", "shop/pricing.py"),
                                                                     ("shop/pricing.py", "shop/orders.py")}
    assert all(d["kinds"] for d in card["dependencies"])
    assert W.cycle_card(load(bundles[0]), "shop/pricing.py")["cycle"] is None


def test_unused_code_is_listed_under_a_prefix_as_candidates(bundles):
    W, load = _W()
    g = load(bundles[1])
    r = W.unused_code(g, "shop/")
    assert {"file": "shop/pricing.py", "symbol": "bulk"} in [{"file": c["file"], "symbol": c["symbol"]} for c in r["candidates"]]
    assert all(c["file"].startswith("shop/") for c in r["candidates"]) and r["caveat"]
    assert W.unused_code(g, "nowhere/")["candidates"] == []


def test_the_new_lookups_on_the_command_line(bundles):
    for args in (("routes", bundles[0]), ("routes", bundles[0], "orders"), ("unused", bundles[1]),
                 ("path", bundles[0], "shop/api.py", "shop/pricing.py"), ("cycle", bundles[1], "shop/orders.py")):
        p = _flow(*args)
        assert p.returncode == 0 and json.loads(p.stdout)["schema"].startswith("pviz.slice."), (args, p.stderr)


def test_c_and_cpp_test_file_names_are_tests():
    sys.path.insert(0, str(FLOW.parent))
    from pviz_slicer.tools._test_paths import is_test_path

    for name in ("db/db_test.cc", "util/arena_test.cpp", "src/c_test.c", "base/files/file_unittest.cc"):
        assert is_test_path(name), name
    for name in ("db/contest.cc", "util/latest.c", "src/attest.cpp", "db/_test.cc", "x/unittest.cc"):
        assert not is_test_path(name), name
