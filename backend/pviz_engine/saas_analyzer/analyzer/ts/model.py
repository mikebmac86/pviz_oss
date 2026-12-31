# SPDX-License-Identifier: AGPL-3.0-only
#analyzer/ts/model.py
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple


@dataclass(frozen=True)
class RawImport:
    spec: str
    kind: str  # "import" | "reexport" | "require" | "dynamic_import"
    symbols: List[str]
    loc: Optional[Tuple[int, int]] = None  # (line, col) 0-based if available

    # Structured ESM import-clause bindings (PVIZ-005 PASS-9 / PVIZ-039),
    # additive alongside the flattened `symbols` list. Each entry:
    #   {"local": str, "imported": Optional[str], "kind": "default"|"namespace"|"named"}
    # `imported` is the original (pre-alias) exported name for "named"
    # bindings, None for "default"/"namespace". Needed by the call-graph
    # resolver to distinguish import aliasing/namespace-vs-named without
    # re-parsing the import statement text.
    # PVIZ-117 (PASS-64): for kind="reexport" the entries are instead
    #   {"exported": Optional[str], "imported": Optional[str], "kind": "named"|"namespace"|"star"}
    # (extract_imports._reexport_bindings_ast).
    bindings: Optional[List[Dict[str, Any]]] = None

    # Recorded gap (type-only imports): `import type ..`, `export type .. from`, or a statement whose
    # every specifier is written `type X`. Such a statement is erased by the compiler: it creates no
    # run-time dependency on the module.
    type_only: bool = False


@dataclass(frozen=True)
class ResolvedImport:
    src_node_id: str
    spec: str
    kind: str
    symbols: List[str]
    dst_node_id: Optional[str]  # resolved internal node id, else None
    unresolved: bool
    loc: Optional[Tuple[int, int]] = None
    bindings: Optional[List[Dict[str, Any]]] = None
    type_only: bool = False