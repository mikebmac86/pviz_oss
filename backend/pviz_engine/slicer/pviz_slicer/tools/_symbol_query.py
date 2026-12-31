# SPDX-License-Identifier: AGPL-3.0-only
"""
pviz_slicer.tools._symbol_query
===============================
One symbol-matching rule for symbol rows, call-graph edges and call-graph
diagnostics (PVIZ-202, PASS-80).

A query is compared against a candidate symbol in three forms, most specific
first, and every match reports which form produced it (its *basis*):

  id         the full candidate ("app/app.go#Base.Flush", "p.Svc", "Flush")
  qualified  a file-prefixed call-graph id without its "<file>#" prefix
             ("Base.Flush", "Owner#m", "{fn outer}.helper")
  leaf       the trailing member name ("Flush", "m", "helper"); an overload
             signature is dropped ("p.C.m(String)" -> "m")

Leaf matching is the rule symbol rows already follow (a Go method row is spelled
"Flush"), so a leaf query finds the rows and the call-graph edges alike. It is
deliberately bounded so it never turns a bare name into a global identity:

  * only unqualified queries leaf-match -- a query containing ".", "#", "::",
    "(" or "/" ("Base.Flush") must match the id or the qualified form;
  * synthetic leaves ("<closure#1>", "<anonymous#2>", "{fn outer}") never
    leaf-match: they are scope markers, not names;
  * every leaf/name-level match is reported, and a query that reaches more
    than one distinct identity is flagged as a name-level union (MatchLedger).

Go package-level initializers (PVIZ-236, PASS-91) call as the synthetic caller
"<file>#<pkgvar:NAME>" (several names of one initializer: "<pkgvar:a,b>"; every
blank "_" initializer of a file: "<pkgvar:_>"; a function literal inside one:
"<file>#<pkgvar:NAME>.<closure#N>", enclosing symbol "<file>#<pkgvar:NAME>").
The synthetic leaf never leaf-matches, so the bare variable name does not find
these callers; the exact query is the qualified form "<pkgvar:NAME>" (or the full
"<file>#<pkgvar:NAME>" id). PkgvarSuggestions offers that exact query whenever a
bare identifier query names such an initializer.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Tuple

from ._language_semantics import normalize_text, symbol_matches

BASIS_ORDER = ("id", "qualified", "leaf")

_OPEN = {")": "(", ">": "<", "}": "{", "]": "["}
_CLOSE = {v: k for k, v in _OPEN.items()}
_QUALIFIER_MARKS = (".", "#", "::", "(", "/")


def query_is_qualified(query: str) -> bool:
    q = normalize_text(query)
    return any(mark in q for mark in _QUALIFIER_MARKS)


def split_symbol_id(symbol_id: str) -> Tuple[str, str]:
    """("<file>", "<qualified>") for a call-graph id; ("", id) when the id has
    no "<file>#" prefix. File paths never contain '#', so the FIRST '#' is the
    boundary (Ruby "<file>#Owner#m", Go "<file>#Run.<closure#1>")."""
    text = normalize_text(symbol_id)
    if "#" not in text:
        return "", text
    file_part, qualified = text.split("#", 1)
    return file_part, qualified


def _strip_signature(text: str) -> str:
    if not text.endswith(")"):
        return text
    depth = 0
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if ch == ")":
            depth += 1
        elif ch == "(":
            depth -= 1
            if depth == 0:
                return text[:i] if i > 0 else text
    return text


def symbol_leaf(name: str) -> Optional[str]:
    """Trailing member name of a (qualified) symbol, or None when there is no
    real name to match (synthetic scope markers, operators like "<=>")."""
    text = _strip_signature(normalize_text(name))
    if not text:
        return None
    depth = 0
    start = 0
    for i in range(len(text) - 1, -1, -1):
        ch = text[i]
        if ch in _OPEN:
            depth += 1
        elif ch in _CLOSE:
            depth -= 1
        elif depth == 0 and ch in ".#:/":
            start = i + 1
            break
    leaf = text[start:]
    if not leaf or leaf[0] in "<{":
        return None
    return leaf


def match_basis(candidate: Any, query: str, *, match: str = "exact", file_prefixed: bool = True) -> Optional[str]:
    """Basis ("id" | "qualified" | "leaf") on which `query` matches
    `candidate`, or None. `file_prefixed` marks call-graph ids
    ("<file>#<qualified>"); symbol rows and external symbols are not."""
    text = normalize_text(candidate)
    if not text or not normalize_text(query):
        return None
    if symbol_matches(text, query, match=match):
        return "id"
    qualified = text
    if file_prefixed:
        _, qualified = split_symbol_id(text)
        if qualified != text and symbol_matches(qualified, query, match=match):
            return "qualified"
    if not query_is_qualified(query):
        leaf = symbol_leaf(qualified)
        if leaf and leaf != qualified and symbol_matches(leaf, query, match=match):
            return "leaf"
    return None


class MatchLedger:
    """Collects (identity, basis) pairs for one query and reports whether the
    result is one identity or a name-level union of several."""

    def __init__(self, query: str, match: str) -> None:
        self.query = normalize_text(query)
        self.match = match
        self._best: Dict[str, str] = {}

    def add(self, identity: str, basis: str) -> None:
        current = self._best.get(identity)
        if current is None or BASIS_ORDER.index(basis) < BASIS_ORDER.index(current):
            self._best[identity] = basis

    def summary(self, *, label: str, sample_cap: int = 50) -> Tuple[Dict[str, Any], List[str]]:
        identities = sorted(self._best)
        leaf_only = sorted(i for i, b in self._best.items() if b == "leaf")
        # Several identities answering one query is a union of same-named
        # (or, for suffix/contains, same-patterned) symbols, never one symbol.
        union = len(identities) > 1
        block = {
            "query_qualified": query_is_qualified(self.query),
            "identities_matched": len(identities),
            "leaf_only_identities_matched": len(leaf_only),
            "name_level_union": union,
            "identities": identities[:sample_cap],
            # PVIZ-232 (PASS-88): uniform <key>_total beside <key>_truncated.
            "identities_total": len(identities),
            "identities_truncated": len(identities) > sample_cap,
            "leaf_only_identities": leaf_only[:sample_cap],
            "leaf_only_identities_total": len(leaf_only),
            "leaf_only_identities_truncated": len(leaf_only) > sample_cap,
        }
        warnings: List[str] = []
        if union:
            warnings.append(
                f"Query {self.query!r} matched {len(identities)} distinct {label} identities by name "
                f"({len(leaf_only)} only by unqualified leaf name); the result is a name-level union, "
                "not one symbol. Re-query with an owner-qualified name (e.g. 'Owner.method') or a full "
                "'<file>#<symbol>' id to isolate one."
            )
        return block, warnings


PKGVAR_PREFIX = "<pkgvar:"
_BARE_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def pkgvar_owner(symbol_id: Any) -> Optional[str]:
    """The "<pkgvar:...>" owner segment of a Go initializer caller id
    ("<file>#<pkgvar:a,b>[.<closure#N>...]"), or None (PVIZ-236)."""
    _, qualified = split_symbol_id(normalize_text(symbol_id))
    if not qualified.startswith(PKGVAR_PREFIX):
        return None
    head, sep, _rest = qualified.partition(">")
    return head + sep if sep else None


class PkgvarSuggestions:
    """PVIZ-236 (PASS-91): offers the exact qualified "<pkgvar:NAME>" query for
    a bare identifier query that names a Go package-level initializer whose
    synthetic caller identity the query itself cannot reach."""

    def __init__(self, query: Any) -> None:
        q = normalize_text(query)
        self.query = q if _BARE_IDENT.match(q or "") else ""
        self._counts: Counter = Counter()

    def observe(self, symbol_id: Any) -> None:
        if not self.query or not symbol_id:
            return
        owner = pkgvar_owner(symbol_id)
        if owner and self.query in owner.replace(PKGVAR_PREFIX, "", 1).rstrip(">").split(","):
            self._counts[owner] += 1

    def suggestions(self, *, unit: str) -> List[Dict[str, Any]]:
        return [
            {
                "query": owner,
                unit: n,
                "reason": (
                    f"Go package-level initializer of {self.query!r} calls as the synthetic caller "
                    f"'<file>#{owner}' (PVIZ-236); synthetic leaves never leaf-match, so query "
                    f"{owner!r} (qualified) or the full '<file>#{owner}' id."
                ),
            }
            for owner, n in sorted(self._counts.items())
        ]


# PVIZ-263 (R00): call_graph edges (symbol-detail call_graph_edges, the
# call-diagnostics RESOLVED_INTERNAL rows) are AGGREGATED caller->callee rows,
# each holding call_site_count concrete call sites. Both commands report the
# row count and the site total side by side under these key suffixes.
CALLEE_ID_FIELDS = ("callee_symbol", "callee_legacy_symbol")
CALLER_ID_FIELDS = ("caller_symbol", "caller_enclosing_symbol", "caller_legacy_symbol")
COUNT_UNITS = (
    "*_rows: aggregated caller->callee rows; *_call_sites_total: concrete call sites "
    "= sum(call_site_count), not len(lines)"
)


def call_site_count(row: Dict[str, Any]) -> int:
    """Concrete call sites an aggregated row stands for (>= 1)."""
    n = row.get("call_site_count")
    return n if isinstance(n, int) and not isinstance(n, bool) and n > 0 else 1


def row_site_counts(prefix: str, rows: List[Dict[str, Any]]) -> Dict[str, int]:
    """{<prefix>_rows, <prefix>_call_sites_total} over the full (uncut) rows."""
    return {
        f"{prefix}_rows": len(rows),
        f"{prefix}_call_sites_total": sum(call_site_count(r) for r in rows),
    }
