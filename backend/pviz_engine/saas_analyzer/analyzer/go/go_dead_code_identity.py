# SPDX-License-Identifier: AGPL-3.0-only
"""
Go dead-code identity adaptation (PVIZ-102, PASS-37).

Go NodeFacts nodes are PACKAGE ids (one node per package directory), while
method_ownership_go.json and call_graph_go.json key every record by FILE id.
analyzer/dead_code.py joins evidence to a node by node id, so without this
adapter no Go method candidate was ever evaluated and package-level
functions were credited only when their callee file happened to be the
package's representative file.

`prepare_go_dead_code_inputs` builds a dead-code-only VIEW of the inputs; it
never mutates the caller's objects and touches only Go nodes/artifacts:

  * nodes: a Go package node that publishes `language_facts.go.member_files`
    gets `functions` restricted to its package-level functions
    (`language_facts.go.function_symbols`), so receiver methods are evaluated
    only by the exact-owner method loop, never as bare-name functions; and
    `dead_code_source_files` = its member files, so the source-occurrence
    fallback counts the whole package instead of one representative file.
  * call graph (go only): `callee_file` of a member file -> its package id.
    Only RESOLVED_INTERNAL records are ever read by dead_code; AMBIGUOUS/
    UNRESOLVED/EXTERNAL records are passed through untouched and still
    credit nothing.
  * ownership (go only): receiver-type records and embedding supertypes of a
    member file -> its package id, so `classes_detailed_for_file(go, pkg)`
    yields that package's receiver types (Go types are package-scoped, so
    same-package files share one owner namespace). Interface declarations
    keep their file id: they still feed the one-hop polymorphic peer sets but
    are never candidates themselves -- calls through an interface are
    AMBIGUOUS (no callee symbol), so an interface method could never be
    credited and would be flagged from missing evidence.

Structural interface satisfaction (call_graph `interface_satisfactions`) is
never read as usage here or in dead_code.

`go_method_uncertainty_reason` never credits a method either: the Go
receiver resolver leaves many real call sites UNRESOLVED (receiver calls
nested in expressions, call arguments, conditions) and interface dispatch
is AMBIGUOUS, so a method whose name matches such a call - or appears as a
`.name` selector anywhere in its package - stays a NO_USE_EVIDENCE
candidate, but with halved confidence and the reason spelled out.

PASS-44 additions (all Go-only, all read-only views):

  * PVIZ-128: `go_symbol_site` returns the exact member file and
    declaration line of a package-level symbol or method from
    `language_facts.go.symbol_locations`, so a finding on a package node
    reports where the symbol is declared instead of (package id, line 0).
  * PVIZ-130: test-likeness is evaluated for that member file; without a
    known site, a package node is test-like only if ALL its member files
    are (`go_node_test_like`), never because its representative
    (alphabetically first) file is a `_test.go` sibling.
  * PVIZ-129: methods listed in call_graph `stdlib_interface_methods`
    (analyzer/go/go_stdlib_interface_policy.py: a receiver type declaring
    the complete method set of an allowlisted standard-library interface
    with exact signatures) get a RUNTIME_HOOK reason. No call edge and no
    satisfaction relation is created; all other methods are unaffected.

Inputs without Go package member facts (older nodefacts, other languages,
callers that already key Go nodes by file) are returned unchanged.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any, Callable, Dict, Mapping, Optional, Set, Tuple

GO_LANGUAGE = "go"
SOURCE_FILES_KEY = "dead_code_source_files"
STDLIB_METHODS_KEY = "go_stdlib_interface_methods"

# Functions the Go runtime invokes without any call site: every package's
# `init` functions and the `main` entry point. `main` is suppressed in any
# package (a non-main package's `main` is rare; missing it is the safe side).
_GO_RUNTIME_ENTRY_FUNCTIONS = {
    "init": "Go package initializer (func init) - run by the Go runtime at package load, never called",
    "main": "Go program entry point (func main) - run by the Go runtime, never called",
}


def _norm(value: Any) -> str:
    return str(value or "").replace("\\", "/").strip().strip("./")


def _go_facts(meta: Any) -> Mapping[str, Any]:
    if not isinstance(meta, Mapping):
        return {}
    facts = meta.get("language_facts")
    go = facts.get(GO_LANGUAGE) if isinstance(facts, Mapping) else None
    return go if isinstance(go, Mapping) else {}


def _is_go(meta: Any) -> bool:
    return isinstance(meta, Mapping) and str(meta.get("language") or "").strip() == GO_LANGUAGE


def go_runtime_hook_reason(*, kind: str, bucket: str, name: str, meta: Mapping[str, Any]) -> Optional[str]:
    """RUNTIME_HOOK reason for a Go package-level `init`/`main`, else None.
    goextract also lists a package's `init` under globals (its package-
    initialization marker); that entry gets the same reason."""
    if not _is_go(meta):
        return None
    name = str(name or "").strip()
    if kind == "func" and bucket == "functions":
        return _GO_RUNTIME_ENTRY_FUNCTIONS.get(name)
    if kind == "var" and bucket == "globals" and name == "init":
        return _GO_RUNTIME_ENTRY_FUNCTIONS["init"]
    if kind == "method":
        stdlib = meta.get(STDLIB_METHODS_KEY)
        ifaces = stdlib.get(name) if isinstance(stdlib, Mapping) else None
        if ifaces:
            return (
                "Go method completes the exact-signature method set of well-known standard-library "
                "interface " + ", ".join(ifaces) + " - invoked by the standard library through an "
                "interface value (go_stdlib_interface_policy; no call edge recorded)"
            )
    return None


def go_file_is_test(path: str) -> bool:
    return _norm(path).endswith("_test.go")


def go_symbol_site(meta: Mapping[str, Any], bucket: str, name: str) -> Optional[Tuple[str, int, Tuple[str, ...]]]:
    """(source file, declaration line, all declaring files) of a Go package
    node's symbol, from `language_facts.go.symbol_locations`; None when the
    node is not Go or the symbol has no recorded site. `bucket` is
    functions | classes | globals | methods (method name "Owner.method").
    Several sites (build-tag variants) report the first in (file, line)
    order and list every declaring file."""
    if not _is_go(meta):
        return None
    locations = _go_facts(meta).get("symbol_locations")
    by_name = locations.get(bucket) if isinstance(locations, Mapping) else None
    sites = by_name.get(name) if isinstance(by_name, Mapping) else None
    parsed = []
    for site in sites if isinstance(sites, list) else ():
        if isinstance(site, (list, tuple)) and len(site) == 2 and _norm(site[0]):
            try:
                parsed.append((_norm(site[0]), int(site[1])))
            except (TypeError, ValueError):
                continue
    if not parsed:
        return None
    parsed.sort()
    return parsed[0][0], parsed[0][1], tuple(sorted({f for f, _ in parsed}))


def go_node_test_like(meta: Mapping[str, Any], is_test: Callable[[str], bool] = go_file_is_test) -> Optional[bool]:
    """Package-level test-likeness of a Go node with member files: True only
    if every member file is test-like by `is_test`; None for other nodes."""
    if not _is_go(meta):
        return None
    members = [_norm(f) for f in (_go_facts(meta).get("member_files") or ()) if _norm(f)]
    if not members:
        return None
    return all(is_test(f) for f in members)


def go_unresolved_call_names(call_graph_artifacts: Optional[Mapping[str, Any]]) -> Set[str]:
    """callee_name of every Go UNRESOLVED/AMBIGUOUS call record."""
    go = call_graph_artifacts.get(GO_LANGUAGE) if isinstance(call_graph_artifacts, Mapping) else None
    calls = go.get("calls") if isinstance(go, Mapping) else None
    out: Set[str] = set()
    for call in calls if isinstance(calls, list) else ():
        if isinstance(call, Mapping) and str(call.get("status") or "") in ("UNRESOLVED", "AMBIGUOUS"):
            name = str(call.get("callee_name") or "").strip()
            if name:
                out.add(name)
    return out


def go_identifier_exported(name: str) -> bool:
    """Go spec: an identifier is exported iff its first character is a
    Unicode upper-case letter (category Lu)."""
    s = str(name or "").strip()
    return bool(s) and unicodedata.category(s[0]) == "Lu"


def go_exported_method_api_reason(owner: str, method_name: str) -> Optional[str]:
    """PVIZ-156 (PASS-53): an exported method on an exported receiver type is
    package API reachable by importers outside the scanned tree, like an
    exported package-level function (which dead_code keeps through the
    node's `exports`). Not a use proof: dead_code keeps the candidate at
    halved confidence with evidence_category EXTERNAL_API_UNCERTAINTY. A
    method on an unexported receiver type, or an unexported method, is
    unaffected (None)."""
    recv = str(owner or "").strip().lstrip("*").split("[", 1)[0].strip()
    recv = recv.rsplit(".", 1)[-1]
    if not (go_identifier_exported(recv) and go_identifier_exported(method_name)):
        return None
    return (
        f"exported method {recv}.{method_name} on an exported receiver type: Go package API "
        "callable from importers outside the scanned tree (cf. exported Go functions, "
        "which are kept); repo-local absence of calls is not sufficient to claim deadness"
    )


def go_method_uncertainty_reason(
    method_name: str, source_text: Optional[str], unresolved_call_names: Set[str],
) -> Optional[str]:
    if method_name in unresolved_call_names:
        return (
            "an UNRESOLVED/AMBIGUOUS Go call with this method name exists (receiver type "
            "not proven, e.g. interface dispatch); not credited as use, confidence halved"
        )
    if source_text and re.search(r"\.\s*" + re.escape(method_name) + r"(?![A-Za-z0-9_])", source_text):
        return (
            "package source contains a ." + method_name + " selector not attributed to this "
            "receiver; not credited as use, confidence halved"
        )
    return None


def prepare_go_dead_code_inputs(
    nodes: Mapping[str, Mapping[str, Any]],
    call_graph_artifacts: Optional[Mapping[str, Any]],
    method_ownership_artifacts: Optional[Mapping[str, Any]],
) -> Tuple[Dict[str, Mapping[str, Any]], Optional[Mapping[str, Any]], Optional[Mapping[str, Any]]]:
    file_to_pkg: Dict[str, str] = {}
    adapted: Dict[str, Mapping[str, Any]] = {}
    for mid, meta in nodes.items():
        if not _is_go(meta):
            continue
        facts = _go_facts(meta)
        members = [_norm(f) for f in (facts.get("member_files") or ()) if _norm(f)]
        if not members:
            continue
        for f in members:
            file_to_pkg.setdefault(f, mid)
        view = dict(meta)
        symbols = facts.get("function_symbols")
        if isinstance(symbols, Mapping):
            view["functions"] = sorted(str(k) for k in symbols if str(k).strip())
        view[SOURCE_FILES_KEY] = sorted(set(members))
        adapted[mid] = view

    if not file_to_pkg:
        return dict(nodes), call_graph_artifacts, method_ownership_artifacts

    go_cg = call_graph_artifacts.get(GO_LANGUAGE) if isinstance(call_graph_artifacts, Mapping) else None
    stdlib = go_cg.get("stdlib_interface_methods") if isinstance(go_cg, Mapping) else None
    for rec in stdlib if isinstance(stdlib, list) else ():
        if not isinstance(rec, Mapping):
            continue
        pkg = file_to_pkg.get(_norm(rec.get("file")))
        owner, method = str(rec.get("owner") or ""), str(rec.get("method") or "")
        ifaces = [str(x) for x in (rec.get("interfaces") or ()) if str(x)]
        if pkg is None or pkg not in adapted or not owner or not method or not ifaces:
            continue
        view = adapted[pkg]
        table = dict(view.get(STDLIB_METHODS_KEY) or {})
        key = f"{owner}.{method}"
        table[key] = sorted(set(table.get(key, [])) | set(ifaces))
        view[STDLIB_METHODS_KEY] = table  # type: ignore[index]

    out_nodes = {mid: adapted.get(mid, meta) for mid, meta in nodes.items()}
    return (
        out_nodes,
        _rekey_call_graph(call_graph_artifacts, file_to_pkg),
        _rekey_ownership(method_ownership_artifacts, file_to_pkg),
    )


def _rekey_call_graph(
    artifacts: Optional[Mapping[str, Any]], file_to_pkg: Mapping[str, str],
) -> Optional[Mapping[str, Any]]:
    if not isinstance(artifacts, Mapping):
        return artifacts
    go = artifacts.get(GO_LANGUAGE)
    if not isinstance(go, Mapping) or not isinstance(go.get("calls"), list):
        return artifacts
    calls = []
    for call in go["calls"]:
        if isinstance(call, Mapping) and str(call.get("status") or "") == "RESOLVED_INTERNAL":
            pkg = file_to_pkg.get(_norm(call.get("callee_file")))
            if pkg is not None:
                call = dict(call, callee_file=pkg)
        calls.append(call)
    out = dict(artifacts)
    out[GO_LANGUAGE] = dict(go, calls=calls)
    return out


def _rekey_ownership(
    artifacts: Optional[Mapping[str, Any]], file_to_pkg: Mapping[str, str],
) -> Optional[Mapping[str, Any]]:
    if not isinstance(artifacts, Mapping):
        return artifacts
    go = artifacts.get(GO_LANGUAGE)
    if not isinstance(go, Mapping):
        return artifacts

    def _rekey(rec: Any) -> Any:
        if not isinstance(rec, Mapping):
            return rec
        pkg = file_to_pkg.get(_norm(rec.get("file")))
        return dict(rec, file=pkg) if pkg is not None else rec

    records = [
        rec if isinstance(rec, Mapping) and rec.get("owner_kind") == "interface" else _rekey(rec)
        for rec in (go.get("records") or ())
    ]
    supertypes = [_rekey(sup) for sup in (go.get("supertypes") or ())]
    out = dict(artifacts)
    out[GO_LANGUAGE] = dict(go, records=records, supertypes=supertypes)
    return out
