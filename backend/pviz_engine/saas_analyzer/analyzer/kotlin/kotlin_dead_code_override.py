# SPDX-License-Identifier: AGPL-3.0-only
"""
Kotlin explicit-`override` dead-code evidence (PVIZ-083, PASS-40).

`override fun run()` is structural proof that the declaration implements a
supertype member, so it may be invoked through a supertype reference that
no static call edge names (`Runnable.run()` from a thread pool, a framework
callback, a library-typed collection). The shared ownership join
(analyzer_store/method_ownership.py::OwnershipIndex) only credits such a
method through a recorded one-hop INTERNAL supertype relation, so overrides
of external/unresolved parents (and of members declared further up an
internal chain) were reported as unused.

This adapter reads the `is_override` / `override_parent_evidence` facts of
the Kotlin ownership records and lets analyzer/dead_code.py treat an
explicit override as polymorphic evidence for THAT exact (file, owner,
method) record only, after every exact evidence channel (call graph,
ownership peers) had its say. It never:

  * names, creates or credits the overridden declaration (no parent id, no
    OwnerSupertype, no call edge -- an external or ambiguous parent stays
    unknown);
  * credits a same-named method without the modifier, a sibling overload,
    or a same-named member of another owner.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Tuple

KOTLIN_LANGUAGE = "kotlin"

_EVIDENCE_TEXT = {
    "internal_member": "an internal supertype declares a same-name/same-arity member",
    "incomplete_ancestry": "the overridden declaration lies outside the analyzed internal hierarchy "
                           "(external, unresolved, typealias or cyclic ancestry)",
    "no_internal_member": "no internal supertype declares it (e.g. a kotlin.Any member)",
}

OverrideKey = Tuple[str, str, str]


def kotlin_explicit_overrides(
    method_ownership_artifacts: Optional[Mapping[str, Any]],
) -> Mapping[OverrideKey, str]:
    """(file, owner_id, method_name) -> override_parent_evidence for every
    Kotlin ownership record carrying the explicit `override` modifier."""
    out: Dict[OverrideKey, str] = {}
    artifact = (method_ownership_artifacts or {}).get(KOTLIN_LANGUAGE)
    if not isinstance(artifact, Mapping):
        return out
    for rec in artifact.get("records") or ():
        if not isinstance(rec, Mapping) or rec.get("is_override") is not True:
            continue
        key = (str(rec.get("file") or ""), str(rec.get("owner_id") or ""), str(rec.get("method_name") or ""))
        if all(key):
            out.setdefault(key, str(rec.get("override_parent_evidence") or ""))
    return out


def kotlin_override_polymorphic_reason(
    overrides: Mapping[OverrideKey, str], language: str, file_id: str, owner_id: str, method_name: str,
) -> Optional[str]:
    """POLYMORPHIC_USE reason for an explicit Kotlin override, else None."""
    if language != KOTLIN_LANGUAGE:
        return None
    evidence = overrides.get((file_id, owner_id, method_name))
    if evidence is None:
        return None
    detail = _EVIDENCE_TEXT.get(evidence, "overridden declaration not identified")
    return (
        f"explicit Kotlin `override` modifier on '{owner_id}.{method_name}' - may be dispatched "
        f"through a supertype reference; {detail}; the overridden declaration is not identified "
        f"or credited (PVIZ-083)"
    )


__all__ = [
    "KOTLIN_LANGUAGE",
    "kotlin_explicit_overrides",
    "kotlin_override_polymorphic_reason",
]
