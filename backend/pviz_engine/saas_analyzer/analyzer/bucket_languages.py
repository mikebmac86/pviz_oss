# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/bucket_languages.py
"""
Registered bucket languages (fork patch 0042, LANGUAGE-EXPANSION-01).

The bucket analyzer (core/build_pipeline/buckets.py::run_bucket_analyzers_default) runs one
analyzer per language family and each writes one *artifact set* under
<artifacts>/analyzers/<bucket>/:

    nodefacts.json                     per-file nodes          (merged by core/artifact_sets_merge)
    edges.json                         file-level edges        (merged by core/artifact_sets_merge)
    folder_index_<bucket>.json         per-file index          (merged folder index, metrics)
    call_graph_<bucket>.json           call sites              (bundle call_graph, code quality)
    method_ownership_<bucket>.json     method owners           (method_symbols, code quality)
    framework_facts_<bucket>.json      framework facts         (bundle framework section)

The seven original languages are wired into each consumer by hand (named arguments, fixed
lists). A language registered HERE is wired into every one of those consumers by the
registry instead: one entry plus its analyzer package is the whole integration. Consumers
only add a registered language's keys when its bucket actually ran (had input files), so a
run without such files is byte-identical to a run before the language existed.

Contract for `runner` (module:function), called exactly like the existing buckets:

    run(*, scan_root: Path, artifact_dir: Path, files: List[Path], cfg: Any) -> Dict
        returns {"meta": {...}}; meta["error"] (str) = the bucket did not complete
        trustworthily (-> BUCKET_HARD_FAILURE); meta["coverage"] (dict, files_requested /
        files_failed / files_with_warnings / ...) = per-language coverage (-> partial).

Contract for `probe` (module:function): () -> core.language_engine_status.EngineStatus.

This module is a dependency-free leaf (stdlib + language_registry only).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Optional, Tuple


@dataclass(frozen=True)
class BucketLanguage:
    canonical: str            # language_registry canonical name ("csharp")
    family: str               # language_registry family code (discovery "lang")
    bucket: str               # bucket key: artifacts/analyzers/<bucket>/, meta keys <bucket>_ok/_files/_out
    runner: str               # "module:function" (see module docstring)
    probe: str                # "module:function" -> EngineStatus
    helper: Optional[str] = None   # trusted helper key (analyzer.helper_resolution), if any

    @property
    def folder_index_name(self) -> str:
        return f"folder_index_{self.bucket}.json"

    @property
    def call_graph_name(self) -> str:
        return f"call_graph_{self.bucket}.json"

    @property
    def method_ownership_name(self) -> str:
        return f"method_ownership_{self.bucket}.json"

    @property
    def framework_facts_name(self) -> str:
        return f"framework_facts_{self.bucket}.json"

    @property
    def artifact_dir(self) -> str:
        return f"analyzers/{self.bucket}"


# One entry per registered language, in a fixed order (fork patches append to it).
REGISTERED: Tuple[BucketLanguage, ...] = (
    BucketLanguage(  # fork patch 0047
        canonical="csharp", family="csharp", bucket="csharp",
        runner="analyzer.csharp.csharp_run:analyze_files_csharp",
        probe="analyzer.csharp.csharp_run:probe",
        helper="pviz-csharp-extract",
    ),
    BucketLanguage(  # fork patch 0050
        canonical="php", family="php", bucket="php",
        runner="analyzer.php.php_run:analyze_files_php",
        probe="analyzer.php.php_run:probe",
        helper="pviz-php-extract",
    ),
    # 2026-12-02: tree-sitter structural languages (no helper process)
    BucketLanguage(
        canonical="cpp", family="cpp", bucket="cpp",
        runner="analyzer.treesitter_structural.run:analyze_files_cpp",
        probe="analyzer.treesitter_structural.run:probe_cpp",
    ),
    BucketLanguage(
        canonical="swift", family="swift", bucket="swift",
        runner="analyzer.treesitter_structural.run:analyze_files_swift",
        probe="analyzer.treesitter_structural.run:probe_swift",
    ),
    BucketLanguage(
        canonical="scala", family="scala", bucket="scala",
        runner="analyzer.treesitter_structural.run:analyze_files_scala",
        probe="analyzer.treesitter_structural.run:probe_scala",
    ),
)


def registered() -> Tuple[BucketLanguage, ...]:
    return REGISTERED


def by_family() -> Dict[str, BucketLanguage]:
    return {b.family: b for b in REGISTERED}


def by_bucket() -> Dict[str, BucketLanguage]:
    return {b.bucket: b for b in REGISTERED}


def by_canonical() -> Dict[str, BucketLanguage]:
    return {b.canonical: b for b in REGISTERED}


def resolve(target: str):
    """'module:function' -> the callable (imported on use, so the registry stays a leaf)."""
    import importlib

    mod, _, fn = target.partition(":")
    return getattr(importlib.import_module(mod), fn)
