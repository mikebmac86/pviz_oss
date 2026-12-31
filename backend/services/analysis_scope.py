# SPDX-License-Identifier: AGPL-3.0-only
# services/analysis_scope.py
"""
The analysis scope of a cloned repository: the code the analyzer is expected to cover.

The artifact validator (services.validation) compares the analyzer's own metrics (bundle
meta) with an independent measurement of the same scope. That measurement is the API
pre-scan (services.repo_scan: the file discovery and SLOC counter that set jobs.pre_sloc)
minus the sources the engine leaves out by its own configuration
(`AnalyzerEngine.scope_exclusions`, applied with the engine's own predicates):

  * java_test_sources: only when a run leaves Java tests out (JavaAnalyzerCfg.include_tests=False).
    The Java bucket then skips src/test/java, *Test.java, ... and the pre-scan, which measures
    the whole repository, counts them. Until fork patch 0097 that was the default; the engine now
    analyzes Java tests by default, declares no exclusion, and the scope equals the pre-scan.

With tests left out, jobs.pre_sloc is not the expected analyzer output. For a Java repository
with large test trees (kafka @ 7596c4b: 60 % of the pre-scan SLOC are Java test sources),
comparing the two made a complete analysis look like a 60 % loss (PVIZ-RELAUNCH-006 WP-A);
the exclusion mechanism remains for that configuration.

Nothing here changes what the analyzer covers; it only states it.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Optional, Tuple

from services.repo_scan import SUPPORTED_EXTENSIONS, _count_sloc_parallel_cached, _discover_all_code_files

# Analyzer languages by file extension. Covers repo_scan.SUPPORTED_EXTENSIONS exactly; the
# bundle reports SLOC per extension (meta.sloc_by_ext_code), summed with the same groups.
LANGUAGE_EXTENSIONS: Dict[str, Tuple[str, ...]] = {
    "python": (".py",),
    "go": (".go",),
    "java": (".java",),
    "rust": (".rs",),
    "kotlin": (".kt", ".kts"),
    "ruby": (".rb", ".rake", ".ru", ".gemspec"),
    "csharp": (".cs",),      # LANGUAGE-EXPANSION-01
    "php": (".php",),        # LANGUAGE-EXPANSION-01
    "cpp": (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"),   # 2026-12-02: tree-sitter structural languages
    "swift": (".swift",),
    "scala": (".scala", ".sc"),
    "typescript/javascript": (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs"),
}
EXTENSION_LANGUAGE: Dict[str, str] = {e: lang for lang, exts in LANGUAGE_EXTENSIONS.items() for e in exts}
assert set(EXTENSION_LANGUAGE) == set(SUPPORTED_EXTENSIONS), "LANGUAGE_EXTENSIONS out of sync with repo_scan"


@dataclass(frozen=True)
class ScopeExclusion:
    """Sources the engine leaves out of the analysis. `excludes(file, scan_root)` is the
    engine's own predicate for them."""
    reason: str
    extensions: frozenset
    excludes: Callable[[Path, Path], bool]


@dataclass
class AnalysisScope:
    prescan_files: int
    prescan_sloc: int
    files: int
    sloc: int
    files_by_language: Dict[str, int] = field(default_factory=dict)
    sloc_by_language: Dict[str, int] = field(default_factory=dict)
    # reason -> {"files": n, "sloc": n}
    excluded: Dict[str, Dict[str, int]] = field(default_factory=dict)

    def as_dict(self) -> Dict[str, Any]:
        return asdict(self)


def measure_analysis_scope(
    scan_root: str | Path,
    exclusions: Iterable[ScopeExclusion] = (),
    *,
    sloc_by_file: Optional[Dict[Path, int]] = None,
) -> AnalysisScope:
    """Measure the clone at scan_root with the pre-scan rules, then remove `exclusions`.
    `sloc_by_file` (pre-counted SLOC per eligible file) skips the counting step."""
    root = Path(scan_root).resolve()
    eligible, _other = _discover_all_code_files(root)
    sloc = sloc_by_file if sloc_by_file is not None else _count_sloc_parallel_cached(eligible)
    rules = tuple(exclusions)

    scope = AnalysisScope(prescan_files=0, prescan_sloc=0, files=0, sloc=0)
    for path in eligible:
        ext = path.suffix.lower()
        n = int(sloc.get(path, 0))
        scope.prescan_files += 1
        scope.prescan_sloc += n
        rule = next((r for r in rules if ext in r.extensions and r.excludes(path, root)), None)
        if rule is not None:
            ex = scope.excluded.setdefault(rule.reason, {"files": 0, "sloc": 0})
            ex["files"] += 1
            ex["sloc"] += n
            continue
        lang = EXTENSION_LANGUAGE[ext]
        scope.files += 1
        scope.sloc += n
        scope.files_by_language[lang] = scope.files_by_language.get(lang, 0) + 1
        scope.sloc_by_language[lang] = scope.sloc_by_language.get(lang, 0) + n
    return scope
