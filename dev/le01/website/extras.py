# SPDX-License-Identifier: AGPL-3.0-only
"""Per-demo facts beyond the common ones (build_demos.py), each computed from the current bundle, the
run record or an independent source check. Assertions guard the narrative statements whose truth
depends on the data: a changed fact stops the build instead of publishing a stale sentence.
"""
import json
from collections import Counter
from pathlib import Path

import facts as DF

# KS01 refresh (2026-11-02): the module graph of these demos is unchanged since October, and more calls
# resolve (patches since: CR01/CR02 call resolution, KS01 compiler-assisted Kotlin). Their "changed" finding
# states exactly that; the assertions below stop the build if it stops being true.
# (Gson is not in this tuple: JT01 re-analyzed it with its Java test classes, so its graph is larger; _x_gson asserts
# what its own "changed" finding states.)
# 2026-11-12 refresh: Prometheus and Fastify left this tuple (vendored code is no longer analyzed, `.mts` modules
# are); each has its own "changed" finding and guard. The call-site count is no longer part of "same graph": the
# analyzer counts more call sites (constructor calls, calls outside named functions), which the finding states.
SAME_GRAPH_MORE_CALLS = ("flask", "arrow")   # tokio left 2026-12-12: its module graph grew (see _x_tokio)


def _reason_share(B, rd, status, reasons):
    """Share (%) of `status` call rows whose reason is in `reasons` (RESOLVED_INTERNAL from the bundle's
    call graph, other statuses from the bundle's complete call diagnostics)."""
    if status == "RESOLVED_INTERNAL":
        rows = [e.get("reason") for e in B["call_graph"]["edges"]]
    else:
        rows = [r.get("reason") for r in _diag_rows(B, status)]
    return pct(sum(1 for r in rows if r in reasons), len(rows))


def _diag_rows(B, status):
    """Every call row of one status. The bundle is self-contained: `call_graph.diagnostics` holds the complete
    lists and says so with `rows_complete`."""
    d = B["call_graph"]["diagnostics"]
    assert d.get("rows_complete") is True, "the bundle's call diagnostics are not complete"
    return d.get(status.lower()) or []


def _registrations(B):
    """Every framework registration, from the population the bundle embeds."""
    p = B["framework"]["population"]
    assert p.get("embedded") is True and p.get("complete") is True, "the bundle's framework population is not embedded"
    return p["registrations"]


def pct(a, b):
    return round(100 * a / b) if b else 0


def _import_pairs(B, prefix):
    return {(e["src"], e["dst"]) for e in B["edges"]
            if e["kind"] == "import" and e["src"].startswith(prefix) and e["dst"].startswith(prefix) and e["src"] != e["dst"]}


def extra(name, f, B, rd, verify_dir):
    c = f["call"]
    x = {"unresolved_pct": pct(c["unresolved"], c["sites"]), "ambiguous_pct": pct(c["ambiguous"], c["sites"]),
         "external_pct": pct(c["external"], c["sites"]),
         "frameworks": ", ".join(f["fw"]["detected"]) or "none", "framework_count": len(f["fw"]["detected"]),
         "dead_modules": B["code_quality"]["dead_code"]["counts"].get("dead_module_candidates")
         if B.get("code_quality") else None}
    # files the analyzer leaves out on purpose, with its own reason (the bundle's discovery record)
    na = (B.get("discovery") or {}).get("not_analysed") or {}
    assert not na or na.get("count_complete") is True, (name, "the count of files not analysed is not complete")
    x["skipped_vendored"] = (na.get("by_reason") or {}).get("vendored", 0)
    x["skipped_minified"] = (na.get("by_reason") or {}).get("minified", 0)
    top = c["top_called"]
    if name == "lobsters":
        x["skip_symbols_prefix"] = ["config/initializers/console_methods.rb#", "lib/tasks/build.rake#RSpec"]
        top = [t for t in top if not t[0].startswith(tuple(x["skip_symbols_prefix"]))]
    x["top_called_symbol"], x["top_called_files"] = (top[0] if top else ("", 0))
    f["x_top"] = x["top_called_symbol"]
    if name in SAME_GRAPH_MORE_CALLS:   # the narrative's "same graph, more calls resolved" statement
        o = f["oct"]
        same = (f["R"]["nodes"], f["R"]["structural_pairs"], f["R"]["cycle_groups"], f["R"]["largest"]) == \
               (o["files"], o["pairs"], o["cycle_groups"], o["largest"])
        assert same, (name, "module graph differs from the October demo: rewrite its 'changed' finding")
        assert c["sites"] > o["sites"], (name, "no more call sites than in October: rewrite its 'changed' finding")
        assert c["resolved"] > o["resolved"], (name, "no more resolved calls than in October: rewrite its 'changed' finding")
    fn = globals().get(f"_x_{name}")
    if fn:
        x.update(fn(f, B, rd, verify_dir))
    return x


def _x_flask(f, B, rd, vd):
    T = json.load(open(vd / "flask-import-cycles.json"))
    rp, tp = _import_pairs(B, "src/flask/"), {(e["src"], e["dst"]) for e in T["edges"]}
    x = {"truth_pairs": T["graphs"]["all"]["edges"], "truth_all": T["graphs"]["all"]["scc_sizes"][0],
         "truth_runtime": T["graphs"]["runtime"]["scc_sizes"][0],
         "truth_import_time_cycles": len(T["graphs"]["import_time"]["scc_sizes"]),
         "truth_missing": len(tp - rp), "truth_extra": len(rp - tp)}
    assert x["truth_missing"] == 0 and x["truth_extra"] == 0, ("Flask import graph differs from the AST", tp - rp, rp - tp)
    assert x["truth_import_time_cycles"] == 0
    assert f["R"]["largest"] == x["truth_all"], "Flask largest cycle differs from the AST cycle"
    big = set(f["R"]["largest_members"])
    assert {"src/flask/__init__.py", "src/flask/json/__init__.py", "src/flask/json/tag.py"} <= big, "Flask cycle membership changed"
    x["reexport_edges"] = sum(1 for e in B["edges"] if e["kind"] == "import" and all(
        str(b.get("status", "")).startswith("reexport") for b in (e.get("evidence") or {}).get("python_import_bindings") or [{"status": ""}]))
    x["runtime_reported"] = ((B["summary"].get("cycles") or {}).get("scc_runtime") or {}).get("largest_scc_size")
    x["fan_in_init"] = f["R"]["fan_in"].get("src/flask/__init__.py", 0)
    x["fan_in_app"] = f["R"]["fan_in"].get("src/flask/app.py", 0)
    x["fan_out_app"] = f["R"]["fan_out"].get("src/flask/app.py", 0)
    return x


def _x_supermemory(f, B, rd, vd):
    # internal Python imports recorded as external: in packages under hyphenated folder names the module path is
    # spelled with underscores (`packages.agent_framework_python...`), which matches no file
    nodes = set(B["nodes"])
    missed = 0
    for rel, n in B["nodes"].items():
        if not rel.endswith(".py"):
            continue
        for imp in n.get("imports_external") or []:
            parts = str(imp).split(".")
            for k in range(len(parts), 1, -1):
                cand = "/".join(parts[:k])
                hy = [cand.replace("_", "-", c) for c in range(1, cand.count("_") + 1)] if "_" in cand else []
                if any(h + ".py" in nodes or h + "/__init__.py" in nodes for h in hy) or \
                        any(("/".join(p.replace("_", "-") if i < 2 else p for i, p in enumerate(parts[:k])) + ext) in nodes
                            for ext in (".py", "/__init__.py")):
                    missed += 1
                    break
    # two files that read one environment variable share a setting; they are not a dependency (Phase 7)
    assert not [e for e in B["edges"] if e["kind"] == "crosstalk"], "Supermemory: environment variables are edges again"
    shared = B.get("shared_configuration") or {}
    by_name = {v["name"]: v for v in shared.get("variables") or []}
    assert len(by_name.get("MODEL_NAME", {}).get("languages") or ()) == 2, \
        ("Supermemory: MODEL_NAME is not read from both languages any more", by_name.get("MODEL_NAME"))
    return {"py_internal_as_external": missed,
            "shared_variables": (shared.get("summary") or {}).get("shared_variables"),
            "cross_language_variables": (shared.get("summary") or {}).get("cross_language_variables"),
            **_supermemory_new_pairs(f, B),
            "_guard": _guard_supermemory(f)}


def _supermemory_new_pairs(f, B):
    """The module dependencies the October demo did not have: imports of the repository's own packages by name."""
    pairs = DF.structural_pairs(B)
    other = len(pairs) - f["oct"]["pairs"]
    by_name = {(e["src"], e["dst"]) for e in B["edges"] if e["kind"] == "import"
               and str((e.get("evidence") or {}).get("spec_clean", "")).startswith("@supermemory/")} & pairs
    assert 0 < other <= len(by_name), ("Supermemory: the new module dependencies are not package imports by name", other, len(by_name))
    assert any((e.get("evidence") or {}).get("spec_clean") == "@supermemory/tools/ai-sdk" for e in B["edges"]), "Supermemory: the example import is gone"
    return {"package_import_pairs": other}


def _guard_supermemory(f):
    assert f["x_top"] == "packages/lib/utils.ts#cn", ("Supermemory: the most-called helper is no longer `cn`", f["x_top"])
    assert f["call"]["resolved"] > f["oct"]["resolved"], "Supermemory: no more resolved calls than in October"
    return True


def _x_prometheus(f, B, rd, vd):
    gl = f["call"]["by_language"].get("go", {})
    t = "github.com/prometheus/prometheus/discovery"
    assert f["run"]["seconds"] * 2 < f["oct"]["seconds"], "Prometheus: no longer a fraction of the October time"
    x = {"go_sites": gl.get("call_sites_total", 0), "go_resolved": gl.get("RESOLVED_INTERNAL", 0),
         "discovery_rows": B["nodes"][t]["importers_count"] if t in B["nodes"] else 0,
         "discovery_distinct": len({e["src"] for e in B["edges"] if e["dst"] == t}),
         "labels_importers": f["R"]["fan_in"].get("github.com/prometheus/prometheus/model/labels", 0),
         "go_cycle_groups": sum(1 for g in f["R"]["groups"] if any(m.startswith("github.com/") for m in g)),
         "ui_cycle_groups": sum(1 for g in DF.sccs(DF.structural_pairs(B)) if all(m.startswith("web/ui/") for m in g))}
    assert x["go_cycle_groups"] == 0, "Prometheus: a Go package cycle appeared"
    x["all_cycles_in_ui"] = x["ui_cycle_groups"] == f["R"]["cycle_groups"]
    assert x["all_cycles_in_ui"], "Prometheus: a cycle outside web/ui"
    # 2026-11-12 refresh: the vendored Flot plugins are not analyzed, so the plugin that imported the graph helpers
    # left the largest cycle; a workspace package imported by name now resolves. The "changed" finding says both.
    o = f["oct"]
    flot = [k for k in B["nodes"] if "/src/vendor/flot/" in k]
    assert flot and all(B["nodes"][k].get("parse_status") == "stub" for k in flot), "Prometheus: the vendored Flot plugins are analyzed again"
    assert not any("/src/vendor/" in m for m in f["R"]["largest_members"]), "Prometheus: a vendored file is in the largest cycle"
    assert any("/vendor/flot/" in p for p in _not_analysed_examples(B, "vendored")), "Prometheus: the Flot plugins are not listed as vendored"
    assert (f["R"]["nodes"], f["R"]["cycle_groups"]) == (o["files"], o["cycle_groups"]) and f["R"]["largest"] == o["largest"] - 1, \
        "Prometheus: the graph differs from what its 'changed' finding says"
    assert f["R"]["structural_pairs"] > o["pairs"] and _more_resolved(f), "Prometheus: rewrite its 'changed' finding"
    assert any("codemirror-promql" in str((e.get("evidence") or {}).get("spec_clean", "")) and e["dst"].startswith("web/ui/module/codemirror-promql/")
               for e in B["edges"] if e["kind"] == "import"), "Prometheus: the workspace package import no longer resolves"
    return x


def _not_analysed_examples(B, reason):
    return (((B.get("discovery") or {}).get("not_analysed") or {}).get("examples") or {}).get(reason) or []


def _more_resolved(f):
    return f["call"]["resolved"] > f["oct"]["resolved"]


def _x_fastify(f, B, rd, vd):
    cross = sum(1 for e in B["call_graph"]["edges"] if e.get("caller_file") and e.get("callee_file")
                and e["caller_file"] != e["callee_file"])
    # 2026-11-12 refresh: calls outside any named function (a test file's anonymous callbacks) are counted now
    rows = list(B["call_graph"]["edges"]) + [r for st in ("UNRESOLVED", "AMBIGUOUS", "EXTERNAL") for r in _diag_rows(B, st)]
    file_level = sum(1 for r in rows if str(r.get("caller_symbol", "")).endswith("#<file>"))
    o = f["oct"]
    assert (f["R"]["cycle_groups"], f["R"]["nodes"]) == (0, o["files"] + 1) and "test/types/dummy-plugin.mts" in B["nodes"], \
        "Fastify: the graph differs from what its 'changed' finding says"
    assert f["call"]["sites"] > 5 * o["sites"] and _more_resolved(f), "Fastify: rewrite its 'changed' finding"
    unres = _diag_rows(B, "UNRESOLVED")
    assert pct(sum(1 for r in unres if str(r.get("caller_file", "")).startswith("test/")), len(unres)) >= 50, "Fastify: unresolved calls are no longer mostly in tests"
    return {"cross_file_resolved": cross, "file_level_pct": pct(file_level, len(rows))}


def _x_gson(f, B, rd, vd):
    pairs = DF.structural_pairs(B)
    imports = {(e["src"], e["dst"]) for e in B["edges"] if e["kind"] == "import"}
    same_pkg = {(s, d) for s, d in pairs if s.rsplit("/", 1)[0] == d.rsplit("/", 1)[0]}
    res = Counter(e.get("reason") for e in B["call_graph"]["edges"])
    order = [r for r, _ in res.most_common(3)]
    assert order == ["java_constructor_call", "java_typed_receiver_declared_method_virtual_dispatch", "java_overload_resolved_by_argument_types"], \
        ("Gson: the order of resolved-call kinds changed", order)
    assert _reason_share(B, rd, "UNRESOLVED", {"java_unknown_receiver_or_local_variable", "java_complex_receiver_expression"}) >= 50, \
        "Gson: unresolved calls are no longer mostly on local variables and chained expressions"
    amb = Counter(r.get("reason") for r in _diag_rows(B, "AMBIGUOUS"))
    assert amb.most_common(1)[0][0] == "java_overload_ambiguous_typed_receiver_method", "Gson: ambiguous calls are no longer mostly overloads"
    assert "java_typed_receiver_virtual_dispatch" not in amb, "Gson: overridden methods are shown as ambiguous again"
    assert any(e.get("reason") == "java_typed_receiver_declared_method_virtual_dispatch" and "JsonElement.getAsString" in str(e.get("callee_symbol"))
               for e in B["call_graph"]["edges"]), "Gson: the getAsString example no longer resolves to the declared method"
    o = f["oct"]
    assert f["R"]["nodes"] > o["files"], "Gson: Java test classes are not in the graph"
    assert (f["R"]["cycle_groups"], f["R"]["largest"]) == (o["cycle_groups"], o["largest"]),         "Gson: the cycles differ from the October demo: rewrite its 'changed' finding"
    # the analyzer's own test classification (language_facts.java.is_test_file), not a path guess
    tests = {k for k, n in B["nodes"].items() if ((n.get("language_facts") or {}).get("java") or {}).get("is_test_file")}
    assert len(tests) == f["R"]["test_files"], ("Gson: test classes differ from the bundle's test count", len(tests), f["R"]["test_files"])
    assert f["call"]["resolved"] > o["resolved"], "Gson: no more resolved calls than in October"
    top = DF.graph_facts(B)["top_importer"]
    importers = {s for s, d in pairs if d == top}
    prod_top = Counter(d for s, d in pairs if s not in tests and d not in tests).most_common(1)[0]
    assert prod_top[0] == "gson/src/main/java/com/google/gson/stream/JsonReader.java", ("Gson: the production-only top importer changed", prod_top)
    return {"top_from_tests": len(importers & tests), "production_top_count": prod_top[1],
            "same_package": len(same_pkg), "same_package_no_import": len(same_pkg - imports),
            "test_nodes": sum(1 for k in B["nodes"] if DF.TESTY.search(k)), "virtual_dispatch": res["java_typed_receiver_declared_method_virtual_dispatch"],
            "ambiguous_overloads": sum(v for k, v in amb.items() if k.startswith("java_overload_ambiguous"))}


def _x_tokio(f, B, rd, vd):
    big = f["R"]["largest_members"]
    assert f["x_top"] == "tokio/src/task/spawn.rs#spawn", ("Tokio: the most-called function is no longer task::spawn", f["x_top"])
    assert _reason_share(B, rd, "UNRESOLVED", {"rust_method_call_unknown_receiver_type"}) >= 50, \
        "Tokio: unresolved calls are no longer mostly method calls on receivers of unknown type"
    # 2026-12-12: the module graph is no longer the October one: modules and `use` items inside `cfg_*!` blocks (macros that only
    # wrap items in a `#[cfg]`) are read, and `mod child;` declarations count as dependencies. Both facts are measured here.
    o = f["oct"]
    assert f["R"]["nodes"] == o["files"] and f["R"]["structural_pairs"] > o["pairs"], "Tokio: the module graph changed in another way"
    assert f["call"]["sites"] > o["sites"] and f["call"]["resolved"] > o["resolved"], "Tokio: no more calls resolved than in October"
    mods = [e for e in B["edges"] if e.get("reason") == "rust_mod_declaration"]
    only = [e for e in mods if e.get("structural") is False]       # a declaration and nothing else: not a dependency
    assert mods and only and len(only) < len(mods), "Tokio: `mod` declaration edges are no longer a mix of declaration-only and used"
    nodes = {DF.norm(k) for k in B["nodes"]}
    # the same graph with the declaration-only links counted too (what the page used to show)
    with_decls = DF.sccs({(DF.norm(e["src"]), DF.norm(e["dst"])) for e in B["edges"]
                          if DF.norm(e["src"]) in nodes and DF.norm(e["dst"]) in nodes and e["src"] != e["dst"]
                          and not DF.test_only(e) and (e.get("structural") is not False or e.get("reason") == "rust_mod_declaration")})
    assert len(with_decls[0]) > len(f["R"]["largest_members"]), "Tokio: the declaration-only links no longer change the largest cycle"
    S = set(big)
    # the way from a crate into `tokio-test` (a dev-dependency) starts in test modules only
    back = [DF.norm(e["src"]) for e in B["edges"] if DF.norm(e["src"]) in S and DF.norm(e["dst"]) in S
            and DF.norm(e["dst"]).startswith("tokio-test/") and not DF.norm(e["src"]).startswith("tokio-test/")]
    assert back and all("/tests" in s or s.endswith("/tests.rs") or s == "tokio/src/task/coop/mod.rs" for s in back), \
        ("Tokio: a non-test module uses tokio-test", [s for s in back if "/tests" not in s and not s.endswith("/tests.rs")])
    return {"crates_in_largest": len({m.split("/")[0] for m in big}), "mod_decl_edges": len(mods),
            "mod_decl_only": len(only), "mod_decl_used": len(mods) - len(only), "largest_with_decls": len(with_decls[0])}


def _x_arrow(f, B, rd, vd):
    regs = _registrations(B)
    atomic_targets = Counter(e["dst"].split("/src/")[1].split("/")[0] for e in B["edges"]
                             if "arrow-atomic" in e["dst"] and "/src/" in e["dst"] and e.get("structural") is not False)
    assert f["x_top"].endswith("#arrow.fx.stm.atomically"), ("Arrow: the most-called function is no longer `atomically`", f["x_top"])
    assert _reason_share(B, rd, "UNRESOLVED", {"kotlin_unknown_receiver_or_local_variable", "kotlin_complex_receiver_expression"}) >= 50, \
        "Arrow: unresolved calls are no longer mostly calls on receivers of unknown type"
    assert _reason_share(B, rd, "RESOLVED_INTERNAL", {"kotlin_semantic_call", "kotlin_semantic_declared_member_virtual_dispatch"}) >= 50, \
        "Arrow: resolved calls no longer mostly compiler-assisted"
    assert Counter(e.get("reason") for e in B["call_graph"]["edges"])["kotlin_constructor_call"] > 0, "Arrow: constructor calls are not in the call graph"
    ext = {str(e.get("callee_symbol", "")).rsplit("#", 1)[-1] for e in B["call_graph"]["edges"]}
    assert {"arrow.core.A::left", "arrow.core.A::right"} <= ext, "Arrow: the left()/right() extension example no longer resolves"
    return {"knit_files": sum(1 for k in B["nodes"] if "/jvmTest/kotlin/examples/" in k),
            "example_entries": sum(1 for r in regs if r.get("kind") == "RUNTIME_ENTRY" and "/jvmTest/kotlin/examples/" in json.dumps(r.get("target"))),
            "atomic_source_set": atomic_targets.most_common(1)[0][0] if atomic_targets else "none"}


def _x_lobsters(f, B, rd, vd):
    nodes = set(B["nodes"])
    pairs = {(e["src"], e["dst"], e["kind"]) for e in B["edges"] if e["dst"] in nodes and e["src"] != e["dst"] and e.get("structural") is not False}
    t = "config/initializers/console_methods.rb"
    assoc = DF.sccs({(a, b) for a, b, k in pairs if k == "rails_association"})
    nocon = DF.sccs({(a, b) for a, b, k in pairs if t not in (a, b)})
    x = {"assoc_cycle": len(assoc[0]) if assoc else 0, "no_console_cycle": len(nocon[0]) if nocon else 0,
         "console_rows": len({e["src"] for e in B["edges"] if e["dst"] == t}),
         "rspec_callers": len({e["caller_file"] for e in B["call_graph"]["edges"] if e["callee_symbol"] == "lib/tasks/build.rake#RSpec"}),
         "inherit_links": len({(e["src"], e["dst"]) for e in B["edges"] if e["kind"] == "inherit"})}
    # KS01 refresh: the reopened-constant artifacts are gone (the Ruby constant-receiver guard); the cycle is the one
    # the October page computed without the artifact. Delta file: compare_demos lineage, both bundles.
    D = json.load(open(vd / "lobsters-ks01-graph-delta.json"))
    x["skipped_vendored_js"] = ((((B.get("discovery") or {}).get("not_analysed") or {}).get("by_language") or {}).get("js") or {}).get("vendored", 0)
    o = f["oct"]
    assert x["console_rows"] == 0 and x["rspec_callers"] == 0, "Lobsters: reopened constants attract calls again"
    assert f["R"]["largest"] == x["no_console_cycle"] and f["R"]["largest"] < o["largest"], "Lobsters: largest cycle changed"
    assert D["pairs_before"] == o["pairs"] and D["pairs_after"] == f["R"]["structural_pairs"] and D["gained"] == 0, "Lobsters: delta file stale"
    assert D["lost"] == D["lost_to_reopening_files"] + D["lost_misread_requires"] + D["lost_constant_uses"]
    assert D["lost_misread_requires"] > 0 and x["skipped_vendored_js"] > 0 and f["R"]["nodes"] < o["files"], "Lobsters: rewrite 'Smaller corrections'"
    x.update({"pairs_lost_reopen": D["lost_to_reopening_files"], "pairs_lost_constants": D["lost_constant_uses"],
              "pairs_lost_requires": D["lost_misread_requires"]})
    return x


def _x_eshop(f, B, rd, vd):
    V = json.load(open(vd / "eshop-verify.json"))
    regs = _registrations(B)
    routes = [r for r in regs if r["kind"] == "ROUTE_HANDLER"]
    gl = f["call"]["by_language"].get("csharp", {})
    diag = {st: _diag_rows(B, st) for st in ("UNRESOLVED", "AMBIGUOUS", "EXTERNAL")}
    unres = Counter(r["reason"] for r in diag.get("UNRESOLVED", []) if r.get("language") == "csharp")
    assert V["types"]["files_identical"] == V["types"]["files"], ("eShop: declarations differ from the source scan", V["types"]["differences"][:5])
    # CG02 refresh: calls on names the repository never declares are counted as external (patch 0110); the page says
    # which unresolved reasons remain largest, so a change of order stops the build.
    order = [k for k, _ in unres.most_common(3)]
    assert order == ["csharp_missing_dependency", "csharp_unknown_receiver_expression", "csharp_unknown_receiver_this"], ("eShop: unresolved reasons changed", order)
    # the third reason is a call on `this` of a method the class does not declare; the page names MAUI's GetValue / SetValue
    this_names = Counter(r["callee_name"] for r in diag.get("UNRESOLVED", []) if r.get("reason") == "csharp_unknown_receiver_this")
    assert {"GetValue", "SetValue"} <= set(this_names), ("eShop: the `this` calls are no longer GetValue / SetValue", this_names.most_common(4))
    ext_undeclared = sum(1 for r in diag.get("EXTERNAL", []) if r.get("language") == "csharp" and r["reason"] == "csharp_name_not_declared_in_repository")
    cs_in_repo = gl.get("RESOLVED_INTERNAL", 0) + gl.get("AMBIGUOUS", 0) + gl.get("UNRESOLVED", 0)
    x = {"types_files": V["types"]["files"], "types_identical": V["types"]["files_identical"],
         "types_src": V["types"]["source_declarations"], "types_an": V["types"]["analyzer_declarations"],
         "routes": len(routes), "routes_exact_path": sum(1 for r in routes if r["attributes"]["route"].get("path_status") == "EXACT"),
         "routes_exact_target": sum(1 for r in routes if (r.get("target") or {}).get("status") == "EXACT"),
         "src_map_calls": V["routes"]["source_literal_map_calls"], "minimal_routes": V["routes"]["analyzer_minimal_api_routes"],
         "cs_sites": gl.get("call_sites_total", 0), "cs_resolved": gl.get("RESOLVED_INTERNAL", 0),
         "cs_resolved_pct": pct(gl.get("RESOLVED_INTERNAL", 0), gl.get("call_sites_total", 0)),
         "cs_in_repo_pct": pct(gl.get("RESOLVED_INTERNAL", 0), cs_in_repo),
         "cs_external_undeclared": ext_undeclared,
         "missing_dep": unres.get("csharp_missing_dependency", 0),
         "missing_dep_pct": pct(unres.get("csharp_missing_dependency", 0), sum(unres.values())),
         "di": sum(1 for r in regs if r["kind"] == "DI_PROVIDER"),
         "entries": sum(1 for r in regs if r["kind"] == "RUNTIME_ENTRY"),
         "projects": V["projects"]}
    return x


def _x_bookstack(f, B, rd, vd):
    V = json.load(open(vd / "bookstack-verify.json"))
    regs = _registrations(B)
    routes = [r for r in regs if r["kind"] == "ROUTE_HANDLER"]
    gl = f["call"]["by_language"].get("php", {})
    diag = {st: _diag_rows(B, st) for st in ("UNRESOLVED", "AMBIGUOUS", "EXTERNAL")}
    unres = Counter(r["reason"] for r in diag.get("UNRESOLVED", []) if r.get("language") == "php")
    src_routes = sum(V["routes"]["source_literal_verb_registrations"].values())
    an_routes = sum(V["routes"]["analyzer_verb_routes_by_file"].values())
    assert src_routes == an_routes, ("BookStack: literal route registrations differ from the inventory", src_routes, an_routes)
    # CG02 refresh: the unresolved calls of this repository are PHP (Laravel) and front-end JavaScript; the page says how they split
    by_lang = Counter(r.get("language") for r in diag.get("UNRESOLVED", []))
    total_unres = sum(by_lang.values())
    assert set(by_lang) == {"php", "typescript_javascript"}, ("BookStack: unresolved calls now come from other languages", dict(by_lang))
    assert unres.most_common(1)[0][0] == "php_unknown_receiver_expression", ("BookStack: the main PHP unresolved reason changed", unres.most_common(3))
    js_top = Counter(r["reason"] for r in diag.get("UNRESOLVED", []) if r.get("language") == "typescript_javascript").most_common(1)[0][0]
    assert js_top == "ts_js_unknown_receiver_or_local_variable", ("BookStack: the main JavaScript unresolved reason changed", js_top)
    assert any(p.startswith("public/libs/tinymce/") for p in _not_analysed_examples(B, "minified")), "BookStack: TinyMCE is not listed as minified"
    return {"psr4_checked": V["psr4"]["types_checked"],
            "php_unres_pct": pct(by_lang["php"], gl.get("call_sites_total", 0)),
            "unres_php_share": pct(by_lang["php"], total_unres), "unres_js_share": pct(by_lang["typescript_javascript"], total_unres), "psr4_ok": V["psr4"]["consistent"], "psr4_bad": V["psr4"]["inconsistent"],
            "src_routes": src_routes, "routes": len(routes),
            "routes_exact_target": sum(1 for r in routes if (r.get("target") or {}).get("status") == "EXACT"),
            "php_sites": gl.get("call_sites_total", 0), "php_resolved": gl.get("RESOLVED_INTERNAL", 0),
            "php_resolved_pct": pct(gl.get("RESOLVED_INTERNAL", 0), gl.get("call_sites_total", 0)),
            "unres_expr": unres.get("php_unknown_receiver_expression", 0),
            "unres_inherited": unres.get("php_method_not_declared_possibly_inherited_from_external_base", 0),
            "unres_helpers": unres.get("php_function_not_in_repository", 0),
            "blade": sum(1 for k in B["nodes"] if k.endswith(".blade.php")),
            "commands": sum(1 for r in regs if r["kind"] == "COMMAND_ENTRY")}


# ------------------------------------------------------------------ syntax-mode languages (2026-12-03)
# jq (C), leveldb (C++), Alamofire (Swift), gitbucket (Scala) are read from tree-sitter syntax trees, without a compiler.
# Two independent checks back each page: verify_syntaxlangs.py (a regular-expression scan of the source, compared with
# the analyzer's declarations and includes) and a call sample (resolved calls drawn at random from the published bundle,
# each labelled by a reviewer who read the source without the analyzer's reasoning).
_SYNTAX_LANG = {"jq": "cpp", "leveldb": "cpp", "alamofire": "swift", "gitbucket": "scala"}


def _syntax_facts(name, f, B, vd):
    lang = _SYNTAX_LANG[name]
    V = json.load(open(vd / f"{name}-verify.json"))
    S = json.load(open(vd / f"{name}-call-sample.json"))
    labels = Counter(r["label"] for r in S["rows"])
    assert len(S["rows"]) == S["sample_size"] and set(labels) <= {"correct", "incorrect", "unclear"}, (name, "call sample")
    assert S["engine"] == f["run"]["engine"], (name, "the call sample was not drawn from this analysis", S["engine"], f["run"]["engine"])
    # 2026-12-03 (review): the engine alone does not tie the sample to this analysis (another commit of the
    # repository on the same engine would pass); the sample records the bundle it was drawn from
    assert S.get("bundle_sha256") == f["bundle_sha256"], (name, "the call sample was drawn from another bundle")
    # the page says who labelled: an AI reviewer unless the evidence file names a person
    assert S.get("labeller"), (name, "the call sample does not say who labelled it")
    ai_labelled = S["labeller"].startswith("AI reviewer")
    in_tests = sum(1 for r in S["rows"] if _is_test_path(r["file"]))
    gl = f["call"]["by_language"][lang]
    unres = Counter(r["reason"] for r in _diag_rows(B, "UNRESOLVED") if r.get("language") == lang)
    unres_rows = [r for r in _diag_rows(B, "UNRESOLVED") if r.get("language") == lang]
    edges = [e for e in B["call_graph"]["edges"] if e.get("language") == lang]
    # counts are call SITES everywhere on the page (an edge with three call lines is three): the limitations count
    # sites, and edges were counted here before (2026-12-03, review)
    sites_of = lambda pred: sum(len(e.get("lines") or [1]) for e in edges if pred(str(e.get("reason", ""))))
    total = f["call"]["by_language"]
    other_sites = sum(v["call_sites_total"] for k, v in total.items() if k != lang)
    in_repo = gl["RESOLVED_INTERNAL"] + gl["AMBIGUOUS"] + gl["UNRESOLVED"]
    x = {"lang_sites": gl["call_sites_total"], "lang_resolved": gl["RESOLVED_INTERNAL"], "lang_external": gl["EXTERNAL"],
         "lang_unresolved": gl["UNRESOLVED"], "lang_in_repo_pct": pct(gl["RESOLVED_INTERNAL"], in_repo),
         "lang_external_pct": pct(gl["EXTERNAL"], gl["call_sites_total"]),
         "lang_unresolved_pct": pct(gl["UNRESOLVED"], gl["call_sites_total"]),
         "files": V["files"], "types_identical": V["types"]["files_identical"], "types_src": V["types"]["source_total"],
         "types_only_src": V["types"]["only_in_source"], "types_only_an": V["types"]["only_in_analyzer"],
         "parse_ok": V["parse_status"].get("ok", 0), "parse_recovered": V["parse_status"].get("recovered", 0),
         "sample_n": S["sample_size"], "sample_correct": labels.get("correct", 0), "sample_incorrect": labels.get("incorrect", 0),
         "sample_unclear": labels.get("unclear", 0), "sample_population": S["population"], "sample_in_tests": in_tests,
         "sample_by": "an AI reviewer" if ai_labelled else "a reviewer",
         "sample_by_cap": "An AI reviewer (a separate Claude session)" if ai_labelled else "A reviewer",
         "sample_caveat": "The labels are an AI model's and have not been audited by a person. " if ai_labelled else "",
         "sample_insight_caveat": " (an AI review, not audited by a person)" if ai_labelled else "",
         "typed_calls": sites_of(lambda r: r.endswith("typed_receiver_call")),
         "inherited_calls": sites_of(lambda r: "inherited" in r),
         "other_sites": other_sites,
         "disk_note": (f"{V.get('files_on_disk_only', 0):,} files of these extensions on disk are outside the analysis "
                       "(vendored or ignored directories)." if V.get("files_on_disk_only")
                       else "No file of these extensions on disk is outside the analysis."),
         "headline_note": (f"The headline figures at the top of this page count every analyzed language of the "
                           f"repository ({other_sites:,} of its call sites are in other languages); the percentages in "
                           f"this text are of the {gl['call_sites_total']:,} call sites of the demo's own language."
                           if other_sites else
                           "The repository has no call sites in another language, so the headline figures at the top "
                           "of this page and the figures in this text count the same calls."),
         "sample_wrong_callees": ", ".join(f"`{c}`" for c in sorted({r["callee"] for r in S["rows"] if r["label"] == "incorrect"})) or "none",
         "files_on_disk_only": V.get("files_on_disk_only", 0),
         "unknown_var": unres.get(f"{lang}_unknown_receiver_variable", 0),
         "unknown_expr": unres.get(f"{lang}_unknown_receiver_expression", 0),
         "not_found_new": unres.get(f"{lang}_method_not_found_on_new_receiver", 0)}
    if "includes" in V:
        x.update({"inc_identical": V["includes"]["files_identical"], "inc_src": V["includes"]["source_total"],
                  "inc_an": V["includes"]["analyzer_total"]})
    if "functions" in V:
        x.update({"fn_identical": V["functions"]["files_identical"], "fn_src": V["functions"]["source_total"],
                  "fn_only_src": V["functions"]["only_in_source"]})
    macros = set(V.get("function_macros") or ())
    # 2026-12-12: an invocation of a macro the repository defines that the analysis could not follow is a MACRO row
    x["macro_calls"] = sum(1 for r in (B["call_graph"]["diagnostics"].get("macro") or [])
                           if r["language"] == lang and str(r["callee_name"]).rsplit(".", 1)[-1] in macros)
    if lang == "cpp":
        x.update(_clang_facts(name, f, B, sites_of))
    return x


def _clang_facts(name, f, B, sites_of):
    """2026-12-03: the C / C++ pages say how the calls were bound. The numbers are the analysis's own report
    (meta.language_analysis[cpp].coverage), and the page is refused when the run was not a clang one."""
    entry = next(la for la in B["meta"]["language_analysis"] if la["language"] == "cpp")
    cov = entry.get("coverage") or {}
    assert cov.get("analysis_mode") == "clang_no_build", (name, "not a clang-bound analysis", cov.get("clang"))
    semantic = sites_of(lambda r: r == "cpp_semantic_target")
    resolved = f["call"]["by_language"]["cpp"]["RESOLVED_INTERNAL"]
    assert cov["clang_units_parsed"] + cov["clang_units_crashed"] + cov["clang_units_timeout"] \
        + cov["clang_units_over_budget"] == cov["clang_units"], (name, cov)
    return {"clang_units": cov["clang_units"], "clang_units_parsed": cov["clang_units_parsed"],
            "clang_units_with_errors": cov["clang_units_with_errors"], "clang_errors": cov["clang_errors"],
            "clang_include_dirs": cov["clang_include_dirs"], "clang_seconds": cov["clang_seconds"],
            "clang_calls_added": cov["clang_calls_added"], "clang_macro_rows": cov["clang_macro_rows_expanded"],
            "clang_unanswered": cov["clang_sites_unanswered"], "clang_stub_headers": cov.get("clang_stub_headers") or "",
            "semantic_calls": semantic, "syntax_calls": resolved - semantic,
            "semantic_pct": pct(semantic, resolved)}


def _is_test_path(path):
    parts = [p.lower() for p in path.split("/")]
    name = parts[-1]
    return (any(p in ("test", "tests", "spec", "specs", "testing", "benchmarks") for p in parts[:-1])
            or "_test." in name or name.startswith("test_") or name.endswith(("tests.swift", "spec.scala", "test.scala")))


def _x_jq(f, B, rd, vd):
    x = _syntax_facts("jq", f, B, vd)
    # the page names two of jq's own macros among the unresolved calls, and the vendored library it leaves out
    V = json.load(open(vd / "jq-verify.json"))
    assert {"BLOCK", "JVP_HAS_KIND"} <= set(V["function_macros"]), "jq: the macros the page names are not defined any more"
    vend = (((B.get("discovery") or {}).get("not_analysed") or {}).get("examples") or {}).get("vendored") or []
    assert any(v.startswith("vendor/decNumber/") for v in vend), "jq: the vendored decNumber library is not among the skipped files"
    # the page says why the undecidable sampled calls are undecidable
    S = json.load(open(vd / "jq-call-sample.json"))
    unclear = [r for r in S["rows"] if r["label"] == "unclear"]
    # 2026-12-12: the reviewed sample no longer holds an undecidable call; the page names the #ifdef case without counting it
    assert all(r["caller"] == "umain" and "WIN32" in r["note"] for r in unclear), ("jq sample", unclear)
    assert not [r for r in S["rows"] if r["label"] == "incorrect"], "jq sample: the page does not discuss an incorrect call"
    return x


def _x_leveldb(f, B, rd, vd):
    x = _syntax_facts("leveldb", f, B, vd)
    # the page names leveldb's interfaces among the calls bound to a declaration (2026-12-03: by clang)
    owners = Counter()
    for e in B["call_graph"]["edges"]:
        owners[e["callee_symbol"].split("#", 1)[1].rsplit("::", 1)[0]] += len(e.get("lines") or [1])
    for iface in ("leveldb::Iterator", "leveldb::Env", "leveldb::Comparator"):
        assert owners.get(iface), ("leveldb: no calls bind to", iface)
    x["iface_calls"] = sum(owners[i] for i in ("leveldb::Iterator", "leveldb::Env", "leveldb::Comparator"))
    # the page says the checkout has no GoogleTest and names the header the build generates
    assert x["clang_stub_headers"] == "gtest/gtest.h", ("leveldb: GoogleTest stand-in not used", x["clang_stub_headers"])
    return x


def _x_alamofire(f, B, rd, vd):
    x = _syntax_facts("alamofire", f, B, vd)
    S = json.load(open(vd / "alamofire-call-sample.json"))
    return x


def _x_gitbucket(f, B, rd, vd):
    x = _syntax_facts("gitbucket", f, B, vd)
    x["java_files"] = sum(1 for n in B["nodes"].values() if n.get("language") == "java")
    S = json.load(open(vd / "gitbucket-call-sample.json"))
    # where the two kinds of unresolved receiver come from (the page gives an example of each)
    rows = [r for r in _diag_rows(B, "UNRESOLVED") if r.get("language") == "scala"]
    x["placeholder_expr"] = sum(1 for r in rows if r.get("reason") == "scala_unknown_receiver_expression"
                                and str(r.get("receiver") or "").strip().startswith("_"))
    return x
