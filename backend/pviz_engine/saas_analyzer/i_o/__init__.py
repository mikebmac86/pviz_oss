# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations
"""
I/O utilities for PViz (headless/CLI)

Exports:
  • Layout persistence (positions + zoom)
  • Path utilities (ensure_extension, unique_path)
  • Workspace I/O + manager (JSON/TOML)

PVIZ-013 (PASS-22): the "Graph JSON serialization (stable schema)" export
(export_json.py: serialize_graph_to_json_dict/export_graph_json/
load_graph_json/GraphJSONError) was removed -- zero callers anywhere in
production code or tests. The real, actively-consumed bundle JSON export
path is `saas_analyzer/i_o/export_llm_json/`.
"""

# -----------------------------------------------------------------------------
# Headless-safe I/O
# -----------------------------------------------------------------------------

# layout
from .layout_store import save_layout_to_disk, load_layout_from_disk, LayoutIOError

# paths
from .path_utils import ensure_extension, unique_path

# workspace/settings I/O
from .workspace_io import (
    WorkspacePaths,
    make_workspace_paths,
    read_json,
    write_json,
    read_toml,
    WorkspaceIOError,
)
from .workspace_manager import WorkspaceManager


__all__ = [
    # layout
    "save_layout_to_disk", "load_layout_from_disk", "LayoutIOError",
    # paths
    "ensure_extension", "unique_path",
    # workspace
    "WorkspacePaths", "make_workspace_paths",
    "read_json", "write_json", "read_toml",
    "WorkspaceIOError", "WorkspaceManager",
]

__version__ = "0.3.0"