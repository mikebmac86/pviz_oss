# SPDX-License-Identifier: AGPL-3.0-only
"""START_HERE routing block (L00): compact point-of-use block printed at the
end of a successful pviz-analyze run.

Routing only (the historical R01/R02 "R1" arm, byte-identical): bundle path and
health, per-language coverage, framework registrations, one runnable slicer
query per task family with a collision-safe output directory, PViz-first vs
source-first task routing, status semantics and capability boundaries/caveats.
It carries no evidence-substitution contract (the R2 lines failed R02).

The function is pure and deterministic: every line is derived from the bundle
object and the printed path; nothing is specific to one corpus.
"""

from __future__ import annotations

from typing import Any

from pviz_slicer.tools._test_paths import is_test_path

SLICER = "/workspace/pviz/tooling/backend/slicer/pviz_slice.py"

_CG_LANG = {"typescript_javascript": ("typescript", "javascript")}
_EXT_LANG = {".py": "python", ".ts": "typescript", ".tsx": "typescript", ".mts": "typescript", ".cts": "typescript",
             ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript", ".go": "go",
             ".java": "java", ".kt": "kotlin", ".kts": "kotlin", ".rs": "rust", ".rb": "ruby"}

def _dict(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _node_language(nid: str, rec: Any) -> str | None:
    lang = _dict(rec).get("language")
    if lang:
        return str(lang)
    name = str(nid).rsplit("/", 1)[-1]
    dot = name.rfind(".")
    return _EXT_LANG.get(name[dot:].lower()) if dot > 0 else None


def _pct(part: int, total: int) -> str:
    return f"{(100 * part / total):.0f}%" if total else "n/a"


def render_start_here(bundle: dict, bundle_path: str) -> str:
    bundle = _dict(bundle)
    meta = _dict(bundle.get("meta"))
    nodes = _dict(bundle.get("nodes"))
    cg_sum = _dict(_dict(_dict(bundle.get("call_graph")).get("summary")).get("by_language"))
    framework = _dict(bundle.get("framework"))
    fw_sum = _dict(framework.get("summary"))

    files_by_lang: dict[str, int] = {}
    test_files_by_lang: dict[str, int] = {}
    for nid, rec in nodes.items():
        lang = _node_language(nid, rec)
        if not lang:
            continue
        files_by_lang[lang] = files_by_lang.get(lang, 0) + 1
        if is_test_path(str(nid)):
            test_files_by_lang[lang] = test_files_by_lang.get(lang, 0) + 1

    degraded = []
    for d in meta.get("pipeline_degradations") or []:
        comp = str(_dict(d).get("component") or "")
        if comp.startswith("language_engine:"):
            degraded.append(comp.split(":", 1)[1])

    lines = ["PVIZ_START_HERE_BEGIN"]
    health = meta.get("analysis_health") or "unknown"
    deg = f"; degraded: {', '.join(sorted(degraded))}" if degraded else ""
    lines.append(f"Bundle: {bundle_path} (generated {meta.get('generated_at')}; analysis_health={health}{deg})")

    cov = []
    total_sites = unresolved_sites = 0
    for cg_lang, row in sorted(cg_sum.items(), key=lambda kv: (-_int(_dict(kv[1]).get("call_sites_total")), kv[0])):
        row = _dict(row)
        sites = _int(row.get("call_sites_total"))
        langs = _CG_LANG.get(cg_lang, (cg_lang,))
        nfiles = sum(files_by_lang.get(lang, 0) for lang in langs)
        if nfiles == 0:
            continue
        label = "/".join(langs)
        total_sites += sites
        unresolved_sites += _int(row.get("UNRESOLVED")) + _int(row.get("AMBIGUOUS"))
        plural = "s" if nfiles != 1 else ""
        if sites == 0:
            cov.append(f"{label} {nfiles} file{plural}, no call graph")
        else:
            resolved = _pct(_int(row.get("RESOLVED_INTERNAL")), sites)
            cov.append(f"{label} {nfiles} file{plural}, {resolved} of {sites} call sites resolved")
    lines.append("Coverage: " + ("; ".join(cov) if cov else "none"))

    by_fw = _dict(fw_sum.get("registrations_by_framework"))
    fw_parts = [f"{fw} {_int(_dict(c).get('EXACT'))} EXACT" for fw, c in sorted(by_fw.items())]
    detected_only = sorted(set(map(str, fw_sum.get("frameworks_detected") or [])) - set(by_fw))
    if fw_parts:
        fw_line = "Framework registrations: " + ", ".join(fw_parts)
        if detected_only:
            fw_line += f" (detected, no registrations: {', '.join(detected_only)})"
    else:
        fw_line = "Framework registrations: none"
    lines.append(fw_line)

    lines.append(f'Query, do not json.load the bundle: S="python3 {SLICER} {bundle_path}"; D=$(mktemp -d); '
                 "run $S <command> ... -o $D/q1 --quiet, then read $D/q1.json (new name per query)")
    lines.append("  callers/callees of a function: $S symbol-detail --symbol NAME --match suffix --no-include-neighbors")
    lines.append("  every call site incl. unresolved: $S call-diagnostics --symbol NAME --match suffix --status all")
    lines.append("  tests to run for a change: $S affected-tests --symbol 'path/file.py#NAME' --max-rows 40"
                 " (or --file path/file.py)")
    lines.append("  importers of a file: $S blast-radius --target path/file.py --direction incoming --depth 1")
    lines.append("  most-depended-on modules: $S hub-summary --top-n 10")
    if fw_parts:
        lines.append("  routes / DI: $S framework-inventory --kind endpoints (or services),"
                     " then $S framework-path --target 'GET /path'")
    pviz_first = "callers/callees, change impact, affected tests, importers/dependents, hubs/cycles"
    if fw_parts:
        pviz_first += ", routes/DI registrations"
    lines.append(f"PViz first for: {pviz_first}.")

    no_tests = sorted(lang for lang, n in files_by_lang.items() if n and not test_files_by_lang.get(lang))
    relation_kinds = {str(_dict(r).get("kind")) for r in (framework.get("relations") or [])}
    decl = _dict(fw_sum.get("declarations_by_kind"))
    src_only = "subprocess/helper invocation, env/config lookup, dynamic imports (__import__, importlib), "
    if "ORM_ACCESS" not in relation_kinds and not _int(decl.get("ORM_ENTITY")):
        src_only += "SQL/ORM table access, "
    src_only += "return values and runtime behaviour, algorithms and business rules"
    if no_tests:
        src_only += f", tests for {', '.join(no_tests)} code (none in the bundle)"
    lines.append(f"Read source directly for (PViz has no evidence): {src_only}.")
    lines.append("Statuses: RESOLVED_INTERNAL/EXACT = proven; AMBIGUOUS = candidates, not a fact; "
                 "UNRESOLVED = unknown, not absent; DYNAMIC = decided at run time (a function value or computed name); "
                 "MACRO = a repository macro expanded by the preprocessor (C/C++), not analyzed; "
                 "EXTERNAL = outside the repo.")
    lines.append("Completeness: COMPLETE / call_graph_complete / truncated=false mean nothing was cut, not that calls"
                 f" were resolved ({_pct(unresolved_sites, total_sites)} of call sites here are unresolved or"
                 ' ambiguous). If "<key>_truncated" is true, quote "<key>_total".')
    lines.append("Caveats (check source): no-callers/dead-code rows do not prove non-use (pytest fixtures,"
                 " __import__ targets); affected-tests misses function-local imports; production test_*.py files"
                 " may be classed as tests.")
    lines.append('Full reference (large, optional): the bundle\'s "guide" key.')
    lines.append("PVIZ_START_HERE_END")
    return "\n".join(lines) + "\n"
