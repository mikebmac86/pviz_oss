# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .config import LANGUAGE_SPECS, LanguageSpec


def edge_key(e: Mapping[str, Any]) -> Tuple[Any, ...]:
    src = str(e.get("src", ""))
    dst = str(e.get("dst", ""))
    kind = str(e.get("kind", "import"))
    subkind = str(e.get("subkind", "")) if e.get("subkind") is not None else ""
    synthetic = bool(e.get("synthetic", False))

    if kind == "crosstalk" and isinstance(e.get("crosstalk"), Mapping):
        ct = e["crosstalk"]
        return (
            src,
            dst,
            kind,
            subkind,
            synthetic,
            str(ct.get("join", "")),
            str(ct.get("candidate_kind", "")),
        )

    return (src, dst, kind, subkind, synthetic)


def _merge_edge_scope(
    retained: Dict[str, Any],
    incoming: Mapping[str, Any],
) -> None:
    """
    Union known source-scope flags for duplicate canonical edges.

    Package-level edges can be observed in both production and test source
    files. Dedupe must therefore preserve both facts rather than retaining
    whichever duplicate happened to arrive first. Unscoped legacy edges remain
    unscoped unless a duplicate supplies scope metadata.
    """
    retained_scope = retained.get("scope")
    incoming_scope = incoming.get("scope")

    if not isinstance(retained_scope, Mapping) and not isinstance(incoming_scope, Mapping):
        return

    merged_scope: Dict[str, Any] = {}
    if isinstance(retained_scope, Mapping):
        merged_scope.update(dict(retained_scope))

    # Preserve any future scope metadata supplied by the incoming edge without
    # allowing it to overwrite the two boolean graph-policy flags below.
    if isinstance(incoming_scope, Mapping):
        for key, value in incoming_scope.items():
            if key not in merged_scope:
                merged_scope[key] = value

    for flag in ("production", "test"):
        values: List[bool] = []
        for scope in (retained_scope, incoming_scope):
            if isinstance(scope, Mapping) and flag in scope:
                values.append(bool(scope.get(flag)))
        if values:
            merged_scope[flag] = any(values)

    retained["scope"] = merged_scope


# ---------------------------------------------------------------------------
# PVIZ-088 (PASS-28): provenance-preserving duplicate merge.
#
# Every input edge is one or more *observations* of the relation identified by
# ``edge_key``. An observation is the edge minus its identity (src/dst/kind)
# and minus the merge-owned fields below. Merging is a pure function of the
# SET of observations (plus the OR of scope flags), so it is deterministic,
# order-independent, idempotent and associative. See
# EDGE_PROVENANCE_MERGE_CONTRACT.md (PASS-28 artifacts).
#
# PVIZ-093 (PASS-60): each observation also has a source scope (the scope of
# the edge(s) it came from; duplicates of one observation OR-merge their
# scopes). When a merged edge keeps several observations whose scopes
# differ, every scoped observation carries its own ``scope`` so an agent can
# see e.g. that the heuristic support came only from test code. When all
# observations share one scope the top-level ``scope`` already says it and
# observations stay scope-free (unchanged shape). On re-merge, observations
# of an edge in which NO observation carries ``scope`` inherit the edge's
# top-level scope; otherwise the per-observation scopes are authoritative.
# ---------------------------------------------------------------------------

_IDENTITY_FIELDS = frozenset({"src", "dst", "kind"})
_MERGE_OWNED_FIELDS = frozenset({"scope", "observations", "evidence_support"})


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def edge_observations(e: Mapping[str, Any]) -> List[Dict[str, Any]]:
    """The observations an edge stands for (a merged edge carries its own),
    without their source scope (see `_scoped_observations`)."""
    return [obs for obs, _scope in _scoped_observations(e)]


def _scoped_observations(e: Mapping[str, Any]) -> List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]]:
    """(observation, source scope or None) for every observation of `e`."""
    edge_scope = dict(e["scope"]) if isinstance(e.get("scope"), Mapping) else None
    obs = e.get("observations")
    if isinstance(obs, list) and obs and all(isinstance(o, Mapping) for o in obs):
        explicit = any("scope" in o for o in obs)
        out: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
        for o in obs:
            content = {k: v for k, v in o.items() if k != "scope"}
            scope = o.get("scope") if explicit else edge_scope
            out.append((content, dict(scope) if isinstance(scope, Mapping) else None))
        return out
    return [(
        {k: v for k, v in e.items() if k not in _IDENTITY_FIELDS and k not in _MERGE_OWNED_FIELDS},
        edge_scope,
    )]


def _or_scopes(scopes: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """OR-merge of several scopes with `_merge_edge_scope` semantics, in
    canonical order (deterministic); None when there is no scope."""
    holder: Dict[str, Any] = {}
    for scope in sorted(scopes, key=_canonical_json):
        if not holder:
            holder["scope"] = dict(scope)
            continue
        _merge_edge_scope(holder, {"scope": scope})
    return holder.get("scope")


def _is_heuristic_observation(obs: Mapping[str, Any]) -> bool:
    """Weak support: the producer explicitly marked the observation heuristic.

    Absent ``heuristic`` means a direct/resolved observation (the established
    producer convention: Python construct/inherit edges set heuristic=True only
    for the global-unique-name fallback). The SCC-policy ``structural`` flag is
    a separate field and does not decide weakness.
    """
    return obs.get("heuristic") is True


def _observation_rank(obs: Mapping[str, Any]) -> Tuple[bool, float, str]:
    conf = obs.get("confidence")
    conf_v = float(conf) if isinstance(conf, (int, float)) and not isinstance(conf, bool) else float("-inf")
    return (_is_heuristic_observation(obs), -conf_v, _canonical_json(obs))


def evidence_support(observations: Sequence[Mapping[str, Any]]) -> str:
    weak = [_is_heuristic_observation(o) for o in observations]
    if all(weak):
        return "heuristic_only"
    if any(weak):
        return "mixed"
    return "structural_only"


def _merged_trust_flags(observations: Sequence[Mapping[str, Any]]) -> Dict[str, Optional[bool]]:
    """
    structural: True if any observation declares structural=True, False if
    observations declare it and none is True, None (absent) if undeclared.

    heuristic: True only when EVERY observation is heuristic; False when any
    observation is non-heuristic and at least one declares the flag; None
    (absent) when no observation declares it. Undeclared ``structural`` never
    turns an all-heuristic relation into a non-heuristic one (PVIZ-088).
    """
    structural_declared = [o["structural"] for o in observations if isinstance(o.get("structural"), bool)]
    heuristic_declared = [o["heuristic"] for o in observations if isinstance(o.get("heuristic"), bool)]
    return {
        "structural": any(structural_declared) if structural_declared else None,
        "heuristic": (
            all(_is_heuristic_observation(o) for o in observations) if heuristic_declared else None
        ),
    }


def _merge_group(group: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """Merge every input edge sharing one ``edge_key`` into one canonical edge."""
    first = group[0]
    if len(group) == 1 and not isinstance(first.get("observations"), list):
        return dict(first)

    distinct: Dict[str, Dict[str, Any]] = {}
    source_scopes: Dict[str, List[Dict[str, Any]]] = {}
    for e in group:
        for obs, scope in _scoped_observations(e):
            key = _canonical_json(obs)
            distinct.setdefault(key, obs)
            if scope is not None:
                source_scopes.setdefault(key, []).append(scope)
    observations = sorted(distinct.values(), key=_observation_rank)
    # PVIZ-093: per-observation scope, kept only when it differs.
    observation_scopes = [_or_scopes(source_scopes.get(_canonical_json(o), ())) for o in observations]
    scopes_differ = len({_canonical_json(s) for s in observation_scopes}) > 1

    scope_holder: Dict[str, Any] = {}
    for e in group:
        if not scope_holder:
            if isinstance(e.get("scope"), Mapping):
                scope_holder["scope"] = dict(e["scope"])
            continue
        _merge_edge_scope(scope_holder, e)

    flags = _merged_trust_flags(observations)
    primary = observations[0]

    if len(observations) == 1:
        # Identical duplicates: one observation, legacy shape (no provenance
        # list), trust flags recomputed from that single observation.
        merged = {k: v for k, v in first.items() if k not in _MERGE_OWNED_FIELDS}
        merged.update(primary)
    else:
        merged = {k: first[k] for k in ("src", "dst", "kind") if k in first}
        for k in sorted(primary):
            merged[k] = primary[k]

    for flag in ("structural", "heuristic"):
        merged.pop(flag, None)
        if flags[flag] is not None:
            merged[flag] = flags[flag]
    # A relation is type-only when EVERY observation of it is: one run-time import of the module beside
    # a type-only one makes it a run-time dependency.
    merged.pop("type_only", None)
    if all(o.get("type_only") is True for o in observations):
        merged["type_only"] = True
    if "scope" in scope_holder:
        merged["scope"] = scope_holder["scope"]
    if len(observations) > 1:
        merged["observations"] = [
            dict(sorted({**o, **({"scope": s} if scopes_differ and s is not None else {})}.items()))
            for o, s in zip(observations, observation_scopes)
        ]
        merged["evidence_support"] = evidence_support(observations)
    return merged


def dedupe_edges(edges: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Deduplicate canonical edges, preserving provenance (PVIZ-088).

    The identity remains ``edge_key``; output order is first appearance of
    each identity. For a duplicated identity:

    * ``scope.production`` / ``scope.test`` are OR-merged; when the kept
      observations differ in source scope each observation also carries
      its own ``scope`` (PVIZ-093);
    * ``structural`` / ``heuristic`` are recomputed from ALL observations
      (``_merged_trust_flags``) -- never first/last writer;
    * the top-level ancillary fields (evidence, confidence, reason, ...) are
      those of the strongest observation: non-heuristic before heuristic,
      then highest confidence, then canonical JSON order;
    * when the duplicates carry >1 distinct observation, every one is kept,
      sorted, in ``observations`` and ``evidence_support`` classifies the
      relation as ``heuristic_only`` / ``structural_only`` / ``mixed``.

    Already-merged edges expand to their ``observations``, so re-merging is
    idempotent and merging is associative.
    """
    groups: Dict[Tuple[Any, ...], List[Mapping[str, Any]]] = {}

    for e in edges:
        if not isinstance(e, Mapping):
            continue
        if not e.get("src") or not e.get("dst"):
            continue
        groups.setdefault(edge_key(e), []).append(e)

    return [_merge_group(group) for group in groups.values()]


def merge_edges_by_language(
    edges_by_lang: Mapping[str, List[Dict[str, Any]]],
    specs: Sequence[LanguageSpec] = LANGUAGE_SPECS,
) -> List[Dict[str, Any]]:
    all_edges: List[Dict[str, Any]] = []
    for spec in specs:
        all_edges.extend(edges_by_lang.get(spec.lang, []))
    return dedupe_edges(all_edges)