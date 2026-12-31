# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/language_registry.py
"""
Canonical language-classification contract (PVIZ-016).

Single source of truth for "what extension belongs to which language" across
every production consumer: discovery (analyzer/discovery_manifest.py), parser
dispatch (core/build_pipeline/buckets.py), bundle/export normalization
(i_o/export_llm_json/builders_discovery.py), per-language metrics filtering
(core/artifact_sets_merge/config.py), and the language-engine-status/
language_analysis contract (core/language_engine_status.py).

This module is intentionally a dependency-free leaf: stdlib only, no imports
from `core`, `i_o`, or any other `analyzer.*` submodule, so every consumer
(including ones that currently sit upstream of `core`) can import it without
risking an import cycle.

Scope: the 8 language *engines* this analyzer actually runs a dedicated
pipeline for. Non-code classifications used only by discovery's broad file
typing (json/yaml/markdown/html/css/csharp/cpp/php/swift/sql/toml/"other")
are NOT part of this contract and remain local to discovery_manifest.py,
since no other consumer branches on them.

Two vocabularies are preserved on purpose (see LANGUAGE_CLASSIFICATION_
CONTRACT.md for the full rationale):
  - `family`: short historical code used by discovery/buckets ("ts", "js",
    "python", "go", "java", "kotlin", "rust", "ruby"). TypeScript and
    JavaScript are distinct families even though they share a parser family.
  - `canonical`: full language name used by language_engine_status /
    language_analysis / metrics ("typescript", "javascript", "python", ...).
Both are derived from one registry below so they can never drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, FrozenSet, Optional, Tuple


@dataclass(frozen=True)
class LanguageSpec:
    canonical: str
    family: str
    parser_family: str
    extensions: Tuple[str, ...]
    aliases: Tuple[str, ...] = field(default_factory=tuple)
    # Extensions that are source-like for this language but are not plain
    # executable/primary source (e.g. .pyi stubs, .kts scripts). Still
    # classified under the same language/family; carried for consumers that
    # need to distinguish "primary" vs "secondary" source files.
    secondary_extensions: Tuple[str, ...] = field(default_factory=tuple)
    # PVIZ-054 (PASS-47): line/block comment syntax shared by every extension
    # of this language. Consumed by analyzer/duplicate_code.py comment
    # stripping; one of COMMENT_STYLES.
    comment_style: str = "c_family"


REGISTRY: Tuple[LanguageSpec, ...] = (
    LanguageSpec(
        canonical="python",
        family="python",
        parser_family="python",
        extensions=(".py", ".pyi"),
        aliases=("py", "python3"),
        secondary_extensions=(".pyi",),
        comment_style="hash",
    ),
    LanguageSpec(
        canonical="typescript",
        family="ts",
        parser_family="ts_js",
        extensions=(".ts", ".tsx", ".mts", ".cts"),
        aliases=("ts", "tsx", "mts", "cts"),
    ),
    LanguageSpec(
        canonical="javascript",
        family="js",
        parser_family="ts_js",
        extensions=(".js", ".jsx", ".mjs", ".cjs"),
        aliases=("js", "jsx"),
    ),
    LanguageSpec(
        canonical="java",
        family="java",
        parser_family="java",
        extensions=(".java",),
        aliases=(),
    ),
    LanguageSpec(
        canonical="kotlin",
        family="kotlin",
        parser_family="kotlin",
        extensions=(".kt", ".kts"),
        aliases=("kt", "kts"),
        secondary_extensions=(".kts",),
    ),
    LanguageSpec(
        canonical="go",
        family="go",
        parser_family="go",
        extensions=(".go",),
        aliases=("golang",),
    ),
    LanguageSpec(
        canonical="rust",
        family="rust",
        parser_family="rust",
        extensions=(".rs",),
        aliases=("rs",),
    ),
    LanguageSpec(
        canonical="ruby",
        family="ruby",
        parser_family="ruby",
        extensions=(".rb", ".rake", ".gemspec", ".ru"),
        aliases=("rb",),
        secondary_extensions=(".rake", ".gemspec", ".ru"),
        comment_style="hash",
    ),
    # Fork patch 0047 (LANGUAGE-EXPANSION-01): C#, a registered bucket language
    # (analyzer/bucket_languages.py); discovery already typed .cs files "csharp".
    LanguageSpec(
        canonical="csharp",
        family="csharp",
        parser_family="csharp",
        extensions=(".cs",),
        aliases=("cs", "c#"),
    ),
    # Fork patch 0050 (LANGUAGE-EXPANSION-01): PHP, a registered bucket language; discovery already
    # typed .php files "php". `#` comments are counted by the PHP bucket's own line counter.
    LanguageSpec(
        canonical="php",
        family="php",
        parser_family="php",
        extensions=(".php",),
        aliases=("php8",),
    ),
    # 2026-12-02: C / C++, Swift and Scala, registered bucket languages analyzed from tree-sitter syntax trees
    # (analyzer/treesitter_structural). C and C++ are one language: a header may belong to either, and one
    # bucket keeps every include between them.
    LanguageSpec(
        canonical="cpp",
        family="cpp",
        parser_family="cpp",
        extensions=(".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx"),
        aliases=("c", "c++", "cxx"),
        secondary_extensions=(".h", ".hpp", ".hh", ".hxx"),
    ),
    LanguageSpec(
        canonical="swift",
        family="swift",
        parser_family="swift",
        extensions=(".swift",),
    ),
    LanguageSpec(
        canonical="scala",
        family="scala",
        parser_family="scala",
        extensions=(".scala", ".sc"),
    ),
)

CANONICAL_LANGUAGES: FrozenSet[str] = frozenset(spec.canonical for spec in REGISTRY)
FAMILIES: FrozenSet[str] = frozenset(spec.family for spec in REGISTRY)

FAMILY_TO_CANONICAL: Dict[str, str] = {spec.family: spec.canonical for spec in REGISTRY}
CANONICAL_TO_FAMILY: Dict[str, str] = {spec.canonical: spec.family for spec in REGISTRY}
FAMILY_TO_PARSER_FAMILY: Dict[str, str] = {spec.family: spec.parser_family for spec in REGISTRY}
CANONICAL_TO_PARSER_FAMILY: Dict[str, str] = {spec.canonical: spec.parser_family for spec in REGISTRY}

EXTENSION_TO_FAMILY: Dict[str, str] = {}
EXTENSION_TO_CANONICAL: Dict[str, str] = {}
for _spec in REGISTRY:
    for _ext in _spec.extensions:
        EXTENSION_TO_FAMILY[_ext] = _spec.family
        EXTENSION_TO_CANONICAL[_ext] = _spec.canonical

ALL_SUPPORTED_EXTENSIONS: FrozenSet[str] = frozenset(EXTENSION_TO_FAMILY)

# PVIZ-054 (PASS-47): comment syntax families. "c_family" = `//` line and
# `/* */` block comments; "hash" = `#` line comments.
COMMENT_STYLES: Tuple[str, ...] = ("c_family", "hash")
EXTENSION_TO_COMMENT_STYLE: Dict[str, str] = {
    _ext: _spec.comment_style for _spec in REGISTRY for _ext in _spec.extensions
}

_SPEC_BY_CANONICAL: Dict[str, LanguageSpec] = {spec.canonical: spec for spec in REGISTRY}


def extensions_for(canonical: str, *, include_secondary: bool = True) -> FrozenSet[str]:
    """Canonical language name -> its registered extensions (lowercase, with
    the leading dot). `include_secondary=False` drops secondary extensions
    (e.g. Kotlin `.kts` scripts). PVIZ-055 (PASS-47): per-language folder
    indexes use this instead of hardcoded suffix literals. KeyError for an
    unknown language, so a typo fails at import time, not silently."""
    spec = _SPEC_BY_CANONICAL[canonical]
    exts = frozenset(spec.extensions)
    if not include_secondary:
        exts -= frozenset(spec.secondary_extensions)
    return exts


def secondary_extensions_for(canonical: str) -> FrozenSet[str]:
    """Canonical language name -> its secondary extensions only."""
    return frozenset(_SPEC_BY_CANONICAL[canonical].secondary_extensions)

# Alias (lowercase) -> canonical / family. Includes every canonical name and
# every family code as trivial self-aliases, plus the extra short forms
# listed in the registry above (e.g. "py", "golang", "tsx").
ALIAS_TO_CANONICAL: Dict[str, str] = {}
ALIAS_TO_FAMILY: Dict[str, str] = {}
for _spec in REGISTRY:
    ALIAS_TO_CANONICAL[_spec.canonical] = _spec.canonical
    ALIAS_TO_CANONICAL[_spec.family] = _spec.canonical
    ALIAS_TO_FAMILY[_spec.family] = _spec.family
    ALIAS_TO_FAMILY[_spec.canonical] = _spec.family
    for _alias in _spec.aliases:
        ALIAS_TO_CANONICAL[_alias] = _spec.canonical
        ALIAS_TO_FAMILY[_alias] = _spec.family


def classify_extension(ext: str) -> Optional[str]:
    """Extension (e.g. '.py', any case) -> family code, or None if unsupported."""
    return EXTENSION_TO_FAMILY.get((ext or "").lower())


def classify_extension_canonical(ext: str) -> Optional[str]:
    """Extension (e.g. '.py', any case) -> canonical language name, or None."""
    return EXTENSION_TO_CANONICAL.get((ext or "").lower())


def classify_filename(path: str) -> Optional[str]:
    """Filename/path -> family code via its suffix, or None if unsupported.

    Pure/deterministic: looks only at the trailing extension of the given
    string. Does not touch the filesystem.
    """
    if not path:
        return None
    # Mirror pathlib.Path(...).suffix semantics without importing pathlib's
    # filesystem-aware Path for a plain string op: last '.'-delimited segment
    # of the final path component, if any.
    name = path.replace("\\", "/").rsplit("/", 1)[-1]
    if "." not in name or name.startswith("."):
        # dotfiles with no further extension (".env") and extensionless
        # files both classify as unsupported.
        dot_idx = name.rfind(".")
        if dot_idx <= 0:
            return None
    ext = "." + name.rsplit(".", 1)[-1]
    return classify_extension(ext)


def canonicalize(name: str) -> Optional[str]:
    """Alias/family/canonical name (any case) -> canonical language name."""
    if not name:
        return None
    return ALIAS_TO_CANONICAL.get(name.strip().lower())


def family_of(name: str) -> Optional[str]:
    """Alias/family/canonical name (any case) -> family code."""
    if not name:
        return None
    return ALIAS_TO_FAMILY.get(name.strip().lower())
