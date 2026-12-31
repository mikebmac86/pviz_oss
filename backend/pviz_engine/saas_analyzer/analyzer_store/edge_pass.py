# SPDX-License-Identifier: AGPL-3.0-only
# analyzer_store/edge_pass.py
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

try:
    import orjson  # speed path
except Exception:  # pragma: no cover
    orjson = None  # type: ignore

import json
import re
from analyzer_store.io_utils import atomic_write_json

try:
    from diagnostics.logging import log_event  # type: ignore
except Exception:  # pragma: no cover
    def log_event(*_a: Any, **_k: Any) -> None:
        return


def _loads_bytes(data: bytes) -> Dict[str, Any]:
    """
    Fast JSON loader for artifact-sized payloads.
    Uses orjson when available; falls back to stdlib json.
    Always returns a dict ({} on error or non-dict root).
    """
    try:
        obj = orjson.loads(data) if orjson else json.loads(
            data.decode("utf-8", errors="ignore")
        )
        return obj if isinstance(obj, dict) else {}
    except Exception as _exc:
        swallowed("analyzer_store/edge_pass:_loads_bytes", _exc)
        return {}


def _load_json(path: Path) -> Dict[str, Any]:
    """Read JSON from disk using bytes -> fast loads; tolerant to errors."""
    try:
        return _loads_bytes(Path(path).read_bytes())
    except Exception as _exc:
        swallowed("analyzer_store/edge_pass:_load_json", _exc)
        return {}


def _as_map_nodes(nf_nodes: Any) -> Dict[str, Dict[str, Any]]:
    """
    Normalize nodefacts["nodes"] into a mapping:
        { node_id: { ...node_record... }, ... }

    Supports both:
      - dict { node_id: rec }
      - list [{ "node_id": "...", ...}, ...]
    """
    if isinstance(nf_nodes, dict):
        return {k: (v or {}) for k, v in nf_nodes.items() if isinstance(k, str)}

    if isinstance(nf_nodes, list):
        return {
            n.get("node_id"): (n or {})
            for n in nf_nodes
            if isinstance(n, dict) and n.get("node_id")
        }

    return {}


# ---------------------------------------------------------------------------
# Token helpers
# ---------------------------------------------------------------------------

def _token_parts(token: str) -> List[str]:
    """
    Split an id into hierarchical parts, handling:
      - NodeIds / file-ids like 'pkg/mod.py'
      - dotted ids like 'pkg.mod'

    Examples:
      'scrapy/core/engine.py'    -> ['scrapy', 'core', 'engine']
      'scrapy/core/__init__.py'  -> ['scrapy', 'core']
      'scrapy.core.engine'       -> ['scrapy', 'core', 'engine']
    """
    t = token.replace("\\", "/").rstrip("/")

    if "/" in t:
        if t.endswith("/__init__.py"):
            t = t[: -len("/__init__.py")]
        elif t.endswith(".py"):
            t = t[:-3]
        return [p for p in t.split("/") if p]

    return [p for p in t.split(".") if p]


def _is_shallower(a: str, b: str) -> bool:
    """
    "Shallower" for prefix-choice:
      - fewer parts wins
      - if equal, shorter string wins
    """
    pa = _token_parts(a)
    pb = _token_parts(b)

    if len(pa) != len(pb):
        return len(pa) < len(pb)

    return len(a) < len(b)


# ---------------------------------------------------------------------------
# Edge construction
# ---------------------------------------------------------------------------

def _strict_edges(
    nf_nodes: Dict[str, Dict[str, Any]],
    scope: Set[str],
) -> List[Dict[str, Any]]:
    """
    Emit edges strictly within `scope`, using canonical direction:

        consumer/importer -> provider/dependency

    IDs are canonical NodeIds: repo-relative POSIX file paths with '.py'
    or '/__init__.py', as emitted by NodeFacts.

    For a node whose `imports` contains another node:

        consumer_id imports provider_id

    emit:

        src = consumer_id
        dst = provider_id

    If a consumer node carries per-import metadata under `imports_meta`,
    attach it to the emitted edge as `edge["meta"]`.
    """
    out: List[Dict[str, Any]] = []

    for consumer_id, rec in nf_nodes.items():
        if consumer_id not in scope:
            continue

        imports_meta = rec.get("imports_meta") or {}

        for provider_id in (rec.get("imports") or []):
            if not isinstance(provider_id, str):
                continue
            if provider_id not in scope:
                continue

            e: Dict[str, Any] = {
                "src": consumer_id,
                "dst": provider_id,
                "kind": "import",
            }

            pm = imports_meta.get(provider_id)
            if isinstance(pm, dict):
                meta = dict(pm)
                tags = meta.get("tags") or []

                if isinstance(tags, (list, tuple)):
                    import_tags = sorted(
                        {
                            str(tag).strip().lower()
                            for tag in tags
                            if isinstance(tag, (str, bytes))
                            and str(tag).strip()
                        }
                    )
                    meta["import_tags"] = import_tags
                    meta["is_delegate"] = "delegate" in import_tags
                    meta["is_dynamic"] = "dynamic" in import_tags

                e["meta"] = meta

            out.append(e)

    return out


def _soft_edges(
    nf_nodes: Dict[str, Dict[str, Any]],
    scope: Set[str],
) -> List[Dict[str, Any]]:
    """
    Conservative soft mapping within `scope`.

    If an import target is not directly in scope but has an in-scope child,
    connect the consumer to the shallowest matching child.

    Canonical direction is preserved:

        consumer/importer -> provider/dependency

    Inferred edges carry `inferred=True`.
    """
    ids = sorted(scope)
    idset = set(ids)

    # Prefix -> shallowest in-scope provider candidate.
    prefix_choice: Dict[str, str] = {}

    for candidate_id in ids:
        parts = _token_parts(candidate_id)

        for k in range(1, len(parts)):
            prefix = ".".join(parts[:k])
            best = prefix_choice.get(prefix)

            if best is None or _is_shallower(candidate_id, best):
                prefix_choice[prefix] = candidate_id

    out: List[Dict[str, Any]] = []

    for consumer_id, rec in nf_nodes.items():
        if consumer_id not in scope:
            continue

        imports_meta = rec.get("imports_meta") or {}

        def _attach_meta(
            edge: Dict[str, Any],
            provider_id: str,
        ) -> Dict[str, Any]:
            pm = imports_meta.get(provider_id)

            if not isinstance(pm, dict):
                return edge

            meta = dict(pm)
            tags = meta.get("tags") or []

            if isinstance(tags, (list, tuple)):
                import_tags = sorted(
                    {
                        str(tag).strip().lower()
                        for tag in tags
                        if isinstance(tag, (str, bytes))
                        and str(tag).strip()
                    }
                )
                meta["import_tags"] = import_tags
                meta["is_delegate"] = "delegate" in import_tags
                meta["is_dynamic"] = "dynamic" in import_tags

            edge["meta"] = meta
            return edge

        for mod_token in (rec.get("imports") or []):
            if not isinstance(mod_token, str):
                continue

            # Direct in-scope match.
            if mod_token in idset:
                provider_id = mod_token
                out.append(
                    _attach_meta(
                        {
                            "src": consumer_id,
                            "dst": provider_id,
                            "kind": "import",
                        },
                        provider_id,
                    )
                )
                continue

            # Prefix-based match to a shallowest in-scope child.
            parts_token = _token_parts(mod_token)
            if parts_token:
                prefix = ".".join(parts_token)

                if prefix in prefix_choice:
                    provider_id = prefix_choice[prefix]
                    out.append(
                        _attach_meta(
                            {
                                "src": consumer_id,
                                "dst": provider_id,
                                "kind": "import",
                                "inferred": True,
                            },
                            provider_id,
                        )
                    )
                    continue

            # Unique basename fallback.
            base = parts_token[-1] if parts_token else ""

            if not base:
                continue

            hits = [
                candidate_id
                for candidate_id in ids
                if _token_parts(candidate_id)[-1] == base
            ]

            if len(hits) == 1:
                provider_id = hits[0]
                out.append(
                    _attach_meta(
                        {
                            "src": consumer_id,
                            "dst": provider_id,
                            "kind": "import",
                            "inferred": True,
                        },
                        provider_id,
                    )
                )

    return out


# ---------------------------------------------------------------------------
# Post-processing: collapse package-__init__ parent edges
# ---------------------------------------------------------------------------

def _pkg_root_for_init(node_id: str) -> Optional[str]:
    """
    If node_id is a package __init__ file, return its package path.

    Examples:
      'diagnostics/__init__.py'     -> 'diagnostics'
      'ui/window/main/__init__.py'  -> 'ui/window/main'
    """
    normalized = node_id.replace("\\", "/")

    if normalized.endswith("/__init__.py"):
        return normalized[: -len("/__init__.py")]

    return None


def _collapse_pkg_parent_edges(
    edges: List[Dict[str, Any]],
    exact_package_imports: Optional[Dict[str, Set[str]]] = None,
) -> List[Dict[str, Any]]:
    """
    For each consumer (`src`), collapse redundant package-parent dependencies.

    Given:

        consumer -> pkg/__init__.py
        consumer -> pkg/.../specific_module.py

    drop the package `__init__.py` edge when a more-specific dependency under
    the same package also exists for that consumer.

    This preserves genuine package-level imports where no more-specific child
    dependency was resolved. PVIZ-165: an edge listed in
    `exact_package_imports` (consumer -> package `__init__` ids an import
    statement names exactly, see `_exact_package_imports`) is never dropped.
    """
    if not edges:
        return edges
    exact = exact_package_imports or {}

    # Under the canonical contract, src is the consumer/importer.
    by_src: Dict[str, List[int]] = {}

    for i, edge in enumerate(edges):
        src = edge.get("src")

        if isinstance(src, str):
            by_src.setdefault(src, []).append(i)

    to_drop: Set[int] = set()

    for consumer_id, indexes in by_src.items():
        if not indexes:
            continue
        keep = exact.get(consumer_id) or set()

        # Provider endpoints are in dst under consumer -> provider direction.
        init_by_pkg: Dict[str, List[int]] = {}
        noninit_dsts: List[str] = []

        for i in indexes:
            edge = edges[i]
            dst = edge.get("dst")

            if not isinstance(dst, str):
                continue

            dst_normalized = dst.replace("\\", "/")
            pkg_root = _pkg_root_for_init(dst_normalized)

            if pkg_root:
                if dst in keep:
                    continue
                init_by_pkg.setdefault(pkg_root, []).append(i)
            else:
                noninit_dsts.append(dst_normalized)

        if not init_by_pkg or not noninit_dsts:
            continue

        pkg_with_child: Set[str] = set()

        for dst_normalized in noninit_dsts:
            for pkg_root in init_by_pkg:
                if dst_normalized.startswith(pkg_root + "/"):
                    pkg_with_child.add(pkg_root)

        for pkg_root in pkg_with_child:
            to_drop.update(init_by_pkg.get(pkg_root, []))

    if not to_drop:
        return edges

    return [edge for i, edge in enumerate(edges) if i not in to_drop]


def _exact_package_imports(
    nf_nodes: Dict[str, Dict[str, Any]],
    scope: Set[str],
    scan_root: Optional[Path],
) -> Dict[str, Set[str]]:
    """PVIZ-165: consumer -> the package `__init__.py` ids one of its own raw
    Python import tokens names exactly, per the canonical import resolver
    with no prefix ascent (`analyzer/python_import_roots.py`, the resolver
    the folder index used to produce `imports`):
      - the token is the package itself (`import pkg`, `from pkg import *`);
      - `from pkg import name`, whose token `pkg.name` is not itself an
        internal module and whose parent `pkg` is the package (the name is
        read from the package namespace).
    A target reached only by ascending more than that (`import pkg.gone.x`)
    is not exact evidence and keeps the legacy collapse. Without a scan
    root no resolver exists and nothing is preserved."""
    if scan_root is None:
        return {}
    try:
        from analyzer.python_import_roots import STATUS_INTERNAL, PythonImportResolver

        py_ids = sorted(n for n in nf_nodes if n.endswith(".py"))
        resolver = PythonImportResolver.for_scan_root(py_ids, Path(scan_root))
    except Exception:
        return {}

    def _exact(token: str, consumer_id: str) -> Optional[str]:
        res = resolver.resolve(token, consumer_id, allow_ascend=False)
        return res.file_id if res.status == STATUS_INTERNAL else None

    out: Dict[str, Set[str]] = {}
    for consumer_id, rec in nf_nodes.items():
        if consumer_id not in scope or not consumer_id.endswith(".py"):
            continue
        inits = {
            p for p in (rec.get("imports") or [])
            if isinstance(p, str) and p in scope and p.endswith("/__init__.py")
        }
        if not inits:
            continue
        kept: Set[str] = set()
        for tok in rec.get("imports_all_raw") or []:
            if not isinstance(tok, str) or not tok.strip("."):
                continue
            hit = _exact(tok, consumer_id)
            if hit is None and "." in tok.strip("."):
                hit = _exact(tok.strip(".").rsplit(".", 1)[0], consumer_id)
            if hit in inits:
                kept.add(hit)
        if kept:
            out[consumer_id] = kept
    return out


# ---------------------------------------------------------------------------
# Inheritance edges
#
# classes_detailed[].bases is already extracted by the Python AST pass (see
# analyzer/ast_common.py ClassInfo.bases) but was previously dead weight at
# the graph level: it never became an edge, so "what does this class extend,
# and where does that live" required opening source files by hand. This pass
# resolves base-class names to the module that defines them, using the same
# canonical NodeId space as import edges.
# ---------------------------------------------------------------------------

def _class_owners(nf_nodes: Dict[str, Dict[str, Any]]) -> Dict[str, Set[str]]:
    """Map bare class name -> set of module NodeIds that define a class with that name."""
    owners: Dict[str, Set[str]] = {}
    for node_id, rec in nf_nodes.items():
        for cls in (rec.get("classes_detailed") or []):
            if isinstance(cls, dict):
                name = cls.get("name")
            else:
                name = getattr(cls, "name", None)
            if isinstance(name, str) and name:
                owners.setdefault(name, set()).add(node_id)
    return owners


def _is_file_private_class_name(name: str) -> bool:
    """`_Cfg` / `__Hidden` -- a leading-underscore, non-dunder name. Python
    does not enforce privacy, but by convention the name is meaningful only
    inside its defining module, so its global uniqueness is accidental and
    must not be used as identity evidence (PVIZ-086)."""
    return name.startswith("_") and not (name.startswith("__") and name.endswith("__"))


def _locally_defined_class_names(rec: Dict[str, Any]) -> Set[str]:
    """Every class name the file defines at any scope: module-level
    `classes_detailed` plus the all-scope `class_names_defined` fact (nested /
    function-local / test-helper classes)."""
    names: Set[str] = set()
    for cls in (rec.get("classes_detailed") or []):
        name = cls.get("name") if isinstance(cls, dict) else getattr(cls, "name", None)
        if isinstance(name, str) and name:
            names.add(name)
    for name in (rec.get("class_names_defined") or []):
        if isinstance(name, str) and name:
            names.add(name)
    return names


_MAX_REEXPORT_HOPS = 4


def _module_dotted_for_node(node_id: str) -> str:
    """'a/b/__init__.py' -> 'a.b'; 'a/b/c.py' -> 'a.b.c' (scan-root dotted)."""
    nid = node_id.replace("\\", "/")
    if nid.endswith("/__init__.py"):
        nid = nid[: -len("/__init__.py")]
    elif nid.endswith(".py"):
        nid = nid[:-3]
    return nid.replace("/", ".")


def _token_module_target(module_part: str, candidates: Sequence[str]) -> Optional[str]:
    """The ONE resolved import among `candidates` whose scan-root dotted
    path is `module_part` or ends with `.module_part` (raw import tokens are
    import-root relative), else None."""
    hits = [
        c for c in candidates
        if (lambda d: d == module_part or d.endswith("." + module_part))(_module_dotted_for_node(c))
    ]
    return hits[0] if len(hits) == 1 else None


def _reexport_targets(
    name: str,
    *,
    consumer_id: str,
    nf_nodes: Dict[str, Dict[str, Any]],
    owner_set: Set[str],
    scope: Set[str],
) -> Tuple[Set[str], Dict[str, List[str]]]:
    """PVIZ-091 (PASS-49): owners of `name` reached through structural
    re-exports. Each hop needs the importing file's own raw import token
    naming `name` (`from M import name`) or a star import (`from M import *`)
    whose module maps to exactly ONE of that file's resolved in-scope imports;
    the walk stops at the first file that owns `name`. Returns
    (owner ids, owner id -> re-exporting chain)."""
    found: Set[str] = set()
    via: Dict[str, List[str]] = {}
    frontier: List[Tuple[str, List[str]]] = [(consumer_id, [])]
    seen: Set[str] = {consumer_id}
    for _hop in range(_MAX_REEXPORT_HOPS + 1):
        nxt: List[Tuple[str, List[str]]] = []
        for file_id, chain in frontier:
            rec = nf_nodes.get(file_id) or {}
            imported = sorted(
                p for p in (rec.get("imports") or [])
                if isinstance(p, str) and p in scope and p != file_id
            )
            if not imported:
                continue
            targets: Set[str] = set()
            for tok in rec.get("imports_all_raw") or []:
                if not isinstance(tok, str) or "." not in tok:
                    continue
                module_part, leaf = tok.rsplit(".", 1)
                if leaf != name and leaf != "*":
                    continue
                target = _token_module_target(module_part, imported)
                if target is not None:
                    targets.add(target)
            for target in sorted(targets):
                if target in owner_set:
                    if chain:  # owner reached through >=1 re-exporting file
                        found.add(target)
                        via.setdefault(target, list(chain))
                elif target not in seen:
                    seen.add(target)
                    nxt.append((target, chain + [target]))
        if found or not nxt:
            break
        frontier = nxt
    return found, via


def _class_name_targets(
    name: str,
    *,
    consumer_id: str,
    owners: Dict[str, Set[str]],
    imported: Set[str],
    local_names: Set[str],
    binds_locally: bool = True,
    nf_nodes: Optional[Dict[str, Dict[str, Any]]] = None,
    scope: Optional[Set[str]] = None,
) -> Tuple[Set[str], Optional[Dict[str, List[str]]]]:
    """PVIZ-086 class-name identity contract shared by construct/inherit edges.

    Returns (provider module ids, re-export chains or None). In order:
      1. a name the consumer defines itself (any scope) binds to that local
         definition -> no cross-file target (`binds_locally=False` only for a
         base that names the class being defined, `class Foo(Foo)`, where the
         base is evaluated before the local name exists);
      2. owners among the consumer's resolved imports -> structural edge;
      3. PVIZ-091 (PASS-49): owners reached through structural re-exports
         (`_reexport_targets`: the consumer's own `from P import Name` and P's
         own `from M import Name` / `from M import *`, each hop resolved to
         exactly one imported file) -> structural edge with its chain.
    The former tier 4 (a PUBLIC name with exactly one owner in the whole
    scope, no import evidence) is removed: it depended on repository-global
    uniqueness, so adding an unrelated same-named class elsewhere changed
    unrelated consumers' edges. File-private `_Name` never had it (PVIZ-086).
    """
    if binds_locally and name in local_names:
        return set(), None
    owner_set = owners.get(name)
    if not owner_set:
        return set(), None
    # Probe from the (small) import side: never copy a popular name's whole
    # owner set per usage.
    resolved = {p for p in imported if p in owner_set and p != consumer_id}
    if resolved:
        return resolved, None
    if nf_nodes is None or scope is None:
        return set(), None
    found, via = _reexport_targets(
        name, consumer_id=consumer_id, nf_nodes=nf_nodes, owner_set=owner_set, scope=scope,
    )
    found.discard(consumer_id)
    if found:
        return found, {k: v for k, v in via.items() if k in found}
    return set(), None


_DOTTED_NAME_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+")


def _python_base_resolver(nf_nodes: Dict[str, Dict[str, Any]], scan_root: Optional[Path]) -> Any:
    if scan_root is None:
        return None
    try:
        from analyzer_store.call_graph_python import PythonBaseResolver

        return PythonBaseResolver(scan_root=Path(scan_root), nodes=nf_nodes)
    except Exception as exc:
        log_event("EDGES:python_base_resolver_failed", err=repr(exc))
        return None


def _inherit_edges(
    nf_nodes: Dict[str, Dict[str, Any]],
    scope: Set[str],
    *,
    base_resolver: Any = None,
) -> List[Dict[str, Any]]:
    """
    Emit `kind="inherit"` edges: src = module defining the subclass,
    dst = module defining the base class.

    PVIZ-194: a dotted base (`mod.Base`, `pkg.mod.Base`) resolves only
    through `base_resolver` (`call_graph_python.PythonBaseResolver`, the
    PVIZ-166 `_resolve_base_class` rule: the head must be an exact module
    object and `Base` a class of that module, re-exports followed). Its bare
    `Base` is never looked up, and without a resolver a dotted base emits
    nothing. Any other non-name base (`f().Base`, `mod.Base[T]`) emits
    nothing.

    Resolution of a bare base (`_class_name_targets`) is two-tiered:
      - the base name's owner is also among the consumer's resolved imports
        (the subclass module actually imports that owner): confidence 0.95;
      - PVIZ-091 (PASS-49): the owner is reached through structural
        re-exports (e.g. a package `__init__` doing `from .models import
        Base`): confidence 0.9, with the re-exporting chain in
        `reexport_via`. The former global-uniqueness heuristic tier is gone.

    Bases that resolve to the defining class's own module, or that have no
    resolvable owner in scope (stdlib/third-party bases such as object,
    Exception, Enum), are not emitted: they add no cross-module
    architectural information.
    """
    owners = _class_owners(nf_nodes)
    out: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, str]] = set()

    for consumer_id, rec in nf_nodes.items():
        if consumer_id not in scope:
            continue

        classes = rec.get("classes_detailed") or []
        if not classes:
            continue

        imported = {
            p for p in (rec.get("imports") or [])
            if isinstance(p, str) and p in scope
        }
        local_names = _locally_defined_class_names(rec)

        for cls in classes:
            if isinstance(cls, dict):
                class_name = cls.get("name")
                bases = cls.get("bases") or []
            else:
                class_name = getattr(cls, "name", None)
                bases = getattr(cls, "bases", None) or []

            if not isinstance(class_name, str):
                continue

            for base in bases:
                if not isinstance(base, str) or not base:
                    continue

                base_name = base.rsplit(".", 1)[-1]
                if base_name == base:
                    resolved, reexport_via = _class_name_targets(
                        base_name,
                        consumer_id=consumer_id,
                        owners=owners,
                        imported=imported,
                        local_names=local_names,
                        binds_locally=(base_name != class_name),
                        nf_nodes=nf_nodes,
                        scope=scope,
                    )
                    declared = base_name
                elif base_resolver is not None and _DOTTED_NAME_RE.fullmatch(base):
                    hit = base_resolver.resolve(consumer_id, class_name, base)
                    if hit is None or hit[0] == consumer_id:
                        continue
                    resolved = {hit[0]}
                    reexport_via = {hit[0]: hit[2]} if hit[2] else None
                    declared = hit[1]
                else:
                    continue
                if not resolved:
                    continue

                for provider_id in resolved:
                    if provider_id not in scope:
                        continue
                    key = (consumer_id, provider_id, class_name + ":" + base)
                    if key in seen:
                        continue
                    seen.add(key)
                    edge: Dict[str, Any] = {
                        "src": consumer_id,
                        "dst": provider_id,
                        "kind": "inherit",
                        # PVIZ-229: `declared_class` is the resolved base's
                        # declared name in dst (the only provider credit).
                        "evidence": {"class": class_name, "base": base, "declared_class": declared},
                    }
                    if reexport_via is not None:
                        # Top-level (not evidence/meta): file paths must not
                        # become dead-code symbol tokens.
                        edge["reexport_via"] = list(reexport_via.get(provider_id) or [])
                        edge["confidence"] = 0.9
                    else:
                        edge["confidence"] = 0.95
                    out.append(edge)

    return out


def _construct_edges(
    nf_nodes: Dict[str, Dict[str, Any]],
    scope: Set[str],
    *,
    usage_resolver: Any = None,
) -> List[Dict[str, Any]]:
    """
    Emit `kind="construct"` edges: src = module that calls a class as a
    constructor (or uses it in isinstance/issubclass), dst = module defining
    that class.

    This is a weaker, independent signal from `kind="import"`: a module can
    reference a class name (and even resolve it via import) without ever
    instantiating it, and conversely some construction patterns resolve via
    re-exports that the import edge alone does not make obvious. Surfacing
    it separately lets an agent distinguish "this module merely imports
    that type" from "this module actually builds instances of it" - useful
    for spotting who is actually coupled to a class's constructor signature
    versus who just re-exports or type-hints with it.

    Resolution mirrors `_inherit_edges` via `_class_name_targets` (PVIZ-086):
    a name the consumer defines itself (any scope) is a self-reference and is
    dropped; high confidence when the owner is among the consumer's resolved
    imports; 0.85 with `reexport_via` when the owner is reached through
    structural re-exports (PVIZ-091). No repository-global bare-name tier.

    PVIZ-213 (PASS-71): with `usage_resolver` (the same
    `call_graph_python.PythonBaseResolver` inherit edges use), a parsable
    `.py` consumer is resolved from its usages as written
    (`PythonBaseResolver.class_usage_targets`): a dotted `core.Base` goes
    through the module object `core` names, and a bare `Base` through the
    consumer's own import bindings of `Base` (or a unique star-import
    export). `class_usages` leaves are then not consulted at all, so neither
    spelling can capture a same-named class in some other imported module.
    `evidence.class_used` is the declared class name. Without a resolver
    the leaf rule above is kept.

    PVIZ-215 (PASS-79): when the consumer wrote the class under a bare
    local name other than the declared one (`from m import X as _X; _X()`,
    or a module-scope `Alias = X`), `evidence.local_names` lists those
    consumer-local spellings. Dead-code unused-import emission reads the
    consumer's binding from there, never from `class_used`.
    """
    owners = _class_owners(nf_nodes)
    out: List[Dict[str, Any]] = []
    seen: Set[Tuple[str, str, str]] = set()

    for consumer_id, rec in nf_nodes.items():
        if consumer_id not in scope:
            continue

        usages = rec.get("class_usages") or []
        if not usages:
            continue

        exact = (
            usage_resolver.class_usage_targets(consumer_id)
            if usage_resolver is not None and consumer_id.endswith(".py") else None
        )
        if exact is not None:
            local_names: Dict[Tuple[str, str], Set[str]] = {}
            for spelling, provider_id, class_name, _via in exact:
                if "." not in spelling and spelling != class_name:
                    local_names.setdefault((provider_id, class_name), set()).add(spelling)
            for _spelling, provider_id, class_name, via in exact:
                if provider_id == consumer_id or provider_id not in scope:
                    continue
                key = (consumer_id, provider_id, class_name)
                if key in seen:
                    continue
                seen.add(key)
                exact_edge: Dict[str, Any] = {
                    "src": consumer_id,
                    "dst": provider_id,
                    "kind": "construct",
                    "evidence": {"class_used": class_name, "declared_class": class_name},
                    "confidence": 0.85 if via else 0.9,
                }
                if (provider_id, class_name) in local_names:
                    exact_edge["evidence"]["local_names"] = sorted(local_names[(provider_id, class_name)])
                if via:
                    exact_edge["reexport_via"] = list(via)
                out.append(exact_edge)
            continue

        imported = {
            p for p in (rec.get("imports") or [])
            if isinstance(p, str) and p in scope
        }
        local_names = _locally_defined_class_names(rec)

        for name in usages:
            if not isinstance(name, str) or not name:
                continue

            resolved, reexport_via = _class_name_targets(
                name,
                consumer_id=consumer_id,
                owners=owners,
                imported=imported,
                local_names=local_names,
                nf_nodes=nf_nodes,
                scope=scope,
            )
            if not resolved:
                continue

            for provider_id in resolved:
                if provider_id not in scope:
                    continue
                key = (consumer_id, provider_id, name)
                if key in seen:
                    continue
                seen.add(key)
                edge: Dict[str, Any] = {
                    "src": consumer_id,
                    "dst": provider_id,
                    "kind": "construct",
                    "evidence": {"class_used": name, "declared_class": name},
                }
                if reexport_via is not None:
                    edge["reexport_via"] = list(reexport_via.get(provider_id) or [])
                    edge["confidence"] = 0.85
                else:
                    edge["confidence"] = 0.9
                out.append(edge)

    return out


# ---------------------------------------------------------------------------
# Top-level artifact builder
# ---------------------------------------------------------------------------

def _attach_python_import_bindings(
    edges: List[Dict[str, Any]],
    base_resolver: Any,
    python_files: Sequence[str] = (),
) -> int:
    """PVIZ-228 (PASS-89): binding-level evidence on Python import edges.

    Every import alias binding of a Python consumer
    (`PythonBaseResolver.import_binding_facts`: local name, imported name,
    line, scope, canonical status) is attached once, under
    `evidence.python_import_bindings`, to the consumer's import edge whose
    dst is the first of the binding's resolved internal targets that has
    one. A binding with no such edge (external module, collapsed package
    edge without a matching target) is not published. An `unused`
    module-scope binding X of file F that any Python file in `python_files`
    consumes from F's namespace (`PythonBaseResolver.module_attribute_uses`:
    `from F import X`, `f.X`, `getattr(f, "X")`, `patch("pkg.f.X")`) is
    re-exported API: status `reexport_consumed`. Returns the number of
    bindings attached."""
    if base_resolver is None:
        return 0
    consumed: Set[Tuple[str, str]] = set()
    for file_id in sorted(python_files):
        try:
            consumed |= base_resolver.module_attribute_uses(file_id)
        except Exception as exc:  # best-effort evidence; never fails the edge pass
            log_event("EDGES:python_module_attribute_uses_failed", src=file_id, err=repr(exc))
    by_src: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for edge in edges:
        src, dst = edge.get("src"), edge.get("dst")
        if (str(edge.get("kind", "import")) == "import" and isinstance(src, str) and src.endswith(".py")
                and isinstance(dst, str)):
            by_src.setdefault(src, {}).setdefault(dst, edge)
    attached = 0
    for src in sorted(by_src):
        try:
            facts = base_resolver.import_binding_facts(src)
        except Exception as exc:  # best-effort evidence; never fails the edge pass
            log_event("EDGES:python_import_bindings_failed", src=src, err=repr(exc))
            continue
        for fact in facts or ():
            edge = next((by_src[src][t] for t in fact.get("targets") or () if t in by_src[src]), None)
            if edge is None:
                continue
            record = {k: v for k, v in fact.items() if k != "targets"}
            if record.get("status") == "unused" and record.get("scope") == "module" and (
                    (src, record.get("local")) in consumed):
                record["status"] = "reexport_consumed"
            evidence = edge.setdefault("evidence", {})
            evidence.setdefault("python_import_bindings", []).append(record)
            attached += 1
    return attached


def build_edges_artifact(
    *,
    nodefacts_path: Path,
    out_path: Path,
    reachable_path: Optional[Path] = None,
    policy: str = "strict",
    scan_root: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Build edges.json from NodeFacts.

    Edge contract:

        src = consumer/importer
        dst = provider/dependency

    `reachable.json`, when supplied, contributes metadata only. Edge emission
    remains global across all nodes in NodeFacts.

    `scan_root` (the NodeFacts file-id root) enables the source-backed exact
    Python rules: package-import preservation through the package collapse
    (PVIZ-165) and dotted-base inherit edges (PVIZ-194).
    """
    nf = _load_json(nodefacts_path)
    nf_nodes = _as_map_nodes(nf.get("nodes") if isinstance(nf, dict) else None)

    seed: Optional[str] = None
    reachable_nodes: Set[str] = set()

    if reachable_path is not None and Path(reachable_path).exists():
        try:
            reach = _load_json(Path(reachable_path))

            if isinstance(reach, dict):
                seed = (
                    reach.get("seed")
                    if isinstance(reach.get("seed"), str)
                    else None
                )

                for node in (reach.get("nodes") or []):
                    if isinstance(node, str):
                        node_id = node
                    elif isinstance(node, dict):
                        node_id = node.get("node_id")
                    else:
                        node_id = None

                    if isinstance(node_id, str) and node_id:
                        reachable_nodes.add(node_id)

        except Exception as exc:
            log_event(
                "EDGES:reachable_load_failed",
                err=repr(exc),
                path=str(reachable_path),
            )

    scope_nodes: Set[str] = set(nf_nodes.keys())

    if policy not in ("strict", "soft"):
        log_event(
            "EDGES:unknown_policy_defaulting_strict",
            policy=str(policy),
        )
        policy = "strict"

    total_import_tokens = 0
    kept_in_scope = 0
    dropped_not_in_scope = 0

    for consumer_id, rec in nf_nodes.items():
        if consumer_id not in scope_nodes:
            continue

        for provider_id in (rec.get("imports") or []):
            if not isinstance(provider_id, str):
                continue

            total_import_tokens += 1

            if provider_id in scope_nodes:
                kept_in_scope += 1
            else:
                dropped_not_in_scope += 1

    if policy == "soft":
        edges = _soft_edges(nf_nodes, scope_nodes)
    else:
        edges = _strict_edges(nf_nodes, scope_nodes)

    edges = _collapse_pkg_parent_edges(
        edges, _exact_package_imports(nf_nodes, scope_nodes, scan_root),
    )

    base_resolver = _python_base_resolver(nf_nodes, scan_root)
    inherit_edges = _inherit_edges(nf_nodes, scope_nodes, base_resolver=base_resolver)
    edges.extend(inherit_edges)

    construct_edges = _construct_edges(nf_nodes, scope_nodes, usage_resolver=base_resolver)
    edges.extend(construct_edges)

    python_import_bindings = _attach_python_import_bindings(
        edges, base_resolver, [nid for nid in scope_nodes if nid.endswith(".py")],
    )

    edges.sort(
        key=lambda edge: (
            edge.get("src", ""),
            edge.get("dst", ""),
            str(edge.get("kind", "import")),
            int(bool(edge.get("inferred"))),
        )
    )

    edge_kind_counts: Dict[str, int] = {}
    for edge in edges:
        k = str(edge.get("kind", "import"))
        edge_kind_counts[k] = edge_kind_counts.get(k, 0) + 1

    payload: Dict[str, Any] = {
        "seed": seed,
        "edges": edges,
        "final_stats": {
            "total_edges": len(edges),
            "policy": policy,
            "nodefacts_nodes": len(scope_nodes),
            "reachable_nodes": len(reachable_nodes),
            "imports_total": total_import_tokens,
            "imports_kept_in_scope": kept_in_scope,
            "imports_dropped_not_in_nodefacts": dropped_not_in_scope,
            "edge_kind_counts": edge_kind_counts,
            "inherit_edges": len(inherit_edges),
            "construct_edges": len(construct_edges),
            "python_import_bindings": python_import_bindings,
        },
    }

    atomic_write_json(payload, out_path)

    log_event(
        "EDGES:build_edges_artifact_done",
        out=str(out_path),
        total_edges=len(edges),
        policy=policy,
        nodefacts_nodes=len(scope_nodes),
        reachable_nodes=len(reachable_nodes),
        imports_total=total_import_tokens,
        imports_kept=kept_in_scope,
        imports_dropped=dropped_not_in_scope,
    )

    return payload