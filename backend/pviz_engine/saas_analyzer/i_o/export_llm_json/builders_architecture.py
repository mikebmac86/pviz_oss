# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

"""
Architecture synthesis layer.

The rest of the exporter emits a faithful, low-level graph: nodes and typed
edges. That graph already *contains* the answers to the architectural
questions an agent asks first ("what's a hub here", "what's a leaf store",
"where are the entry points", "what's coupled in a cycle") but answering them
previously required writing a custom script to walk thousands of edges.

This module computes those answers once, deterministically, from data the
exporter already has in memory (node degree counts, scc membership, zones,
test provenance) and exposes them as a single ranked, bounded-size section so
an agent can read a short list instead of reconstructing it.
"""

from collections import defaultdict
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .summary import node_is_test
from .utils import edge_counts_from_edges

_ENTRY_POINT_BASENAMES = {
    "main", "__main__", "manage", "app", "cli", "server", "wsgi", "asgi",
    "index", "run", "bootstrap", "entrypoint", "entry_point", "worker",
}

# Hubs below this combined degree are not architecturally interesting enough
# to rank; keeps the list focused on real integration points on small repos
# while still surfacing something on tiny ones.
_MIN_HUB_DEGREE = 3
_MAX_LIST = 20

# Discovery-manifest seed `kind` -> entry-point category. These seeds come
# from analyzer/discovery_manifest.py, which already scans config files,
# pyproject/setup.cfg, and source text for concrete, language-specific
# executable-entrypoint evidence (declared console_scripts, `if __name__ ==
# "__main__"`, ASGI/WSGI callables, Django/Celery/Alembic bootstraps, Rails
# config, Rust/Go/Java/Kotlin mains...). That evidence was previously computed
# and written to discovery_manifest.json and then never read again by the
# architecture section, which instead re-derived a much weaker signal
# (unreferenced + conventional filename) from scratch. This maps that richer,
# already-computed evidence onto a small set of categories an agent can act
# on directly instead of a single undifferentiated "entry point" bucket.
_SEED_KIND_CATEGORY: Dict[str, str] = {
    # Declared/packaged CLI commands and language `main` functions: the
    # strongest possible entry-point evidence (an explicit declaration, not
    # a pattern match).
    "console_script": "cli_entry_point",
    "package_main": "cli_entry_point",
    "python_dash_m": "cli_entry_point",
    "go_main": "cli_entry_point",
    "java_main": "cli_entry_point",
    "kotlin_main": "cli_entry_point",
    "rust_main": "cli_entry_point",
    "ruby_bin_script": "cli_entry_point",
    # Script-shaped files: runnable directly, but via a weaker pattern match
    # (main guard / shebang / referenced as `python file.py`) rather than a
    # formal declaration.
    "script_main_guard": "script_entry_point",
    "script_main_guard_call_main": "script_entry_point",
    "python_file_exec": "script_entry_point",
    "kotlin_script": "script_entry_point",
    "ruby_script_shebang": "script_entry_point",
    # Web/worker framework bootstraps: processes started by a server/worker
    # runtime rather than invoked directly; coupling here usually means
    # "changing this changes how the whole process starts", not "this is
    # dead code because nothing imports it".
    "asgi_cmd": "framework_bootstrap",
    "wsgi_cmd": "framework_bootstrap",
    "asgi_app_heuristic": "framework_bootstrap",
    "wsgi_app_heuristic": "framework_bootstrap",
    "django_wsgi": "framework_bootstrap",
    "django_asgi": "framework_bootstrap",
    "django_manage": "framework_bootstrap",
    "celery_app_heuristic": "framework_bootstrap",
    "celery_app_cmd": "framework_bootstrap",
    "ruby_rack_config": "framework_bootstrap",
    "ruby_rails_application": "framework_bootstrap",
    "ruby_rails_environment": "framework_bootstrap",
    "ruby_procfile": "framework_bootstrap",
    "ruby_sidekiq_signal": "framework_bootstrap",
    # Migration/tooling entries: invoked by a build/release tool, not by the
    # application itself.
    "alembic_env": "migration_tooling_entry",
    "alembic_ini": "migration_tooling_entry",
    "ruby_rake_file": "migration_tooling_entry",
    # Test bootstraps: collected and run by the test runner; "unreferenced"
    # is expected and not a sign of dead code.
    "pytest_test_file": "test_bootstrap",
    "unittest_main": "test_bootstrap",
}

# Path segments that suggest a script is a one-off research/analysis
# artifact rather than a maintained application entry point. Narrows
# "script_entry_point" to "research_or_analysis_script" when applicable;
# this is a path heuristic layered on top of the stronger seed evidence, so
# it only ever downgrades confidence, never invents a category from
# nothing.
_RESEARCH_PATH_HINTS = (
    "research/", "notebooks/", "notebook/", "experiments/", "experiment/",
    "scratch/", "sandbox/", "analysis/",
)


def _basename_no_ext(file_path: Optional[str]) -> str:
    if not isinstance(file_path, str) or not file_path:
        return ""
    stem = file_path.replace("\\", "/").rsplit("/", 1)[-1]
    if "." in stem:
        stem = stem.rsplit(".", 1)[0]
    return stem.lower()


def _node_label(nodes: Mapping[str, Any], nid: str) -> Dict[str, Any]:
    n = nodes.get(nid)
    if isinstance(n, Mapping):
        return {"file": n.get("file"), "name": n.get("name")}
    return {"file": None, "name": None}


def _classify_hub(in_deg: int, out_deg: int) -> str:
    if in_deg >= _MIN_HUB_DEGREE and out_deg >= _MIN_HUB_DEGREE:
        return "integration_hub"
    if in_deg >= _MIN_HUB_DEGREE and out_deg < _MIN_HUB_DEGREE:
        return "foundational_dependency"
    if out_deg >= _MIN_HUB_DEGREE and in_deg < _MIN_HUB_DEGREE:
        return "aggregator"
    return "leaf"


def _discovery_seeds_by_file(discovery_data: Any) -> Dict[str, List[Dict[str, Any]]]:
    """
    Flatten discovery_manifest.json's per-language `seeds` lists into
    file -> [seed, ...], keeping only seed kinds this module knows how to
    categorize. Each seed already carries confidence/evidence/source from
    analyzer/discovery_manifest.py's text/config scan.
    """
    by_file: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    if not isinstance(discovery_data, Mapping):
        return by_file

    for lang_key in ("python", "go", "java", "kotlin", "rust", "ruby"):
        lang_block = discovery_data.get(lang_key)
        if not isinstance(lang_block, Mapping):
            continue
        for seed in lang_block.get("seeds") or []:
            if not isinstance(seed, Mapping):
                continue
            kind = seed.get("kind")
            file_ = seed.get("file")
            if not (isinstance(kind, str) and isinstance(file_, str)):
                continue
            if kind not in _SEED_KIND_CATEGORY:
                continue
            by_file[file_].append(seed)

    return by_file


def _best_seed(seeds: List[Dict[str, Any]]) -> Dict[str, Any]:
    return max(seeds, key=lambda s: float(s.get("confidence", 0.0)))


def _is_research_path(file_path: str) -> bool:
    lowered = file_path.lower()
    return any(hint in lowered for hint in _RESEARCH_PATH_HINTS)


def _framework_entry_candidates(
    nodes: Mapping[str, Any],
    in_by_dst: Mapping[str, int],
    framework_entries: Optional[List[Mapping[str, Any]]],
) -> List[Tuple[int, float, str, Dict[str, Any]]]:
    """FW-03 (campaign PVIZ-FRAMEWORK-20261020): one entry point per node
    holding EXACT entry-kind framework registrations (RUNTIME_ENTRY,
    ROUTE_HANDLER, FILE_ROUTE, COMMAND_ENTRY, RPC_IMPLEMENTATION) with their
    exact symbol ids; ranked above discovery seeds (identity-exact)."""
    if not framework_entries:
        return []
    file_to_node: Dict[str, str] = {}
    for nid in sorted(nodes):
        n = nodes[nid]
        if not isinstance(n, Mapping):
            continue
        files = [n.get("file") if isinstance(n.get("file"), str) else nid, nid]
        for payload in (n.get("language_facts") or {}).values() if isinstance(n.get("language_facts"), Mapping) else ():
            if isinstance(payload, Mapping) and isinstance(payload.get("member_files"), list):
                files.extend(f for f in payload["member_files"] if isinstance(f, str))
        for f in files:
            file_to_node.setdefault(f, nid)
    grouped: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    for e in framework_entries:
        nid = file_to_node.get(str(e.get("file") or ""))
        if nid is not None:
            grouped[nid].append(e)
    out: List[Tuple[int, float, str, Dict[str, Any]]] = []
    for nid in sorted(grouped):
        rows = sorted(grouped[nid], key=lambda e: (str(e.get("symbol")), str(e.get("registration"))))
        kinds = sorted({str(e.get("kind")) for e in rows})
        frameworks = sorted({str(e.get("framework")) for e in rows})
        symbols = sorted({str(e.get("symbol")) for e in rows})
        out.append((4, 0.95, nid, {
            "node_id": nid,
            **_node_label(nodes, nid),
            "category": "framework_entry_point",
            "confidence": 0.95,
            "confidence_basis": "framework_registration",
            "evidence": [str(e.get("registration")) for e in rows[:5]],
            "evidence_total": len(rows),
            "source": "framework_registration",
            "in_degree": int(in_by_dst.get(nid, 0)),
            "symbols": symbols[:5],
            "symbols_total": len(symbols),
            "registration_kinds": kinds,
            "frameworks": frameworks,
            "reason": (
                f"exact framework registration(s) {', '.join(kinds)} by {', '.join(frameworks)} "
                "bind declarations of this node (framework section, EXACT status)"
            ),
        }))
    return out


def _find_entry_points(
    nodes: Mapping[str, Any],
    in_by_dst: Mapping[str, int],
    discovery_data: Any = None,
    framework_entries: Optional[List[Mapping[str, Any]]] = None,
) -> List[Dict[str, Any]]:
    seeds_by_file = _discovery_seeds_by_file(discovery_data)
    candidates: List[Tuple[int, float, str, Dict[str, Any]]] = list(
        _framework_entry_candidates(nodes, in_by_dst, framework_entries)
    )
    seeded_files: set = set()

    for nid, n in nodes.items():
        if not isinstance(n, Mapping):
            continue

        file_ = n.get("file") if isinstance(n.get("file"), str) else nid
        in_deg = int(in_by_dst.get(nid, 0))
        out_deg = n.get("dependencies_count")
        out_deg = int(out_deg) if isinstance(out_deg, int) else 0

        file_seeds = seeds_by_file.get(file_) or []
        if file_seeds:
            seeded_files.add(file_)
            seed = _best_seed(file_seeds)
            category = _SEED_KIND_CATEGORY[seed["kind"]]
            confidence = float(seed.get("confidence", 0.5))

            if category == "script_entry_point" and _is_research_path(file_):
                category = "research_or_analysis_script"

            # node_is_test() is a filename/path convention; pytest_test_file
            # is concrete text evidence (the manifest scanner matched
            # pytest's own collection convention). They should agree, but if
            # they ever disagree, trust the category derived for this
            # candidate list, not the test filter.
            candidates.append((
                3, confidence, nid,
                {
                    "node_id": nid,
                    **_node_label(nodes, nid),
                    "category": category,
                    "confidence": confidence,
                    "confidence_basis": "discovery_manifest_evidence",
                    "evidence": seed.get("evidence") or [],
                    "source": seed.get("source") or seed["kind"],
                    "in_degree": in_deg,
                    "reason": (
                        f"discovery scan matched '{seed['kind']}' "
                        f"({', '.join(seed.get('evidence') or []) or 'no further evidence recorded'})"
                    ),
                },
            ))

    for nid, n in nodes.items():
        if not isinstance(n, Mapping) or node_is_test(n):
            continue

        file_ = n.get("file") if isinstance(n.get("file"), str) else nid
        if file_ in seeded_files:
            continue  # already covered by stronger discovery-manifest evidence above

        in_deg = int(in_by_dst.get(nid, 0))
        if in_deg > 0:
            continue

        out_deg = n.get("dependencies_count")
        out_deg = int(out_deg) if isinstance(out_deg, int) else 0

        basename = _basename_no_ext(file_)
        name_hit = basename in _ENTRY_POINT_BASENAMES

        # Zero in-repo importers alone is weak evidence (dead code and entry
        # points look identical from the import graph); only surface it as a
        # likely entry point when either a conventional name matches or the
        # node still does real work (has outgoing dependencies).
        if not name_hit and out_deg == 0:
            continue

        confidence = 0.6 if name_hit else 0.35
        category = "unknown_script_root"
        reason = (
            "unreferenced in-repo and matches a conventional entry-point "
            "filename, but no concrete text/config evidence was found "
            "(heuristic, not a declared entrypoint)"
            if name_hit
            else "unreferenced in-repo with outgoing dependencies (script-like), "
            "but no concrete text/config evidence was found (weak heuristic)"
        )
        candidates.append((
            1 if name_hit else 0,
            confidence,
            nid,
            {
                "node_id": nid,
                **_node_label(nodes, nid),
                "category": category,
                "confidence": confidence,
                "confidence_basis": "filename_and_degree_heuristic",
                "evidence": [],
                "source": "architecture_heuristic",
                "in_degree": in_deg,
                "reason": reason,
            },
        ))

    candidates.sort(key=lambda t: (-t[0], -t[1], t[2]))
    return [c[3] for c in candidates[:_MAX_LIST]]


def _find_cycles(nodes: Mapping[str, Any]) -> List[Dict[str, Any]]:
    groups: Dict[Any, List[str]] = defaultdict(list)
    for nid, n in nodes.items():
        if not isinstance(n, Mapping):
            continue
        scc_id = n.get("scc_id")
        scc_size = n.get("scc_size")
        if scc_id is None or not isinstance(scc_size, int) or scc_size <= 1:
            continue
        groups[scc_id].append(nid)

    out = [
        {"scc_id": sid, "size": len(members), "members": sorted(members)}
        for sid, members in groups.items()
        if len(members) > 1
    ]
    out.sort(key=lambda g: -g["size"])
    return out[:_MAX_LIST]


def _directory_prefix(file_path: Optional[str], depth: int = 2) -> Optional[str]:
    if not isinstance(file_path, str) or not file_path:
        return None
    parts = file_path.replace("\\", "/").split("/")
    dir_parts = parts[:-1]  # exclude the filename itself
    if not dir_parts:
        return None  # top-level file, not a package/directory cluster
    return "/".join(dir_parts[:depth])


def _fallback_directory_clusters(
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    """
    When the zones subsystem has not produced package-level groupings (it is
    opt-in and can be skipped depending on repository shape), fall back to a
    directory-prefix clustering so `clusters` is never silently empty on a
    multi-directory repository. This is coarser than zones but costs nothing
    extra: it reuses the file paths already present on every node.
    """
    node_to_cluster: Dict[str, str] = {}
    members: Dict[str, List[str]] = defaultdict(list)

    for nid, n in nodes.items():
        if not isinstance(n, Mapping):
            continue
        prefix = _directory_prefix(n.get("file") or nid)
        if not prefix:
            continue
        node_to_cluster[nid] = prefix
        members[prefix].append(nid)

    # A directory with only one member is not a meaningful cluster.
    members = {k: v for k, v in members.items() if len(v) > 1}
    if not members:
        return []

    internal = defaultdict(int)
    external_in = defaultdict(int)
    external_out = defaultdict(int)

    for e in edges:
        if not isinstance(e, Mapping):
            continue
        s, d = e.get("src"), e.get("dst")
        if not (isinstance(s, str) and isinstance(d, str)):
            continue
        cs, cd = node_to_cluster.get(s), node_to_cluster.get(d)
        if not cs or not cd or cs not in members or cd not in members:
            continue
        if cs == cd:
            internal[cs] += 1
        else:
            external_out[cs] += 1
            external_in[cd] += 1

    clusters = []
    for prefix, member_ids in members.items():
        ext_in = external_in.get(prefix, 0)
        ext_out = external_out.get(prefix, 0)
        if ext_in >= _MIN_HUB_DEGREE and ext_out < 2:
            role = "shared_foundation"
        elif ext_out >= _MIN_HUB_DEGREE and ext_in < 2:
            role = "consumer_boundary"
        elif ext_in == 0 and ext_out == 0:
            role = "isolated_subsystem"
        else:
            role = "coupled_subsystem"
        clusters.append({
            "zone_id": prefix,
            "package": prefix,
            "kind": "directory_fallback",
            "basis": "directory_prefix",
            "caveat": (
                "Zones were unavailable, so this cluster is a directory-path "
                "prefix grouping, not a dependency-derived boundary. "
                "Directory layout does not necessarily reflect architecture - "
                "treat `role` here as weaker evidence than a `by-package` cluster."
            ),
            "level": None,
            "members": len(member_ids),
            "internal_edges": internal.get(prefix, 0),
            "external_in": ext_in,
            "external_out": ext_out,
            "role": role,
        })

    clusters.sort(key=lambda c: -c["members"])
    return clusters[:_MAX_LIST]


def _build_clusters(
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
    zones: List[Mapping[str, Any]],
) -> List[Dict[str, Any]]:
    if not zones:
        return _fallback_directory_clusters(nodes, edges)

    node_to_zone: Dict[str, str] = {}
    zone_meta: Dict[str, Dict[str, Any]] = {}

    for z in zones:
        if not isinstance(z, Mapping):
            continue
        zid = z.get("zone_id")
        members = z.get("member_files") or []
        if not (isinstance(zid, str) and zid and isinstance(members, list)):
            continue
        valid_members = [m for m in members if isinstance(m, str)]
        for m in valid_members:
            node_to_zone.setdefault(m, zid)
        zone_meta[zid] = {
            "zone_id": zid,
            "package": z.get("package"),
            "kind": z.get("kind"),
            "level": z.get("level"),
            "members": len(valid_members),
        }

    internal = defaultdict(int)
    external_in = defaultdict(int)
    external_out = defaultdict(int)

    for e in edges:
        if not isinstance(e, Mapping):
            continue
        s, d = e.get("src"), e.get("dst")
        if not (isinstance(s, str) and isinstance(d, str)):
            continue
        zs, zd = node_to_zone.get(s), node_to_zone.get(d)
        if not zs or not zd:
            continue
        if zs == zd:
            internal[zs] += 1
        else:
            external_out[zs] += 1
            external_in[zd] += 1

    clusters = []
    for zid, meta in zone_meta.items():
        ext_in = external_in.get(zid, 0)
        ext_out = external_out.get(zid, 0)
        if ext_in >= _MIN_HUB_DEGREE and ext_out < 2:
            role = "shared_foundation"
        elif ext_out >= _MIN_HUB_DEGREE and ext_in < 2:
            role = "consumer_boundary"
        elif ext_in == 0 and ext_out == 0:
            role = "isolated_subsystem"
        else:
            role = "coupled_subsystem"
        clusters.append({
            **meta,
            "basis": "package_dependency_zones",
            "internal_edges": internal.get(zid, 0),
            "external_in": ext_in,
            "external_out": ext_out,
            "role": role,
        })

    clusters.sort(key=lambda c: -c["members"])
    return clusters[:_MAX_LIST]


def _test_adjacency(
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
    in_by_dst: Mapping[str, int],
) -> Dict[str, Any]:
    """
    Static import/call adjacency between test-like files and the modules
    they touch.

    IMPORTANT: this is NOT test coverage. It only reflects whether a test
    file imports or references a module at the top of its dependency graph
    (a statically observed edge) - it has no idea whether that module's
    code paths are actually exercised, whether the test asserts anything
    meaningful, or whether the module is reached indirectly (via fixtures,
    dependency injection, dynamic imports, or a helper the test calls into).
    A module with a direct test edge is "referenced by a test file"; a
    module without one is "not referenced by a test file" - it may still be
    exercised indirectly and thoroughly, or not at all. Treat
    `no_direct_test_reference_high_fanin` as a prioritized list of modules
    worth checking for *any* test reference, not a confirmed gap.
    """
    referenced: set = set()
    for e in edges:
        if not isinstance(e, Mapping):
            continue
        s, d = e.get("src"), e.get("dst")
        if not (isinstance(s, str) and isinstance(d, str)):
            continue
        sn = nodes.get(s)
        dn = nodes.get(d)
        if isinstance(sn, Mapping) and isinstance(dn, Mapping):
            if node_is_test(sn) and not node_is_test(dn):
                referenced.add(d)

    unreferenced_hubs: List[Dict[str, Any]] = []
    for nid, n in nodes.items():
        if not isinstance(n, Mapping) or node_is_test(n):
            continue
        if nid in referenced:
            continue
        in_deg = int(in_by_dst.get(nid, 0))
        if in_deg >= _MIN_HUB_DEGREE:
            unreferenced_hubs.append({"node_id": nid, "importers": in_deg, **_node_label(nodes, nid)})

    unreferenced_hubs.sort(key=lambda h: -h["importers"])

    non_test_nodes = [nid for nid, n in nodes.items() if isinstance(n, Mapping) and not node_is_test(n)]
    return {
        "basis": "static_import_adjacency",
        "caveat": (
            "Counts direct static edges from test-like files to non-test "
            "modules. This is adjacency, not coverage: it cannot see "
            "indirect reach (fixtures, DI, dynamic import, call-through "
            "helpers) and says nothing about assertion quality or line/"
            "branch execution."
        ),
        "non_test_nodes": len(non_test_nodes),
        "non_test_nodes_with_direct_test_reference": len(referenced & set(non_test_nodes)),
        "no_direct_test_reference_high_fanin": unreferenced_hubs[:_MAX_LIST],
    }


def build_architecture(
    *,
    nodes: Mapping[str, Any],
    edges: List[Mapping[str, Any]],
    zones: List[Mapping[str, Any]],
    discovery_data: Any = None,
    framework_entries: Optional[List[Mapping[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Precomputed architectural reasoning over the canonical node/edge graph.

    Every field here is reconstructible from `nodes` + `edges` + `zones`
    (+ discovery_manifest seeds, for entry points) with their own code; this
    section exists so an agent does not have to write that code to get
    oriented.

    All roles here are derived purely from the *static* import/inherit
    graph plus, for entry points, text/config evidence gathered during
    discovery. None of it is a dynamic trace: a node with zero observed
    edges was not observed to be isolated at runtime, it simply has no
    statically detected import/inherit relationship in this graph - see
    `isolated_nodes[].caveat`.
    """
    out_by_src, in_by_dst = edge_counts_from_edges(edges)

    hubs: List[Dict[str, Any]] = []
    isolated: List[Dict[str, Any]] = []

    for nid, n in nodes.items():
        if not isinstance(n, Mapping) or node_is_test(n):
            continue
        in_deg = int(in_by_dst.get(nid, 0))
        out_deg = int(out_by_src.get(nid, 0))
        role = _classify_hub(in_deg, out_deg)
        if role == "leaf":
            if in_deg == 0 and out_deg == 0:
                isolated.append({
                    "node_id": nid,
                    **_node_label(nodes, nid),
                    "basis": "no_observed_static_edges",
                    "caveat": (
                        "No import/inherit edge was observed to or from this "
                        "node in the static graph. That is not the same as "
                        "semantic isolation: it may be loaded dynamically, "
                        "referenced by string/path (plugin, config, "
                        "entry_points), used only from outside this repo, or "
                        "simply dead code - the graph alone cannot "
                        "distinguish these."
                    ),
                })
            continue
        hubs.append({
            "node_id": nid,
            **_node_label(nodes, nid),
            "in_degree": in_deg,
            "out_degree": out_deg,
            "role": role,
            "basis": "observed_static_degree",
        })

    hubs.sort(key=lambda h: -(h["in_degree"] + h["out_degree"]))

    return {
        "summary": (
            "Precomputed architectural roles derived from the node/edge graph: "
            "integration hubs (high fan-in and fan-out, risky to change), "
            "foundational dependencies (high fan-in, low fan-out, safe-ish leaf stores), "
            "aggregators (high fan-out, low fan-in, orchestration/glue code), "
            "entry points (categorized by concrete discovery-manifest evidence "
            "where available, else a weaker filename/degree heuristic - see "
            "each entry's confidence_basis), "
            "cycles (mutually dependent module groups), and cluster boundaries "
            "(from zones when available, else a directory-prefix fallback - "
            "see each cluster's `kind`)."
        ),
        "hubs": hubs[:_MAX_LIST],
        "entry_points": _find_entry_points(nodes, in_by_dst, discovery_data, framework_entries),
        "cycles": _find_cycles(nodes),
        "clusters": _build_clusters(nodes, edges, zones),
        "isolated_nodes": isolated[:_MAX_LIST],
        "test_association": _test_adjacency(nodes, edges, in_by_dst),
    }
