# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Tuple

from analyzer.language_registry import EXTENSION_TO_CANONICAL as EXT_TO_LANG

# Note: an earlier, independently-maintained version of this table also
# listed ".mts"/".cts" -> "typescript". Those two extensions were never
# recognized by discovery (analyzer/discovery_manifest.py) or by the parser
# dispatcher (core/build_pipeline/buckets.py), so a .mts/.cts file could
# never reach this per-language folder_index in the first place; the extra
# entries were dead weight. Removed as part of the PVIZ-016 canonical
# registry unification rather than carried forward as unreachable config.

_CODE_EXTS = set(EXT_TO_LANG)


@dataclass(frozen=True)
class LanguageSpec:
    lang: str
    key: str
    fallback_dir: str
    nodefacts_candidates: Tuple[str, ...]
    edges_candidates: Tuple[str, ...]
    folder_index_candidates: Tuple[str, ...]
    reachable_candidates: Tuple[str, ...] = ("reachable.json",)


LANGUAGE_SPECS: Tuple[LanguageSpec, ...] = (
    LanguageSpec(
        lang="python",
        key="py",
        fallback_dir="analyzers/python",
        nodefacts_candidates=("nodefacts.json",),
        edges_candidates=("edges.json", "classic/edges/full.json"),
        folder_index_candidates=("folder_index.json",),
    ),
    LanguageSpec(
        lang="ts",
        key="ts",
        fallback_dir="analyzers/ts",
        nodefacts_candidates=("nodefacts.json",),
        edges_candidates=("edges.json",),
        folder_index_candidates=("folder_index.json",),
    ),
    LanguageSpec(
        lang="go",
        key="go",
        fallback_dir="analyzers/go",
        nodefacts_candidates=("nodefacts.json",),
        edges_candidates=("edges_go.json", "edges.json"),
        folder_index_candidates=("folder_index_go.json", "folder_index.json"),
    ),
    LanguageSpec(
        lang="java",
        key="java",
        fallback_dir="analyzers/java",
        nodefacts_candidates=("nodefacts.json",),
        edges_candidates=("edges_java.json", "edges.json"),
        folder_index_candidates=("folder_index_java.json", "folder_index.json"),
    ),
    LanguageSpec(
        lang="kotlin",
        key="kotlin",
        fallback_dir="analyzers/kotlin",
        nodefacts_candidates=("nodefacts.json",),
        edges_candidates=("edges_kotlin.json", "edges.json"),
        folder_index_candidates=("folder_index_kotlin.json", "folder_index.json"),
    ),
    LanguageSpec(
        lang="rust",
        key="rust",
        fallback_dir="analyzers/rust",
        nodefacts_candidates=("nodefacts.json",),
        edges_candidates=("edges_rust.json", "edges.json"),
        folder_index_candidates=("folder_index_rust.json", "folder_index.json"),
    ),
    LanguageSpec(
        lang="ruby",
        key="ruby",
        fallback_dir="analyzers/ruby",
        nodefacts_candidates=("nodefacts.json",),
        # ruby_run.py writes edges_name = "edges.json" (not a language-prefixed name)
        edges_candidates=("edges.json",),
        folder_index_candidates=("folder_index_ruby.json", "folder_index.json"),
    ),
)