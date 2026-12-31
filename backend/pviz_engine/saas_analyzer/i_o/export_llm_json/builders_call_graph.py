# SPDX-License-Identifier: AGPL-3.0-only
# i_o/export_llm_json/builders_call_graph.py
"""
Canonical function-level call graph bundle section (PVIZ-005 PASS-7 / PASS-8).

Merges per-language `call_graph_<language>.json` artifacts (written by
analyzer_store/call_graph_python.py, analyzer/ruby/ruby_call_graph.py,
analyzer/rust/rust_call_graph.py, analyzer/go/go_call_graph.py,
analyzer/kotlin/kotlin_call_graph.py, analyzer/java/java_call_graph.py,
analyzer/ts/ts_js_call_graph.py) into one bounded, deterministic bundle
section. This is a SEPARATE section from `edges` (file-level graph) by
design -- see CALL_GRAPH_ARCHITECTURE.md. It never mutates or replaces the
existing `edges` contract.

Only RESOLVED_INTERNAL records become authoritative `edges` entries in this
section. UNRESOLVED / AMBIGUOUS / EXTERNAL records are retained only as
small, capped diagnostic samples so the limitation is visible to agents
without letting diagnostic volume dominate bundle size.

PVIZ-087 (PASS-28): `edges`, `producers` and `fixtures` are COMPLETE -- the
standard bundle serializes the whole canonical call graph. The former
5000-record caps were a PASS-7 size preference with no consumer requirement;
bounded views (slicer `max_edges`, diagnostic samples) are derived from this
complete section and never truncate it. `summary.truncated` is retained (always
false) together with total/included counts so an accidental reintroduction of
truncation is detectable.

PVIZ-088 (PASS-28): call sites collapsed into one edge are merged order-
independently. `reason`/`container_key`/`confidence` come from the strongest
call site (highest confidence, then reason, then container_key), not from the
first record; when distinct resolution reasons support the same edge they are
all kept, sorted, in `reasons`.

PVIZ-092 (PASS-47): `diagnostics.*_sample` lists are filled by a
deterministic per-language fair share (water-filling over the languages that
have that status, each language's candidates in canonical call-site order)
instead of first-come in language iteration order, so a high-volume language
(usually Python) can no longer starve every other language out of the
150-record budget. Every language with diagnostics of a status is
represented whenever the budget allows one record per language.

PVIZ-094 (PASS-47): producers/fixtures/interface records are sorted by a
TOTAL key (the historical key, then canonical JSON of the whole record), so
their order never depends on artifact record order.

PVIZ-122 (PASS-47): `summary.interface_satisfactions_total` is the exact
relation total (listed + counted-but-unlisted); `_included` is the listed
count, `_truncated` says whether any relation was left unlisted, and
`_structural_total` is the exact structural-method-set satisfier total. The
satisfaction relation itself is unchanged.

PVIZ-231 (PASS-88): the bounded `diagnostics.*_sample` lists stay as they are,
but the FULL diagnostic population (every UNRESOLVED / AMBIGUOUS / EXTERNAL
call-site row, same row shape, canonical order) can be captured through
build_call_graph(diagnostic_population=...) and published by the exporter as
a sidecar file beside the bundle (`<bundle stem>.call_diagnostics.json`).
`call_graph.diagnostics_population` references it by file name + sha256 +
per-status row counts, so a consumer can verify it belongs to this bundle.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Mapping, Optional, Tuple

# Self-contained bundle (owner decision 2026-11-12): the diagnostics lists hold EVERY call site of
# their status and an edge's `lines` every line of it; `diagnostics.rows_complete` says so. The keys
# are named for what they hold: `diagnostics.unresolved` / `ambiguous` / `external` and `edges[].lines`.
# Bundles of earlier engine versions called them `unresolved_sample`, .., `sample_lines` (then a fair
# sample of 150 rows and 5 lines, the rest in a file beside the bundle); the slicer reads both.
DIAGNOSTIC_POPULATION_SCHEMA = "pviz.call_graph_diagnostics_population.v1"
DIAGNOSTIC_POPULATION_SUFFIX = ".call_diagnostics.json"
# sample key -> status, in report order
_POPULATION_STATUSES = (
    ("unresolved", "UNRESOLVED"),
    ("ambiguous", "AMBIGUOUS"),
    ("external", "EXTERNAL"),
    # accuracy overhaul (owner decision 2026-12-10): the callee is decided at run time (call_graph_types.DYNAMIC)
    ("dynamic", "DYNAMIC"),
    # accuracy overhaul (owner decision 2026-12-12): an invocation of a repository macro (call_graph_types.MACRO)
    ("macro", "MACRO"),
)
_SAMPLE_LINES_CAP = None


# ---------------------------------------------------------------------------------------------------------------------
# call_graph.metrics (2026-12-11): how much of the code the graph decides, split by production / test code, and the
# facts that change how those numbers should be read. Computed from the same call rows as `summary` and `diagnostics`.
# ---------------------------------------------------------------------------------------------------------------------
METRICS_SCHEMA = "call_graph_metrics@v1"
_METRIC_STATUSES = ("RESOLVED_INTERNAL", "AMBIGUOUS", "UNRESOLVED", "EXTERNAL", "DYNAMIC", "MACRO")
# confidence bands of the rows; each language has its own scale (TS/JS exact rules use 0.7-0.8, Ruby/Python 0.85-0.95), so
# a band is only comparable within one language -- no global "assumption" cut
_CONF_BANDS = ((0.85, ">=0.85"), (0.65, "0.65-0.85"), (0.0, "<0.65"))
_METRIC_DEFINITIONS = {
    "resolution_rate": "R / (R + A + U): the share of in-repository questions the analyzer settled (EXTERNAL, DYNAMIC and MACRO left out)",
    "coverage": "R / (R + A + U + D + M): the share of those call sites that carry an edge; DYNAMIC (callee chosen at run time) and "
                "MACRO (a repository macro, expanded by the preprocessor and not analyzed) count against it",
    "decided_share": "(R + E + D) / all: the share of ALL call sites with an answer -- an edge, outside code, or chosen at run time; "
                     "the rest (A + U, and M: macro invocations) the reader must check by hand",
    "scopes": "vendored / test / production by the caller's file, in that order. vendored: code the repository carries but did "
              "not write -- under a vendor / vendors / third_party / bower_components directory or a .docset bundle, a "
              "distributed JS / CSS library (a leading `/*!` license comment), a generated file (`Code generated .. DO NOT EDIT`, "
              "`@generated`) or a minified one. test: its node's test flag (nodes[].is_test) when the file is a node, else the "
              "bundle's file-name conventions (`_test.go`, `test_*.py`, `*Test.kt`, `.spec.` ..), or a file under a test/, "
              "tests/, spec/, specs/ or __tests__/ directory. production: the rest. combined = all three",
    "confidence_bands": "RESOLVED_INTERNAL / EXTERNAL rows per confidence band, per language. Each language analyzer has its own "
                        "confidence scale (TS/JS exact rules sit at 0.7-0.8, Ruby / Python ones at 0.85-0.95): compare bands within a "
                        "language, never across languages; the row `reason` names the rule",
}
# where one diagnostic row is not one source call, per language
_COUNTING_NOTES = {
    "ruby": "One row per (caller, receiver, method): repeated calls of the same method on the same receiver in one method count "
            "once. Calls inside class-body blocks (Minitest-style `it \"..\" do .. end` in a test class) are not extracted, so "
            "those tests' calls are not counted at all.",
}


def _rate(num: int, den: int) -> Optional[float]:
    return round(num / den, 4) if den else None


def _scope_block(c: Mapping[str, int]) -> Dict[str, Any]:
    r, a, u, e, d, m = (c.get(s, 0) for s in ("RESOLVED_INTERNAL", "AMBIGUOUS", "UNRESOLVED", "EXTERNAL", "DYNAMIC", "MACRO"))
    sites = c.get("sites", 0)
    return {"sites": sites, **{s: c.get(s, 0) for s in _METRIC_STATUSES},
            "resolution_rate": _rate(r, r + a + u), "coverage": _rate(r, r + a + u + d + m),
            "decided_share": _rate(r + e + d, sites)}


def _call_graph_metrics(per_language: Mapping[str, List[Mapping[str, Any]]], test_files: Any,
                        candidate_sites_by_language: Mapping[str, Any], vendored_files: Any = None) -> Dict[str, Any]:
    """`test_files`: a callable (caller file -> is test), a set of test files, or None (no classification).
    `vendored_files` (2026-12-11): a callable (caller file -> vendored / generated) or None; such a file is its own
    `vendored` scope, before test and production."""
    if test_files is not None and not callable(test_files):
        _set = set(test_files)
        test_files = _set.__contains__
    zero = lambda: {"sites": 0, **{s: 0 for s in _METRIC_STATUSES}}
    by_lang: Dict[str, Dict[str, Dict[str, int]]] = {}
    total = {"combined": zero(), "production": zero(), "test": zero(), "vendored": zero()}
    bands: Dict[str, Dict[str, Dict[str, int]]] = {}
    macros: Dict[str, Dict[str, Any]] = {}
    for lang, calls in per_language.items():
        if not calls:
            continue
        scopes = {"combined": zero(), "production": zero(), "test": zero(), "vendored": zero()}
        lang_bands = bands.setdefault(lang, {s: {b: 0 for _t, b in _CONF_BANDS} for s in ("RESOLVED_INTERNAL", "EXTERNAL")})
        for call in calls:
            status = str(call.get("status") or "")
            if status not in _METRIC_STATUSES:
                continue
            _cf = str(call.get("caller_file") or "")
            if vendored_files is not None and vendored_files(_cf):
                scope = "vendored"
            else:
                scope = "test" if test_files is not None and test_files(_cf) else "production"
            for key in ("combined", scope):
                for bucket in (scopes[key], total[key]):
                    bucket["sites"] += 1
                    bucket[status] += 1
            if status == "MACRO":
                _m = macros.setdefault(lang, {"invocations": 0, "plain": 0, "hides_calls": 0, "_hiding": {}})
                _kind = "hides_calls" if call.get("macro_kind") == "hides_calls" else "plain"
                _m["invocations"] += 1
                _m[_kind] += 1
                if _kind == "hides_calls":
                    _n = str(call.get("callee_name") or "")
                    _m["_hiding"][_n] = _m["_hiding"].get(_n, 0) + 1
            conf = call.get("confidence")
            if status in lang_bands and isinstance(conf, (int, float)):
                lang_bands[status][next(b for t, b in _CONF_BANDS if conf >= t)] += 1
        by_lang[lang] = {k: _scope_block(v) for k, v in scopes.items()}
    all_sites = total["combined"]["sites"]
    out: Dict[str, Any] = {
        "schema": METRICS_SCHEMA,
        "definitions": dict(_METRIC_DEFINITIONS),
        "by_scope": {k: _scope_block(v) for k, v in total.items()},
        "by_language": dict(sorted(by_lang.items())),
        "test_share_of_sites": _rate(total["test"]["sites"], all_sites) if test_files is not None else None,
        "vendored_share_of_sites": _rate(total["vendored"]["sites"], all_sites) if vendored_files is not None else None,
        "evidence": {
            "confidence_bands_by_language": dict(sorted(bands.items())),
            # Finding M18: an unknown-receiver call with ONE same-named repository method offered -- never counted as R
            "candidate_edge_call_sites": sum(int(v) for v in (candidate_sites_by_language or {}).values()
                                             if isinstance(v, (int, float))),
        },
        "counting_notes": {lang: note for lang, note in _COUNTING_NOTES.items() if lang in by_lang},
        # 2026-12-12: repository-macro invocations (MACRO), per language: how many, how many of them are of macros whose
        # body calls functions (those calls are not analyzed: the blind spot), and which macros those are
        "macro_invocations": {
            lang: {"invocations": m["invocations"], "plain": m["plain"], "hides_calls": m["hides_calls"],
                   "hides_calls_share": _rate(m["hides_calls"], m["invocations"]),
                   "top_hiding_macros": [{"macro": n, "invocations": c} for n, c in
                                         sorted(m["_hiding"].items(), key=lambda kv: (-kv[1], kv[0]))[:10]]}
            for lang, m in sorted(macros.items())},
        # filled in by the exporter once the run's degradations are final: a degraded language's calls may be missing
        "degraded_languages": [],
    }
    if test_files is None:
        out["by_scope"]["production"] = out["by_scope"]["test"] = None
        out["scope_note"] = "no test classification was available: only `combined` is meaningful"
    return out


def _calls_from_artifact(artifact: Optional[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    if not isinstance(artifact, Mapping):
        return []
    calls = artifact.get("calls")
    if not isinstance(calls, list):
        return []
    return [c for c in calls if isinstance(c, Mapping)]


def _list_field_from_artifact(artifact: Optional[Mapping[str, Any]], field: str) -> List[Mapping[str, Any]]:
    if not isinstance(artifact, Mapping):
        return []
    items = artifact.get(field)
    if not isinstance(items, list):
        return []
    return [i for i in items if isinstance(i, Mapping)]


def _primary_call_rank(call: Mapping[str, Any]) -> Tuple[float, str, str]:
    """Sort key: the strongest call site of a collapsed edge sorts first."""
    conf = call.get("confidence")
    conf_v = float(conf) if isinstance(conf, (int, float)) else float("-inf")
    ck = call.get("container_key")
    return (-conf_v, str(call.get("reason") or ""), "" if ck is None else str(ck))


def _canonical_json(record: Mapping[str, Any]) -> str:
    return json.dumps(record, sort_keys=True, default=str, separators=(",", ":"))


def _diagnostic_order_key(sample: Mapping[str, Any]) -> Tuple[str, int, str, str, str, str, str]:
    """Canonical call-site order inside one language's diagnostic candidates."""
    line = sample.get("line")
    return (
        str(sample.get("caller_file") or ""),
        line if isinstance(line, int) else -1,
        str(sample.get("caller_symbol") or ""),
        str(sample.get("callee_name") or ""),
        str(sample.get("receiver") or ""),
        str(sample.get("reason") or ""),
        _canonical_json(sample),
    )


def _fair_language_quotas(counts: Mapping[str, int], cap: int) -> Dict[str, int]:
    """Water-filling: split `cap` across languages as evenly as their
    candidate counts allow; any language with fewer candidates than its share
    keeps all of them and the remainder is redistributed. Leftover slots that
    cannot be split evenly go to languages in sorted-name order."""
    quotas = {lang: 0 for lang in counts}
    remaining = cap
    active = sorted(lang for lang, n in counts.items() if n > 0)
    while remaining > 0 and active:
        share = remaining // len(active)
        if share == 0:
            for lang in active[:remaining]:
                quotas[lang] += 1
            break
        nxt = []
        for lang in active:
            take = min(share, counts[lang] - quotas[lang])
            quotas[lang] += take
            remaining -= take
            if quotas[lang] < counts[lang]:
                nxt.append(lang)
        active = nxt
    return quotas


def _fair_diagnostic_sample(
    candidates_by_language: Mapping[str, List[Dict[str, Any]]], cap: int,
) -> List[Dict[str, Any]]:
    quotas = _fair_language_quotas({lang: len(c) for lang, c in candidates_by_language.items()}, cap)
    out: List[Dict[str, Any]] = []
    for lang in sorted(candidates_by_language):
        ordered = sorted(candidates_by_language[lang], key=_diagnostic_order_key)
        out.extend(ordered[: quotas.get(lang, 0)])
    return out


def diagnostic_population_sidecar_name(bundle_name: str) -> str:
    """`current.json` -> `current.call_diagnostics.json`."""
    stem = bundle_name[:-5] if bundle_name.endswith(".json") else bundle_name
    return f"{stem}{DIAGNOSTIC_POPULATION_SUFFIX}"


def encode_diagnostic_population(population: Mapping[str, List[Dict[str, Any]]]) -> bytes:
    """Canonical, deterministic sidecar bytes for a captured population
    ({status: rows}); no timestamps or paths, so equal analyses give equal
    bytes."""
    payload = {
        "schema": DIAGNOSTIC_POPULATION_SCHEMA,
        "rows_by_status": {status: len(population.get(status) or []) for _, status in _POPULATION_STATUSES},
        "rows": {status: list(population.get(status) or []) for _, status in _POPULATION_STATUSES},
    }
    return (json.dumps(payload, sort_keys=True, default=str, separators=(",", ":")) + "\n").encode("utf-8")


def diagnostic_population_reference(
    population: Mapping[str, List[Dict[str, Any]]], payload: bytes, sidecar_name: str,
) -> Dict[str, Any]:
    """The bundle-side pointer (`call_graph.diagnostics_population`)."""
    rows_by_status = {status: len(population.get(status) or []) for _, status in _POPULATION_STATUSES}
    return {
        "schema": DIAGNOSTIC_POPULATION_SCHEMA,
        "sidecar": sidecar_name,
        "location": "same directory as this bundle file",
        "sha256": hashlib.sha256(payload).hexdigest(),
        "bytes": len(payload),
        "rows_total": sum(rows_by_status.values()),
        "rows_by_status": rows_by_status,
        "complete": True,
    }


def build_call_graph(
    *,
    python_call_graph: Optional[Mapping[str, Any]] = None,
    ruby_call_graph: Optional[Mapping[str, Any]] = None,
    rust_call_graph: Optional[Mapping[str, Any]] = None,
    go_call_graph: Optional[Mapping[str, Any]] = None,
    kotlin_call_graph: Optional[Mapping[str, Any]] = None,
    java_call_graph: Optional[Mapping[str, Any]] = None,
    typescript_javascript_call_graph: Optional[Mapping[str, Any]] = None,
    diagnostic_population: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    extra_call_graphs: Optional[Mapping[str, Optional[Mapping[str, Any]]]] = None,
    test_files: Any = None,
    vendored_files: Any = None,
) -> Dict[str, Any]:
    """`diagnostic_population` (PVIZ-231): when a dict is passed it is filled
    with {status: every diagnostic row of that status} -- languages in sorted
    order, each language's rows in canonical call-site order (the order the
    fair sample draws from). The returned section is unchanged by it.

    `test_files` (2026-12-11): which caller files are tests -- a callable (file -> bool) or a set; `metrics` splits
    every rate into production / test by the caller's file. None: only the combined scope is reported."""
    per_language: Dict[str, List[Mapping[str, Any]]] = {
        "python": _calls_from_artifact(python_call_graph),
        "ruby": _calls_from_artifact(ruby_call_graph),
        "rust": _calls_from_artifact(rust_call_graph),
        "go": _calls_from_artifact(go_call_graph),
        "kotlin": _calls_from_artifact(kotlin_call_graph),
        "java": _calls_from_artifact(java_call_graph),
        "typescript_javascript": _calls_from_artifact(typescript_javascript_call_graph),
    }
    # Fork patch 0042: registered bucket languages (analyzer/bucket_languages.py), same contract.
    extra = {lang: art for lang, art in (extra_call_graphs or {}).items() if lang not in per_language}
    for lang, art in extra.items():
        per_language[lang] = _calls_from_artifact(art)

    languages_present = sorted(lang for lang, calls in per_language.items() if calls)

    by_language_summary: Dict[str, Dict[str, int]] = {}
    # PVIZ-079 (PASS-63): EXTERNAL call sites carrying an exact external
    # identity, per language and provider source.
    external_symbol_counts: Dict[str, Dict[str, int]] = {}
    resolved_grouped: Dict[Tuple[str, str, str, str, str], Dict[str, Any]] = {}
    diagnostics: Dict[str, List[Dict[str, Any]]] = {
        "unresolved": [],
        "ambiguous": [],
        "external": [],
        "dynamic": [],
        "macro": [],
    }
    # sample key -> language -> every candidate record (sampled below)
    diagnostic_candidates: Dict[str, Dict[str, List[Dict[str, Any]]]] = {k: {} for k in diagnostics}

    for lang, calls in per_language.items():
        counts = {"call_sites_total": 0, "RESOLVED_INTERNAL": 0, "UNRESOLVED": 0, "AMBIGUOUS": 0, "EXTERNAL": 0,
                  "DYNAMIC": 0, "MACRO": 0}
        for call in calls:
            status = str(call.get("status") or "")
            counts["call_sites_total"] += 1
            if status in counts:
                counts[status] += 1

            if status == "RESOLVED_INTERNAL":
                caller_file = str(call.get("caller_file") or "")
                caller_symbol = str(call.get("caller_symbol") or "")
                callee_file = str(call.get("callee_file") or "")
                callee_symbol = str(call.get("callee_symbol") or "")
                reason = str(call.get("reason") or "")
                key = (lang, caller_symbol, callee_symbol, caller_file, callee_file)
                entry = resolved_grouped.get(key)
                if entry is None:
                    entry = {
                        "language": lang,
                        "caller_file": caller_file,
                        "caller_symbol": caller_symbol,
                        "callee_file": callee_file,
                        "callee_symbol": callee_symbol,
                        "confidence": None,
                        "reason": reason,
                        "call_site_count": 0,
                        "lines": [],
                        # PVIZ-068 (PASS-20): the literal dict key that
                        # carried the receiver through a container step,
                        # when `reason` is one of the container/parameter-
                        # flow kinds -- None for every other reason.
                        "container_key": None,
                        "_primary": None,
                        "_reasons": set(),
                        "_lines": set(),
                    }
                    # PVIZ-045 (PASS-58): a synthetic closure caller names
                    # its enclosing named function -- only when set.
                    if call.get("caller_enclosing_symbol"):
                        entry["caller_enclosing_symbol"] = str(call.get("caller_enclosing_symbol"))
                    # PVIZ-191 (PASS-74): legacy per-(owner, name) aliases of
                    # signature-qualified Java overload ids -- only when set.
                    for alias_key in ("caller_legacy_symbol", "callee_legacy_symbol"):
                        if call.get(alias_key):
                            entry[alias_key] = str(call.get(alias_key))
                    resolved_grouped[key] = entry
                entry["call_site_count"] += 1
                entry["_reasons"].add(reason)
                line = call.get("line")
                if isinstance(line, int):
                    entry["_lines"].add(line)
                if entry["_primary"] is None or _primary_call_rank(call) < _primary_call_rank(entry["_primary"]):
                    entry["_primary"] = call
            elif status in ("UNRESOLVED", "AMBIGUOUS", "EXTERNAL", "DYNAMIC", "MACRO"):
                bucket = diagnostic_candidates.get(status.lower())
                if bucket is not None:
                    sample = {
                        "language": lang,
                        "caller_file": call.get("caller_file"),
                        "caller_symbol": call.get("caller_symbol"),
                        "callee_name": call.get("callee_name"),
                        "receiver": call.get("receiver"),
                        "reason": call.get("reason"),
                        "line": call.get("line"),
                    }
                    if call.get("caller_enclosing_symbol"):
                        sample["caller_enclosing_symbol"] = call.get("caller_enclosing_symbol")
                    if call.get("caller_legacy_symbol"):
                        sample["caller_legacy_symbol"] = call.get("caller_legacy_symbol")
                    # PVIZ-077: interface-dispatch sites name the interface
                    # (candidates: interface_satisfactions), only when set.
                    if call.get("dispatch_owner"):
                        sample["dispatch_owner"] = call.get("dispatch_owner")
                    # PASS-50: possible (never edge) callees, only when set.
                    if call.get("possible_callee_symbols"):
                        sample["possible_callee_symbols"] = list(call.get("possible_callee_symbols"))
                    # Finding M18: the candidate of an unknown-receiver call, only when set.
                    if call.get("candidate_callee_symbol"):
                        sample["candidate_callee_symbol"] = call.get("candidate_callee_symbol")
                        sample["candidate_basis"] = call.get("candidate_basis")
                    # accuracy overhaul: where a DYNAMIC call's function value comes from, only when set.
                    if call.get("dynamic_kind"):
                        sample["dynamic_kind"] = call.get("dynamic_kind")
                    # 2026-12-12: whether a MACRO call's macro body calls functions itself, only when set.
                    if call.get("macro_kind"):
                        sample["macro_kind"] = call.get("macro_kind")
                    # PVIZ-079: exact external callee identity, only when set.
                    if call.get("external_symbol"):
                        sample["external_symbol"] = call.get("external_symbol")
                        sample["external_source"] = call.get("external_source")
                    bucket.setdefault(lang, []).append(sample)
                if call.get("external_symbol"):
                    per_source = external_symbol_counts.setdefault(lang, {})
                    src = str(call.get("external_source") or "unknown")
                    per_source[src] = per_source.get(src, 0) + 1

        by_language_summary[lang] = counts

    for key, by_lang in diagnostic_candidates.items():
        diagnostics[key] = [
            row for lang in sorted(by_lang) for row in sorted(by_lang[lang], key=_diagnostic_order_key)
        ]
    diagnostics["rows_complete"] = True

    if diagnostic_population is not None:
        for key, status in _POPULATION_STATUSES:
            by_lang = diagnostic_candidates.get(key) or {}
            diagnostic_population[status] = [
                row for lang in sorted(by_lang) for row in sorted(by_lang[lang], key=_diagnostic_order_key)
            ]

    resolved_edges = sorted(
        resolved_grouped.values(),
        key=lambda e: (e["language"], e["caller_file"], e["caller_symbol"], e["callee_symbol"], e["callee_file"]),
    )
    for e in resolved_edges:
        primary = e.pop("_primary")
        reasons = sorted(e.pop("_reasons"))
        e["lines"] = sorted(e.pop("_lines"))[:_SAMPLE_LINES_CAP]
        conf = primary.get("confidence")
        e["confidence"] = conf if isinstance(conf, (int, float)) else None
        e["reason"] = str(primary.get("reason") or "")
        e["container_key"] = primary.get("container_key")
        if len(reasons) > 1:
            e["reasons"] = reasons

    edges_by_language: Dict[str, int] = {}
    for e in resolved_edges:
        edges_by_language[e["language"]] = edges_by_language.get(e["language"], 0) + 1

    # Finding M18 (owner decision 2026-11-12): candidate edges of unknown-receiver calls, kept apart from
    # `edges` and from every RESOLVED_INTERNAL count (analyzer_store/candidate_edges.py).
    from analyzer_store.candidate_edges import group_candidate_edges

    candidate_edges, candidate_edges_by_language, candidate_sites_by_language = group_candidate_edges(
        per_language, sample_lines_cap=_SAMPLE_LINES_CAP)

    # PVIZ-017/PVIZ-060 (PVIZ-PASS-18): canonical producer (factory/provider
    # function or classmethod factory) and pytest-fixture produced-type
    # evidence, merged from the per-language artifacts the same way `calls`
    # is. This is the first-class semantic relationship distinct from a
    # direct-construction call edge -- see FACTORY_CONSTRUCTION_CONTRACT.md.
    # PVIZ-067 (PASS-19): every language artifact is merged through the same
    # `producers`/`fixtures` field names -- the shape was already
    # language-neutral (PVIZ-PASS-18), so adding Java/Kotlin/Go/Rust/Ruby/
    # TS-JS evidence required no bundle schema change, only each adapter
    # populating its own artifact's `producers` list.
    producers_all: List[Dict[str, Any]] = []
    fixtures_all: List[Dict[str, Any]] = []
    for lang, artifact in (
        ("python", python_call_graph),
        ("ruby", ruby_call_graph),
        ("rust", rust_call_graph),
        ("go", go_call_graph),
        ("kotlin", kotlin_call_graph),
        ("java", java_call_graph),
        ("typescript_javascript", typescript_javascript_call_graph),
        *extra.items(),  # fork patch 0042
    ):
        for p in _list_field_from_artifact(artifact, "producers"):
            entry = dict(p)
            entry["language"] = lang
            producers_all.append(entry)
        for f in _list_field_from_artifact(artifact, "fixtures"):
            entry = dict(f)
            entry["language"] = lang
            fixtures_all.append(entry)

    # PVIZ-077 (PASS-31): structural interface-satisfaction evidence (Go
    # only today), merged through language-neutral field names. A separate
    # evidence kind from call edges: a satisfaction relation is never a
    # dispatch target proof (see GO_INTERFACE_CALLGRAPH_INTEGRATION.md).
    interface_method_sets_all: List[Dict[str, Any]] = []
    interface_satisfactions_all: List[Dict[str, Any]] = []
    for lang, artifact in (("go", go_call_graph),):
        for s in _list_field_from_artifact(artifact, "interface_method_sets"):
            entry = dict(s)
            entry["language"] = lang
            interface_method_sets_all.append(entry)
        for s in _list_field_from_artifact(artifact, "interface_satisfactions"):
            entry = dict(s)
            entry["language"] = lang
            interface_satisfactions_all.append(entry)
    _iface_key = lambda e: (str(e.get("language") or ""), str((e.get("interface") or {}).get("owner_qualified") or ""))
    interface_method_sets_all.sort(key=lambda e: _iface_key(e) + (_canonical_json(e),))
    interface_satisfactions_all.sort(
        key=lambda e: _iface_key(e) + (str((e.get("concrete") or {}).get("owner_qualified") or ""), _canonical_json(e))
    )

    # PVIZ-094: total keys -- the historical (language, file, symbol) prefix
    # keeps the familiar grouping; produced_class and canonical JSON of the
    # whole record break every remaining tie.
    producers_all.sort(key=lambda e: (
        str(e.get("language") or ""), str(e.get("producer_file") or ""), str(e.get("producer_symbol") or ""),
        str(e.get("produced_class") or ""), _canonical_json(e),
    ))
    fixtures_all.sort(key=lambda e: (
        str(e.get("language") or ""), str(e.get("producer_file") or ""), str(e.get("fixture_name") or ""),
        str(e.get("produced_class") or ""), _canonical_json(e),
    ))

    # PVIZ-122: exact vs listed interface-satisfaction counts. Only the Go
    # artifact carries satisfaction evidence today; its meta block holds the
    # exact structural total and the per-reason unlisted counts.
    iface_meta = {}
    if isinstance(go_call_graph, Mapping):
        meta_block = go_call_graph.get("meta")
        if isinstance(meta_block, Mapping) and isinstance(meta_block.get("interface_satisfaction"), Mapping):
            iface_meta = meta_block["interface_satisfaction"]
    unlisted_by_reason = {
        reason: int(iface_meta.get(f"unlisted_{reason}") or 0)
        for reason in ("cross_package_not_co_visible", "over_per_interface_cap", "over_total_cap")
    }
    unlisted_total = sum(unlisted_by_reason.values())
    structural_total_raw = iface_meta.get("structural_satisfiers_total")
    structural_total = int(structural_total_raw) if isinstance(structural_total_raw, int) else None

    # PVIZ-079 (PASS-63): Go external-symbol provider summary (counts and
    # GOROOT version only -- no absolute paths in the bundle).
    external_symbols_by_language: Dict[str, Any] = {}
    go_ext_meta: Mapping[str, Any] = {}
    if isinstance(go_call_graph, Mapping) and isinstance(go_call_graph.get("meta"), Mapping):
        raw_ext = go_call_graph["meta"].get("external_symbols")
        go_ext_meta = raw_ext if isinstance(raw_ext, Mapping) else {}
    for lang in sorted(set(external_symbol_counts) | ({"go"} if go_ext_meta else set())):
        entry: Dict[str, Any] = {
            "calls_with_external_symbol": sum(external_symbol_counts.get(lang, {}).values()),
            "calls_by_source": dict(sorted(external_symbol_counts.get(lang, {}).items())),
        }
        if lang == "go" and go_ext_meta:
            entry["provider"] = {
                k: go_ext_meta.get(k)
                for k in (
                    "schema_version", "enabled", "goroot_source", "goroot_version", "vendor_mode",
                    "gomodcache_source", "packages_indexed", "packages_unavailable", "module_contexts", "network",
                )
                if k in go_ext_meta
            }
        external_symbols_by_language[lang] = entry

    # PVIZ-151 (PASS-51): what each language's type solver was built from
    # (Java only today; see analyzer/java/java_type_solver_report.py).
    type_solver_by_language: Dict[str, Any] = {}
    if isinstance(java_call_graph, Mapping):
        jmeta = java_call_graph.get("meta")
        if isinstance(jmeta, Mapping) and isinstance(jmeta.get("type_solver"), Mapping) and jmeta.get("type_solver"):
            type_solver_by_language["java"] = dict(jmeta["type_solver"])

    return {
        "schema_version": "call_graph@v1",
        "languages_present": languages_present,
        "summary": {
            "by_language": by_language_summary,
            "resolved_internal_edges_total": len(resolved_grouped),
            "resolved_internal_edges_included": len(resolved_edges),
            "resolved_internal_edges_by_language": dict(sorted(edges_by_language.items())),
            "truncated": len(resolved_edges) != len(resolved_grouped),
            "producers_total": len(producers_all),
            "producers_included": len(producers_all),
            "producers_truncated": False,
            "fixtures_total": len(fixtures_all),
            "fixtures_included": len(fixtures_all),
            "fixtures_truncated": False,
            "interface_method_sets_total": len(interface_method_sets_all),
            "interface_satisfactions_total": len(interface_satisfactions_all) + unlisted_total,
            "interface_satisfactions_included": len(interface_satisfactions_all),
            "interface_satisfactions_truncated": unlisted_total > 0,
            "interface_satisfactions_unlisted_by_reason": unlisted_by_reason,
            "interface_satisfactions_structural_total": structural_total,
            "type_solver_by_language": type_solver_by_language,
            "external_symbols_by_language": external_symbols_by_language,
            # Finding M18: NOT part of the resolved totals above. Absent languages have none.
            "candidate_edges_total": len(candidate_edges),
            "candidate_edges_by_language": candidate_edges_by_language,
            "candidate_call_sites_by_language": candidate_sites_by_language,
        },
        "edges": resolved_edges,
        "candidate_edges": candidate_edges,
        "producers": producers_all,
        "fixtures": fixtures_all,
        "interface_method_sets": interface_method_sets_all,
        "interface_satisfactions": interface_satisfactions_all,
        "diagnostics": diagnostics,
        "metrics": _call_graph_metrics(per_language, test_files, candidate_sites_by_language, vendored_files),
    }
