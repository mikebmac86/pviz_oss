# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_ui_macros.py
"""
Rust UI macro-DSL components (FP10 COMPONENT / COMPONENT_USES, FW-28,
campaign PVIZ-FRAMEWORK-20261020, pass F08): Leptos, Dioxus, Yew.

Declarations (EXACT, from items the parser reports)
  Leptos  `#[component] fn Name(props..) -> impl IntoView`
  Dioxus  `#[component] fn Name(props..) -> Element`
  Yew     `#[function_component(Name)] fn name(..) -> Html` (the component
          is the fn; its tag name is the attribute argument when given) and
          `impl Component for T` struct components (+ LIFECYCLE_HOOK on the
          contract methods create / changed / update / view / rendered /
          destroy, FRAMEWORK_LIFECYCLE owner -> hook).
  Registrar proof: the attribute / trait path expands through the file's
  `use` aliases (or a framework prelude glob providing a name the file does
  not declare) to the framework crate, and the Cargo manifest scope
  detects the framework; otherwise a registrar_unproven row.

Uses (PARTIAL by design)
  `view! {..}` (Leptos), `rsx! {..}` (Dioxus) and `html! {..}` (Yew) bodies
  are token trees the parser does not expand. A bounded token scan of the
  comment-stripped body (string literals blanked) collects component tags
  -- `<Name ..>` / `<path::Name ..>` (Leptos, Yew) and `Name { .. }`
  (Dioxus); lowercase tags are elements -- and resolves each through the
  Rust resolver from the enclosing fn (EXACT internal fn / type), the
  framework prelude (EXTERNAL, e.g. leptos_router `<Route>`), else
  UNRESOLVED external_unknown. Only EXACT uses become COMPONENT_USES
  relations (src = the enclosing fn / method, aggregated with a use count,
  `scan_status: PARTIAL`); the others are diagnostics rows. The scan never
  expands macros: tags produced by nested user macros, conditional
  fragments built outside the macro, and dynamic components are not
  observed, so the use set is a lower bound (contract: PARTIAL).

Not modelled: client-side routing (`<Route path=.. view=..>`,
`#[derive(Routable)]`, yew_router `#[at]`), props flow, signals /
reactivity, Yew agents, Dioxus hooks.
"""
from __future__ import annotations

import re
from types import SimpleNamespace
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework import rust_tokens as rt
from analyzer_store import framework_facts as ff

ADAPTER = "rust.ui_macros@1"
_INPUTS = ("rustparser.attributes", "rust.use_paths", "rust.source_text")
# framework -> (crates, component attribute leaves, macro, tag syntax)
FRAMEWORKS = {
    "leptos": (("leptos",), ("component",), "view", "angle"),
    "dioxus": (("dioxus", "dioxus_core", "dioxus_core_macro"), ("component",), "rsx", "brace"),
    "yew": (("yew",), ("function_component",), "html", "angle"),
}
_KNOWN = {"component", "function_component", "view", "rsx", "html", "Component"}
YEW_HOOKS = {"create": 1, "changed": 2, "update": 3, "view": 4, "rendered": 5, "destroy": 9}
_ANGLE_TAG = re.compile(r"<\s*((?:[a-z_][a-z0-9_]*\s*::\s*)*[A-Z][A-Za-z0-9_]*)")
_BRACE_TAG = re.compile(r"(?<![A-Za-z0-9_:.\"'])((?:[a-z_][a-z0-9_]*\s*::\s*)*[A-Z][A-Za-z0-9_]*)\s*\{")


def _blank_strings(text: str) -> str:
    out = list(text)
    i = 0
    while i < len(text):
        j = rt._skip_literal(text, i)
        if j != i:
            for k in range(i + 1, j - 1):
                if out[k] != "\n":
                    out[k] = " "
            i = j
            continue
        i += 1
    return "".join(out)


def rust_ui_macros(*, parse_cache: Mapping[str, Any], calls: Sequence[Any] = (), detection: Any = None,
                   scan_root: Any = None, **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer.framework.rust_adapter import _Resolver
    from analyzer.framework.rust_persistence import _Rust
    from analyzer_store.call_graph_types import make_symbol_id

    base = _Rust(parse_cache=parse_cache, calls=calls, detection=detection, scan_root=scan_root)
    pc = base.pc
    if not any(base.detected(fw, f) for fw in FRAMEWORKS for f in pc):
        return {}
    res = _Resolver(parse_cache)
    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    decls: Dict[str, Dict[str, Any]] = {}
    diags: List[Dict[str, Any]] = []

    def proven(fid: str, written: str, fw: str) -> bool:
        crates = FRAMEWORKS[fw][0]
        return any(base.proven(fid, written, c, _KNOWN) for c in crates)

    def declare(sym: str, fw: str, *, name: str, kind: str, fid: str, marker: str, rule: str,
                extra: Optional[Mapping[str, Any]] = None) -> None:
        if sym in decls:
            return
        attrs: Dict[str, Any] = {"name": name, "component_kind": kind}
        attrs.update(extra or {})
        decls[sym] = {"kind": "COMPONENT", "framework": fw, "language": "rust", "symbol": sym, "status": ff.EXACT,
                      "attributes": attrs, "evidence": {"file": fid, "marker": marker, "rule": rule, "adapter": ADAPTER}}

    # ---- declarations ---------------------------------------------------------------------
    for fid in sorted(pc):
        pf = pc[fid]
        fws = [fw for fw in FRAMEWORKS if base.detected(fw, fid)]
        for fn in getattr(pf, "functions", None) or ():
            if getattr(fn, "in_fn", False) or tuple(getattr(fn, "lexical_module_path", ()) or ()):
                continue
            for a in getattr(fn, "attrs", None) or ():
                aname = str(getattr(a, "name", "") or "").replace(" ", "")
                leaf = aname.rsplit("::", 1)[-1]
                cands = [fw for fw, spec in FRAMEWORKS.items() if leaf in spec[1]]
                if not cands:
                    continue
                hit = next((fw for fw in cands if fw in fws and proven(fid, aname, fw)), None)
                if hit is None:
                    if any(fw in fws for fw in cands):
                        diags.append(ff.registrar_unproven_row(
                            framework=next(fw for fw in cands if fw in fws), language="rust", kind="COMPONENT",
                            site={"file": fid, "caller_symbol": make_symbol_id(fid, name=str(fn.name))},
                            raw=f"#[{aname}] fn {fn.name}", rule=f"{ADAPTER}.attribute_unproven"))
                    continue
                props = [str(getattr(p, "name", "") or "").replace("mut ", "").strip()
                         for p in getattr(fn, "params_rich", None) or ()]
                extra: Dict[str, Any] = {"props": [p for p in props if p and p != "self"]}
                tag = str(fn.name)
                if hit == "yew":
                    m = re.search(r"\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\)", str(getattr(a, "tokens", "") or ""))
                    if m:
                        tag = m.group(1)
                    extra["tag"] = tag
                declare(make_symbol_id(fid, name=str(fn.name)), hit, name=tag, kind="function", fid=fid,
                        marker=f"#[{aname}]", rule=f"{hit}.component_attribute", extra=extra)
        # Yew struct components
        if "yew" not in fws:
            continue
        for impl in getattr(pf, "impls", None) or ():
            trait = str(getattr(impl, "trait_name", "") or "").replace(" ", "")
            if trait.rsplit("::", 1)[-1] != "Component" or getattr(impl, "in_fn", False) \
                    or tuple(getattr(impl, "lexical_module_path", ()) or ()):
                continue
            tname = str(getattr(impl, "target", "") or "").split("<", 1)[0].strip()
            tid = make_symbol_id(fid, name=tname)
            if not proven(fid, trait, "yew"):
                diags.append(ff.registrar_unproven_row(
                    framework="yew", language="rust", kind="COMPONENT", site={"file": fid, "caller_symbol": tid},
                    raw=f"impl {trait} for {tname}", rule=f"{ADAPTER}.trait_unproven"))
                continue
            declare(tid, "yew", name=tname, kind="type", fid=fid, marker="impl yew::Component",
                    rule="yew.component_trait")
            for m in getattr(impl, "methods_rich", None) or ():
                mname = str(getattr(m, "name", "") or "")
                if mname not in YEW_HOOKS:
                    continue
                msym = make_symbol_id(fid, qualifier_chain=[tname], name=mname)
                regs.append(ff.make_registration(
                    framework="yew", language="rust", kind="LIFECYCLE_HOOK", mechanism="type_contract",
                    site={"file": fid, "caller_symbol": tid, "registrar": "yew::html::Component"},
                    target={"status": ff.EXACT, "symbol": msym, "reason": "rust_trait_contract_method"},
                    adapter=ADAPTER, rule="yew.Component", inputs=_INPUTS,
                    attributes={"lifecycle": {"phase": mname, "rank": YEW_HOOKS[mname], "owner": tid,
                                              "contract": "yew::html::Component"}},
                    registrar_leaf=mname))
                rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": tid, "dst": msym, "status": ff.EXACT,
                             "framework": "yew", "language": "rust", "order": YEW_HOOKS[mname],
                             "order_status": ff.EXACT, "attributes": {"phase": mname}})

    # `#[function_component(Tag)]` generates the component type `Tag` in the
    # fn's own module: a same-file `<Tag/>` names that declaration
    gen_tags = {(str(d["evidence"]["file"]), str(d["attributes"].get("tag"))): sym for sym, d in decls.items()
                if d["framework"] == "yew" and d["attributes"].get("tag")}
    # ---- uses: bounded macro-body scans -------------------------------------------------
    uses: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    udiags: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
    for fid in sorted(pc):
        pf = pc[fid]
        fws = [fw for fw in FRAMEWORKS if base.detected(fw, fid)]
        if not fws:
            continue
        base.text(fid)
        text = rt.strip_comments(base.raw_texts.get(fid, ""))
        offs = rt.line_offsets(text)
        macros = {FRAMEWORKS[fw][2]: fw for fw in fws}
        if not any(re.search(r"\b" + mac + r"\s*!", text) for mac in macros):
            continue
        # fn bodies: module-level fns and impl methods (innermost wins)
        top = {str(f.name) for f in getattr(pf, "functions", None) or ()
               if not getattr(f, "in_fn", False) and not tuple(getattr(f, "lexical_module_path", ()) or ())}
        impls: List[Tuple[int, int, str]] = []
        for m in re.finditer(r"\bimpl\b", text):
            hit = rt.item_body(text, r"\bimpl\b(?:\s*<[^{;]*?>)?[^{;]*", m.start())
            if hit is None or hit[0] != m.start():
                continue
            head = text[m.start():hit[1]]
            mm = re.search(r"\bfor\s+([A-Za-z_][A-Za-z0-9_]*)", head) or \
                re.search(r"\bimpl\b(?:\s*<[^>]*>)?\s*([A-Za-z_][A-Za-z0-9_]*)", head)
            if mm:
                impls.append((hit[1], hit[2], mm.group(1)))
        bodies: List[Tuple[int, int, str, Optional[str]]] = []
        for m in re.finditer(r"\bfn\s+([A-Za-z_][A-Za-z0-9_]*)", text):
            hit = rt.item_body(text, r"\bfn\s+" + re.escape(m.group(1)) + r"\b", m.start())
            if hit is None or hit[0] != m.start():
                continue
            owner = next((o for s, e, o in impls if s < m.start() < e), None)
            bodies.append((hit[1], hit[2], m.group(1), owner))

        def enclosing(off: int) -> Optional[Tuple[str, Optional[str]]]:
            best = None
            for s, e, name, owner in bodies:
                if s < off < e and (owner is not None or name in top):
                    if best is None or (e - s) < (best[1] - best[0]):
                        best = (s, e, name, owner)
            return (best[2], best[3]) if best else None

        for mac, fw in sorted(macros.items()):
            for m in re.finditer(r"\b" + mac + r"(?=\s*!)", text):
                if not proven(fid, mac, fw):
                    diags.append(ff.registrar_unproven_row(
                        framework=fw, language="rust", kind="COMPONENT_USES",
                        site={"file": fid, "line": rt.line_of(offs, m.start())}, raw=f"{mac}!",
                        rule=f"{ADAPTER}.macro_unproven"))
                    continue
                grp = rt.macro_body(text, m.end())
                if grp is None:
                    continue
                encl = enclosing(m.start())
                if encl is None:
                    continue
                fname, owner = encl
                src = make_symbol_id(fid, qualifier_chain=[owner] if owner else [], name=fname)
                body = _blank_strings(text[grp[0] + 1:grp[1]])
                rx = _BRACE_TAG if FRAMEWORKS[fw][3] == "brace" else _ANGLE_TAG
                fake = SimpleNamespace(caller_name=fname, caller_owner=owner, caller_scope=None,
                                       lexical_scope_known=True, lexical_module_path=[])
                for tm in rx.finditer(body):
                    tag = re.sub(r"\s+", "", tm.group(1))
                    line = rt.line_of(offs, grp[0] + 1 + tm.start(1))
                    gen = gen_tags.get((fid, tag))
                    tgt = {"status": ff.EXACT, "symbol": gen, "reason": "yew_function_component_tag"} if gen else \
                        _resolve_tag(fid, fake, tag, fw, res, base, proven)
                    _use(uses, udiags, fw=fw, src=src, tag=tag, target=tgt, file=fid, line=line,
                         rule=f"{fw}.{mac}_macro_scan")
    for (_src, dst, _fw), rel in uses.items():
        rel["attributes"]["declared_component"] = dst in decls
    return {
        "registrations": regs,
        "relations": rels + [uses[k] for k in sorted(uses)],
        "declarations": [decls[k] for k in sorted(decls)],
        "diagnostics": diags + [udiags[k] for k in sorted(udiags, key=lambda k: tuple(str(x) for x in k))],
    }


def _resolve_tag(fid: str, fake: Any, tag: str, fw: str, res: Any, base: Any, proven: Any) -> Dict[str, Any]:
    st, reason, sym, possible = res.resolve(fid, fake, tag)
    if st == "RESOLVED_INTERNAL" and sym:
        return {"status": ff.EXACT, "symbol": sym, "reason": reason}
    if st == "AMBIGUOUS" and len(possible) >= 2:
        return {"status": ff.AMBIGUOUS, "candidates": possible, "reason": reason}
    tsym = base.struct_symbol(fid, tag)
    if tsym:
        return {"status": ff.EXACT, "symbol": tsym, "reason": "rust_type_path", "target_kind": "type"}
    full = res.expand(fid, tag)
    head = tag.split("::", 1)[0]
    if full and head in base.uses.get(fid, {}):
        return {"status": ff.EXTERNAL, "external_symbol": full, "reason": "use_path"}
    if "::" not in tag and head not in base.local_items.get(fid, set()) and \
            any(g.split("::", 1)[0].startswith(c) for c in FRAMEWORKS[fw][0] for g in base.globs.get(fid, ())):
        return {"status": ff.UNRESOLVED, "reason": "external_unknown", "note": "framework_glob_name"}
    return {"status": ff.UNRESOLVED, "reason": "external_unknown"}


def _use(uses: Dict[Tuple[str, str, str], Dict[str, Any]], udiags: Dict[Tuple[Any, ...], Dict[str, Any]], *,
         fw: str, src: str, tag: str, target: Mapping[str, Any], file: str, line: int, rule: str) -> None:
    status = str(target.get("status"))
    if status == ff.EXACT:
        key = (src, str(target["symbol"]), fw)
        slot = uses.get(key)
        if slot is None:
            slot = uses[key] = {"kind": "COMPONENT_USES", "src": src, "dst": str(target["symbol"]), "status": ff.EXACT,
                                "framework": fw, "language": "rust",
                                "attributes": {"tag": tag, "uses": 0, "file": file, "line": line, "rule": rule,
                                               "resolution": target.get("reason"), "scan": "bounded_token_scan",
                                               "scan_status": ff.PARTIAL}}
        slot["attributes"]["uses"] += 1
        return
    dkey = (file, src, tag, status, str(target.get("reason")), fw)
    row = udiags.get(dkey)
    if row is None:
        row = {"framework": fw, "language": "rust", "kind": "COMPONENT_USES", "status": status,
               "reason": str(target.get("reason") or ""), "site": {"file": file, "caller_symbol": src, "line": line},
               "raw": tag, "rule": rule, "count": 0, "scan_status": ff.PARTIAL}
        for k in ("candidates", "external_symbol", "note"):
            if target.get(k):
                row[k] = target[k] if not isinstance(target[k], list) else list(target[k])
        udiags[dkey] = row
    row["count"] += 1
