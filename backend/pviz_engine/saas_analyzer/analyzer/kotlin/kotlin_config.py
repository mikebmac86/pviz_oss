# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


@dataclass
class KotlinAnalyzerCfg:
    include_globs: List[str] = field(default_factory=lambda: ["**/*.kt", "**/*.kts"])
    exclude_globs: List[str] = field(default_factory=lambda: [
        "**/.git/**", "**/target/**", "**/build/**", "**/out/**", "**/.gradle/**",
        "**/.idea/**", "**/.cache/**", "**/.pviz_store/**", "**/generated/**",
        "**/build/generated/**",
    ])

    max_file_bytes: int = 200_000_000
    max_bytes_per_file: int = 200_000_000

    include_tests: bool = False
    include_kts: bool = True
    include_generated: bool = False

    kotlin_node_id_space: str = "file"  # "file" first; "package" later once maps are stable.
    kotlinparser_cli_path: Optional[Path] = None
    kotlinparser_timeout_s: int = 120
    # PVIZ-031: explicit-file batch parsing (one JVM per chunk of listed files).
    kotlin_use_directory_batch: bool = True
    kotlin_batch_min_files: int = 2
    kotlin_batch_max_files: int = 256
    kotlinparser_batch_per_file_timeout_s: int = 5

    nodefacts_name: str = "nodefacts.json"
    edges_name: str = "edges.json"
    folder_index_name: str = "folder_index_kotlin.json"

    kotlin_parse_cache: Optional[Dict[str, Any]] = None
    kotlin_file_id_to_package: Dict[str, str] = field(default_factory=dict)
    kotlin_fq_decl_to_file: Dict[str, str] = field(default_factory=dict)
    kotlin_package_to_files: Dict[str, List[str]] = field(default_factory=dict)

    kotlin_include_external_edges: bool = False

    # PVIZ-214: optional JVM pin for kotlinparser_cli, same contract as
    # JavaAnalyzerCfg.java_bin (helper_resolution.resolve_interpreter): an
    # absolute path, or a bare command looked up on the trusted PATH; it takes
    # precedence over PVIZ_JAVA_BIN / JAVA_HOME / PATH and an unusable value
    # never falls through. None = unpinned (env, then trusted PATH).
    java_bin: Optional[str] = None

    # Java <-> Kotlin calls: the repository also has Java sources, so the Kotlin run writes what Java
    # code can see of its declarations (analyzer/kotlin/kotlin_jvm_view.py) for the Java run that follows.
    repo_has_java: bool = False
