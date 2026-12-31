# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rails_adapter.py
"""
Rails reference adapter (FW-04, pass F01).

`ruby_rails_hook_metadata(analysis, events=[...])` (analyzer/ruby/
ruby_ancestry.py) records one event per exact credit it gives; this module
turns those events into framework facts WITHOUT re-resolving anything, so
the records and the method_ownership `raw_metadata` leaves (the leaf
projection of the same credits) cannot diverge:

  route events     ROUTE_HANDLER, mechanism dsl_call, site = the routes file
                   (`<routes file>#<file>` caller, the Ruby call graph's
                   file-body caller id), attributes.route = verb, path,
                   controller#action, path_status (EXACT for an unscoped
                   literal path; PARTIAL inside namespace/scope/resource
                   blocks or engine mounts, whose prefix composition is
                   FW-11), join key (`~` marked when PARTIAL)
  callback events  LIFECYCLE_HOOK, mechanism dsl_call, attributes.callback =
                   verb, phase, registering class, receiving class; the
                   class body has no call-graph caller id, so the record is
                   anchored on its target

Registrar proof (model sec. 1 rule 2, DSL/file convention): Rails must be
detected (manifest Gemfile and/or `require "rails..."`) in the Ruby
manifest scope holding the registering site. Without it every event is a
`registrar_unproven` diagnostics row -- the legacy leaf credit is unchanged
either way (liveness `legacy_leaf`).
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

ADAPTER = "rails_reference@1"

_RESOURCES = {
    "index": ("GET", ""), "create": ("POST", ""), "new": ("GET", "/new"), "show": ("GET", "/:id"),
    "edit": ("GET", "/:id/edit"), "update": ("PATCH", "/:id"), "destroy": ("DELETE", "/:id"),
}
_RESOURCE = {
    "show": ("GET", ""), "create": ("POST", ""), "new": ("GET", "/new"), "edit": ("GET", "/edit"),
    "update": ("PATCH", ""), "destroy": ("DELETE", ""),
}


def _s(x: Any) -> str:
    return "" if x is None else str(x)


def _phase(verb: str, leaf: str) -> str:
    if leaf == "callback_condition":
        return "condition"
    if verb.startswith("validate") or "validation" in verb:
        return "validation"
    for p in ("before", "after", "around"):
        if p in verb:
            return p
    return "callback"


def _join(method: str, path: str, exact: bool) -> str:
    from core.build_pipeline.py_crosstalk_contract import join_http

    key = join_http(method, path, canon_params=True)
    return key if exact else key.replace(f"http:{method.upper()}:", f"http:{method.upper()}:~", 1)


def _route_rows(ev: Mapping[str, Any]) -> List[Dict[str, Any]]:
    route = ev.get("route") or {}
    kind = _s(route.get("kind"))
    action = _s(ev.get("action"))
    scoped = bool(
        route.get("scoped") or route.get("scope_module") or route.get("scope_controller")
        or route.get("module_option") or ev.get("engine")
    )
    rows: List[Tuple[str, str]] = []
    if kind in ("resources", "resource"):
        names = [_s(n) for n in route.get("names") or () if _s(n)] or [_s(route.get("name"))]
        seg = _s(ev.get("controller_path")).rsplit("/", 1)[-1]
        name = names[0] if len(names) == 1 else (seg if seg in names else "")
        table = _RESOURCES if kind == "resources" else _RESOURCE
        if action in table and name:
            method, suffix = table[action]
            rows.append((method, f"/{name}{suffix}"))
            if action == "update":
                rows.append(("PUT", f"/{name}{suffix}"))
        else:
            scoped = True
            rows.append(("GET", ""))
    else:
        if kind == "root":
            methods, path = ["GET"], "/"
        elif kind == "match":
            vias = [_s(v).upper() for v in route.get("via") or ()]
            methods = ["ANY"] if "ALL" in vias else sorted(vias)
            path = "/" + _s(route.get("path")).lstrip("/")
        else:
            methods, path = [kind.upper()], "/" + _s(route.get("path")).lstrip("/")
        rows.extend((m, path) for m in methods)
    out: List[Dict[str, Any]] = []
    for method, path in rows:
        exact = not scoped and bool(path)
        attr: Dict[str, Any] = {
            "protocol": "http", "method": method,
            "controller_action": f"{_s(ev.get('controller_path'))}#{action}",
            "path_status": ff.EXACT if exact else (ff.PARTIAL if path else ff.UNRESOLVED),
        }
        if path:
            attr["path"] = path if exact else "{?}" + path
            attr["join"] = _join(method, path, exact)
        if ev.get("engine"):
            attr["engine"] = _s(ev.get("engine"))
        out.append(attr)
    return out


def rails_registrations(
    events: Sequence[Mapping[str, Any]], detection: Any,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    # A class-body callback credits its target once per receiving class
    # (the registering class and each internal subclass); one record per
    # (site, target, leaf) keeps the receivers as a sorted list.
    merged: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    ordered: List[Mapping[str, Any]] = []
    for ev in events:
        if ev.get("source") != "callback":
            ordered.append(ev)
            continue
        key = (_s(ev.get("site_file")), int(ev.get("line") or 0), _s(ev.get("verb")), _s(ev.get("file")),
               _s(ev.get("fq")), _s(ev.get("leaf")))
        if key not in merged:
            merged[key] = {**ev, "receiver_classes": set()}
            ordered.append(merged[key])
        merged[key]["receiver_classes"].add(_s(ev.get("receiver_class")))
    for ev in ordered:
        target = f"{_s(ev.get('file'))}#{_s(ev.get('fq'))}"
        leaf = _s(ev.get("leaf"))
        if ev.get("source") == "route":
            route = ev.get("route") or {}
            site_file = _s(route.get("_site_file"))
            loc = route.get("loc") if isinstance(route.get("loc"), Mapping) else {}
            line = int(loc.get("line") or 0) or None
            registrar = f"rails:routes.{_s(route.get('kind'))}"
            site = {"file": site_file, "line": line, "caller_symbol": f"{site_file}#<file>" if site_file else None,
                    "registrar": registrar}
            proven = bool(site_file) and detection is not None and detection.detected_for_file("rails", site_file, "gem")
            if not proven:
                diags.append(ff.registrar_unproven_row(
                    framework="rails", language="ruby", kind="ROUTE_HANDLER", site=site,
                    raw=f"{_s(route.get('kind'))} -> {_s(ev.get('controller_path'))}#{_s(ev.get('action'))}",
                    rule="rails.routes",
                ))
                continue
            for attr in _route_rows(ev):
                regs.append(ff.make_registration(
                    framework="rails", language="ruby", kind="ROUTE_HANDLER", mechanism="dsl_call",
                    site=site, target={"status": ff.EXACT, "symbol": target, "target_kind": "callable"},
                    adapter=ADAPTER, rule=f"rails.routes.{leaf}",
                    inputs=["rubyextract.rails.dsl.routes", "ruby_ancestry"],
                    attributes={"route": attr, "rails_leaf": {"leaf": leaf}},
                    registrar_leaf=_s(route.get("kind")) or "route", liveness="legacy_leaf",
                ))
        elif ev.get("source") == "callback":
            verb = _s(ev.get("verb"))
            site_file = _s(ev.get("site_file"))
            site = {"file": site_file, "line": int(ev.get("line") or 0) or None,
                    "registrar": f"rails:{verb}", "registrar_class": _s(ev.get("registrar_class"))}
            proven = bool(site_file) and detection is not None and detection.detected_for_file("rails", site_file, "gem")
            if not proven:
                diags.append(ff.registrar_unproven_row(
                    framework="rails", language="ruby", kind="LIFECYCLE_HOOK", site=site,
                    raw=f"{verb} :{_s(ev.get('name'))}", rule="rails.callbacks",
                ))
                continue
            regs.append(ff.make_registration(
                framework="rails", language="ruby", kind="LIFECYCLE_HOOK", mechanism="dsl_call",
                site=site, target={"status": ff.EXACT, "symbol": target, "target_kind": "callable"},
                adapter=ADAPTER, rule=f"rails.callbacks.{leaf}",
                inputs=["rubyextract.ancestry.hooks", "ruby_ancestry"],
                attributes={"callback": {
                    "verb": verb, "phase": _phase(verb, leaf), "role": "condition" if leaf == "callback_condition" else "callback",
                    "registrar_class": _s(ev.get("registrar_class")),
                    "receiver_classes": sorted(ev.get("receiver_classes") or ()),
                }, "rails_leaf": {"leaf": leaf}},
                registrar_leaf=verb, liveness="legacy_leaf",
            ))
    return regs, diags


def leaf_projection(events: Sequence[Mapping[str, Any]]) -> Dict[Tuple[str, str], Tuple[str, ...]]:
    """The raw_metadata view of the events: (file, fq) -> sorted leaves;
    equal to ruby_rails_hook_metadata's return value (parity tests)."""
    out: Dict[Tuple[str, str], set] = {}
    for ev in events:
        out.setdefault((_s(ev.get("file")), _s(ev.get("fq"))), set()).add(_s(ev.get("leaf")))
    return {k: tuple(sorted(v)) for k, v in out.items()}
