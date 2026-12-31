# SPDX-License-Identifier: AGPL-3.0-only
"""Deterministic count ranking shared by slice tools.

``Counter.most_common`` breaks ties by insertion order, which follows set/dict
iteration over bundle data and can vary with PYTHONHASHSEED. Ranking by
(-count, key) keeps truncated top-N slices stable across runs.
"""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple


def ranked_counts(counts: Mapping[Any, int], n: Optional[int] = None) -> List[Tuple[Any, int]]:
    items = sorted(counts.items(), key=lambda kv: (-kv[1], str(kv[0])))
    return items if n is None else items[:n]


def ranked_section(key: str, counts: Mapping[Any, int], n: Optional[int] = None) -> Dict[str, Any]:
    """PVIZ-198 (PASS-80): a ranked dict plus its truncation markers.

    Returns ``{key: {...top n...}, key_total: <distinct keys before the cut>,
    key_truncated: <True when entries were dropped>}`` so a consumer can tell a
    complete ranking from a bounded one. Spread it into the enclosing result
    dict (``**ranked_section(...)``); uncapped rankings (n=None) carry the
    markers too, with ``key_truncated`` always False.
    """
    ranked = ranked_counts(counts, n)
    return {
        key: dict(ranked),
        f"{key}_total": len(counts),
        f"{key}_truncated": len(ranked) < len(counts),
    }


def bounded_markers(key: str, total: int, shown: int) -> Dict[str, Any]:
    """PVIZ-232 (PASS-88): ``{key_total, key_truncated}`` for any bounded
    result surface (top-N list, capped rows, per-row nested ranking)."""
    return {f"{key}_total": total, f"{key}_truncated": shown < total}


def bounded_section(key: str, items: Sequence[Any], n: Optional[int] = None) -> Dict[str, Any]:
    """PVIZ-232 (PASS-88): the first ``n`` of the already-ordered ``items``
    plus their truncation markers; ``n`` None or <= 0 keeps every item (the
    markers are still present, ``key_truncated`` False). Spread it into the
    enclosing result dict like ranked_section."""
    items = list(items)
    shown = items if n is None or n <= 0 else items[:n]
    return {key: shown, **bounded_markers(key, len(items), len(shown))}
