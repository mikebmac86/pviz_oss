# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/components.py
"""
Component model (FP10, FW-21, campaign PVIZ-FRAMEWORK-20261020, pass F04):
COMPONENT declarations and COMPONENT_USES relations for the TS/JS family.

  React / Preact / Solid   JSX elements (extract_components.jsx_record)
  Vue / Nuxt / Svelte /    template elements of ingested single-file
    Astro                  components (analyzer/ts/sfc.py)
  Lit                      `@customElement('x-y')` / `customElements.define`
                           classes; uses in `html`...`` templates
  Angular                  `@Component({selector})` classes (registrar
                           `Component` imported from @angular/core); uses in
                           inline `template:` and `templateUrl` HTML files

A use is NEVER a call: an EXACT use is a COMPONENT_USES relation (src = the
enclosing caller id for JSX / tagged templates, the SFC file id for SFC
templates, the component class for Angular templates; dst = the component
identity), aggregated per (src, dst) with a use count. Non-exact uses are
diagnostics rows (kind COMPONENT_USES) with their status:

  EXACT       a tag bound (lexical / import / export rules of the TS
              resolver, analyzer/framework/ts_values.py) to exactly one
              internal identity; an SFC default import names the SFC file;
              Vue `components: {X}` / global `app.component('X', X)`
              registrations; Nuxt auto-imported components/ (one file);
              custom-element tags with exactly one registered element
  AMBIGUOUS   the resolver's candidates; a Nuxt auto-import name or a
              custom-element tag with several registrations
  EXTERNAL    a package import (`<Link>` from next/link), framework
              built-ins (`<RouterLink>` with vue-router, `<NuxtLink>`)
  UNRESOLVED  dynamic components (`<component :is>`, `<svelte:component>`,
              a local `const Dyn = ..`), unbound names (external_unknown)

Pass F09 (FW-29): React root render entries. `createRoot(el).render(<App/>)`
(also through a `const root = createRoot(..)` binding) and `hydrateRoot(el,
<App/>)` from `react-dom/client`, and the legacy `ReactDOM.render(<App/>, el)`
/ `render(<App/>, el)` from `react-dom` (registrar proven by the package
import binding, never by the method name) -> a RUNTIME_ENTRY registration
(framework react, entry_kind root_render) whose target is the JSX root
element's identity under the same resolver rules as a JSX use; a local
`render` / `createRoot` registers nothing.

Intrinsic elements (lowercase HTML tags, `svg:rect`, framework built-ins
such as `<template>`, `<slot>`, `<svelte:head>`, `<Fragment>` in Astro)
produce no fact. Framework attribution needs proof: a JSX file is React /
Preact / Solid only by its own import of the package or a manifest
declaration in its npm scope (else no JSX fact at all); an SFC is only
ingested when its framework is detected (FW-20).
"""
from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer_store import framework_facts as ff

ADAPTER = "ts.components@1"
LANG = "typescript_javascript"

_JSX_FRAMEWORKS = (("solid", ("solid-js",)), ("preact", ("preact",)), ("react", ("react", "react-dom")))
_VUE_BUILTINS = frozenset({"component", "transition", "transition-group", "keep-alive", "teleport", "suspense",
                           "slot", "template", "Transition", "TransitionGroup", "KeepAlive", "Teleport",
                           "Suspense", "Component"})
_VUE_ROUTER_GLOBALS = {"RouterLink": "RouterLink", "RouterView": "RouterView", "router-link": "RouterLink",
                       "router-view": "RouterView"}
_NUXT_GLOBALS = frozenset({"NuxtLink", "NuxtPage", "NuxtLayout", "NuxtLoadingIndicator", "NuxtErrorBoundary",
                           "NuxtWelcome", "NuxtIsland", "NuxtRouteAnnouncer", "NuxtImg", "NuxtPicture",
                           "ClientOnly", "DevOnly", "NuxtClientFallback", "Body", "Head", "Html", "Meta",
                           "Title", "Link", "Style", "Base", "NoScript"})
_SVELTE_SPECIAL = frozenset({"svelte:head", "svelte:window", "svelte:document", "svelte:body", "svelte:options",
                             "svelte:fragment", "svelte:element", "svelte:boundary"})
_ASTRO_BUILTINS = frozenset({"Fragment", "slot"})
_LIT_PACKAGES = ("lit", "lit-element", "lit-html", "@lit/")
_KEBAB = re.compile(r"-([a-z0-9])")


def _pascal(tag: str) -> str:
    t = _KEBAB.sub(lambda m: m.group(1).upper(), tag)
    return t[:1].upper() + t[1:]


def _is_custom_element(tag: str) -> bool:
    return "-" in tag and tag[:1].islower()


def _spec_is(spec: str, pkgs: Iterable[str]) -> bool:
    return any(spec == p or spec.startswith(p + "/") or (p.endswith("/") and spec.startswith(p)) for p in pkgs)


@lru_cache(maxsize=None)
def _html_parser() -> Any:
    try:
        from tree_sitter_language_pack import get_parser  # type: ignore

        return get_parser("html")
    except Exception:
        return None


def html_elements(text: str, *, line: int, col: int) -> Optional[List[Dict[str, Any]]]:
    """Element tags of an HTML template text (line / col mapped onto the
    enclosing file); None when the html grammar is unavailable."""
    parser = _html_parser()
    if parser is None:
        return None
    data = text.encode("utf-8")
    root = parser.parse(text).root_node()
    out: List[Dict[str, Any]] = []
    stack = [root]
    while stack:
        n = stack.pop()
        k = n.kind()
        if k in ("start_tag", "self_closing_tag"):
            nm = next((n.child(i) for i in range(n.child_count()) if n.child(i).kind() == "tag_name"), None)
            if nm is not None:
                p = nm.start_position()
                out.append({"tag": data[nm.start_byte():nm.end_byte()].decode("utf-8", errors="replace"),
                            "line": line + int(p.row), "col": (col + int(p.column)) if p.row == 0 else int(p.column),
                            "offset": int(nm.start_byte())})
        for i in range(n.child_count() - 1, -1, -1):
            stack.append(n.child(i))
    return sorted(out, key=lambda e: e["offset"])


class _Acc:
    def __init__(self) -> None:
        self.decls: Dict[str, Dict[str, Any]] = {}
        self.uses: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
        self.diags: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    def declare(self, symbol: str, framework: str, *, component_kind: str, file: str, line: Optional[int],
                name: str, marker: str, rule: str, extra: Optional[Mapping[str, Any]] = None) -> None:
        if symbol in self.decls:
            return
        attrs: Dict[str, Any] = {"name": name, "component_kind": component_kind}
        attrs.update(extra or {})
        ev: Dict[str, Any] = {"file": file, "marker": marker, "rule": rule, "adapter": ADAPTER}
        if isinstance(line, int):
            ev["line"] = line
        self.decls[symbol] = {"kind": "COMPONENT", "framework": framework, "language": LANG, "symbol": symbol,
                              "status": ff.EXACT, "attributes": attrs, "evidence": ev}

    def use(self, *, framework: str, src: str, tag: str, target: Mapping[str, Any], file: str,
            line: Optional[int], rule: str) -> None:
        status = str(target.get("status"))
        if status == ff.EXACT:
            key = (src, str(target["symbol"]), framework)
            slot = self.uses.get(key)
            if slot is None:
                attrs: Dict[str, Any] = {"tag": tag, "uses": 0, "file": file, "rule": rule}
                if isinstance(line, int):
                    attrs["line"] = line
                if target.get("reason"):
                    attrs["resolution"] = target["reason"]
                slot = self.uses[key] = {"kind": "COMPONENT_USES", "src": src, "dst": str(target["symbol"]),
                                         "status": ff.EXACT, "framework": framework, "language": LANG,
                                         "attributes": attrs}
            slot["attributes"]["uses"] += 1
            return
        dkey = (file, src, tag, status, str(target.get("reason")), framework)
        row = self.diags.get(dkey)
        if row is None:
            site: Dict[str, Any] = {"file": file, "caller_symbol": src}
            if isinstance(line, int):
                site["line"] = line
            row = {"framework": framework, "language": LANG, "kind": "COMPONENT_USES", "status": status,
                   "reason": str(target.get("reason") or ""), "site": site, "raw": tag, "rule": rule, "count": 0}
            if target.get("candidates"):
                row["candidates"] = list(target["candidates"])
            if target.get("external_symbol"):
                row["external_symbol"] = target["external_symbol"]
            self.diags[dkey] = row
        row["count"] += 1


def _manifest_scopes(detection: Any) -> Dict[str, Set[str]]:
    """framework -> npm scopes whose detection has manifest evidence."""
    out: Dict[str, Set[str]] = {}
    for d in getattr(detection, "detections", None) or ():
        if any(e.get("kind") == "manifest" for e in d.get("evidence") or ()):
            out.setdefault(str(d.get("framework")), set()).add(str(d.get("scope")))
    return out


def component_facts(
    *,
    detection: Any,
    resolver: Any,
    files: Sequence[str],
    jsx_elements_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    templates_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    decorator_templates_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    sfc_facts_by_file: Mapping[str, Mapping[str, Any]],
    default_exports_by_file: Mapping[str, Mapping[str, Any]],
    decorator_facts_by_file: Mapping[str, Mapping[str, Any]],
    call_sites_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    class_records_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    read_text: Any,
) -> Dict[str, List[Dict[str, Any]]]:
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    manifests = getattr(detection, "manifests", None)
    mscopes = _manifest_scopes(detection)
    acc = _Acc()

    def scope_of(f: str) -> str:
        return (manifests.scope_for("npm", f) if manifests is not None else None) or "."

    def detected(fw: str, f: str) -> bool:
        return scope_of(f) in mscopes.get(fw, ())

    def file_imports(f: str) -> Dict[str, Tuple[str, str, Optional[str], Optional[str]]]:
        return resolver.imports.get(f, {})

    def caller_symbol(f: str, rec: Mapping[str, Any]) -> str:
        cname, owner = rec.get("caller"), rec.get("owner_class")
        qual = ts_js_member_name(owner, str(cname), bool(rec.get("is_static"))) if owner and cname else (cname or "<module>")
        return make_symbol_id(f, name=str(qual))

    # ---- custom element registry (Lit + Angular element selectors) ----------------------
    registry: Dict[Tuple[str, str], Set[str]] = {}   # (scope, tag) -> component symbols
    reg_fw: Dict[str, str] = {}
    angular_components: Dict[str, Tuple[str, str]] = {}  # symbol -> (file, class)

    def extends_lit(f: str, cls: str) -> bool:
        for cr in class_records_by_file.get(f) or ():
            if cr.get("name") == cls and not cr.get("kind"):
                ext = cr.get("extends") or {}
                nm = ext.get("qualifier") if ext.get("kind") == "member" else ext.get("name")
                imp = file_imports(f).get(str(nm or ""))
                return bool(imp and _spec_is(imp[0], _LIT_PACKAGES) and not imp[3])
        return False

    for f in sorted(decorator_facts_by_file):
        facts = decorator_facts_by_file.get(f) or {}
        for cls in facts.get("classes") or ():
            for dec in cls.get("decorators") or ():
                nm = str(dec.get("name") or "")
                imp = file_imports(f).get(str(dec.get("object") or nm))
                if imp is None or imp[3]:
                    continue
                args = dec.get("args") or []
                sym = make_symbol_id(f, name=str(cls.get("name")))
                if nm == "customElement" and _spec_is(imp[0], _LIT_PACKAGES) and args \
                        and args[0].get("kind") == "string" and _is_custom_element(str(args[0].get("value") or "")):
                    tag = str(args[0]["value"])
                    registry.setdefault((scope_of(f), tag), set()).add(sym)
                    reg_fw[sym] = "lit"
                    acc.declare(sym, "lit", component_kind="custom_element", file=f, line=cls.get("line"),
                                name=str(cls.get("name")), marker=f"{imp[0]}:customElement", rule="lit.customElement",
                                extra={"tag": tag})
                elif nm == "Component" and imp[0] == "@angular/core" and args and args[0].get("kind") == "object":
                    fields = args[0].get("fields") or {}
                    sel = fields.get("selector") or {}
                    extra: Dict[str, Any] = {}
                    if sel.get("kind") == "string":
                        extra["selector"] = str(sel.get("value") or "")
                        for part in str(sel.get("value") or "").split(","):
                            part = part.strip()
                            if re.fullmatch(r"[a-z][a-z0-9]*(-[a-z0-9]+)+", part):
                                registry.setdefault((scope_of(f), part), set()).add(sym)
                    tu = fields.get("templateUrl") or {}
                    if tu.get("kind") == "string":
                        extra["template_url"] = str(tu.get("value") or "")
                    reg_fw[sym] = "angular"
                    angular_components[sym] = (f, str(cls.get("name")))
                    acc.declare(sym, "angular", component_kind="class", file=f, line=cls.get("line"),
                                name=str(cls.get("name")), marker="@angular/core:Component", rule="angular.Component",
                                extra=extra)
    for f in sorted(call_sites_by_file):
        for rec in call_sites_by_file.get(f) or ():
            callee, obj, args = rec.get("callee") or {}, rec.get("object") or {}, rec.get("args") or []
            if callee.get("kind") != "member" or callee.get("name") != "define" or obj.get("kind") != "ident" \
                    or obj.get("name") != "customElements" or len(args) < 2:
                continue
            if "customElements" in file_imports(f) or resolver.scope(f).local("customElements", int(rec.get("site") or 0)):
                continue
            tag, cls = args[0], args[1]
            if tag.get("kind") != "string" or cls.get("kind") != "ident" or not _is_custom_element(str(tag.get("value"))):
                continue
            if not extends_lit(f, str(cls.get("name"))):
                continue
            sym = make_symbol_id(f, name=str(cls.get("name")))
            registry.setdefault((scope_of(f), str(tag["value"])), set()).add(sym)
            reg_fw[sym] = "lit"
            acc.declare(sym, "lit", component_kind="custom_element", file=f, line=rec.get("line"),
                        name=str(cls.get("name")), marker="customElements.define", rule="lit.customElements.define",
                        extra={"tag": str(tag["value"])})

    def custom_element(f: str, tag: str) -> Optional[Dict[str, Any]]:
        syms = sorted(registry.get((scope_of(f), tag)) or ())
        if len(syms) == 1:
            return {"status": ff.EXACT, "symbol": syms[0], "reason": "custom_element_registration"}
        if len(syms) > 1:
            return {"status": ff.AMBIGUOUS, "candidates": syms, "reason": "custom_element_registration"}
        return None

    # ---- JSX (React / Preact / Solid) ------------------------------------------------
    def jsx_framework(f: str) -> Optional[str]:
        specs = {v[0] for v in file_imports(f).values()}
        for fw, pkgs in _JSX_FRAMEWORKS:
            if any(_spec_is(s, pkgs) for s in specs):
                return fw
        for fw, _pkgs in _JSX_FRAMEWORKS:
            if detected(fw, f):
                return fw
        return None

    # ---- pass F09 (FW-29): React root render sites ------------------------------------
    root_renders: Dict[str, List[Tuple[int, int, str, Mapping[str, Any], str]]] = {}
    for f in sorted(call_sites_by_file):
        imps = file_imports(f)
        if not any(_spec_is(v[0], ("react-dom",)) and not v[3] for v in imps.values()):
            continue
        recs = list(call_sites_by_file.get(f) or ())

        def pkg_import(name: Any, pos: Any, f: str = f, imps: Mapping[str, Any] = imps) -> Optional[Tuple[Any, ...]]:
            imp = imps.get(str(name or ""))
            if imp is None or imp[3] or resolver.scope(f).local(str(name), int(pos or 0)):
                return None
            return imp

        root_sites: Set[int] = set()
        root_names: Set[str] = set()
        for rec in recs:
            callee = rec.get("callee") or {}
            if callee.get("kind") != "ident":
                continue
            imp = pkg_import(callee.get("name"), callee.get("pos"))
            if imp is not None and imp[0] == "react-dom/client" and (imp[2] or callee.get("name")) == "createRoot":
                root_sites.add(int(rec.get("site") or 0))
                if (rec.get("assigned") or {}).get("name") and rec.get("caller") is None:
                    root_names.add(str(rec["assigned"]["name"]))
        for rec in recs:
            callee, obj, args = rec.get("callee") or {}, rec.get("object") or {}, list(rec.get("args") or ())
            arg: Optional[Mapping[str, Any]] = None
            registrar = ""
            if callee.get("kind") == "member" and callee.get("name") == "render" and args:
                if (obj.get("kind") == "call" and int(obj.get("site") or -1) in root_sites) or (
                        obj.get("kind") == "ident" and str(obj.get("name")) in root_names
                        and not resolver.scope(f).local(str(obj.get("name")), int(obj.get("pos") or 0))):
                    arg, registrar = args[0], "react-dom/client:createRoot().render"
                elif obj.get("kind") == "ident":
                    imp = pkg_import(obj.get("name"), obj.get("pos"))
                    if imp is not None and imp[0] == "react-dom" and imp[1] in ("default", "namespace"):
                        arg, registrar = args[0], "react-dom:render"
            elif callee.get("kind") == "ident" and args:
                imp = pkg_import(callee.get("name"), callee.get("pos"))
                leaf = (imp[2] or callee.get("name")) if imp is not None else None
                if imp is not None and imp[0] == "react-dom/client" and leaf == "hydrateRoot" and len(args) > 1:
                    arg, registrar = args[1], "react-dom/client:hydrateRoot"
                elif imp is not None and imp[0] == "react-dom" and leaf in ("render", "hydrate"):
                    arg, registrar = args[0], f"react-dom:{leaf}"
            if arg is None or arg.get("kind") != "other":
                continue
            m = re.match(r"^<\s*([A-Za-z_$][\w$.]*)", str(arg.get("value") or ""))
            if m:
                root_renders.setdefault(f, []).append((int(rec.get("line") or 0), int(rec.get("site") or 0), m.group(1),
                                                       rec, registrar))
    tickets: Dict[Tuple[str, int], int] = {}

    pending: List[Tuple[str, str, str, str, Optional[int], int, str]] = []
    for f in sorted(jsx_elements_by_file):
        fw = jsx_framework(f)
        if fw is None:
            continue
        for rec in jsx_elements_by_file.get(f) or ():
            caller, owner = rec.get("caller"), rec.get("owner_class")
            # declarations: a PascalCase callable (or a class whose render
            # method) returns JSX
            if caller and not owner and str(caller).split(".")[-1][:1].isupper():
                acc.declare(make_symbol_id(f, name=str(rec.get("path") or caller)), fw, component_kind="function",
                            file=f, line=None, name=str(caller).split(".")[-1], marker="jsx", rule=f"{fw}.jsx_function")
            elif caller == "render" and owner:
                acc.declare(make_symbol_id(f, name=str(owner)), fw, component_kind="class", file=f, line=None,
                            name=str(owner), marker="jsx", rule=f"{fw}.jsx_class_render")
            kind, tag = rec.get("kind"), str(rec.get("tag") or "")
            src = caller_symbol(f, rec)
            if kind == "namespace" or kind == "other":
                continue
            if kind == "ident" and not tag[:1].isupper() and not tag[:1] in ("_", "$"):
                if _is_custom_element(tag):
                    tgt = custom_element(f, tag)
                    if tgt is not None:
                        acc.use(framework=fw, src=src, tag=tag, target=tgt, file=f, line=rec.get("line"),
                                rule=f"{fw}.jsx_custom_element")
                continue  # intrinsic element
            t = resolver.request(f, str(rec.get("name")), pos=int(rec.get("pos") or 0), line=rec.get("line"),
                                 member=rec.get("member") if kind == "member" else None,
                                 caller=str(rec.get("caller") or "<module>"), owner_class=owner,
                                 is_static=bool(rec.get("is_static")))
            pending.append((fw, src, tag, f, rec.get("line"), t, f"{fw}.jsx_element"))
            tickets[(f, int(rec.get("pos") or 0))] = t

    # ---- SFC templates ----------------------------------------------------------------
    nuxt_auto: Dict[Tuple[str, str], Set[str]] = {}
    global_vue: Dict[Tuple[str, str], List[Tuple[str, int]]] = {}
    sfc_ids = set(sfc_facts_by_file)
    for f in sorted(sfc_facts_by_file):
        kind = str((sfc_facts_by_file[f] or {}).get("kind") or "")
        fw = {"vue": "vue", "svelte": "svelte", "astro": "astro"}.get(kind)
        if fw is None:
            continue
        acc.declare(f, fw, component_kind="sfc", file=f, line=1, name=f.rsplit("/", 1)[-1].rsplit(".", 1)[0],
                    marker=f"sfc:{kind}", rule=f"{fw}.sfc_file")
        if kind == "vue" and detected("nuxt", f):
            scope = scope_of(f)
            base = "" if scope == "." else scope + "/"
            for root in ("components/", "app/components/"):
                if f.startswith(base + root):
                    parts = f[len(base + root):].rsplit(".", 1)[0].split("/")
                    name = ""
                    for p in parts:
                        seg = _pascal(p)
                        name = seg if seg.startswith(name) and name else name + seg
                    nuxt_auto.setdefault((scope, name), set()).add(f)
    # Vue global registrations: `createApp(..).component('Name', X)` / `app.component(..)`
    for f in sorted(call_sites_by_file):
        if not any(v[0] == "vue" and not v[3] for v in file_imports(f).values()):
            continue
        app_sites: Set[int] = set()
        for rec in call_sites_by_file.get(f) or ():
            callee = rec.get("callee") or {}
            imp = file_imports(f).get(str(callee.get("name") or "")) if callee.get("kind") == "ident" else None
            if imp is not None and imp[0] == "vue" and (imp[2] or "") == "createApp" \
                    and not resolver.scope(f).local(str(callee.get("name")), int(rec.get("site") or 0)):
                app_sites.add(int(rec.get("site") or 0))
        if not app_sites:
            continue
        app_names = {str((rec.get("assigned") or {}).get("name")) for rec in call_sites_by_file.get(f) or ()
                     if int(rec.get("site") or 0) in app_sites and (rec.get("assigned") or {}).get("name")}
        for rec in call_sites_by_file.get(f) or ():
            callee, obj, args = rec.get("callee") or {}, rec.get("object") or {}, rec.get("args") or []
            if callee.get("kind") != "member" or callee.get("name") != "component" or len(args) < 2:
                continue
            on_app = (obj.get("kind") == "call" and int(obj.get("site") or -1) in app_sites) or \
                     (obj.get("kind") == "ident" and str(obj.get("name")) in app_names)
            if not on_app or args[0].get("kind") != "string" or args[1].get("kind") != "ident":
                continue
            t = resolver.request(f, str(args[1]["name"]), pos=int(args[1].get("pos") or 0), line=rec.get("line"))
            global_vue.setdefault((scope_of(f), str(args[0]["value"])), []).append((f, t))

    for f in sorted(sfc_facts_by_file):
        sf = sfc_facts_by_file[f] or {}
        kind = str(sf.get("kind") or "")
        fw = {"vue": "vue", "svelte": "svelte", "astro": "astro"}[kind] if kind in ("vue", "svelte", "astro") else None
        if fw is None:
            continue
        end_pos = 10 ** 12  # module scope
        imports = file_imports(f)
        sc = resolver.scope(f)
        local_names = set(imports) | set(sc.module_decls) | set(resolver.module_globals.get(f, ())) \
            | set(resolver.classes.get(f, ()))
        options_components: Dict[str, Mapping[str, Any]] = {}
        dexp = default_exports_by_file.get(f) or {}
        val = dexp.get("value") or {}
        comps = (val.get("fields") or {}).get("components") if isinstance(val, Mapping) else None
        if isinstance(comps, Mapping) and comps.get("kind") == "object":
            for k, v in (comps.get("fields") or {}).items():
                if isinstance(v, Mapping) and v.get("kind") == "ident":
                    options_components[str(k)] = v
        for el in sf.get("elements") or ():
            tag = str(el.get("tag") or "")
            line = el.get("line")
            rule = f"{fw}.template_element"
            if el.get("dynamic"):
                acc.use(framework=fw, src=f, tag=tag, target={"status": ff.UNRESOLVED, "reason": "dynamic_expression"},
                        file=f, line=line, rule=rule)
                continue
            if kind == "vue" and tag in _VUE_BUILTINS and not el.get("member"):
                continue
            if kind == "svelte" and (tag in _SVELTE_SPECIAL or tag == "svelte:self"):
                continue
            if kind == "astro" and tag in _ASTRO_BUILTINS:
                continue
            head, member = tag, el.get("member")
            if kind != "vue" and "." in tag:
                head, member = tag.split(".", 1)
            names = [head] + ([_pascal(head)] if "-" in head else [])
            # a lowercase single-word tag is an HTML element in Vue / Svelte /
            # Astro templates, never a script binding of the same spelling
            if not head[:1].isupper() and "-" not in head and not member:
                names = []
            target: Optional[Dict[str, Any]] = None
            fw_use = fw
            bound = next((n for n in names if n in local_names), None)
            if bound is not None:
                t = resolver.request(f, bound, pos=end_pos, line=line, member=member)
                pending.append((fw, f, tag, f, line, t, rule))
                continue
            opt = next((options_components[n] for n in names + [head.lower()] if n in options_components), None)
            if opt is not None:
                t = resolver.request(f, str(opt.get("name")), pos=int(opt.get("pos") or end_pos), line=line)
                pending.append((fw, f, tag, f, line, t, "vue.options_components"))
                continue
            if kind == "vue":
                glob = next((global_vue.get((scope_of(f), n)) for n in names if global_vue.get((scope_of(f), n))), None)
                if glob:
                    if len(glob) == 1:
                        gf, gt = glob[0]
                        pending.append((fw, f, tag, f, line, gt, "vue.global_component"))
                        continue
                    target = {"status": ff.UNRESOLVED, "reason": "string_target_ambiguous"}
                lazy = [n[4:] for n in names if n.startswith("Lazy") and len(n) > 4]
                auto = next((nuxt_auto.get((scope_of(f), n)) for n in names + lazy if nuxt_auto.get((scope_of(f), n))), None)
                if target is None and auto:
                    fw_use = "nuxt"
                    autos = sorted(auto)
                    target = ({"status": ff.EXACT, "symbol": autos[0], "reason": "nuxt_auto_import_component"}
                              if len(autos) == 1 else
                              {"status": ff.AMBIGUOUS, "candidates": autos, "reason": "nuxt_auto_import_component"})
                if target is None and any(n in _VUE_ROUTER_GLOBALS for n in names) and detected_dep(detection, f, "vue-router"):
                    target = {"status": ff.EXTERNAL, "external_symbol": f"vue-router:{_VUE_ROUTER_GLOBALS[next(n for n in names if n in _VUE_ROUTER_GLOBALS)]}",
                              "reason": "framework_global_component"}
                if target is None and detected("nuxt", f) and any(n in _NUXT_GLOBALS for n in names):
                    fw_use = "nuxt"
                    target = {"status": ff.EXTERNAL, "external_symbol": f"nuxt:{next(n for n in names if n in _NUXT_GLOBALS)}",
                              "reason": "framework_global_component"}
            if target is None and _is_custom_element(head):
                target = custom_element(f, head)
            if target is None:
                if head[:1].isupper() or "-" in head:
                    target = {"status": ff.UNRESOLVED, "reason": "external_unknown"}
                else:
                    continue  # intrinsic element
            acc.use(framework=fw_use, src=f, tag=tag, target=target, file=f, line=line, rule=rule)

    # ---- Lit html`` and Angular templates --------------------------------------------
    for f in sorted(templates_by_file):
        for rec in templates_by_file.get(f) or ():
            imp = file_imports(f).get(str(rec.get("tag") or ""))
            if imp is None or imp[3] or not _spec_is(imp[0], _LIT_PACKAGES) or (imp[2] or "html") not in ("html", "svg"):
                continue
            els = html_elements(str(rec.get("text") or ""), line=int(rec.get("line") or 1), col=int(rec.get("col") or 0))
            for el in els or ():
                tag = el["tag"]
                if not _is_custom_element(tag):
                    continue
                tgt = custom_element(f, tag) or {"status": ff.UNRESOLVED, "reason": "external_unknown"}
                acc.use(framework="lit", src=caller_symbol(f, rec), tag=tag, target=tgt, file=f, line=el["line"],
                        rule="lit.html_template")

    outlets: Dict[str, List[Tuple[str, Optional[int]]]] = {}   # host component -> <router-outlet> sites
    for sym in sorted(angular_components):
        f, cls = angular_components[sym]
        texts: List[Tuple[str, str, int, int]] = []
        for dt in decorator_templates_by_file.get(f) or ():
            if dt.get("class") == cls:
                texts.append((f, str(dt.get("text") or ""), int(dt.get("line") or 1), int(dt.get("col") or 0)))
        url = (acc.decls.get(sym) or {}).get("attributes", {}).get("template_url")
        if url:
            from posixpath import dirname, join, normpath

            hp = normpath(join(dirname(f), str(url)))
            txt = read_text(hp)
            if txt is not None:
                texts.append((hp, txt, 1, 0))
            else:
                acc.use(framework="angular", src=sym, tag=str(url),
                        target={"status": ff.UNRESOLVED, "reason": "string_target_unmatched"}, file=f, line=None,
                        rule="angular.templateUrl")
        for tf, text, line, col in texts:
            for el in html_elements(text, line=line, col=col) or ():
                tag = el["tag"]
                if not _is_custom_element(tag):
                    continue
                if tag == "router-outlet":
                    outlets.setdefault(sym, []).append((tf, el["line"]))
                    continue
                tgt = custom_element(f, tag) or {"status": ff.UNRESOLVED, "reason": "external_unknown"}
                acc.use(framework="angular", src=sym, tag=tag, target=tgt, file=tf, line=el["line"],
                        rule="angular.template")

    _angular_router_outlets(acc, resolver, outlets, decorator_facts_by_file, call_sites_by_file,
                            default_exports_by_file, file_imports, pending, scope_of)

    # ---- resolve pending identifier uses ------------------------------------------------
    for fw, src, tag, f, line, t, rule in pending:
        tgt = resolver.outcome(t)
        if tgt.get("status") == ff.EXACT and tgt.get("target_kind") != "file":
            sym = str(tgt["symbol"])
            leaf = sym.split("#", 1)[-1].split(".")[-1]
            if leaf[:1].isupper():
                tf = sym.split("#", 1)[0]
                acc.declare(sym, fw if tf not in sfc_ids else fw, component_kind="type" if tgt.get("target_kind") == "type"
                            else "function", file=tf, line=None, name=leaf, marker="use", rule=f"{fw}.used_as_component")
        acc.use(framework=fw, src=src, tag=tag, target=tgt, file=f, line=line, rule=rule)

    # ---- pass F09 (FW-29): React root render entries ------------------------------------
    regs: List[Dict[str, Any]] = []
    for f in sorted(root_renders):
        jsx = sorted(jsx_elements_by_file.get(f) or (), key=lambda r: int(r.get("pos") or 0))
        for line, site, tag, rec, registrar in sorted(root_renders[f], key=lambda x: x[1]):
            el = next((j for j in jsx if str(j.get("tag") or "") == tag and int(j.get("pos") or 0) >= site), None)
            t = tickets.get((f, int(el.get("pos") or 0))) if el is not None else None
            target = dict(resolver.outcome(t)) if t is not None else {
                "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": tag}
            if target.get("status") not in (ff.EXACT, ff.AMBIGUOUS, ff.UNRESOLVED, ff.EXTERNAL):
                target = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": tag}
            regs.append(ff.make_registration(
                framework="react", language=LANG, kind="RUNTIME_ENTRY", mechanism="imperative_call",
                site={"file": f, "line": line, "caller_symbol": caller_symbol(f, rec), "registrar": registrar},
                target=target, adapter=ADAPTER, rule="react.root_render", inputs=("ts.call_sites", "ts.jsx_elements"),
                attributes={"entry": {"entry_kind": "root_render", "runtime": "react", "component": tag}},
                registrar_leaf=registrar.rsplit(":", 1)[-1].split(".")[-1].replace("()", "")))

    return {
        "registrations": regs,
        "declarations": [acc.decls[k] for k in sorted(acc.decls)],
        "relations": [acc.uses[k] for k in sorted(acc.uses)],
        "diagnostics": [acc.diags[k] for k in sorted(acc.diags, key=lambda k: tuple(str(x) for x in k))],
    }


def _angular_router_outlets(acc: Any, resolver: Any, outlets: Mapping[str, Sequence[Tuple[str, Optional[int]]]],
                            decorator_facts_by_file: Mapping[str, Mapping[str, Any]],
                            call_sites_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
                            default_exports_by_file: Mapping[str, Mapping[str, Any]], file_imports: Any,
                            pending: List[Any], scope_of: Any) -> None:
    """Angular `<router-outlet>` (2026-12-02): the components a router outlet renders. The route arrays given to
    `provideRouter(routes)` / `RouterModule.forRoot(routes)` (in the same file or imported by name) are the root
    routes; `children` and `loadChildren` (a lazily imported array, `default` or named) nest. An outlet in a
    component that some route renders shows that route's children; an outlet in a component no route renders (the
    bootstrap component) shows the root routes of its own package (npm manifest scope). Each routed component (`component: X`, or `loadComponent` of an
    imported class) is a COMPONENT_USES of the outlet's host, tag `router-outlet`; with no route array found, the
    outlet stays an unresolved use, as before."""
    from analyzer_store.call_graph_types import make_symbol_id

    arrays: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    for f, facts in decorator_facts_by_file.items():
        for ra in (facts or {}).get("route_arrays") or ():
            arrays[(f, str(ra.get("name")))] = list(ra.get("routes") or ())
    resolved = resolver.gi.get("resolved_imports_by_file") or {}

    def dst_of(f: str, spec: str) -> Optional[str]:
        for ri in resolved.get(f) or ():
            if str(getattr(ri, "spec", "")) == spec and getattr(ri, "dst_node_id", None):
                return str(ri.dst_node_id)
        return None

    def array_named(f: str, name: str) -> Optional[Tuple[str, str]]:
        if (f, name) in arrays:
            return (f, name)
        imp = file_imports(f).get(name)
        if imp and imp[3]:
            key = (str(imp[3]), "default" if imp[1] == "default" else str(imp[2] or name))
            return key if key in arrays else None
        return None

    roots: List[Tuple[str, str]] = []
    for f in sorted(call_sites_by_file):
        for rec in call_sites_by_file.get(f) or ():
            callee, obj, args = rec.get("callee") or {}, rec.get("object") or {}, rec.get("args") or []
            name = str(callee.get("name") or "")
            if not args or args[0].get("kind") != "ident":
                continue
            if name == "provideRouter" and callee.get("kind") != "member":
                imp = file_imports(f).get("provideRouter")
            elif name in ("forRoot", "forChild") and callee.get("kind") == "member" and obj.get("kind") == "ident" \
                    and obj.get("name") == "RouterModule":
                imp = file_imports(f).get("RouterModule")
            else:
                continue
            if not imp or imp[0] != "@angular/router":
                continue
            key = array_named(f, str(args[0].get("name")))
            if key is not None and key not in roots and name != "forChild":
                roots.append(key)

    def unresolved(host: str, tf: str, line: Optional[int]) -> None:
        acc.use(framework="angular", src=host, tag="router-outlet",
                target={"status": ff.UNRESOLVED, "reason": "external_unknown"}, file=tf, line=line,
                rule="angular.template")

    if not roots:
        for host in sorted(outlets):
            for tf, line in outlets[host]:
                unresolved(host, tf, line)
        return

    # (route file, route dict) of every route reachable from the roots, with the parent route's component
    Target = Tuple[str, Any]          # ("ticket", t) | ("symbol", sym)
    by_parent: Dict[Optional[str], List[Tuple[Target, str, Optional[int]]]] = {}
    component_of_route: Dict[int, Optional[str]] = {}
    seen_arrays: Set[Tuple[str, str]] = set()

    def class_symbol(f: str, name: str, pos: int) -> Optional[str]:
        """A component class named in `f`: declared there, or the class a named import of it points to."""
        if resolver.scope(f).local(name, pos):
            return None
        if name in resolver.classes.get(f, ()):
            return make_symbol_id(f, name=name)
        imp = file_imports(f).get(name)
        if imp and imp[3] and imp[1] == "named":
            cls = str(imp[2] or name)
            if cls in resolver.classes.get(str(imp[3]), ()):
                return make_symbol_id(str(imp[3]), name=cls)
        return None

    def component_target(f: str, r: Mapping[str, Any]) -> Optional[Target]:
        c = r.get("component")
        if isinstance(c, Mapping) and c.get("name"):
            sym = class_symbol(f, str(c["name"]), int(c.get("pos") or 0))
            if sym is not None:
                return ("symbol", sym)
            return ("ticket", resolver.request(f, str(c["name"]), pos=int(c.get("pos") or 0), line=r.get("line")))
        lazy = r.get("loadComponent")
        if isinstance(lazy, Mapping) and lazy.get("spec"):
            dst = dst_of(f, str(lazy["spec"]))
            if dst is None:
                return None
            export = str(lazy.get("export") or "default")
            if export == "default":
                d = default_exports_by_file.get(dst) or {}
                export = str(d.get("name") or "") if d.get("name") else ""
            return ("symbol", make_symbol_id(dst, name=export)) if export else None
        return None

    def walk(key: Tuple[str, str], parent: Optional[str]) -> None:
        if key in seen_arrays:
            return
        seen_arrays.add(key)
        walk_list(key[0], arrays.get(key) or (), parent)

    def walk_list(f: str, routes: Sequence[Mapping[str, Any]], parent: Optional[str]) -> None:
        for r in routes:
            tgt = component_target(f, r)
            host_key: Optional[str] = None
            if tgt is not None:
                host_key = f"{tgt[0]}:{tgt[1]}"
                by_parent.setdefault(parent, []).append((tgt, f, r.get("line")))
            # children render in this route's component; a componentless route passes them to its parent's outlet
            child_parent = host_key if tgt is not None else parent
            if isinstance(r.get("children"), list):
                walk_list(f, r["children"], child_parent)
            ref = r.get("children_ref")
            if isinstance(ref, Mapping) and ref.get("name"):
                k2 = array_named(f, str(ref["name"]))
                if k2 is not None:
                    walk(k2, child_parent)
            lazy = r.get("loadChildren")
            if isinstance(lazy, Mapping) and lazy.get("spec"):
                dst = dst_of(f, str(lazy["spec"]))
                if dst is not None:
                    k3 = (dst, str(lazy.get("export") or "default"))
                    if k3 in arrays:
                        walk(k3, child_parent)

    for key in roots:
        walk(key, f"root:{scope_of(key[0])}")

    # which routed key is each outlet host? (a ticket resolves later: compare symbols then)
    def symbol_of(t: Target) -> Optional[str]:
        if t[0] == "symbol":
            return str(t[1])
        o = resolver.outcome(t[1])
        return str(o["symbol"]) if o.get("status") == ff.EXACT and o.get("symbol") else None

    parent_symbol: Dict[Optional[str], Optional[str]] = {}
    for parent in by_parent:
        if parent is not None and not parent.startswith("root:"):
            kind, _, val = parent.partition(":")
            parent_symbol[parent] = symbol_of((kind, int(val) if kind == "ticket" else val))
    routed = {s for s in parent_symbol.values() if s}
    for children in by_parent.values():
        for t, _f, _l in children:
            s = symbol_of(t)
            if s:
                routed.add(s)
    for host in sorted(outlets):
        sites = outlets[host]
        for tf, line in sites:
            keys = [p for p, s in parent_symbol.items() if s == host] if host in routed else [f"root:{scope_of(tf)}"]
            if not any(by_parent.get(p) for p in keys):
                unresolved(host, tf, line)
            for p in keys:
                for t, rf, rline in by_parent.get(p) or ():
                    if t[0] == "ticket":
                        pending.append(("angular", host, "router-outlet", tf, line, t[1], "angular.router_outlet"))
                    else:
                        acc.use(framework="angular", src=host, tag="router-outlet",
                                target={"status": ff.EXACT, "symbol": str(t[1])}, file=tf, line=line,
                                rule="angular.router_outlet")


def detected_dep(detection: Any, f: str, package: str) -> bool:
    manifests = getattr(detection, "manifests", None)
    if manifests is None:
        return False
    scope = manifests.scope_for("npm", f) or "."
    return any(d.coordinate == package for d in manifests.visible_deps("npm", scope))
