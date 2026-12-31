# SPDX-License-Identifier: AGPL-3.0-only
"""
Kotlin property public-API dead-code policy (PVIZ-249, PASS-89).

dead_code.py judges a file-scope declaration with no positive evidence dead
when its identifier occurs exactly once in the DECLARING file. That is sound
for a function, whose cross-file uses arrive through the exact-identity call
graph (language_facts.kotlin.function_symbols). A property read is not a
call site: `import v.top; top + 1`, `v.top` and the Java accessor
`InitsKt.getTop()` produce no call-graph, edge or same-file occurrence
evidence. So a non-private property's other-file reads are invisible, and
one same-file occurrence is not evidence of deadness -- it is public API
whose use cannot be observed (EvidenceCategory.EXTERNAL_API_UNCERTAINTY).

Policy: only a property whose every same-named declaration in the file is
`private` (file- or class-closed: all of its uses are in this file) can be
an unused_variable candidate. `public`, `internal` and `protected` ones are
not candidates; the suppression is recorded (suppression_class
"public_api"), never silent. A node without the visibility fact (older
parser output) keeps the previous behaviour.
"""

from __future__ import annotations

from typing import Any, Mapping, Optional

KOTLIN_LANGUAGE = "kotlin"
PUBLIC_API_SUPPRESSION_CLASS = "public_api"


def kotlin_property_visibilities(meta: Mapping[str, Any], name: str) -> Optional[tuple]:
    """Declared visibilities of the Kotlin properties named `name` in this
    node, or None when the node publishes no visibility fact for it."""
    facts = meta.get("language_facts") if isinstance(meta, Mapping) else None
    kotlin = facts.get(KOTLIN_LANGUAGE) if isinstance(facts, Mapping) else None
    table = kotlin.get("property_visibility") if isinstance(kotlin, Mapping) else None
    if not isinstance(table, Mapping):
        return None
    values = table.get(name)
    if not isinstance(values, (list, tuple, set)):
        return None
    out = tuple(sorted({str(v).strip() for v in values if str(v).strip()}))
    return out or None


def kotlin_property_api_reason(meta: Mapping[str, Any], name: str) -> Optional[str]:
    """Reason text when `name` is a non-private Kotlin property (not a dead
    variable candidate), else None."""
    visibilities = kotlin_property_visibilities(meta, name)
    if not visibilities or visibilities == ("private",):
        return None
    shown = ", ".join(v for v in visibilities if v != "private")
    return (
        f"non-private Kotlin property (visibility {shown}): reads from other files "
        "(imports, qualified access, JVM accessors) are not call sites, so "
        "repo-local absence of use is not evidence of deadness; public API"
    )
