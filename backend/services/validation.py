# SPDX-License-Identifier: AGPL-3.0-only
# services/validation.py
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Tuple, Optional, Set

from services.analysis_scope import LANGUAGE_EXTENSIONS, AnalysisScope


@dataclass
class ValidationResult:
    ok: bool
    reason: str
    details: Dict[str, Any] = field(default_factory=dict)


# A language is checked on its own once the scope holds at least this much of its code.
LANGUAGE_MIN_SLOC = 1_000

# Reasons starting with this prefix mean the bundle lacks code that was in scope.
OUTPUT_MISSING_PREFIX = "Analyzer output missing"


_BASE_CODE_EXTS: Tuple[str, ...] = (".py", ".java", ".ts", ".tsx", ".js", ".jsx", ".go", ".mjs", ".cjs", ".rs")

# Bundles name languages the analyzer's way in meta.languages ("typescript",
# "javascript", "kotlin", "ruby", ...) and label TS/JS nodes by extension ("ts", "tsx",
# "mjs", ...). The short tags ("ts", "python", ...) stay mapped as well.
_LANG_EXTS: Dict[str, Tuple[str, ...]] = {
    "python": (".py",),
    "ts": (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"),
    "go": (".go",),
    "java": (".java",),
    "rust": (".rs",),
    "typescript": (".ts", ".tsx", ".mts", ".cts"),
    "tsx": (".tsx",),
    "mts": (".mts",),
    "cts": (".cts",),
    "javascript": (".js", ".jsx", ".mjs", ".cjs"),
    "js": (".js",),
    "jsx": (".jsx",),
    "mjs": (".mjs",),
    "cjs": (".cjs",),
    "kotlin": (".kt", ".kts"),
    "ruby": (".rb",),
    "csharp": (".cs",),   # LANGUAGE-EXPANSION-01
    "php": (".php",),     # LANGUAGE-EXPANSION-01
    "cpp": (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"),   # 2026-12-02
    "swift": (".swift",),
    "scala": (".scala", ".sc"),
    "vue": (".vue",),
    "svelte": (".svelte",),
    "astro": (".astro",),
}
_CODE_EXTS: Tuple[str, ...] = _BASE_CODE_EXTS + (
    ".mts", ".cts", ".kt", ".kts", ".rb", ".vue", ".svelte", ".astro",
    ".cs", ".php",  # LANGUAGE-EXPANSION-01
    ".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx", ".swift", ".scala", ".sc",  # 2026-12-02
)
# Extension -> language, for bundles without meta.languages
_EXT_LANGS: Dict[str, str] = {
    ext: lang
    for lang in ("python", "go", "java", "rust", "kotlin", "ruby", "csharp", "php", "cpp", "swift", "scala", "vue",
                 "svelte", "astro")
    for ext in _LANG_EXTS[lang]
}
_EXT_LANGS.update({ext: "typescript" for ext in _LANG_EXTS["typescript"]})
_EXT_LANGS.update({ext: "javascript" for ext in _LANG_EXTS["javascript"]})


def _load_artifact_json(json_path: Path) -> Dict[str, Any]:
    if not json_path.exists():
        raise FileNotFoundError(f"Artifact JSON not found at {json_path}")
    text = json_path.read_text(encoding="utf-8")
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Artifact JSON is not valid JSON: {e}") from e


def _basic_shape_check(data: Dict[str, Any]) -> ValidationResult:
    """
    Very light structural check:
      - artifact must be an object
      - must contain 'nodes' and 'edges'
      - 'nodes' can be dict or list
      - 'edges' must be a list
    """
    if not isinstance(data, dict):
        return ValidationResult(ok=False, reason="Artifact root must be a JSON object")

    if "nodes" not in data:
        return ValidationResult(ok=False, reason="Missing top-level key 'nodes'")
    if "edges" not in data:
        return ValidationResult(ok=False, reason="Missing top-level key 'edges'")

    nodes = data["nodes"]
    edges = data["edges"]

    if not isinstance(nodes, (dict, list)):
        return ValidationResult(ok=False, reason="Field 'nodes' must be either an object or a list")

    if not isinstance(edges, list):
        return ValidationResult(ok=False, reason="Field 'edges' must be a list")

    return ValidationResult(ok=True, reason="basic shape OK")


def _iter_nodes(data_or_nodes: Dict[str, Any] | list[Any]) -> Iterable[dict]:
    nodes = data_or_nodes["nodes"] if isinstance(data_or_nodes, dict) and "nodes" in data_or_nodes else data_or_nodes
    if isinstance(nodes, dict):
        it = nodes.values()
    else:
        it = nodes
    for n in it:
        if isinstance(n, dict):
            yield n


def _infer_bundle_languages(data: Dict[str, Any]) -> Set[str]:
    """
    Prefer meta.languages if present; otherwise infer from node ids/paths by extension.
    """
    meta = data.get("meta")
    if isinstance(meta, dict):
        langs = meta.get("languages")
        if isinstance(langs, list) and all(isinstance(x, str) for x in langs):
            return {x.strip().lower() for x in langs if x.strip()}

    # Infer from node ids/paths
    exts: Set[str] = set()
    for n in _iter_nodes(data):
        # common keys where a path-like id shows up
        for k in ("id", "node_id", "path", "rel_posix", "file", "filename", "name"):
            v = n.get(k)
            if isinstance(v, str) and v.strip():
                suf = Path(v.strip()).suffix.lower()
                if suf:
                    exts.add(suf)
                break

    return {_EXT_LANGS[e] for e in exts if e in _EXT_LANGS}


def _allowed_exts_for_languages(langs: Set[str]) -> Set[str]:
    out: Set[str] = set()
    for l in langs:
        exts = _LANG_EXTS.get(l)
        if exts:
            out |= set(exts)
    # If we can't map, fall back to all code
    return out or set(_CODE_EXTS)


def _metrics_from_folder_index(
    folder_index: Dict[str, Any],
    *,
    allowed_exts: Optional[Set[str]] = None,
) -> Tuple[int, int]:
    """
    Derive file_count and SLOC from folder_index.json.

    Notes:
      - Filters to code extensions via _CODE_EXTS (or allowed_exts if provided).
      - Uses ONLY 'sloc' (does not fall back to 'loc' for folder_index).
      - Skips entries explicitly marked ineligible or skipped.
    """
    files = folder_index.get("files", {})
    if isinstance(files, dict):
        iterable = files.values()
    elif isinstance(files, list):
        iterable = files
    else:
        iterable = []

    file_count = 0
    sloc_total = 0

    path_keys = (
        "rel_posix",
        "path",
        "id",
        "node_id",
        "file",
        "filename",
        "name",
        "rel",
    )

    allow = allowed_exts if allowed_exts is not None else set(_CODE_EXTS)

    for f in iterable:
        if not isinstance(f, dict):
            continue

        # Respect explicit eligibility flags if present
        if f.get("eligible") is False:
            continue

        # Respect parse_status where present
        ps = f.get("parse_status")
        if isinstance(ps, str) and ps.strip().lower() == "skipped":
            continue

        p = ""
        for k in path_keys:
            v = f.get(k)
            if isinstance(v, str) and v.strip():
                p = v.strip()
                break

        if not p:
            facts = f.get("facts")
            if isinstance(facts, dict):
                if facts.get("eligible") is False:
                    continue
                fps = facts.get("parse_status")
                if isinstance(fps, str) and fps.strip().lower() == "skipped":
                    continue
                for k in ("rel_posix", "path", "id", "node_id", "file", "name"):
                    v = facts.get(k)
                    if isinstance(v, str) and v.strip():
                        p = v.strip()
                        break

        p = str(p or "")
        suf = Path(p).suffix.lower() if p else ""
        if suf not in allow:
            continue

        file_count += 1

        sloc = f.get("sloc", 0)
        try:
            if sloc is not None:
                sloc_total += int(sloc)
        except (TypeError, ValueError):
            pass

    return file_count, sloc_total


def _metrics_from_json(
    data: Dict[str, Any],
    *,
    allowed_exts: Optional[Set[str]] = None,
) -> Tuple[int, int]:
    """
    Derive file_count and total_sloc from artifact JSON nodes.

    Important:
      - If allowed_exts is provided, nodes are filtered by path-like extension before counting.
      - This function may fall back to 'loc' when 'sloc' is missing, but only for nodes that
        pass the extension filter (if provided).
    """
    file_count = 0
    sloc_total = 0

    used_sloc = 0
    used_loc_fallback = 0
    missing_both = 0
    bad_value = 0
    filtered_out = 0

    path_keys = ("rel_posix", "path", "id", "node_id", "file", "filename", "name")

    for n in _iter_nodes(data):
        # Optional extension filter
        if allowed_exts is not None:
            p = ""
            for k in path_keys:
                v = n.get(k)
                if isinstance(v, str) and v.strip():
                    p = v.strip()
                    break
            suf = Path(p).suffix.lower() if p else ""
            if suf not in allowed_exts:
                filtered_out += 1
                continue

        file_count += 1

        if "sloc" in n:
            val = n.get("sloc")
            used_sloc += 1
        elif "loc" in n:
            val = n.get("loc")
            used_loc_fallback += 1
        else:
            missing_both += 1
            continue

        try:
            if val is not None:
                sloc_total += int(val)
        except (TypeError, ValueError):
            bad_value += 1
            continue

    print(
        "[VALIDATION] _metrics_from_json used | "
        f"files={file_count}, sloc_sum={sloc_total}, "
        f"sloc_fields={used_sloc}, "
        f"loc_fallbacks={used_loc_fallback}, "
        f"missing={missing_both}, "
        f"bad_values={bad_value}, "
        f"filtered_out={filtered_out}"
    )

    return file_count, sloc_total


def _find_discovery_manifest(root: Path) -> Optional[Path]:
    """
    Try common manifest names (new + legacy).
    """
    candidates = (
        root / "discovery_manifest@v1.json",
        root / "discovery_manifest.json",
        root / "discovery_manifest@v1",  # in case someone writes without .json
        root / "discovery_manifest",
    )
    for p in candidates:
        if p.exists() and p.is_file():
            return p
    return None

def validate_artifact(
    *,
    json_path: str,
    expected_file_count: int,
    expected_sloc: int,
    artifacts_root: str | Path | None = None,
    file_count_tolerance_ratio: float = 0.50,
    sloc_tolerance_ratio: float = 0.50,
    scope: Optional[AnalysisScope] = None,
    language_min_sloc: int = LANGUAGE_MIN_SLOC,
    bundle_data: Optional[Dict[str, Any]] = None,
) -> ValidationResult:
    """
    Validate a PViz output bundle against shallow-scan metrics.

    `bundle_data`: the bundle at `json_path`, already parsed by the caller (the worker parses the
    standard bundle once for validation, job-id injection and recompression); it is read, not
    modified. Without it the bundle is loaded from `json_path`, as before.

    With `scope` (services.analysis_scope, measured on the clone), the bundle is compared
    with the analysis scope instead of the whole-repository pre-scan figures
    (expected_file_count / expected_sloc are then not used); see _validate_against_scope.

    Updated for the new export behavior:
      - Bundler now stamps compact SLOC into bundle.meta:
          meta["sloc_code"], meta["sloc_code_files"], meta["sloc_source"], ...
        and no longer requires persisting folder_index.json.
      - Therefore, SLOC validation prefers bundle.meta.sloc_code first.
      - We NEVER treat NodeFacts 'loc' as 'sloc' (previous inflation bug). NodeFacts is not
        a valid SLOC fallback unless it explicitly provides 'sloc' fields (rare).
      - File-count validation still prefers canonical folder_index.json if it exists,
        but falls back to nodefacts.json / bundle nodes when it doesn't.

    Also retained:
      - If discovery_manifest exists, recompute expected metrics scoped to bundle languages.
      - Basic bundle structural validation.

    Language tags are the analyzer's (meta.languages: typescript, javascript,
    kotlin, ruby, vue, svelte, astro, ...).
    """
    artifact = Path(json_path)

    # 1) Load bundle.json for basic structure + language inference
    if bundle_data is not None:
        data = bundle_data
    else:
        try:
            data = _load_artifact_json(artifact)
        except Exception as e:
            return ValidationResult(ok=False, reason=str(e))

    shape = _basic_shape_check(data)
    if not shape.ok:
        return shape

    if scope is not None:
        return _validate_against_scope(
            data,
            scope,
            file_count_tolerance_ratio=file_count_tolerance_ratio,
            sloc_tolerance_ratio=sloc_tolerance_ratio,
            language_min_sloc=language_min_sloc,
        )

    root = Path(artifacts_root) if artifacts_root is not None else artifact.parent

    # 2) Determine bundle languages and allowed extensions for scoped validation
    bundle_langs = _infer_bundle_languages(data)
    allowed_exts = _allowed_exts_for_languages(bundle_langs)

    # 3) If we have a discovery manifest, recompute expected_* in a scope-aware way
    dm_p = _find_discovery_manifest(root)
    if dm_p is not None:
        try:
            dm = _load_artifact_json(dm_p)
            scoped_files, scoped_sloc = _metrics_from_folder_index(dm, allowed_exts=allowed_exts)

            if scoped_files > 0:
                expected_file_count = scoped_files
            if scoped_sloc > 0:
                expected_sloc = scoped_sloc

            print(
                "[VALIDATION] discovery_manifest scoped expectations | "
                f"langs={sorted(bundle_langs) if bundle_langs else ['<infer-failed>']}, "
                f"expected_files={expected_file_count}, expected_sloc={expected_sloc}"
            )
        except Exception as e:
            print(f"[VALIDATION] discovery_manifest ignored (load/parse failed): {e!r}")

    # 4) Compute json-side metrics (prefer canonical artifacts / bundle meta)
    json_file_count = 0
    json_sloc_total = 0

    fi_p = root / "folder_index.json"
    nf_p = root / "nodefacts.json"

    # --- FILE COUNT: prefer folder_index.json if present ---
    if fi_p.exists():
        try:
            fi = _load_artifact_json(fi_p)
            json_file_count, _ = _metrics_from_folder_index(fi, allowed_exts=allowed_exts)
        except Exception:
            json_file_count = 0

    # Fallback: nodefacts.json (counts nodes filtered by allowed_exts)
    if json_file_count == 0 and nf_p.exists():
        try:
            nf = _load_artifact_json(nf_p)
            json_file_count, _ = _metrics_from_json(nf, allowed_exts=allowed_exts)
        except Exception:
            pass

    # Fallback: embedded folder_index (if you ever opt-in), else bundle nodes
    if json_file_count == 0:
        folder_index = data.get("folder_index") or data.get("folders")
        if isinstance(folder_index, dict):
            json_file_count, _ = _metrics_from_folder_index(folder_index, allowed_exts=allowed_exts)
        else:
            json_file_count, _ = _metrics_from_json(data, allowed_exts=allowed_exts)

    # --- SLOC: prefer bundle.meta.sloc_code (NEW canonical) ---
    meta = data.get("meta")
    if isinstance(meta, dict):
        v = meta.get("sloc_code")
        if v is not None:
            try:
                json_sloc_total = int(v)
            except (TypeError, ValueError):
                json_sloc_total = 0

    # Optional: if folder_index.json exists (some pipelines may still persist it), it can override
    # but only if it yields a non-trivial value.
    if json_sloc_total == 0 and fi_p.exists():
        try:
            fi = _load_artifact_json(fi_p)
            _, json_sloc_total = _metrics_from_folder_index(fi, allowed_exts=allowed_exts)
        except Exception:
            json_sloc_total = 0

    # Optional: embedded folder_index in bundle (only if you opted-in to include it)
    if json_sloc_total == 0:
        folder_index = data.get("folder_index") or data.get("folders")
        if isinstance(folder_index, dict):
            _, json_sloc_total = _metrics_from_folder_index(folder_index, allowed_exts=allowed_exts)

    # IMPORTANT: Do NOT fall back to NodeFacts 'loc' for SLOC.
    # If you ever add explicit sloc fields to nodes, you can extend _metrics_from_json
    # with a sloc_only=True mode and use it here. For now, we skip if unavailable.

    print(
        "[VALIDATION] json-side metrics | "
        f"files={json_file_count}, sloc={json_sloc_total}, "
        f"sloc_source={(meta.get('sloc_source') if isinstance(meta, dict) else None)!r}"
    )

    # 5) Compare file counts
    # If json_file_count is 0, treat it as "uncomputable" (common in Go package-mode or when
    # folder_index isn't persisted). Do not hard-fail on an uncomputable metric.
    if expected_file_count > 0:
        if json_file_count == 0:
            print(
                "[VALIDATION] File count check skipped | "
                "reason='json_file_count unavailable/uncomputable'"
            )
        else:
            diff = abs(json_file_count - expected_file_count)
            ratio = diff / float(expected_file_count)
            if ratio > file_count_tolerance_ratio:
                return ValidationResult(
                    ok=False,
                    reason=(
                        "File count mismatch between shallow scan and bundle metrics: "
                        f"shallow={expected_file_count}, bundle={json_file_count}, "
                        f"ratio={ratio:.3f} > {file_count_tolerance_ratio:.3f}"
                    ),
                )
            
    # 6) Compare SLOC totals (code-only via allowed_exts)
    # If json_sloc_total is unavailable, skip SLOC validation (don't fail on an uncomputable metric).
    if expected_sloc > 0 and json_sloc_total > 0:
        diff = abs(json_sloc_total - expected_sloc)
        ratio = diff / float(expected_sloc)
        if ratio > sloc_tolerance_ratio:
            return ValidationResult(
                ok=False,
                reason=(
                    "SLOC mismatch between shallow scan and JSON: "
                    f"shallow={expected_sloc}, json={json_sloc_total}, "
                    f"ratio={ratio:.3f} > {sloc_tolerance_ratio:.3f}"
                ),
            )
    elif expected_sloc > 0 and json_sloc_total == 0:
        print(
            "[VALIDATION] SLOC check skipped | "
            "reason='bundle meta sloc_code missing and no folder index available'"
        )

    return ValidationResult(
        ok=True,
        reason=(
            "artifact validation passed: "
            f"shallow_files={expected_file_count}, json_files={json_file_count}, "
            f"shallow_sloc={expected_sloc}, json_sloc={json_sloc_total}"
        ),
    )

def _meta_int(meta: Dict[str, Any], key: str) -> Optional[int]:
    try:
        v = meta.get(key)
        return None if v is None else int(v)
    except (TypeError, ValueError) as _exc:
        swallowed("services/validation:_meta_int", _exc)
        return None


def _validate_against_scope(
    data: Dict[str, Any],
    scope: AnalysisScope,
    *,
    file_count_tolerance_ratio: float,
    sloc_tolerance_ratio: float,
    language_min_sloc: int,
) -> ValidationResult:
    """
    Compare the analyzer's own metrics (meta.sloc_code, meta.metrics_code_files,
    meta.sloc_by_ext_code: per-file counts from the merged folder index, for every
    language) with the analysis scope. The scope and the bundle count the same files, each
    with its own SLOC counter; the tolerances are unchanged.

    Checks, in order:
      1. meta.sloc_code is present and non-zero when the scope holds code;
      2. every language with at least `language_min_sloc` scoped SLOC is present in the
         bundle with no more than `sloc_tolerance_ratio` of it missing. This catches the
         loss of one language's output, which the totals can hide in a mixed repository;
      3. file count, then total SLOC, within their tolerances (both directions).
    """
    meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
    json_sloc = _meta_int(meta, "sloc_code")
    json_files = _meta_int(meta, "metrics_code_files")
    by_ext = meta.get("sloc_by_ext_code") if isinstance(meta.get("sloc_by_ext_code"), dict) else {}
    json_by_lang: Dict[str, int] = {}
    for lang, exts in LANGUAGE_EXTENSIONS.items():
        n = 0
        for e in exts:
            try:
                n += int(by_ext.get(e) or 0)
            except (TypeError, ValueError) as _exc:
                swallowed("services/validation:_validate_against_scope", _exc)
                pass
        if n:
            json_by_lang[lang] = n

    details: Dict[str, Any] = {
        "basis": "analysis_scope",
        "prescan_files": scope.prescan_files,
        "prescan_sloc": scope.prescan_sloc,
        "excluded": scope.excluded,
        "scoped_files": scope.files,
        "scoped_sloc": scope.sloc,
        "scoped_sloc_by_language": scope.sloc_by_language,
        "json_files": json_files,
        "json_sloc": json_sloc,
        "json_sloc_by_language": json_by_lang,
    }
    print("[VALIDATION] scope reconciliation | " + json.dumps(details, sort_keys=True))

    def fail(reason: str) -> ValidationResult:
        return ValidationResult(ok=False, reason=reason, details=details)

    if scope.sloc > 0 and not json_sloc:
        return fail(
            f"{OUTPUT_MISSING_PREFIX}: bundle meta.sloc_code={json_sloc!r} "
            f"but the analysis scope holds {scope.sloc} SLOC in {scope.files} files"
        )

    for lang, expected in sorted(scope.sloc_by_language.items()):
        if expected < language_min_sloc:
            continue
        got = json_by_lang.get(lang, 0)
        deficit = (expected - got) / float(expected)
        if deficit > sloc_tolerance_ratio:
            return fail(
                f"{OUTPUT_MISSING_PREFIX} for {lang}: scoped_sloc={expected}, json_sloc={got}, "
                f"deficit={deficit:.3f} > {sloc_tolerance_ratio:.3f}"
            )

    if scope.files > 0 and json_files:
        ratio = abs(json_files - scope.files) / float(scope.files)
        if ratio > file_count_tolerance_ratio:
            return fail(
                "File count mismatch between analysis scope and bundle metrics: "
                f"scoped={scope.files}, bundle={json_files}, "
                f"ratio={ratio:.3f} > {file_count_tolerance_ratio:.3f}"
            )

    if scope.sloc > 0:
        ratio = abs(json_sloc - scope.sloc) / float(scope.sloc)
        if ratio > sloc_tolerance_ratio:
            return fail(
                "SLOC mismatch between analysis scope and JSON: "
                f"scoped={scope.sloc}, json={json_sloc}, "
                f"ratio={ratio:.3f} > {sloc_tolerance_ratio:.3f}"
            )

    details["completeness"] = assess_completeness(meta, scope, language_min_sloc=language_min_sloc)
    excluded = ", ".join(f"{k}={v['files']} files/{v['sloc']} sloc" for k, v in sorted(scope.excluded.items()))
    return ValidationResult(
        ok=True,
        reason=(
            "artifact validation passed (analysis scope): "
            f"prescan_files={scope.prescan_files}, prescan_sloc={scope.prescan_sloc}, "
            f"excluded=[{excluded}], "
            f"scoped_files={scope.files}, json_files={json_files}, "
            f"scoped_sloc={scope.sloc}, json_sloc={json_sloc}"
        ),
        details=details,
    )


# --- analysis completeness (PVIZ-RELAUNCH-013) ---------------------------------------
#
# The SLOC reconciliation above catches the loss of most of a language. The engine also
# states what it could not do (meta.analysis_health, meta.pipeline_degradations and, from
# engine patch 0009, the run-time fidelity and file coverage of every language). A job
# must not be reported as complete when that statement says a material part is missing:
#   incomplete  a language with >= language_min_sloc in scope is unavailable this run, or
#               more than MAX_FAILED_FILE_RATIO of its files could not be analyzed, or a
#               high-severity degradation outside the languages -> the job fails;
#   partial     anything else the engine reports as degraded -> the job completes with a
#               warning that names what is missing;
#   complete    analysis_health == "complete".

MAX_FAILED_FILE_RATIO = float(os.getenv("PVIZ_ANALYSIS_MAX_FAILED_FILE_RATIO", "0.02") or 0.02)

# meta.language_analysis names -> analysis_scope buckets
_SCOPE_LANGUAGE = {"typescript": "typescript/javascript", "javascript": "typescript/javascript"}


def assess_completeness(meta: Dict[str, Any], scope: AnalysisScope, *, language_min_sloc: int = LANGUAGE_MIN_SLOC,
                        max_failed_ratio: Optional[float] = None) -> Dict[str, Any]:
    ratio_limit = MAX_FAILED_FILE_RATIO if max_failed_ratio is None else max_failed_ratio
    health = str(meta.get("analysis_health") or "unknown")
    problems: list = []
    notes: list = []   # PSQ01: what a complete analysis still discloses (files read with syntax recovery)
    noted: set = set()
    material = False
    for entry in meta.get("language_analysis") or []:
        if not isinstance(entry, dict):
            continue
        lang = str(entry.get("language") or "")
        in_scope = int(scope.sloc_by_language.get(_SCOPE_LANGUAGE.get(lang, lang), 0) or 0)
        fidelity = str(entry.get("fidelity") or "")
        cov = entry.get("coverage") if isinstance(entry.get("coverage"), dict) else {}
        requested = int(cov.get("files_requested") or 0)
        failed = int(cov.get("files_failed") or 0)
        if fidelity == "full" and not failed and int(cov.get("files_with_warnings") or 0) and requested:
            # PSQ01 (engine patch 0024 state 2): every file analyzed at full fidelity, some only with the
            # parser's syntax-error recovery. Not partial, but a complete result must not hide it. TypeScript
            # and JavaScript share one bucket (and one coverage): noted once, as the scope language.
            label = _SCOPE_LANGUAGE.get(lang, lang)
            if label not in noted:
                noted.add(label)
                notes.append(f"{label}: {int(cov.get('files_with_warnings') or 0)} of {requested} files "
                             f"read with syntax recovery")
        if fidelity == "unavailable":
            problems.append(f"{lang}: not analyzed")
            material = material or in_scope >= language_min_sloc
        elif fidelity == "reduced" or failed:
            share = failed / float(requested) if requested else 0.0
            warned = int(cov.get("files_with_warnings") or 0)
            runtime = entry.get("runtime") if isinstance(entry.get("runtime"), dict) else {}
            if requested and not failed and warned and "PartialExtraction" in str(runtime.get("reason") or ""):
                # EL02 Gate B (engine patch 0024): every file analyzed, some without part of their structure
                problems.append(f"{lang}: {warned} of {requested} files analyzed partially")
            elif requested:
                problems.append(f"{lang}: {failed} of {requested} files not analyzed")
            else:
                problems.append(f"{lang}: reduced fidelity")
            material = material or (in_scope >= language_min_sloc and share > ratio_limit)
    for rec in meta.get("pipeline_degradations") or []:
        if not isinstance(rec, dict):
            continue
        comp = str(rec.get("component") or "")
        if comp.endswith("_bucket") or comp.endswith("_coverage") or comp.startswith("language_engine:"):
            continue                                    # judged per language above
        problems.append(f"{comp}: {str(rec.get('reason') or '')[:120]}")
        material = material or str(rec.get("severity")) == "high"
    if material:
        verdict = "incomplete"
    elif problems or health not in ("complete", "unknown"):
        verdict = "partial"
    else:
        verdict = "complete"
    return {"verdict": verdict, "analysis_health": health, "problems": problems[:10],
            "notes": notes[:10], "max_failed_file_ratio": ratio_limit}
