# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/parent_resolution.py
"""
Shared `OwnerSupertype.parent_resolution` contract (PVIZ-061, PASS-26;
shared module since PVIZ-205, PASS-75).

Every language's ownership builder states HOW a supertype relation's parent
was proven. A value in OWNER_IDENTITY_RESOLUTIONS means `parent_owner_id` is
an exact owner identity (the same key that language's ownership records are
indexed by), so OwnershipIndex may join on it and chain transitive
polymorphic credit through it. Any other value means the parent is raw
source text; the relation stays in the artifact for auditability but is
never joined.

The vocabulary is shared; the evidence behind each value stays language-
specific (each builder documents its own proof):

  identity     fully_qualified, explicit_import, same_file, same_package,
               wildcard_import, lexical_scope, type_solver,
               enclosing_member_type, single_type_import, on_demand_import,
               function_local
               default_import, reexport            (TS/JS, PASS-75)
               lexical_constant                    (Ruby, PASS-75)
  raw text     unresolved, ambiguous, external_import, external_qualified,
               cycle_rejected
               external_global, dynamic_expression (TS/JS, PASS-75)
               external_constant, dynamic          (Ruby, PASS-75)
"""
from __future__ import annotations

OWNER_IDENTITY_RESOLUTIONS = frozenset({
    "fully_qualified", "explicit_import", "same_file", "same_package", "wildcard_import",
    "lexical_scope",  # PVIZ-096 (PASS-30); "same_file" kept for pre-PASS-30 artifacts
    # PVIZ-111 (PASS-43): Java (java_call_graph._superclass_of details).
    "type_solver", "enclosing_member_type", "single_type_import", "on_demand_import",
    # PVIZ-174 (PASS-57): Rust trait declared in the impl's own function body.
    "function_local",
    # PVIZ-205 (PASS-75): TS/JS default import / default export, re-export
    # barrel or namespace member; Ruby exact lexical constant lookup.
    "default_import", "reexport", "lexical_constant",
})

# Raw-text (never joined) values; informational -- OwnershipIndex only
# tests membership in OWNER_IDENTITY_RESOLUTIONS.
RAW_TEXT_RESOLUTIONS = frozenset({
    "unresolved", "ambiguous", "external_import", "external_qualified", "cycle_rejected",
    "external_global", "dynamic_expression", "external_constant", "dynamic",
})


def is_owner_identity_resolution(resolution: str) -> bool:
    return resolution in OWNER_IDENTITY_RESOLUTIONS
