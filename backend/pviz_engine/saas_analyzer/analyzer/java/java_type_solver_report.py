# SPDX-License-Identifier: AGPL-3.0-only
"""
Java type-solver observability (PVIZ-151 / PVIZ-152, PASS-51).

The JavaParser CLI builds one symbol solver per invocation from the
convention source roots (`*/src/<set>/java`) and, since PASS-51, from source
roots derived from package declaration vs. file path (flat / Eclipse-style
layouts). It reports what it was built from (`java_type_solver@v1`, see
javaparser_engine.last_type_solver_report). This module joins that report
with the parsed facts into the `meta.type_solver` block of
call_graph_java.json, so an agent can tell "the solver had no source roots"
(raw-name scoping only) from "the solver ran and resolved N supertypes".

Counts only -- no fq is invented or changed here.
"""

from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from typing import Any, Dict, Mapping, Optional

_MAX_REJECTED_SAMPLES = 20


def _trace_swallowed(report: Optional[Mapping[str, Any]]) -> None:
    """What the Java helper absorbed (Diag.java), as trace events: a summary line, one event per (site, exception) at full, and a
    degradation when it absorbed an Error (a stack overflow or an out-of-memory in the helper), which is not the expected unresolved-symbol
    noise: the affected files' call resolution is then partial. Never raises."""
    try:
        sw = (report or {}).get("swallowed") if isinstance(report, Mapping) else None
        if not isinstance(sw, Mapping):
            return
        from collections import Counter
        from diagnostics.logging import degraded, log_event

        rows = [r for r in (sw.get("by_site") or ()) if isinstance(r, Mapping)]
        by_class: Counter = Counter()
        for r in rows:
            by_class[str(r.get("exception"))] += int(r.get("count") or 0)
        total, errors = int(sw.get("total") or 0), int(sw.get("errors") or 0)
        roots = [r for r in (sw.get("unsolved_roots") or ()) if isinstance(r, Mapping)]
        log_event("JAVA:helper_swallowed_summary", total=total, errors=errors, sites=len(rows), overflow=int(sw.get("overflow") or 0),
                  by_exception=dict(by_class.most_common(6)),
                  top_unsolved_roots={str(r.get("root")): int(r.get("count") or 0) for r in roots[:8]})
        for r in rows[:60]:
            log_event("JAVA:helper_swallowed", site=r.get("site"), exception=r.get("exception"), count=r.get("count"),
                      sample=r.get("sample"), file=r.get("file"))
        if errors:
            worst = [r for r in rows if r.get("is_error")][:3]
            degraded("java_helper_errors",
                     f"the Java helper absorbed {errors} java.lang.Error(s): "
                     + "; ".join(f"{r.get('exception')} at {r.get('site')} x{r.get('count')} (first in {r.get('file')})" for r in worst),
                     fallback="call resolution of the affected files is partial", stage="java", language="java",
                     affected_outputs=["call_graph"], severity="medium")
    except Exception as _exc:  # tracing must not change a result
        swallowed("analyzer/java/java_type_solver_report:_trace_swallowed", _exc)


def java_type_solver_summary(
    parse_cache: Mapping[str, Any], report: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """`report` is the CLI's java_type_solver@v1 object (None when the
    regex engine ran, or the jar predates PASS-51)."""
    supertype_clauses = 0
    supertype_clauses_solved = 0
    files_with_rejections = 0
    rejected_total = 0
    samples = []
    for file_id in sorted(parse_cache or {}):
        pf = parse_cache[file_id]
        if str(getattr(pf, "parse_status", "") or "") not in ("ok", "warn"):
            continue
        for sup in getattr(pf, "class_supertypes", None) or ():
            if not isinstance(sup, Mapping) or not (sup.get("extends_raw") or sup.get("extends_fq")):
                continue
            supertype_clauses += 1
            if any(str(x) for x in (sup.get("extends_fq") or ())):
                supertype_clauses_solved += 1
        rejected = [r for r in (getattr(pf, "solver_rejected_bindings", None) or ()) if isinstance(r, Mapping)]
        if rejected:
            files_with_rejections += 1
            rejected_total += len(rejected)
            for r in rejected:
                if len(samples) < _MAX_REJECTED_SAMPLES:
                    samples.append({"file": file_id, **{k: r.get(k) for k in ("context", "written", "solver_fq", "import")}})

    out: Dict[str, Any] = {
        "report_available": report is not None,
        "class_extends_clauses": supertype_clauses,
        "class_extends_clauses_solver_resolved": supertype_clauses_solved,
        "files_with_rejected_bindings": files_with_rejections,
        "rejected_bindings_listed": rejected_total,
        "rejected_binding_samples": samples,
    }
    if report is None:
        out["mode"] = "unavailable"
        _trace_summary(out)
        return out
    _trace_swallowed(report)
    conv = list(report.get("convention_source_roots") or ())
    derived = [dict(d) for d in (report.get("derived_source_roots") or ()) if isinstance(d, Mapping)]
    if not report.get("enabled"):
        mode = "disabled"
    elif conv and derived:
        mode = "convention_and_derived_roots"
    elif conv:
        mode = "convention_roots"
    elif derived:
        mode = "derived_roots"
    else:
        mode = "no_source_roots"  # JDK reflection only: internal fq stays null
    out.update({
        "mode": mode,
        "convention_source_roots": conv,
        "derived_source_roots": derived,
        "source_roots_total": int(report.get("source_roots_total") or 0),
        "derived_scan": dict(report.get("derived_scan") or {}),
        "classpath_entries": int(report.get("classpath_entries") or 0),
        "files_parsed": int(report.get("files_parsed") or 0),
        "import_contradictions_rejected": int(report.get("import_contradictions_rejected") or 0),
        "invocation": str(report.get("invocation") or ""),
        "invocations": int(report.get("invocations") or 0),
    })
    _trace_summary(out)
    return out


def _trace_summary(out: Mapping[str, Any]) -> None:
    """The one line that explains Java's resolution fidelity: how the type solver ran (source roots, dependency jars). Informational: a
    repository without dependency jars is normal, so this is a trace event and not a degradation."""
    try:
        from diagnostics.logging import log_event
        log_event("JAVA:type_solver_summary", mode=out.get("mode"), classpath_entries=out.get("classpath_entries"),
                  source_roots=out.get("source_roots_total"), files_parsed=out.get("files_parsed"),
                  note=("no dependency jars: calls into libraries cannot be typed" if not out.get("classpath_entries") else None))
    except Exception as _exc:  # tracing must not change a result
        swallowed("analyzer/java/java_type_solver_report:_trace_summary", _exc)
        pass


__all__ = ["java_type_solver_summary"]
