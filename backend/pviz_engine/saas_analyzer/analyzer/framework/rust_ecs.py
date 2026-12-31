# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_ecs.py
"""
Bevy ECS (FP19 ECS_SYSTEM / ECS_ACCESS, FW-28, campaign
PVIZ-FRAMEWORK-20261020, pass F08).

ECS is data-oriented scheduling: the scheduler runs systems by schedule
label and data-access sets; no caller/callee relation exists between
systems, so nothing here is a call or a file edge.

Registrar proof: a Bevy name is proven when it expands through the file's
own `use` aliases (or a fully qualified path) to a Bevy crate (`bevy`,
`bevy_app`, `bevy_ecs`, `bevy_internal`), or when it is a documented
`bevy::prelude` name brought in by a Bevy prelude glob (`use
bevy::prelude::*`) that the file does not declare itself; AND the file's
Cargo manifest scope detects Bevy. A local `struct Query` / `struct App`
never proves anything (control).

App values   `App::new()` / `App::empty()` (and builder chains on them via
             the helper's `recv_call` links), a `let` binding of one
             (`recv_binding`), or a fn parameter typed `&mut App` (a
             `Plugin::build(&self, app: &mut App)` body, a helper fn).
add_systems  `app.add_systems(<schedule>, <systems>)`: the arguments are
             read by a bounded token scan of the call (rust_tokens; the
             helper flattens tuples to text). Every leaf system is one
             ECS_SYSTEM registration (target = the fn resolved by the Rust
             resolver: EXACT / AMBIGUOUS / EXTERNAL; a parameter is
             UNRESOLVED `parameter_value`, a local value / loop variable
             `dynamic_expression`, a closure `unsupported_form`) with
             attributes.ecs {schedule, schedule_status (EXACT for a proven
             built-in label / OnEnter(..) / an internal label type, else
             PARTIAL), sets, run_if, before, after, ordering_status} and
             attributes.schedule (FP12 shape). `.chain()` orders successive
             tuple members; `.before(x)` / `.after(x)` name a system (EXACT
             id) or a set label (kept as text, PARTIAL); `.run_if(c)`
             conditions are scheduler-run systems too (role run_condition).
ECS_ACCESS   per EXACT system fn, from its parameter TYPES (no body
             analysis): `Query<D, F>` / `Single<D, F>` data `&T` read,
             `&mut T` / `Mut<T>` write, `Option<&T>` / `Ref<T>` read, filters
             `With / Changed / Added / Or` (mode filter) and `Without`
             (mode exclude); `Res<T>` / `NonSend<T>` read, `ResMut<T>` /
             `NonSendMut<T>` write, `EventReader<E>` read, `EventWriter<E>`
             write, `ParamSet<(..)>` members, `Option<Res..>`. Relations
             (src = system, dst = the component / resource / event TYPE: an
             internal type id, or `ext:<path>` for a proven external type)
             are EXACT only; an unprovable wrapper or type stays in the
             registration's `access` list with its status, never a relation.
Plugins      `impl Plugin for T` (trait proven) -> LIFECYCLE_HOOK on
             `build` / `ready` / `finish` / `cleanup` (type_contract) +
             FRAMEWORK_LIFECYCLE; `add_plugins(..)` members are listed on the
             app entry (EXACT internal type / EXTERNAL Bevy plugin).
Entry        `.run()` on a proven App value -> RUNTIME_ENTRY entry_kind app
             (target = the fn that runs the app).
Declarations `#[derive(Component | Resource | Event | Bundle | States)]`
             structs / enums -> ECS_COMPONENT declarations (ecs_kind).

Not modelled (contract): observers / triggers, `World` exclusive-system
parameter internals, system sets' own ordering (`configure_sets`), schedule
runners, closure systems' parameter types, run-time state transitions.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import rust_tokens as rt
from analyzer_store import framework_facts as ff

ADAPTER = "rust.ecs@1"
_INPUTS = ("rustparser.calls", "rustparser.params", "rust.use_paths", "rust.source_text")
BEVY_CRATES = ("bevy", "bevy_app", "bevy_ecs", "bevy_internal")
SCHEDULES = frozenset({"Startup", "PreStartup", "PostStartup", "First", "PreUpdate", "StateTransition", "Update",
                       "PostUpdate", "Last", "FixedFirst", "FixedPreUpdate", "FixedUpdate", "FixedPostUpdate",
                       "FixedLast", "SpawnScene", "Main", "FixedMain", "RunFixedMainLoop"})
STATE_SCHEDULES = frozenset({"OnEnter", "OnExit", "OnTransition"})
_WRAPPERS = {"Query": "query", "Single": "query", "Populated": "query", "Res": "resource", "ResMut": "resource",
             "NonSend": "resource", "NonSendMut": "resource", "EventReader": "event", "EventWriter": "event",
             "Commands": "commands", "Local": "local", "ParamSet": "param_set", "Option": "option"}
_WRITE_WRAPPERS = {"ResMut", "NonSendMut", "EventWriter"}
# documented `bevy::prelude` names a prelude glob provides (bounded list)
PRELUDE = frozenset(set(_WRAPPERS) | SCHEDULES | STATE_SCHEDULES | {
    "App", "Plugin", "PluginGroup", "DefaultPlugins", "MinimalPlugins", "With", "Without", "Changed", "Added",
    "Or", "Ref", "Mut", "Has", "AnyOf", "Entity", "Component", "Resource", "Event", "Bundle", "States",
    "SystemSet", "ScheduleLabel", "IntoSystemConfigs", "Time", "Transform", "GlobalTransform", "Camera2d",
    "Camera3d", "Camera", "Name", "Children", "Parent", "Visibility", "Assets", "Handle", "Image", "Mesh",
    "Window", "ButtonInput", "KeyCode", "MouseButton", "Sprite", "Text", "Node", "Color", "Vec2", "Vec3",
    "Quat", "Timer", "TimerMode", "AssetServer", "State", "NextState", "in_state", "World",
})
PLUGIN_PHASES = {"build": 1, "ready": 2, "finish": 3, "cleanup": 4}
_APP_CTORS = {"App::new", "App::empty", "App::default"}
_DERIVE_KINDS = {"Component": "component", "Resource": "resource", "Event": "event", "Bundle": "bundle",
                 "States": "states"}


def _norm_type(t: str) -> str:
    s = re.sub(r"\s*([<>(),&:;\[\]'])\s*", r"\1", str(t or "").strip())
    s = re.sub(r"&mut(?=[A-Za-z_(\[])", "&mut ", s)
    return re.sub(r"\s+", " ", s)


def _parse_type(s: str) -> Tuple[str, List[str]]:
    """`Name<a,b>` -> (Name, [a, b]); `(a,b)` -> ("()", [a, b]); `&mut T`
    -> ("&mut", [T]); `&T` -> ("&", [T]); `&'a T` keeps the lifetime out."""
    s = s.strip()
    if s.startswith("&"):
        rest = re.sub(r"^&('[A-Za-z_]+\s*)?", "", s)
        if rest.startswith("mut "):
            return "&mut", [rest[4:].strip()]
        return "&", [rest.strip()]
    if s.startswith("(") and s.endswith(")"):
        return "()", [p for p, _o in rt.split_top(s[1:-1], angle=True)]
    m = re.match(r"^([A-Za-z_][A-Za-z0-9_:]*)\s*<(.*)>$", s, re.S)
    if m:
        return m.group(1), [p for p, _o in rt.split_top(m.group(2), angle=True)
                            if not re.match(r"^'[A-Za-z_]+$", p)]
    return s, []


class _Node:
    __slots__ = ("kind", "path", "raw", "items", "mods", "off")

    def __init__(self, kind: str, raw: str, off: int, path: Optional[str] = None,
                 items: Optional[List["_Node"]] = None) -> None:
        self.kind, self.raw, self.off, self.path = kind, raw, off, path
        self.items = items or []
        self.mods: List[Tuple[str, List[Tuple[str, int]]]] = []


def _parse_systems(text: str, off: int, depth: int = 0) -> _Node:
    """System-config expression text -> node tree (tuples, paths, method
    modifiers). Unparseable text is an `other` node."""
    t = text.strip()
    lead = len(text) - len(text.lstrip())
    off += lead
    if depth > 8:
        return _Node("other", t, off)
    i = 0
    node: Optional[_Node] = None
    if t.startswith("("):
        close = rt.matching(t, 0)
        if close is None:
            return _Node("other", t, off)
        parts = rt.split_top(t[1:close], angle=True)
        inner = t[1:close]
        if len(parts) == 1 and not inner.rstrip().endswith(","):
            node = _parse_systems(parts[0][0], off + 1 + parts[0][1], depth + 1)
        else:
            node = _Node("tuple", t[:close + 1], off, items=[_parse_systems(p, off + 1 + o, depth + 1) for p, o in parts])
        i = close + 1
    elif t.startswith("|") or t.startswith("move ") or t.startswith("move|"):
        return _Node("closure", t[:80], off)
    else:
        m = re.match(r"(?:::)?[A-Za-z_][A-Za-z0-9_]*(?:\s*::\s*(?:<[^<>]*>|[A-Za-z_][A-Za-z0-9_]*))*", t)
        if not m:
            return _Node("other", t[:80], off)
        p = rt.plain_path(m.group(0))
        if p is None:
            return _Node("other", t[:80], off)
        node = _Node("system", m.group(0), off, path=p)
        i = m.end()
    while i < len(t):
        m = re.compile(r"\s*\.\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:::\s*<[^()]*?>\s*)?\(").match(t, i)
        if not m:
            break
        close = rt.matching(t, m.end() - 1)
        if close is None:
            break
        node.mods.append((m.group(1), [(a, off + m.end() + o) for a, o in rt.split_top(t[m.end():close], angle=True)]))
        i = close + 1
    if t[i:].strip():
        return _Node("other", t[:80], off)
    return node


def rust_ecs(*, parse_cache: Mapping[str, Any], calls: Sequence[Any] = (), detection: Any = None,
             scan_root: Any = None, **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer.framework.rust_adapter import _caller_symbol, _Resolver
    from analyzer.framework.rust_persistence import _Rust
    from analyzer_store.call_graph_types import make_symbol_id

    base = _Rust(parse_cache=parse_cache, calls=calls, detection=detection, scan_root=scan_root)
    pc = base.pc
    if not any(base.detected("bevy", f) for f in pc):
        return {}
    res = _Resolver(parse_cache)
    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    decls: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    first: Dict[Tuple[str, int, str, str], List[Any]] = {}
    for rc in calls or ():
        first.setdefault((rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or "")), []).append(rc)

    def bevy_path(fid: str, written: str) -> Optional[str]:
        w = re.sub(r"::<[^<>]*>", "", str(written or "").replace(" ", "")).lstrip(":")
        if not w:
            return None
        head, sep, rest = w.partition("::")
        uses = base.uses.get(fid, {})
        if head in uses:
            full = uses[head] + (sep + rest if sep else "")
            return full if full.split("::", 1)[0] in BEVY_CRATES else None
        if head in base.local_items.get(fid, set()):
            return None
        if head in BEVY_CRATES:
            return w
        if head in PRELUDE and any(g.split("::", 1)[0] in BEVY_CRATES for g in base.globs.get(fid, ())):
            return f"bevy::prelude::{w}"
        return None

    def is_bevy(fid: str, written: str, leaf: str) -> bool:
        full = bevy_path(fid, written)
        return bool(full) and full.rsplit("::", 1)[-1] == leaf

    # ---- item indexes -------------------------------------------------------------------
    fn_items: Dict[str, Tuple[str, Any]] = {}       # symbol -> (file, fn item)
    for fid in sorted(pc):
        pf = pc[fid]
        for fn in getattr(pf, "functions", None) or ():
            if getattr(fn, "in_fn", False) or tuple(getattr(fn, "lexical_module_path", ()) or ()):
                continue
            fn_items[make_symbol_id(fid, name=str(fn.name))] = (fid, fn)
        for impl in getattr(pf, "impls", None) or ():
            if getattr(impl, "in_fn", False) or tuple(getattr(impl, "lexical_module_path", ()) or ()):
                continue
            tname = str(getattr(impl, "target", "") or "").split("<", 1)[0].strip()
            for m in getattr(impl, "methods_rich", None) or ():
                fn_items.setdefault(make_symbol_id(fid, qualifier_chain=[tname], name=str(m.name)), (fid, m))

    def enclosing_fn(fid: str, call: Any) -> Optional[Any]:
        owner = getattr(call, "caller_owner", None)
        name = str(getattr(call, "caller_name", "") or "")
        sym = make_symbol_id(fid, qualifier_chain=[owner] if owner else [], name=name)
        hit = fn_items.get(sym)
        return hit[1] if hit else None

    def params_of(fn: Any) -> List[Tuple[str, str]]:
        out = []
        for p in getattr(fn, "params_rich", None) or ():
            nm = str(getattr(p, "name", "") or "").replace("mut ", "").strip()
            out.append((nm, _norm_type(str(getattr(p, "ty", "") or ""))))
        return out

    def type_id(fid: str, ty: str) -> Tuple[Optional[str], str]:
        """(type key, status) of a component / resource / event type."""
        name = ty.split("<", 1)[0].strip()
        p = rt.plain_path(name)
        if p is None:
            return None, ff.UNRESOLVED
        sym = base.struct_symbol(fid, p)
        if sym is None:
            full = base.full(fid, p)
            mod, _, nm = full.rpartition("::")
            f2 = base.file_of_mod.get(mod) if mod else (fid if nm in base.local_items.get(fid, set()) else None)
            if f2 and nm in {str(e.name) for e in getattr(pc[f2], "enums", None) or ()}:
                sym = make_symbol_id(f2, name=nm)
        if sym is not None:
            return sym, ff.EXACT
        bp = bevy_path(fid, p)
        if bp:
            return f"ext:{bp}", ff.EXTERNAL
        full = res.expand(fid, p)
        if full and "::" in full and p.split("::", 1)[0] in base.uses.get(fid, {}):
            return f"ext:{full}", ff.EXTERNAL
        return None, ff.UNRESOLVED

    def query_data(fid: str, ty: str, out: List[Dict[str, Any]], param: str, *, filt: bool = False,
                   optional: bool = False, depth: int = 0) -> None:
        if depth > 6:
            return
        head, args = _parse_type(ty)
        leaf = head.rsplit("::", 1)[-1]
        if head in ("&", "&mut") and args:
            tid, st = type_id(fid, args[0])
            out.append({"param": param, "param_kind": "query", "mode": "write" if head == "&mut" else "read",
                        "type": args[0], "type_id": tid, "type_status": st, **({"optional": True} if optional else {})})
            return
        if head == "()":
            for a in args:
                query_data(fid, a, out, param, filt=filt, optional=optional, depth=depth + 1)
            return
        if leaf in ("Option",) and args and is_bevy_or_std(fid, head):
            query_data(fid, args[0], out, param, filt=filt, optional=True, depth=depth + 1)
            return
        if leaf in ("Ref", "Mut", "With", "Without", "Changed", "Added", "Has") and args and is_bevy(fid, head, leaf):
            mode = {"Ref": "read", "Mut": "write", "Without": "exclude", "Has": "filter"}.get(leaf, "filter")
            tid, st = type_id(fid, args[0])
            out.append({"param": param, "param_kind": "query", "mode": mode, "type": args[0], "type_id": tid,
                        "type_status": st, "wrapper": leaf, **({"optional": True} if optional else {})})
            return
        if leaf in ("Or", "AnyOf") and args and is_bevy(fid, head, leaf):
            for a in args:
                query_data(fid, a, out, param, filt=filt, optional=optional, depth=depth + 1)
            return
        if leaf == "Entity" and is_bevy(fid, head, leaf):
            return
        out.append({"param": param, "param_kind": "query", "mode": "unknown", "type": ty, "type_status": ff.UNRESOLVED})

    def is_bevy_or_std(fid: str, head: str) -> bool:
        return head in ("Option", "std::option::Option", "core::option::Option") and \
            "Option" not in base.local_items.get(fid, set())

    def access_of(fid: str, ty: str, param: str, out: List[Dict[str, Any]], depth: int = 0) -> None:
        head, args = _parse_type(ty)
        leaf = head.rsplit("::", 1)[-1]
        if head in ("&", "&mut") or depth > 4:
            return
        if leaf == "Option" and args and is_bevy_or_std(fid, head):
            before = len(out)
            access_of(fid, args[0], param, out, depth + 1)
            for row in out[before:]:
                row["optional"] = True
            return
        if leaf not in _WRAPPERS or leaf == "Option":
            return
        if not is_bevy(fid, head, leaf):
            out.append({"param": param, "param_kind": _WRAPPERS[leaf], "wrapper": leaf, "type": ty,
                        "wrapper_status": ff.UNRESOLVED, "reason": "registrar_unproven"})
            return
        kind = _WRAPPERS[leaf]
        if kind == "query":
            if args:
                query_data(fid, args[0], out, param)
            for a in args[1:]:
                query_data(fid, a, out, param, filt=True)
            return
        if kind == "param_set":
            if args:
                h2, members = _parse_type(args[0])
                for mm in (members if h2 == "()" else [args[0]]):
                    access_of(fid, mm, param, out, depth + 1)
            return
        if kind in ("resource", "event") and args:
            tid, st = type_id(fid, args[0])
            out.append({"param": param, "param_kind": kind, "wrapper": leaf,
                        "mode": "write" if leaf in _WRITE_WRAPPERS else "read",
                        "type": args[0], "type_id": tid, "type_status": st})
            return
        if kind == "commands":
            out.append({"param": param, "param_kind": "commands", "wrapper": leaf, "mode": "write",
                        "type": "Commands", "type_status": ff.EXTERNAL, "note": "deferred_structural_changes"})

    # ---- call-site tables ---------------------------------------------------------------
    texts: Dict[str, Tuple[str, List[int]]] = {}

    def text_of(fid: str) -> Tuple[str, List[int]]:
        if fid not in texts:
            base.text(fid)
            t = rt.strip_comments(base.raw_texts.get(fid, ""))
            texts[fid] = (t, rt.line_offsets(t))
        return texts[fid]

    def proven_ctor(fid: str, call: Any) -> bool:
        path = str(getattr(call, "callee_path", "") or "").replace(" ", "")
        if not any(path == c or path.endswith("::" + c) for c in _APP_CTORS):
            return False
        csym = _caller_symbol(fid, call)
        hits = first.get((fid, int(getattr(call, "line", 0) or 0), csym, path)) or []
        if hits and not all(h.status == "EXTERNAL" for h in hits):
            return False
        head = path.rsplit("::", 1)[0]
        return is_bevy(fid, head, "App")

    app_values: Dict[str, Dict[Tuple[int, int], str]] = {}

    def app_proof(fid: str, call: Any, sites: Mapping[Tuple[int, int], Any]) -> Optional[str]:
        cur: Any = call
        for _ in range(64):
            rc = getattr(cur, "recv_call", None)
            rb = getattr(cur, "recv_binding", None)
            if isinstance(rc, Mapping):
                nxt = sites.get((int(rc.get("line") or 0), int(rc.get("col") or 0)))
                if nxt is None:
                    return None
                if str(getattr(nxt, "kind", "")) == "call":
                    return "app_constructor" if proven_ctor(fid, nxt) else None
                cur = nxt
                continue
            if isinstance(rb, (list, tuple)) and len(rb) == 2:
                nxt = sites.get((int(rb[0]), int(rb[1])))
                if nxt is not None and str(getattr(nxt, "kind", "")) == "call":
                    return "app_binding" if proven_ctor(fid, nxt) else None
                return None
            recv = str(getattr(cur, "receiver", "") or "").strip()
            if re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", recv):
                fn = enclosing_fn(fid, cur)
                for nm, ty in params_of(fn) if fn is not None else ():
                    if nm == recv:
                        h, a = _parse_type(ty)
                        inner = a[0] if h in ("&", "&mut") and a else ty
                        return "app_parameter" if is_bevy(fid, inner, "App") else None
            return None
        return None

    # ---- plugins (type contract) --------------------------------------------------------
    plugin_types: Dict[str, Dict[str, Any]] = {}     # type id -> {file, methods}
    for fid in sorted(pc):
        if not base.detected("bevy", fid):
            continue
        for impl in getattr(pc[fid], "impls", None) or ():
            trait = str(getattr(impl, "trait_name", "") or "")
            if not trait or trait.rsplit("::", 1)[-1] != "Plugin":
                continue
            tname = str(getattr(impl, "target", "") or "").split("<", 1)[0].strip()
            nested = getattr(impl, "in_fn", False) or tuple(getattr(impl, "lexical_module_path", ()) or ())
            if not is_bevy(fid, trait, "Plugin"):
                diags.append(ff.registrar_unproven_row(
                    framework="bevy", language="rust", kind="LIFECYCLE_HOOK",
                    site={"file": fid, "caller_symbol": make_symbol_id(fid, name=tname)},
                    raw=f"impl {trait} for {tname}", rule=f"{ADAPTER}.plugin_unproven"))
                continue
            if nested:
                continue
            tid = make_symbol_id(fid, name=tname)
            plugin_types[tid] = {"file": fid, "name": tname, "methods": [str(m.name) for m in getattr(impl, "methods_rich", None) or ()]}

    # ---- calls: add_systems / add_plugins / run --------------------------------------------
    plugin_adders: Dict[str, List[str]] = {}
    systems_seen: Dict[str, Tuple[str, Any]] = {}
    app_runs: List[Tuple[str, Any, str]] = []
    app_info: Dict[str, Dict[str, Any]] = {}          # caller fn -> {plugins, schedules}
    def schedule_label(fid: str, txt: str) -> Dict[str, Any]:
        t = txt.strip()
        p = rt.plain_path(t)
        if p is not None:
            leaf = p.rsplit("::", 1)[-1]
            if leaf in SCHEDULES and is_bevy(fid, p, leaf):
                return {"kind": "ecs_schedule", "value": leaf, "schedule_status": ff.EXACT, "label_kind": "builtin"}
            sym = base.struct_symbol(fid, p)
            if sym:
                return {"kind": "ecs_schedule", "value": p, "schedule_status": ff.EXACT, "label_kind": "custom",
                        "label_type": sym}
            return {"kind": "ecs_schedule", "value": p, "schedule_status": ff.PARTIAL, "label_kind": "unproven"}
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_:]*)\s*\((.*)\)$", t, re.S)
        if m and m.group(1).rsplit("::", 1)[-1] in STATE_SCHEDULES and is_bevy(fid, m.group(1), m.group(1).rsplit("::", 1)[-1]):
            inner = rt.plain_path(m.group(2))
            val = f"{m.group(1).rsplit('::', 1)[-1]}({inner or '{?}'})"
            return {"kind": "ecs_schedule", "value": val, "schedule_status": ff.EXACT if inner else ff.PARTIAL,
                    "label_kind": "state"}
        return {"kind": "ecs_schedule", "value": "{?}", "schedule_status": ff.PARTIAL, "label_kind": "dynamic",
                "raw": t[:80]}

    def resolve_system(fid: str, call: Any, node: _Node, pnames: set) -> Dict[str, Any]:
        if node.kind == "closure":
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "closure"}
        if node.kind != "system" or not node.path:
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": node.raw[:80]}
        path = node.path
        if "::" not in path and path in pnames:
            return {"status": ff.UNRESOLVED, "reason": "parameter_value", "raw": path}
        st, reason, sym, possible = res.resolve(fid, call, path)
        if st == "RESOLVED_INTERNAL" and sym:
            return {"status": ff.EXACT, "symbol": sym, "reason": reason}
        if st == "AMBIGUOUS" and len(possible) >= 2:
            return {"status": ff.AMBIGUOUS, "candidates": possible, "reason": reason}
        if st == "EXTERNAL":
            full = bevy_path(fid, path) or res.expand(fid, path)
            if full:
                return {"status": ff.EXTERNAL, "external_symbol": full, "reason": reason}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": path, "resolver_reason": reason}

    def emit_systems(fid: str, call: Any, csym: str, line: int, col: int, root: _Node,
                     schedule: Mapping[str, Any], pnames: set, text: str, offs: List[int], proof: str) -> None:
        leaves: List[Tuple[_Node, Dict[str, Any]]] = []

        def ref(txt: str) -> Dict[str, Any]:
            n = _parse_systems(txt, 0)
            if n.kind == "system" and n.path:
                t = resolve_system(fid, call, n, pnames)
                if t["status"] == ff.EXACT:
                    return {"system": t["symbol"], "status": ff.EXACT}
                sset = set_id(n.path)
                if sset:
                    return {"set": sset, "status": ff.EXACT}
                return {"label": n.path, "status": ff.PARTIAL}
            m = re.match(r"^([A-Za-z_][A-Za-z0-9_:]*)\s*\(", txt.strip())
            return {"label": txt.strip()[:80], "status": ff.PARTIAL,
                    **({"label_fn": m.group(1)} if m else {})}

        def walk(n: _Node, inherited: Dict[str, List[Any]]) -> List[List[_Node]]:
            ctx = {k: list(v) for k, v in inherited.items()}
            chained = False
            for mname, margs in n.mods:
                if mname in ("chain", "chain_ignore_deferred"):
                    chained = True
                elif mname == "before":
                    ctx["before"] += [ref(a) for a, _o in margs]
                elif mname == "after":
                    ctx["after"] += [ref(a) for a, _o in margs]
                elif mname in ("run_if", "distributive_run_if"):
                    ctx["run_if"] += [(a, o) for a, o in margs]
                elif mname == "in_set":
                    ctx["sets"] += [a.strip()[:80] for a, _o in margs]
                else:
                    ctx["other"] += [mname]
            if n.kind == "tuple":
                groups = [walk(it, ctx) for it in n.items]
                flat = [x for g in groups for grp in g for x in grp]
                if chained:
                    for i in range(1, len(groups)):
                        prev = [x for grp in groups[i - 1] for x in grp]
                        cur = [x for grp in groups[i] for x in grp]
                        for x in cur:
                            x_ctx = node_ctx[id(x)]
                            x_ctx["chain_after"] += prev
                        for x in prev:
                            node_ctx[id(x)]["chain_before"] += cur
                return [flat]
            node_ctx[id(n)] = dict(ctx, chain_after=[], chain_before=[])
            leaves.append((n, node_ctx[id(n)]))
            return [[n]]

        def set_id(path: str) -> Optional[str]:
            """An internal system-set label TYPE (`#[derive(SystemSet)]`)."""
            sym = base.struct_symbol(fid, path)
            if sym is None:
                full = base.full(fid, path)
                mod, _, nm = full.rpartition("::")
                f2 = base.file_of_mod.get(mod) if mod else (fid if nm in base.local_items.get(fid, set()) else None)
                if f2 and nm in {str(e.name) for e in getattr(pc[f2], "enums", None) or ()}:
                    sym = make_symbol_id(f2, name=nm)
            if sym is None and "::" in path:
                # the usual label is a VARIANT of the set enum (`in_set(Phase::Simulate)`): the set is its enum
                return set_id(path.rsplit("::", 1)[0])
            return sym

        node_ctx: Dict[int, Dict[str, Any]] = {}
        walk(root, {"before": [], "after": [], "run_if": [], "sets": [], "other": []})
        targets = {id(n): resolve_system(fid, call, n, pnames) for n, _c in leaves}

        def order_ref(x: _Node) -> Dict[str, Any]:
            t = targets[id(x)]
            return {"system": t["symbol"], "status": ff.EXACT} if t["status"] == ff.EXACT else \
                {"label": x.raw[:80], "status": ff.PARTIAL}

        for n, c in leaves:
            tgt = targets[id(n)]
            before = c["before"] + [order_ref(x) for x in c["chain_before"]]
            after = c["after"] + [order_ref(x) for x in c["chain_after"]]
            conds = []
            for ctext, coff in c["run_if"]:
                cn = _parse_systems(ctext, coff)
                ct = resolve_system(fid, call, cn, pnames)
                conds.append({k: v for k, v in ct.items() if k in ("status", "symbol", "candidates", "external_symbol",
                                                                    "raw", "reason")})
                if ct["status"] == ff.EXACT or (cn.kind == "system" and ct["status"] in (ff.AMBIGUOUS,)):
                    register(fid, csym, line, col, ct, schedule, role="run_condition", proof=proof,
                             extra={"condition_of": tgt.get("symbol") or n.raw[:80]}, off=coff, offs=offs)
            ordering_refs = before + after
            ecs = {"schedule": schedule["value"], "schedule_status": schedule["schedule_status"],
                   "label_kind": schedule.get("label_kind"), "role": "system", "app_proof": proof,
                   "sets": sorted(set(c["sets"])), "run_if": conds,
                   "set_ids": sorted({x for x in (set_id(rt.plain_path(t) or "") if rt.plain_path(t) else None
                                                  for t in c["sets"]) if x}),
                   "before": _dedupe(before), "after": _dedupe(after),
                   "ordering_status": ff.EXACT if all(r.get("status") == ff.EXACT for r in ordering_refs) else ff.PARTIAL}
            if c["other"]:
                ecs["modifiers"] = sorted(set(c["other"]))
            register(fid, csym, line, col, tgt, schedule, role="system", proof=proof, ecs=ecs, off=n.off, offs=offs)

    def register(fid: str, csym: str, line: int, col: int, tgt: Mapping[str, Any], schedule: Mapping[str, Any], *,
                 role: str, proof: str, ecs: Optional[Dict[str, Any]] = None, extra: Optional[Mapping[str, Any]] = None,
                 off: Optional[int] = None, offs: Optional[List[int]] = None) -> None:
        e = dict(ecs or {"schedule": schedule["value"], "schedule_status": schedule["schedule_status"],
                         "label_kind": schedule.get("label_kind"), "role": role, "app_proof": proof})
        e.update(extra or {})
        target = {k: v for k, v in tgt.items() if k in ("status", "symbol", "candidates", "external_symbol", "raw",
                                                        "reason", "resolver_reason")}
        if target.get("status") == ff.EXACT:
            hit = fn_items.get(str(target["symbol"]))
            access: List[Dict[str, Any]] = []
            if hit is not None:
                for nm, ty in params_of(hit[1]):
                    if nm in ("self", "&self", "&mut self"):
                        continue
                    access_of(hit[0], ty, nm, access)
            e["access"] = access
            systems_seen.setdefault(str(target["symbol"]), (fid, access))
        sline = rt.line_of(offs, off) if (off is not None and offs) else line
        regs.append(ff.make_registration(
            framework="bevy", language="rust", kind="ECS_SYSTEM", mechanism="imperative_call",
            site={"file": fid, "line": line, "col": col, "caller_symbol": csym,
                  "registrar": "bevy::app::App::add_systems", "system_line": sline},
            target=target, adapter=ADAPTER, rule=f"bevy.add_systems.{role}", inputs=_INPUTS,
            attributes={"ecs": e, "schedule": {k: v for k, v in schedule.items() if k != "label_type"}},
            registrar_leaf="add_systems",
        ))

    for fid in sorted(pc):
        pf = pc[fid]
        if not base.detected("bevy", fid):
            continue
        sites: Dict[Tuple[int, int], Any] = {}
        for call in getattr(pf, "calls", None) or ():
            if getattr(call, "pos", None):
                sites[(int(call.pos[0]), int(call.pos[1]))] = call
        text, offs = text_of(fid)
        for call in getattr(pf, "calls", None) or ():
            if str(getattr(call, "kind", "")) != "method_call" or not getattr(call, "pos", None):
                continue
            mname = str(getattr(call, "method_name", "") or "")
            if mname not in ("add_systems", "add_plugins", "run"):
                continue
            proof = app_proof(fid, call, sites)
            csym = _caller_symbol(fid, call)
            line, col = int(call.pos[0]), int(call.pos[1])
            if proof is None:
                if mname == "add_systems":
                    diags.append(ff.registrar_unproven_row(
                        framework="bevy", language="rust", kind="ECS_SYSTEM",
                        site={"file": fid, "line": line, "col": col, "caller_symbol": csym},
                        raw=f"{getattr(call, 'receiver', '')}.add_systems", rule=f"{ADAPTER}.app_unproven"))
                continue
            info = app_info.setdefault(csym, {"plugins": [], "schedules": []})
            if mname == "run":
                app_runs.append((fid, call, csym))
                continue
            args = rt.call_args_at(text, offs, line, col, mname)
            if args is None:
                diags.append({"framework": "bevy", "language": "rust", "kind": "ECS_SYSTEM",
                              "status": ff.UNRESOLVED, "reason": "unsupported_form",
                              "site": {"file": fid, "line": line, "caller_symbol": csym},
                              "raw": mname, "rule": f"bevy.{mname}.token_scan"})
                continue
            if mname == "add_plugins":
                for ptxt, _o in (args[:1]):
                    node = _parse_systems(ptxt, 0)
                    members = node.items if node.kind == "tuple" else [node]
                    for mnode in members:
                        head = mnode.path or ""
                        if mnode.kind != "system" or not head:
                            m2 = re.match(r"\s*([A-Za-z_][A-Za-z0-9_:]*)\s*(?:\{|\()", mnode.raw)
                            head = rt.plain_path(m2.group(1)) if m2 else ""
                            if head and head.rsplit("::", 1)[-1] in ("new", "default"):
                                head = head.rsplit("::", 1)[0]
                        row: Dict[str, Any] = {"raw": mnode.raw[:80]}
                        sym = base.struct_symbol(fid, head) if head else None
                        if sym and sym in plugin_types:
                            row.update(plugin=sym, status=ff.EXACT)
                            plugin_adders.setdefault(sym, []).append(csym)
                        elif head and bevy_path(fid, head):
                            row.update(external_symbol=bevy_path(fid, head), status=ff.EXTERNAL)
                        elif sym:
                            row.update(plugin=sym, status=ff.UNRESOLVED, reason="plugin_impl_not_found")
                        else:
                            row.update(status=ff.UNRESOLVED, reason="dynamic_expression")
                        info["plugins"].append(row)
                continue
            # ---- add_systems
            if len(args) < 2:
                continue
            sched_txt = args[0][0]
            schedule = schedule_label(fid, sched_txt)
            info["schedules"].append(schedule["value"])
            root = _parse_systems(args[1][0], args[1][1])
            fn = enclosing_fn(fid, call)
            pnames = {nm for nm, _t in params_of(fn)} if fn is not None else set()
            emit_systems(fid, call, csym, line, col, root, schedule, pnames, text, offs, proof)

    for fid, call, csym in app_runs:
        info = app_info.get(csym) or {"plugins": [], "schedules": []}
        regs.append(ff.make_registration(
            framework="bevy", language="rust", kind="RUNTIME_ENTRY", mechanism="imperative_call",
            site={"file": fid, "line": int(call.pos[0]), "col": int(call.pos[1]), "caller_symbol": csym,
                  "registrar": "bevy::app::App::run"},
            target={"status": ff.EXACT, "symbol": csym, "reason": "bevy_app_runner"}, adapter=ADAPTER,
            rule="bevy.App.run", inputs=_INPUTS,
            attributes={"entry": {"entry_kind": "app", "runtime": "bevy",
                                  "plugins": sorted(info["plugins"], key=lambda r: ff._canonical(r)),
                                  "schedules": sorted(set(info["schedules"]))}},
            registrar_leaf="run",
        ))
    # ---- plugin lifecycle -------------------------------------------------------------------
    for tid, p in sorted(plugin_types.items()):
        for mname in p["methods"]:
            if mname not in PLUGIN_PHASES:
                continue
            msym = make_symbol_id(p["file"], qualifier_chain=[p["name"]], name=mname)
            adders = sorted(set(plugin_adders.get(tid) or ()))
            regs.append(ff.make_registration(
                framework="bevy", language="rust", kind="LIFECYCLE_HOOK", mechanism="type_contract",
                site={"file": p["file"], "caller_symbol": tid, "registrar": "bevy::app::Plugin"},
                target={"status": ff.EXACT, "symbol": msym, "reason": "rust_trait_contract_method"},
                adapter=ADAPTER, rule="bevy.Plugin", inputs=_INPUTS,
                attributes={"lifecycle": {"phase": mname, "rank": PLUGIN_PHASES[mname], "owner": tid,
                                          "contract": "bevy::app::Plugin", "added_by": adders,
                                          "added": bool(adders)}},
                registrar_leaf=mname,
            ))
            rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": tid, "dst": msym, "status": ff.EXACT,
                         "framework": "bevy", "language": "rust", "order": PLUGIN_PHASES[mname],
                         "order_status": ff.EXACT, "attributes": {"phase": mname}})
    # ---- ECS_ACCESS relations -------------------------------------------------------------
    seen_rel: set = set()
    for sym in sorted(systems_seen):
        _f, access = systems_seen[sym]
        for a in access:
            tid = a.get("type_id")
            if not tid or a.get("mode") in (None, "unknown") or a.get("type_status") not in (ff.EXACT, ff.EXTERNAL):
                continue
            key = (sym, tid, a["mode"], a.get("param_kind"))
            if key in seen_rel:
                continue
            seen_rel.add(key)
            attrs = {"mode": a["mode"], "param_kind": a.get("param_kind"), "param": a.get("param"),
                     "type_status": a.get("type_status")}
            if a.get("optional"):
                attrs["optional"] = True
            rels.append({"kind": "ECS_ACCESS", "src": sym, "dst": tid, "status": ff.EXACT, "framework": "bevy",
                         "language": "rust", "attributes": attrs})
    # ---- ECS component / resource / event declarations ------------------------------------
    for fid in sorted(pc):
        if not base.detected("bevy", fid):
            continue
        for coll in ("structs", "enums"):
            for it in getattr(pc[fid], coll, None) or ():
                if getattr(it, "in_fn", False) or tuple(getattr(it, "lexical_module_path", ()) or ()):
                    continue
                kinds = []
                for d in getattr(it, "derives", None) or ():
                    dd = str(d).replace(" ", "")
                    leaf = dd.rsplit("::", 1)[-1]
                    if leaf in _DERIVE_KINDS and is_bevy(fid, dd, leaf):
                        kinds.append(_DERIVE_KINDS[leaf])
                if not kinds:
                    continue
                decls.append({"kind": "ECS_COMPONENT", "framework": "bevy", "language": "rust",
                              "symbol": make_symbol_id(fid, name=str(it.name)), "status": ff.EXACT,
                              "attributes": {"name": str(it.name), "ecs_kinds": sorted(set(kinds))},
                              "evidence": {"file": fid, "marker": "derive", "rule": "bevy.derive", "adapter": ADAPTER}})
    return {"registrations": regs, "relations": rels, "declarations": decls, "diagnostics": diags}


def _dedupe(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        out.setdefault(ff._canonical(r), dict(r))
    return [out[k] for k in sorted(out)]
