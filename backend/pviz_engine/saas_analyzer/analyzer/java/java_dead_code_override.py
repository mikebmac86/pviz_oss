# SPDX-License-Identifier: AGPL-3.0-only
"""
Java `@Override` dead-code evidence (PVIZ-153, PASS-51).

`@Override public void run()` is compiler-checked proof that the method
overrides or implements a supertype member, so it may be invoked through a
supertype reference no static call edge names (a `Runnable` handed to an
executor, a framework callback, `toString()` from string concatenation). The
shared ownership join (OwnershipIndex) only credits such a method through an
exact INTERNAL supertype relation, so overrides of external / unresolved
parents (`extends org.ext.Base`, `extends java.util.ArrayList`) were reported
as unused.

Bounded on purpose (Kotlin PVIZ-083 parity, but narrower): the annotation is
polymorphic evidence for THAT exact (file, owner, method) record only, and
only when the analyzed internal ancestry can NOT account for the overridden
declaration:

  incomplete_ancestry -- some superclass / superinterface is external,
                         unresolved or ambiguous;
  no_internal_member  -- the ancestry is complete and internal but declares
                         no candidate, i.e. a java.lang.Object member.

`internal_member` overrides get nothing here: the overridden declaration is
internal, so the exact ownership / call-graph channels decide (an internal
family nobody calls stays reportable). This adapter never names, creates or
credits the overridden declaration (no parent id, no OwnerSupertype, no call
edge) and never credits a method without the annotation.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Tuple

JAVA_LANGUAGE = "java"

_CREDITED_EVIDENCE = {
    "incomplete_ancestry": "the overridden declaration lies outside the analyzed internal hierarchy "
                           "(external, unresolved or ambiguous supertype)",
    "no_internal_member": "no internal supertype declares it (a java.lang.Object member)",
}

OverrideKey = Tuple[str, str, str]


def java_explicit_overrides(
    method_ownership_artifacts: Optional[Mapping[str, Any]],
) -> Mapping[OverrideKey, str]:
    """(file, owner_id, method_name) -> override_parent_evidence for every
    Java ownership record carrying `@Override`."""
    out: Dict[OverrideKey, str] = {}
    artifact = (method_ownership_artifacts or {}).get(JAVA_LANGUAGE)
    if not isinstance(artifact, Mapping):
        return out
    for rec in artifact.get("records") or ():
        if not isinstance(rec, Mapping) or rec.get("is_override") is not True:
            continue
        key = (str(rec.get("file") or ""), str(rec.get("owner_id") or ""), str(rec.get("method_name") or ""))
        if all(key):
            out.setdefault(key, str(rec.get("override_parent_evidence") or ""))
    return out


def java_override_polymorphic_reason(
    overrides: Mapping[OverrideKey, str], language: str, file_id: str, owner_id: str, method_name: str,
) -> Optional[str]:
    """POLYMORPHIC_USE reason for a creditable Java `@Override`, else None."""
    if language != JAVA_LANGUAGE:
        return None
    detail = _CREDITED_EVIDENCE.get(overrides.get((file_id, owner_id, method_name)) or "")
    if detail is None:
        return None
    return (
        f"explicit Java @Override on '{owner_id}.{method_name}' - may be dispatched through a "
        f"supertype reference; {detail}; the overridden declaration is not identified or "
        f"credited (PVIZ-153)"
    )


__all__ = [
    "JAVA_LANGUAGE",
    "java_explicit_overrides",
    "java_override_polymorphic_reason",
]
