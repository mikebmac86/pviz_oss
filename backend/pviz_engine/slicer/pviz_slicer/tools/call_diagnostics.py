# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools.call_diagnostics
==================================
Call-graph diagnostics query surface (PVIZ-202, PASS-80).

Exposes, without raw bundle parsing, the per-call-site diagnostics the
analyzer records in ``call_graph``:

  * ``diagnostics.unresolved`` / ``ambiguous`` / ``external`` (``*_sample`` in
    bundles of earlier engine versions) -- UNRESOLVED / AMBIGUOUS / EXTERNAL call sites with
    their reason, dispatch_owner, possible_callee_symbols, external_symbol /
    external_source and caller identity;
  * ``edges`` -- grouped RESOLVED_INTERNAL edges (opt-in via --status).

Rows are filtered by language, status, reason and symbol. Symbol matching uses
the shared rule of symbol-detail (_symbol_query.match_basis): identity fields
match on id / qualified / leaf; ``callee_name`` -- the call's spelling, which
for an unresolved call is NOT an identity -- matches only as basis
"spelling" and never counts toward identity resolution.

Two truncation levels are reported separately:
  * bundle level: the analyzer samples at most a fixed number of diagnostic
    sites per status (fair across languages); ``bundle_coverage`` compares the
    rows present in the bundle with the call-site totals in
    ``call_graph.summary.by_language``;
  * output level: ``--max-rows`` bounds the emitted rows (rows_truncated).

PVIZ-231 (PASS-88): when the bundle references a full diagnostic population
(``call_graph.diagnostics_population`` -> ``<bundle stem>.call_diagnostics.json``
beside the bundle) and that file is present with the referenced sha256, the
UNRESOLVED / AMBIGUOUS / EXTERNAL rows come from it -- every call site, not the
bundle's bounded sample (``diagnostics_source``: auto | bundle | sidecar).
``bundle_coverage`` then reports ``rows_source: "sidecar"`` and
``rows_complete``; the bundle sample counts and ``bundle_sampled`` stay
reported. A missing / mismatched sidecar falls back to the samples (auto) with
a warning, or is an error (sidecar).
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ..loader import BundleGraph
from ._ranking import ranked_section
from ._symbol_query import (
    CALLEE_ID_FIELDS,
    COUNT_UNITS,
    MatchLedger,
    PkgvarSuggestions,
    match_basis,
    row_site_counts,
)


SCHEMA = "pviz.slice.call_diagnostics.v1"

STATUSES = ("UNRESOLVED", "AMBIGUOUS", "EXTERNAL", "DYNAMIC", "MACRO", "RESOLVED_INTERNAL")
DEFAULT_STATUSES = ("UNRESOLVED", "AMBIGUOUS", "EXTERNAL", "DYNAMIC", "MACRO")
DIAGNOSTICS_SOURCES = ("auto", "bundle", "sidecar")
POPULATION_SCHEMA = "pviz.call_graph_diagnostics_population.v1"

# status -> key of its list in `call_graph.diagnostics`; bundles of earlier engine versions used `<key>_sample`
_SAMPLE_KEYS = {
    "UNRESOLVED": "unresolved",
    "AMBIGUOUS": "ambiguous",
    "EXTERNAL": "external",
    "DYNAMIC": "dynamic",  # accuracy overhaul: decided at run time; absent from bundles of earlier engines
    "MACRO": "macro",      # accuracy overhaul (2026-12-12): a repository macro invocation; absent from earlier bundles
}


def diagnostic_rows(diagnostics: Any, status: str) -> Any:
    """The bundle's list of one status, under its current key or the one earlier engine versions wrote."""
    if not isinstance(diagnostics, dict):
        return None
    key = _SAMPLE_KEYS[status]
    return diagnostics[key] if key in diagnostics else diagnostics.get(key + "_sample")

# Fields holding a "<file>#<symbol>" call-graph identity.
_ID_FIELDS = (
    "caller_symbol",
    "callee_symbol",
    "caller_enclosing_symbol",
    "caller_legacy_symbol",
    "callee_legacy_symbol",
)
# Identity fields that are not file-prefixed.
_EXTERNAL_FIELDS = ("external_symbol", "dispatch_owner")
_LIST_ID_FIELDS = ("possible_callee_symbols",)


def _split_values(values: Optional[Iterable[str]]) -> List[str]:
    out: List[str] = []
    for value in values or ():
        for part in str(value).split(","):
            part = part.strip()
            if part and part not in out:
                out.append(part)
    return out


def _normalize_statuses(statuses: Optional[Iterable[str]]) -> Tuple[str, ...]:
    wanted = [s.upper() for s in _split_values(statuses)]
    if not wanted:
        return DEFAULT_STATUSES
    if "ALL" in wanted:
        return STATUSES
    unknown = sorted(set(wanted) - set(STATUSES))
    if unknown:
        raise ValueError(f"unknown status {unknown}; expected any of {list(STATUSES)} or 'all'")
    return tuple(s for s in STATUSES if s in wanted)


def _row_basis(row: Dict[str, Any], symbol: str, match: str) -> Dict[str, Any]:
    """{field: basis} for every matching field. List fields map to
    {value: basis}; callee_name maps to "spelling"."""
    out: Dict[str, Any] = {}
    for field in _ID_FIELDS:
        value = str(row.get(field) or "")
        basis = match_basis(value, symbol, match=match) if value else None
        if basis:
            out[field] = basis
    for field in _EXTERNAL_FIELDS:
        value = str(row.get(field) or "")
        basis = match_basis(value, symbol, match=match, file_prefixed=False) if value else None
        if basis:
            out[field] = basis
    for field in _LIST_ID_FIELDS:
        values = row.get(field)
        if not isinstance(values, list):
            continue
        hits = {}
        for value in values:
            basis = match_basis(str(value or ""), symbol, match=match)
            if basis:
                hits[str(value)] = basis
        if hits:
            out[field] = hits
    callee_name = str(row.get("callee_name") or "")
    if callee_name and match_basis(callee_name, symbol, match=match, file_prefixed=False):
        out["callee_name"] = "spelling"
    return out


def _record_identities(ledger: MatchLedger, row: Dict[str, Any], bases: Dict[str, Any]) -> None:
    for field, basis in bases.items():
        if field == "callee_name":
            continue
        if isinstance(basis, dict):
            for value, value_basis in basis.items():
                ledger.add(value, value_basis)
        else:
            ledger.add(str(row.get(field)), basis)


def _first_line(row: Dict[str, Any]) -> int:
    line = row.get("line")
    if isinstance(line, int):
        return line
    lines = row.get("lines") if "lines" in row else row.get("sample_lines")
    if isinstance(lines, list) and lines and isinstance(lines[0], int):
        return lines[0]
    return -1


def _sort_key(row: Dict[str, Any]) -> Tuple[Any, ...]:
    return (
        STATUSES.index(row["status"]),
        str(row.get("language") or ""),
        str(row.get("caller_file") or ""),
        _first_line(row),
        str(row.get("caller_symbol") or ""),
        str(row.get("callee_symbol") or row.get("callee_name") or ""),
        str(row.get("reason") or ""),
    )


def _iter_bundle_rows(call_graph: Dict[str, Any], statuses: Sequence[str]) -> Iterable[Dict[str, Any]]:
    diagnostics = call_graph.get("diagnostics") if isinstance(call_graph.get("diagnostics"), dict) else {}
    for status in statuses:
        if status == "RESOLVED_INTERNAL":
            records = call_graph.get("edges")
        else:
            records = diagnostic_rows(diagnostics, status)
        if not isinstance(records, list):
            continue
        for record in records:
            if isinstance(record, dict):
                # A copy: the bundle's call_graph section is never mutated.
                yield dict(record, status=status)


def load_diagnostic_population(
    call_graph: Dict[str, Any], bundle_path: Optional[str],
) -> Tuple[Optional[Dict[str, List[Dict[str, Any]]]], Dict[str, Any]]:
    """PVIZ-231: (rows by status | None, status block) for the sidecar the
    bundle references. The file must sit beside the bundle and match the
    referenced sha256 and per-status row counts -- anything else is reported,
    never silently used."""
    ref = call_graph.get("diagnostics_population")
    if not isinstance(ref, dict):
        return None, {"state": "not_published"}
    name = str(ref.get("sidecar") or "")
    info: Dict[str, Any] = {
        "state": "unavailable",
        "sidecar": name,
        "sha256": ref.get("sha256"),
        "rows_total": ref.get("rows_total"),
    }
    if not name or "/" in name or "\\" in name or not bundle_path:
        info["state"] = "unresolvable_reference"
        return None, info
    path = Path(bundle_path).parent / name
    info["path"] = str(path)
    if not path.is_file():
        info["state"] = "missing_file"
        return None, info
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != ref.get("sha256"):
        info["state"] = "sha256_mismatch"
        return None, info
    try:
        payload = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        info["state"] = "unreadable"
        return None, info
    rows = payload.get("rows") if isinstance(payload, dict) else None
    if payload.get("schema") != POPULATION_SCHEMA or not isinstance(rows, dict):
        info["state"] = "unknown_schema"
        return None, info
    population = {
        status: [r for r in rows.get(status) or [] if isinstance(r, dict)] for status in _SAMPLE_KEYS
    }
    expected = ref.get("rows_by_status") if isinstance(ref.get("rows_by_status"), dict) else {}
    # a status the sidecar's engine did not have (DYNAMIC, MACRO before the accuracy overhaul) counts as 0 rows
    if any(len(population[s]) != expected.get(s, 0 if s in ("DYNAMIC", "MACRO") else None) for s in _SAMPLE_KEYS):
        info["state"] = "row_count_mismatch"
        return None, info
    info["state"] = "used"
    return population, info


def _iter_population_rows(
    population: Dict[str, List[Dict[str, Any]]], call_graph: Dict[str, Any], statuses: Sequence[str],
) -> Iterable[Dict[str, Any]]:
    for status in statuses:
        if status == "RESOLVED_INTERNAL":
            yield from _iter_bundle_rows(call_graph, (status,))
            continue
        for record in population.get(status) or []:
            yield dict(record, status=status)


def _bundle_sample_counts(call_graph: Dict[str, Any], statuses: Sequence[str], languages: Sequence[str]) -> Counter:
    counts: Counter = Counter()
    for row in _iter_bundle_rows(call_graph, statuses):
        if languages and str(row.get("language") or "") not in languages:
            continue
        counts[row["status"]] += 1
    return counts


def _bundle_coverage(
    call_graph: Dict[str, Any],
    statuses: Sequence[str],
    languages: Sequence[str],
    rows_in_bundle: Counter,
    population_rows: Optional[Counter] = None,
) -> Dict[str, Any]:
    summary = call_graph.get("summary") if isinstance(call_graph.get("summary"), dict) else {}
    by_language = summary.get("by_language") if isinstance(summary.get("by_language"), dict) else {}
    coverage: Dict[str, Any] = {}
    for status in statuses:
        total = 0
        for lang, counts in by_language.items():
            if languages and lang not in languages:
                continue
            if isinstance(counts, dict) and isinstance(counts.get(status), int):
                total += counts[status]
        present = rows_in_bundle.get(status, 0)
        if status == "RESOLVED_INTERNAL":
            # Edges are grouped per (caller, callee); call_sites_total counts
            # sites. Completeness comes from the analyzer's own edge cap flag.
            coverage[status] = {
                "call_sites_total": total,
                "edge_rows_in_bundle": present,
                "bundle_truncated": bool(summary.get("truncated")),
            }
        else:
            coverage[status] = {
                "call_sites_total": total,
                "sample_rows_in_bundle": present,
                "bundle_sampled": present < total,
            }
            # PVIZ-231 (PASS-88): where this output's rows came from and
            # whether they are every call site of the status.
            if population_rows is not None:
                rows = population_rows.get(status, 0)
                coverage[status].update(
                    {"rows_source": "sidecar", "population_rows": rows, "rows_complete": rows >= total}
                )
            else:
                # A self-contained bundle lists every call site (`diagnostics.rows_complete`); an earlier
                # one holds a bounded sample.
                complete = present >= total
                coverage[status].update({"rows_source": "bundle" if complete else "bundle_sample",
                                         "rows_complete": complete})
    return coverage


def build_call_diagnostics_slice(
    graph: BundleGraph,
    *,
    language: Optional[Iterable[str]] = None,
    status: Optional[Iterable[str]] = None,
    reason: Optional[Iterable[str]] = None,
    symbol: Optional[str] = None,
    match: str = "exact",
    identity_only: bool = False,
    max_rows: int = 500,
    diagnostics_source: str = "auto",
) -> Dict[str, Any]:
    if match not in {"exact", "suffix", "contains"}:
        raise ValueError("match must be one of: exact, suffix, contains")
    if diagnostics_source not in DIAGNOSTICS_SOURCES:
        raise ValueError(f"diagnostics_source must be one of: {', '.join(DIAGNOSTICS_SOURCES)}")

    statuses = _normalize_statuses(status)
    languages = _split_values(language)
    reasons = _split_values(reason)
    symbol = (symbol or "").strip() or None
    max_rows = max(int(max_rows or 0), 0)

    call_graph = getattr(graph, "call_graph", {}) or {}
    if not isinstance(call_graph, dict):
        call_graph = {}

    population: Optional[Dict[str, List[Dict[str, Any]]]] = None
    population_info: Dict[str, Any] = {"state": "not_requested"}
    if diagnostics_source != "bundle":
        population, population_info = load_diagnostic_population(call_graph, getattr(graph, "bundle_path", None))
        if population is None and diagnostics_source == "sidecar":
            raise ValueError(
                "diagnostics_source=sidecar but the full diagnostic population is unavailable "
                f"({population_info.get('state')})"
            )

    ledger = MatchLedger(symbol or "", match)
    pkgvar = PkgvarSuggestions(symbol or "")  # PVIZ-236
    rows_in_source: Counter = Counter()
    matched: List[Dict[str, Any]] = []
    spelling_only = 0

    source_rows = (
        _iter_population_rows(population, call_graph, statuses)
        if population is not None
        else _iter_bundle_rows(call_graph, statuses)
    )
    for row in source_rows:
        lang = str(row.get("language") or "")
        if languages and lang not in languages:
            continue
        rows_in_source[row["status"]] += 1
        pkgvar.observe(row.get("caller_enclosing_symbol") or row.get("caller_symbol"))
        if reasons and str(row.get("reason") or "") not in reasons:
            continue
        if symbol:
            bases = _row_basis(row, symbol, match)
            if identity_only:
                bases.pop("callee_name", None)
            if not bases:
                continue
            if set(bases) == {"callee_name"}:
                spelling_only += 1
            _record_identities(ledger, row, bases)
            row["match_basis"] = bases
        matched.append(row)

    matched.sort(key=_sort_key)
    emitted = matched[:max_rows] if max_rows > 0 else matched

    by_status = Counter(r["status"] for r in matched)
    by_language = Counter(str(r.get("language") or "") for r in matched)
    by_reason = Counter(str(r.get("reason") or "") for r in matched)

    # PVIZ-263 (R00): RESOLVED_INTERNAL rows are aggregated caller->callee
    # rows; report them beside the call sites they represent (all matched
    # rows, before --max-rows). Absent when RESOLVED_INTERNAL is not queried.
    site_counts: Dict[str, Any] = {}
    if "RESOLVED_INTERNAL" in statuses:
        resolved = [r for r in matched if r["status"] == "RESOLVED_INTERNAL"]
        site_counts.update(row_site_counts("resolved_internal", resolved))
        if symbol:
            incoming = [r for r in resolved if set(r.get("match_basis") or ()) & set(CALLEE_ID_FIELDS)]
            site_counts.update(row_site_counts("resolved_internal_incoming", incoming))
        site_counts["count_units"] = COUNT_UNITS

    warnings: List[str] = []
    resolution: Optional[Dict[str, Any]] = None
    if symbol:
        resolution, resolution_warnings = ledger.summary(label="call-graph symbol")
        resolution["rows_matched_by_callee_spelling_only"] = spelling_only
        warnings.extend(resolution_warnings)
        if spelling_only:
            warnings.append(
                f"{spelling_only} row(s) matched only by callee_name spelling: the call is spelled "
                f"{symbol!r} but its target is not proven to be any symbol of that name "
                "(use --identity-only to drop them)."
            )
    query_suggestions = pkgvar.suggestions(unit="rows")
    for sug in query_suggestions:
        warnings.append(f"Query suggestion: {sug['query']!r} -- {sug['reason']}")
    if not call_graph:
        warnings.append("Bundle has no call_graph section.")

    rows_in_bundle = _bundle_sample_counts(call_graph, statuses, languages) if population is not None else rows_in_source
    coverage = _bundle_coverage(
        call_graph, statuses, languages, rows_in_bundle, rows_in_source if population is not None else None
    )
    if population_info.get("state") not in ("used", "not_requested", "not_published"):
        warnings.append(
            f"The bundle references a full diagnostic population ({population_info.get('sidecar')}) but it "
            f"is unavailable ({population_info.get('state')}); rows come from the bundle's bounded samples."
        )
    if any(
        c.get("bundle_truncated") or (c.get("rows_complete") is False)
        for c in coverage.values()
    ):
        warnings.append(
            "Rows are not exhaustive for some statuses (see bundle_coverage.*.rows_complete / "
            "bundle_truncated): the bundle holds a bounded sample of these call sites."
        )

    result: Dict[str, Any] = {
        "schema": SCHEMA,
        "format": {
            "encoding": "call-diagnostics",
            "notes": [
                "UNRESOLVED/AMBIGUOUS/EXTERNAL rows are call_graph.diagnostics samples; "
                "RESOLVED_INTERNAL rows are aggregated caller->callee call_graph.edges "
                "(summary.count_units; opt-in: --status all).",
                "dispatch_owner names the interface/owner of a dynamic-dispatch site; "
                "possible_callee_symbols are POSSIBLE targets, never resolved edges; "
                "external_symbol/external_source give a proven external callee identity.",
                "Symbol matching (shared with symbol-detail): identity fields match on the full id, "
                "the qualified name after '<file>#', or -- for unqualified queries only -- the "
                "trailing member leaf; callee_name matches only as 'spelling'. rows[].match_basis "
                "names each matching field and its basis.",
                "PVIZ-236: Go package-level initializers call as '<file>#<pkgvar:NAME>'; query the "
                "exact qualified '<pkgvar:NAME>' (query_suggestions offers it for a bare name).",
                "bundle_coverage.*.bundle_sampled / bundle_truncated: the bundle itself is bounded; "
                "summary.rows_truncated: this output is bounded by --max-rows.",
                "PVIZ-231: with the bundle's full-population sidecar present (diagnostics_population.state "
                "'used'), UNRESOLVED/AMBIGUOUS/EXTERNAL rows are EVERY call site "
                "(bundle_coverage.*.rows_source 'sidecar', rows_complete); otherwise they are the bundle "
                "samples (rows_source 'bundle_sample').",
            ],
        },
        "filters": {
            "language": languages,
            "status": list(statuses),
            "reason": reasons,
            "symbol": symbol,
            "match": match,
            "identity_only": identity_only,
            "diagnostics_source": diagnostics_source,
        },
        "summary": {
            "rows_source": "sidecar" if population is not None else (
                "bundle_sample" if any(c.get("rows_complete") is False for c in coverage.values()) else "bundle"),
            "rows_in_bundle_scope": sum(rows_in_bundle.values()),
            "rows_in_source_scope": sum(rows_in_source.values()),
            "rows_matched": len(matched),
            "rows_emitted": len(emitted),
            # PVIZ-232 (PASS-88): uniform rows_total beside rows_truncated.
            "rows_total": len(matched),
            "rows_truncated": len(emitted) < len(matched),
            "max_rows": max_rows,
            **site_counts,
            "rows_with_external_symbol": sum(1 for r in matched if r.get("external_symbol")),
            "rows_with_dispatch_owner": sum(1 for r in matched if r.get("dispatch_owner")),
            "rows_with_possible_callees": sum(1 for r in matched if r.get("possible_callee_symbols")),
        },
        "bundle_coverage": coverage,
        "diagnostics_population": population_info,
        **ranked_section("by_status", by_status),
        **ranked_section("by_language", by_language),
        **ranked_section("by_reason", by_reason),
        "rows": emitted,
        "warnings": warnings,
    }
    if resolution is not None:
        result["match_resolution"] = resolution
    if symbol:
        result["query_suggestions"] = query_suggestions
    return result


def build(graph: BundleGraph, **kwargs: Any) -> Dict[str, Any]:
    return build_call_diagnostics_slice(graph, **kwargs)
