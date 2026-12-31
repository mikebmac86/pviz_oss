# SPDX-License-Identifier: AGPL-3.0-only
#saas_analyzer/analyzer/java/config.py
from __future__ import annotations
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional


@dataclass
class JavaAnalyzerCfg:
    """
    Config for Java analyzer (Phase 1: FolderIndex + symbols).

    Philosophy:
      - Keep config surface minimal and stable
      - Mirror GoAnalyzerCfg / TSAnalyzerCfg where concepts overlap
      - Reflect Java-specific conventions (packages, tests, generated sources)
    """

    # ------------------------------------------------------------------
    # File discovery (mostly informational; BUCKETS already selects *.java)
    # ------------------------------------------------------------------
    include_globs: List[str] = field(default_factory=lambda: [
        "**/*.java",
    ])

    exclude_globs: List[str] = field(default_factory=lambda: [
        "**/.git/**",
        "**/target/**",          # Maven
        "**/build/**",           # Gradle / general
        "**/out/**",             # IDE output
        "**/.gradle/**",
        "**/.idea/**",
        "**/.cache/**",
        "**/.pviz_store/**",
    ])

    # ------------------------------------------------------------------
    # Size / safety limits
    # ------------------------------------------------------------------
    # Canonical name used by some analyzers (kept for cross-lang symmetry).
    # FolderIndex currently checks max_file_bytes first, then falls back.
    max_file_bytes: int = 200_000_000  # 200 MB

    # Back-compat alias (some callers/configs may still set this).
    # Keep in sync with max_file_bytes if you use both externally.
    max_bytes_per_file: int = 200_000_000  # 200 MB

    # ------------------------------------------------------------------
    # Java-specific behavior toggles
    # ------------------------------------------------------------------
    # Test sources (src/test/java, *Test.java, ...) are analyzed by default, so tests appear in the graph and map to the
    # code they exercise (fork patch 0097, owner-approved output change). False restores the production-only scope.
    include_tests: bool = True
    include_generated: bool = False
    respect_module_info: bool = True

    # If True, collapse edges/nodes to package-level IDs (only if your edge/node builders honor it)
    package_level_graph: bool = True

    # ------------------------------------------------------------------
    # Artifact output filenames (match canonical exporter expectations)
    # ------------------------------------------------------------------
    nodefacts_name: str = "nodefacts.json"
    edges_name: str = "edges.json"
    folder_index_name: str = "folder_index_java.json"

    # ------------------------------------------------------------------
    # Reserved for future expansion (kept for symmetry / forwards-compat)
    # ------------------------------------------------------------------
    enable_javac: bool = False

    # PVIZ-177: optional JVM pin for the JavaParser CLI, same contract as the
    # Kotlin engine's cfg.java_bin (helper_resolution.resolve_interpreter):
    # an absolute path, or a bare command looked up on the trusted PATH; it
    # takes precedence over PVIZ_JAVA_BIN / JAVA_HOME / PATH and an unusable
    # value never falls through. None = unpinned (env, then trusted PATH).
    java_bin: Optional[str] = None

    # Java <-> Kotlin calls: the Kotlin run's artifact directory (it ran first), holding its JVM view
    # (jvm_view_kotlin.json) and its call graph. None: the repository has no Kotlin sources.
    kotlin_artifact_dir: Optional[Path] = None

    # Optional: explicit classpath roots (Phase 2+)
    classpath: Optional[List[Path]] = None
