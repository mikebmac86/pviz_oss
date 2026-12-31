# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/producer_chaining.py
"""
Bounded producer chaining (PVIZ-207, PASS-75), shared by the TypeScript/
JavaScript, Ruby and Rust producer builders.

A DIRECT producer is a callable whose every return value is a proven
construction (PVIZ-067 / PVIZ-070: `new T()`, `T.new`, `T { .. }`). A CHAIN
producer is a callable whose every return value is either such a
construction or a call; each value-site call is resolved by the language's
own exact call-resolution rules (the same ones its PVIZ-071 receiver-binding
join uses) to an internal callee identity. The chain producer is proven only
when:

  * every value-site call resolved to exactly one internal callee, and that
    callee is itself a proven producer (direct, or a chain producer proven
    at a smaller depth);
  * every value site -- constructions and resolved callees alike -- agrees
    on ONE produced type identity (agree-or-drop);
  * the chain is at most MAX_PRODUCER_CHAIN_DEPTH hops deep.

Anything else stops: an unknown or unresolved call, a callee that is not a
producer, a callee with conflicting producer evidence, a cycle (callables
waiting on each other never become proven), or the depth bound. The
language layer decides what a value site is and how a call resolves; this
module only performs the fixed point, so every language applies the same
stopping rules.

Traceability: a proven chain records `chained_from` (the exact callee
producer keys it relied on, each itself a producers[] entry) and
`chain_depth` (1 = every callee is a direct producer).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Generic, Hashable, List, Mapping, Optional, Sequence, Tuple, TypeVar

PRODUCER_CHAIN_EVIDENCE_KIND = "producer_chain"
PRODUCER_CHAIN_CONFIDENCE = 0.7
MAX_PRODUCER_CHAIN_DEPTH = 8

LEAF_TYPE = "type"          # value: the produced type identity
LEAF_PRODUCER = "producer"  # value: the callee's producer key
LEAF_UNKNOWN = "unknown"    # value: None

K = TypeVar("K", bound=Hashable)
T = TypeVar("T", bound=Hashable)


@dataclass(frozen=True)
class ChainLeaf:
    kind: str
    value: Any = None


def type_leaf(value: Any) -> ChainLeaf:
    return ChainLeaf(LEAF_TYPE, value) if value is not None else ChainLeaf(LEAF_UNKNOWN)


def producer_leaf(key: Any) -> ChainLeaf:
    return ChainLeaf(LEAF_PRODUCER, key) if key is not None else ChainLeaf(LEAF_UNKNOWN)


UNKNOWN_LEAF = ChainLeaf(LEAF_UNKNOWN)


@dataclass(frozen=True)
class ProvenChain(Generic[K, T]):
    produced: T
    depth: int
    chained_from: Tuple[K, ...]


def resolve_producer_chains(
    direct: Mapping[K, Optional[T]],
    chains: Mapping[K, Sequence[ChainLeaf]],
    *,
    max_depth: int = MAX_PRODUCER_CHAIN_DEPTH,
) -> Dict[K, ProvenChain]:
    """Proven chain producers, keyed like `chains`.

    `direct`: key -> produced type of a direct producer, or None when the key
    has conflicting / unresolvable direct evidence (it then stops every chain
    through it). A key present in both maps is ambiguous and never a chain
    result. Deterministic: keys are visited in `repr` order, round by round,
    and a chain proven in round n has depth <= n."""
    proven: Dict[K, ProvenChain] = {}
    direct = {k: (None if k in chains else v) for k, v in direct.items()}
    pending = sorted((k for k in chains if k not in direct), key=repr)
    for _round in range(max(0, int(max_depth))):
        progressed = False
        still: List[K] = []
        for key in pending:
            hit = _try_prove(chains[key], direct, proven, max_depth)
            if hit is None:
                still.append(key)
            elif hit is not False:
                proven[key] = hit
                progressed = True
        pending = still
        if not progressed or not pending:
            break
    return proven


def _try_prove(leaves: Sequence[ChainLeaf], direct: Mapping[Any, Any], proven: Mapping[Any, ProvenChain], max_depth: int):
    """ProvenChain, None (a callee is not proven yet), or False (never)."""
    types = set()
    via: List[Any] = []
    depth = 0
    waiting = False
    for leaf in leaves or ():
        if leaf.kind == LEAF_TYPE:
            types.add(leaf.value)
        elif leaf.kind == LEAF_PRODUCER:
            if leaf.value in direct:
                produced = direct[leaf.value]
                if produced is None:
                    return False
                types.add(produced)
            elif leaf.value in proven:
                hit = proven[leaf.value]
                types.add(hit.produced)
                depth = max(depth, hit.depth)
            else:
                waiting = True
                continue
            if leaf.value not in via:
                via.append(leaf.value)
        else:
            return False
        if len(types) > 1:
            return False
    if waiting:
        return None
    if not via or len(types) != 1 or depth + 1 > max_depth:
        return False
    return ProvenChain(next(iter(types)), depth + 1, tuple(sorted(via, key=repr)))
