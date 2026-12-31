# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/file_routes.py
"""
File-convention routing engine (FP04 FILE_ROUTE, FW-19, campaign
PVIZ-FRAMEWORK-20261020, pass F04).

A route defined by a file's LOCATION and its EXPORTS. Registrar proof is the
framework's documented convention root inside an npm manifest scope whose
manifest declares the framework (model sec. 1 rule 2: detection + the
documented root directory); the same tree in an undetected scope yields
nothing. Conventions (data, one row per framework convention):

  Next.js        app/ | src/app/        page, route (GET/POST/.. exports),
                                        layout, template, loading, error,
                                        global-error, not-found, default
                 pages/ | src/pages/    pages (+ getServerSideProps /
                                        getStaticProps / getStaticPaths),
                                        api/** endpoints, _app/_document/_error
  Nuxt           pages/ | app/pages/    .vue (SFC file) / .tsx pages
                 layouts/               layouts
                 server/api|routes/     Nitro handlers (method suffix .get.ts)
  Nitro          routes/ api/ server/routes/ server/api/ (standalone nitro)
  SvelteKit      src/routes/            +page(.svelte|.ts|.server.ts),
                                        +layout*, +error.svelte, +server.ts
  Astro          src/pages/             .astro pages, .ts endpoints
  React Router / app/routes/            flat routes v2 (+ folder route.tsx),
    Remix                               app/root.tsx; app/routes.ts config
                                        (route/index/layout/prefix,
                                        flatRoutes()) cross-checked
  TanStack       src/routes/            createFileRoute('/p')({component,
    Router                              loader, ..}) (path cross-checked
                                        against the file name)
  SolidStart     src/routes/            default page + GET/POST.. exports
  Strapi         src/api/<api>/         routes/ (createCoreRouter UID ->
                                        CRUD routes, custom {routes:[..]}),
                                        controllers/ services/ policies/
                                        middlewares/ modules

Segment kinds: static, dynamic ([id] / $id / :id), catch_all ([...x] / $),
optional_catch_all ([[...x]]), optional ([[x]] / ($x) / {-$x}), group
((x)), parallel (@slot), intercept ((.)x), pathless (_layout), index,
mixed (a-[id]). Paths use `:name` params, `*name` splats, `?` optional;
the join key is the shared http join (`route_join`).

Targets are export identities resolved by the TS/JS rules: the default
export (`export default function Page` -> `<file>#Page`; an anonymous
default / `defineEventHandler(fn)` callback -> `<file>#<anonymous#N>`; a
re-exported binding via the resolver), a named export (`export async
function GET`), an SFC page -> the SFC file (target_kind file). A
non-callable export (`export const GET = wrap(h)`) is UNRESOLVED
dynamic_expression; a route file without its required export is an
`export_missing` diagnostics row. Never a call, never a file edge.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import re
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework.imperative import route_join
from analyzer_store import framework_facts as ff

ADAPTER = "ts.file_routes@1"
LANG = "typescript_javascript"
CODE_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")
_METHODS = ("get", "post", "put", "patch", "delete", "head", "options", "connect", "trace")
_NEXT_VERBS = ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS")
_KIT_VERBS = ("GET", "HEAD", "POST", "PUT", "DELETE", "PATCH", "OPTIONS")
_ASTRO_VERBS = ("GET", "POST", "PUT", "PATCH", "DELETE", "ALL", "get", "post", "put", "patch", "del", "all")
_SOLID_VERBS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
_ROUTE_ROLES_WITH_JOIN = ("page", "endpoint", "data", "action")
_NITRO_WRAPPERS = ("defineEventHandler", "eventHandler", "defineCachedEventHandler", "cachedEventHandler",
                   "defineWebSocketHandler", "defineLazyEventHandler", "lazyEventHandler")
_NITRO_WRAPPER_PKGS = ("h3", "#imports", "nitropack", "nitropack/runtime", "nuxt", "#app", "nitro")


@dataclass(frozen=True)
class Convention:
    framework: str
    name: str
    roots: Tuple[str, ...]
    grammar: str
    url_prefix: str = ""
    requires: Tuple[str, ...] = ()        # one of these npm deps must be declared
    excludes: Tuple[str, ...] = ()        # ... and none of these


CONVENTIONS: Tuple[Convention, ...] = (
    Convention("nextjs", "next:app_router", ("app", "src/app"), "next_app", requires=("next",)),
    Convention("nextjs", "next:pages_router", ("pages", "src/pages"), "next_pages", requires=("next",)),
    Convention("nuxt", "nuxt:pages", ("pages", "app/pages"), "nuxt_pages", requires=("nuxt",)),
    Convention("nuxt", "nuxt:layouts", ("layouts", "app/layouts"), "nuxt_layouts", requires=("nuxt",)),
    Convention("nuxt", "nuxt:server_api", ("server/api",), "nitro", "/api", requires=("nuxt",)),
    Convention("nuxt", "nuxt:server_routes", ("server/routes",), "nitro", requires=("nuxt",)),
    Convention("nitro_h3", "nitro:api", ("api", "server/api"), "nitro", "/api", requires=("nitropack", "nitro"),
               excludes=("nuxt",)),
    Convention("nitro_h3", "nitro:routes", ("routes", "server/routes"), "nitro", requires=("nitropack", "nitro"),
               excludes=("nuxt",)),
    Convention("svelte", "sveltekit:routes", ("src/routes",), "sveltekit", requires=("@sveltejs/kit",)),
    Convention("astro", "astro:pages", ("src/pages",), "astro", requires=("astro",)),
    Convention("react_router", "react_router:flat_routes", ("app/routes",), "remix_flat",
               requires=("@remix-run/dev", "@remix-run/react", "@remix-run/node", "@react-router/dev",
                         "@react-router/fs-routes")),
    Convention("tanstack_router", "tanstack:file_routes", ("src/routes", "app/routes"), "tanstack",
               requires=("@tanstack/react-router", "@tanstack/solid-router", "@tanstack/react-start",
                         "@tanstack/solid-start")),
    Convention("solid", "solidstart:routes", ("src/routes",), "solid", requires=("@solidjs/start",)),
    Convention("strapi", "strapi:api", ("src/api",), "strapi", requires=("@strapi/strapi",)),
)


@dataclass
class Spec:
    role: str
    pieces: List[str] = field(default_factory=list)
    segments: List[Dict[str, Any]] = field(default_factory=list)
    method: Optional[str] = None
    target: str = "default"               # default | verbs | none
    verbs: Tuple[str, ...] = ()
    data: Tuple[Tuple[str, str, Optional[str]], ...] = ()   # (export, role, method)
    attrs: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------- segment grammar
_BRACKET = re.compile(r"\[\[?\.{0,3}[^\[\]]+\]?\]")


def bracket_segment(seg: str) -> Tuple[str, str, Dict[str, Any]]:
    """`[[...x]]` `[...x]` `[[x]]` `[x=m]` `[x]` and mixed `a-[x]` ->
    (kind, piece, extra)."""
    m = re.fullmatch(r"\[\[\.\.\.([^\]]+)\]\]", seg)
    if m:
        return "optional_catch_all", f"*{m.group(1)}?", {"name": m.group(1)}
    m = re.fullmatch(r"\[\.\.\.([^\]]+)\]", seg)
    if m:
        return "catch_all", f"*{m.group(1)}", {"name": m.group(1)}
    m = re.fullmatch(r"\[\[([^\]=]+)(?:=([^\]]+))?\]\]", seg)
    if m:
        ex = {"name": m.group(1)}
        if m.group(2):
            ex["matcher"] = m.group(2)
        return "optional", f":{m.group(1)}?", ex
    m = re.fullmatch(r"\[([^\]=]+)(?:=([^\]]+))?\]", seg)
    if m:
        ex = {"name": m.group(1)}
        if m.group(2):
            ex["matcher"] = m.group(2)
        return "dynamic", f":{m.group(1)}", ex
    if "[" in seg and "]" in seg:
        piece = re.sub(r"\[(?:\.\.\.)?([^\]=]+)(?:=[^\]]+)?\]", lambda mm: f":{mm.group(1)}", seg)
        return "mixed", piece, {}
    return "static", seg, {}


def _seg(kind: str, text: str, **extra: Any) -> Dict[str, Any]:
    d = {"kind": kind, "text": text}
    d.update({k: v for k, v in extra.items() if v is not None})
    return d


def _split_ext(name: str) -> Tuple[str, str]:
    p = PurePosixPath(name)
    return name[: -len(p.suffix)] if p.suffix else name, p.suffix.lower()


def _dir_segments(spec: Spec, dirs: Sequence[str], *, groups: bool = True, parallel: bool = False,
                  intercept: bool = False, private_underscore: bool = False) -> bool:
    """Append directory segments; False when a segment excludes the file."""
    for d in dirs:
        if private_underscore and d.startswith("_"):
            return False
        if groups and re.fullmatch(r"\([^()]+\)", d):
            spec.segments.append(_seg("group", d))
            continue
        if parallel and d.startswith("@"):
            spec.segments.append(_seg("parallel", d))
            spec.attrs["parallel_slot"] = d
            continue
        if intercept:
            m = re.fullmatch(r"((?:\(\.{1,3}\))+)(.+)", d)
            if m:
                spec.segments.append(_seg("intercept", d, level=m.group(1)))
                spec.attrs["intercepting"] = True
                k, piece, ex = bracket_segment(m.group(2))
                spec.pieces.append(piece)
                continue
        if d.startswith("%5F"):
            spec.segments.append(_seg("static", d))
            spec.pieces.append("_" + d[3:])
            continue
        k, piece, ex = bracket_segment(d)
        spec.segments.append(_seg(k, d, **ex))
        spec.pieces.append(piece)
    return True


def g_next_app(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".js", ".jsx", ".ts", ".tsx"):
        return None
    roles = {"page": "page", "route": "endpoint", "layout": "layout", "template": "template", "loading": "loading",
             "error": "error", "global-error": "error", "not-found": "not_found", "default": "parallel_default"}
    if stem not in roles:
        return None
    spec = Spec(role=roles[stem])
    if not _dir_segments(spec, parts[:-1], parallel=True, intercept=True, private_underscore=True):
        return None
    if stem == "page":
        spec.method = "GET"
        spec.data = (("generateMetadata", "data", None), ("generateStaticParams", "data", None))
    elif stem == "route":
        spec.target, spec.verbs = "verbs", _NEXT_VERBS
    elif stem == "layout":
        spec.data = (("generateMetadata", "data", None), ("generateStaticParams", "data", None))
    return spec


def g_next_pages(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".js", ".jsx", ".ts", ".tsx"):
        return None
    if len(parts) == 1 and stem in ("_app", "_document", "_error"):
        return Spec(role={"_app": "app", "_document": "document", "_error": "error"}[stem])
    if len(parts) == 1 and stem in ("404", "500"):
        spec = Spec(role="error_page", pieces=[stem], segments=[_seg("static", stem)])
        return spec
    api = parts[0] == "api"
    spec = Spec(role="endpoint" if api else "page", method="*" if api else "GET")
    if not _dir_segments(spec, parts[:-1], groups=False):
        return None
    if stem == "index":
        spec.segments.append(_seg("index", stem))
    else:
        k, piece, ex = bracket_segment(stem)
        spec.segments.append(_seg(k, stem, **ex))
        spec.pieces.append(piece)
    if not api:
        spec.data = (("getServerSideProps", "data", "GET"), ("getStaticProps", "data", "GET"),
                     ("getStaticPaths", "data", None))
    return spec


def _stem_segment(spec: Spec, stem: str) -> None:
    if stem == "index":
        spec.segments.append(_seg("index", stem))
        return
    k, piece, ex = bracket_segment(stem)
    spec.segments.append(_seg(k, stem, **ex))
    spec.pieces.append(piece)


def g_nuxt_pages(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".vue", ".tsx", ".jsx", ".ts", ".js"):
        return None
    spec = Spec(role="page", method="GET")
    _dir_segments(spec, parts[:-1])
    if re.fullmatch(r"\([^()]+\)", stem):
        spec.segments.append(_seg("group", stem))
    else:
        _stem_segment(spec, stem)
    return spec


def g_nuxt_layouts(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".vue", ".tsx", ".jsx"):
        return None
    return Spec(role="layout", attrs={"layout": "/".join(list(parts[:-1]) + [stem])})


def g_nitro(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".ts", ".js", ".mjs"):
        return None
    method = None
    if "." in stem and stem.rsplit(".", 1)[1].lower() in _METHODS:
        stem, m = stem.rsplit(".", 1)
        method = m.upper()
    spec = Spec(role="endpoint", method=method or "*")
    _dir_segments(spec, parts[:-1], groups=False)
    _stem_segment(spec, stem)
    return spec


def g_sveltekit(parts: Sequence[str]) -> Optional[Spec]:
    name = parts[-1]
    if not name.startswith("+"):
        return None
    table = {
        "+page.svelte": ("page", "default"), "+page.ts": ("page_data", "load"), "+page.js": ("page_data", "load"),
        "+page.server.ts": ("page_server", "load"), "+page.server.js": ("page_server", "load"),
        "+layout.svelte": ("layout", "default"), "+layout.ts": ("layout_data", "load"),
        "+layout.js": ("layout_data", "load"), "+layout.server.ts": ("layout_data", "load"),
        "+layout.server.js": ("layout_data", "load"), "+error.svelte": ("error", "default"),
        "+server.ts": ("endpoint", "verbs"), "+server.js": ("endpoint", "verbs"),
    }
    if name not in table:
        return None
    kind, how = table[name]
    spec = Spec(role="page" if kind == "page" else kind)
    _dir_segments(spec, parts[:-1])
    if kind == "page":
        spec.method = "GET"
    elif how == "load":
        spec.target = "none"
        spec.data = (("load", "data", "GET"),)
        if kind == "page_server":
            spec.data = (("load", "data", "GET"), ("actions", "action", "POST"))
        spec.role = "data"
    elif how == "verbs":
        spec.target, spec.verbs = "verbs", _KIT_VERBS + ("fallback",)
    return spec


def g_astro(parts: Sequence[str]) -> Optional[Spec]:
    if any(p.startswith("_") for p in parts):
        return None
    name = parts[-1]
    stem, ext = _split_ext(name)
    if ext == ".astro":
        spec = Spec(role="page", method="GET")
    elif ext in (".ts", ".js", ".mjs"):
        spec = Spec(role="endpoint", target="verbs", verbs=_ASTRO_VERBS)
    else:
        return None
    _dir_segments(spec, parts[:-1], groups=False)
    _stem_segment(spec, stem)
    return spec


def _flat_tokens(name: str) -> List[str]:
    out, cur, depth = [], "", 0
    for ch in name:
        if ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        if ch == "." and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return out


_REMIX_EXPORTS = (("loader", "data", "GET"), ("action", "action", "POST"), ("clientLoader", "client_data", None),
                  ("clientAction", "client_data", None), ("ErrorBoundary", "error", None),
                  ("HydrateFallback", "route_module", None), ("meta", "route_module", None),
                  ("links", "route_module", None), ("headers", "route_module", None),
                  ("shouldRevalidate", "route_module", None))


def remix_route_name(name: str) -> Spec:
    spec = Spec(role="page", method="GET", data=_REMIX_EXPORTS)
    for tok in _flat_tokens(name):
        if tok == "_index":
            spec.segments.append(_seg("index", tok))
        elif tok == "$":
            spec.segments.append(_seg("catch_all", tok, name="*"))
            spec.pieces.append("*")
        elif re.fullmatch(r"\(\$[^()]+\)", tok):
            spec.segments.append(_seg("optional", tok, name=tok[2:-1]))
            spec.pieces.append(f":{tok[2:-1]}?")
        elif re.fullmatch(r"\([^()$]+\)", tok):
            spec.segments.append(_seg("optional", tok))
            spec.pieces.append(f"{tok[1:-1]}?")
        elif tok.startswith("$"):
            unnested = tok.endswith("_") and len(tok) > 2
            name = tok[1:-1] if unnested else tok[1:]
            spec.segments.append(_seg("dynamic", tok, name=name, unnested=True if unnested else None))
            spec.pieces.append(f":{name}")
        elif tok.startswith("_"):
            spec.segments.append(_seg("pathless", tok))
        elif tok.endswith("_") and len(tok) > 1:
            spec.segments.append(_seg("static", tok, unnested=True))
            spec.pieces.append(tok[:-1].replace("[", "").replace("]", ""))
        else:
            spec.segments.append(_seg("static", tok))
            spec.pieces.append(tok.replace("[", "").replace("]", ""))
    if spec.segments and spec.segments[-1]["kind"] == "pathless":
        # `_auth.tsx` is a pathless layout: it wraps `_auth.login.tsx`, it is not a page at "/"
        spec.role, spec.method = "layout", None
    return spec


def g_remix_flat(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".js", ".jsx", ".ts", ".tsx"):
        return None
    if len(parts) == 1:
        name = stem
    elif len(parts) == 2 and stem == "route":
        name = parts[0]
    else:
        return None
    return remix_route_name(name)


def tanstack_name(tokens: Sequence[str]) -> Spec:
    spec = Spec(role="page", method="GET")
    for tok in tokens:
        if tok == "__root":
            spec.role = "root"
            spec.method = None
            spec.segments.append(_seg("root", tok))
        elif tok == "index":
            spec.segments.append(_seg("index", tok))
        elif tok == "$":
            spec.segments.append(_seg("catch_all", tok, name="_splat"))
            spec.pieces.append("*")
        elif re.fullmatch(r"\{-\$[^{}]+\}", tok):
            spec.segments.append(_seg("optional", tok, name=tok[3:-1]))
            spec.pieces.append(f":{tok[3:-1]}?")
        elif tok.startswith("$"):
            spec.segments.append(_seg("dynamic", tok, name=tok[1:]))
            spec.pieces.append(f":{tok[1:]}")
        elif re.fullmatch(r"\([^()]+\)", tok):
            spec.segments.append(_seg("group", tok))
        elif tok.startswith("_"):
            spec.segments.append(_seg("pathless", tok))
        elif tok.endswith("_") and len(tok) > 1:
            spec.segments.append(_seg("static", tok, unnested=True))
            spec.pieces.append(tok[:-1])
        else:
            spec.segments.append(_seg("static", tok))
            spec.pieces.append(tok)
    if spec.segments and spec.segments[-1]["kind"] == "pathless":
        spec.role, spec.method = "layout", None
    return spec


def g_tanstack(parts: Sequence[str]) -> Optional[Spec]:
    if any(p.startswith("-") for p in parts):
        return None
    stem, ext = _split_ext(parts[-1])
    if ext not in (".js", ".jsx", ".ts", ".tsx") or stem.endswith(".gen") or stem.startswith("routeTree"):
        return None
    lazy = stem.endswith(".lazy")
    if lazy:
        stem = stem[: -len(".lazy")]
    tokens: List[str] = []
    for d in parts[:-1]:
        tokens.extend(_flat_tokens(d))
    if stem != "route":
        tokens.extend(_flat_tokens(stem))
    spec = tanstack_name(tokens)
    spec.target = "tanstack"
    if lazy:
        spec.attrs["lazy"] = True
    return spec


def g_solid(parts: Sequence[str]) -> Optional[Spec]:
    stem, ext = _split_ext(parts[-1])
    if ext not in (".js", ".jsx", ".ts", ".tsx"):
        return None
    spec = Spec(role="page", method="GET", data=tuple((v, "endpoint", v) for v in _SOLID_VERBS))
    _dir_segments(spec, parts[:-1])
    if re.fullmatch(r"\([^()]+\)", stem):
        spec.segments.append(_seg("index", stem, renamed=True))
    else:
        _stem_segment(spec, stem)
    return spec


GRAMMARS: Dict[str, Callable[[Sequence[str]], Optional[Spec]]] = {
    "next_app": g_next_app, "next_pages": g_next_pages, "nuxt_pages": g_nuxt_pages,
    "nuxt_layouts": g_nuxt_layouts, "nitro": g_nitro, "sveltekit": g_sveltekit, "astro": g_astro,
    "remix_flat": g_remix_flat, "tanstack": g_tanstack, "solid": g_solid,
}


def route_path(prefix: str, pieces: Sequence[str]) -> str:
    segs = [s for s in prefix.split("/") if s] + [x for p in pieces if p for x in str(p).split("/") if x]
    return "/" + "/".join(segs)


# ---------------------------------------------------------------- engine
class _Ctx:
    def __init__(self, *, resolver: Any, sfc_ids: Set[str], default_exports: Mapping[str, Mapping[str, Any]],
                 exports: Mapping[str, Mapping[str, Any]], call_sites: Mapping[str, Sequence[Mapping[str, Any]]],
                 raw_imports: Mapping[str, Sequence[Any]]) -> None:
        self.r = resolver
        self.sfc_ids = sfc_ids
        self.default_exports = default_exports
        self.cjs_exports: Mapping[str, Mapping[str, Any]] = {}   # `module.exports = <value>` (Strapi JavaScript)
        self.exports = exports
        self.call_sites = call_sites
        self.raw_imports = raw_imports
        self.pending: List[Tuple[Dict[str, Any], int]] = []

    def site(self, f: str, pos: Any) -> Optional[Mapping[str, Any]]:
        for rec in self.call_sites.get(f) or ():
            if rec.get("site") == pos and (rec.get("callee") or {}).get("kind") != "other":
                return rec
        return None

    def symbol(self, f: str, name: str) -> Optional[Dict[str, Any]]:
        from analyzer_store.call_graph_types import make_symbol_id

        sc = self.r.scope(f)
        if name in sc.module_decls:
            return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=name), "reason": "ts_js_module_export_declaration"}
        if name in self.r.classes.get(f, ()):
            return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=name), "target_kind": "type",
                    "reason": "ts_js_module_export_class"}
        return None

    def value(self, f: str, arg: Mapping[str, Any], *, line: Optional[int]) -> Dict[str, Any]:
        """Target of a value written as an argument / object field."""
        from analyzer_store.call_graph_types import make_symbol_id

        k = arg.get("kind")
        if k in ("arrow", "function"):
            if arg.get("anon"):
                return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=str(arg["anon"])), "anonymous": True,
                        "reason": "ts_js_inline_callback"}
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form"}
        if k == "ident" and arg.get("name"):
            local = self.symbol(f, str(arg["name"]))
            if local is not None and not self.r.scope(f).local(str(arg["name"]), int(arg.get("pos") or 0)):
                return local
            tgt: Dict[str, Any] = {"_pending": True}
            self.pending.append((tgt, self.r.request(f, str(arg["name"]), pos=int(arg.get("pos") or 0), line=line)))
            return tgt
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}

    def default_target(self, f: str, *, wrappers: Tuple[str, ...] = ()) -> Optional[Dict[str, Any]]:
        from analyzer_store.call_graph_types import make_symbol_id

        if f in self.sfc_ids:
            return {"status": ff.EXACT, "symbol": f, "target_kind": "file", "reason": "sfc_component_file"}
        d = self.default_exports.get(f)
        if not d:
            return None
        k = d.get("kind")
        raw = str(d.get("name") or d.get("callee") or k)
        if k == "ident":
            local = self.symbol(f, str(d["name"]))
            if local is not None:
                return local
            if wrappers:
                # `const h = defineEventHandler(fn); export default h` (module const)
                hits = [r for r in self.call_sites.get(f) or ()
                        if (r.get("assigned") or {}).get("name") == d["name"] and r.get("caller") is None
                        and str((r.get("assigned") or {}).get("decl")) == "const"
                        and (r.get("callee") or {}).get("kind") == "ident"
                        and str((r.get("callee") or {}).get("name")) in wrappers]
                if len(hits) == 1 and hits[0].get("args") and not self.r.scope(f).local(str(d["name"]), 10 ** 12):
                    name = str(hits[0]["callee"]["name"])
                    imp = self.r.import_binding(f, name)
                    if (imp is not None and not imp[3] and imp[0] in _NITRO_WRAPPER_PKGS) or \
                            (imp is None and name not in self.r.scope(f).module_decls):
                        out = self.value(f, hits[0]["args"][0], line=d.get("line"))
                        out.setdefault("wrapper", name)
                        return out
            tgt: Dict[str, Any] = {"_pending": True, "raw": raw}
            self.pending.append((tgt, self.r.request(f, str(d["name"]), pos=10 ** 12, line=d.get("line"))))
            return tgt
        if k in ("function", "arrow"):
            if d.get("name"):
                return self.symbol(f, str(d["name"])) or {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": raw}
            if d.get("anon"):
                return {"status": ff.EXACT, "symbol": make_symbol_id(f, name=str(d["anon"])), "anonymous": True,
                        "reason": "ts_js_anonymous_default_export"}
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": raw}
        if k == "class":
            if d.get("name"):
                return self.symbol(f, str(d["name"])) or {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": raw}
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": raw}
        if k == "call" and wrappers and str(d.get("callee") or "") in wrappers:
            rec = self.site(f, d.get("site"))
            name = str(d.get("callee"))
            imp = self.r.import_binding(f, name)
            proven = (imp is not None and not imp[3] and imp[0] in _NITRO_WRAPPER_PKGS) or \
                     (imp is None and name not in self.r.scope(f).module_decls)
            if rec is not None and proven and rec.get("args"):
                out = self.value(f, rec["args"][0], line=d.get("line"))
                out.setdefault("wrapper", name)
                return out
            return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": raw}
        if k == "object":
            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "object"}
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": raw}

    def named_target(self, f: str, name: str) -> Optional[Dict[str, Any]]:
        ev = self.exports.get(f) or {}
        local = (ev.get("local_exports") or {}).get(name)
        if local is None and name in (ev.get("declared_exports") or ()):
            local = name
        if local is None:
            for ri in self.raw_imports.get(f) or ():
                if getattr(ri, "kind", "") == "reexport":
                    for b in getattr(ri, "bindings", None) or ():
                        if isinstance(b, Mapping) and (b.get("exported") or b.get("imported")) == name:
                            return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": f"reexport:{name}"}
            return None
        got = self.symbol(f, str(local))
        if got is not None:
            return got
        return {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(local)}

    def finish(self) -> None:
        for tgt, ticket in self.pending:
            out = self.r.outcome(ticket)
            raw = tgt.get("raw")
            tgt.clear()
            tgt.update(out)
            if raw and not tgt.get("raw"):
                tgt["raw"] = raw


def _manifest_deps(detection: Any, scope: str) -> Set[str]:
    m = getattr(detection, "manifests", None)
    if m is None:
        return set()
    return {d.coordinate for d in m.visible_deps("npm", scope)}


def file_route_facts(
    *,
    detection: Any,
    resolver: Any,
    files: Sequence[str],
    sfc_ids: Set[str],
    default_exports_by_file: Mapping[str, Mapping[str, Any]],
    export_evidence_by_file: Mapping[str, Mapping[str, Any]],
    call_sites_by_file: Mapping[str, Sequence[Mapping[str, Any]]],
    raw_imports_by_file: Mapping[str, Sequence[Any]],
    read_text: Callable[[str], Optional[str]],
    cjs_exports_by_file: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> Dict[str, List[Dict[str, Any]]]:
    manifests = getattr(detection, "manifests", None)
    if manifests is None:
        return {}
    ctx = _Ctx(resolver=resolver, sfc_ids=sfc_ids, default_exports=default_exports_by_file,
               exports=export_evidence_by_file, call_sites=call_sites_by_file, raw_imports=raw_imports_by_file)
    ctx.cjs_exports = cjs_exports_by_file or {}
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    fileset = sorted(set(files))
    by_scope: Dict[str, List[str]] = {}
    for f in fileset:
        by_scope.setdefault(manifests.scope_for("npm", f) or ".", []).append(f)

    staged: List[Tuple[Any, ...]] = []

    def emit(conv: Convention, f: str, spec: Spec, role: str, method: Optional[str], tgt: Optional[Dict[str, Any]],
             export: str, *, line: Optional[int] = None, mechanism: str = "file_convention",
             registrar: Optional[str] = None, extra_route: Optional[Mapping[str, Any]] = None,
             path_override: Optional[str] = None) -> None:
        """Stage one registration; targets waiting on the resolver are
        completed by ctx.finish() before the records are built."""
        if tgt is None:
            return
        # no URL of their own: the application shell, a root module (and its other exports), and the module
        # files of a Strapi api (a controller is reached through the routes that name it)
        no_url = spec.role == "root" or role in ("app", "document", "root", "controller", "service", "policy",
                                                 "middleware")
        path = path_override if path_override is not None else (
            None if no_url else route_path(conv.url_prefix, spec.pieces))
        route: Dict[str, Any] = {"protocol": "http", "role": role, "export": export, "convention": conv.name,
                                 "segments": list(spec.segments)}
        if path is not None:
            exact = "{?}" not in path
            route["path"] = path
            route["path_status"] = ff.EXACT if exact else ff.PARTIAL
            if method and role in _ROUTE_ROLES_WITH_JOIN:
                # an optional segment means two URL shapes: the join key drops
                # the marker and is excluded from exact joins (`~`)
                route["join"] = route_join(method, path.replace("?", ""), exact and "?" not in path)
        if method:
            route["method"] = method
        route.update(spec.attrs)
        route.update(extra_route or {})
        staged.append((conv, f, role, export, line, mechanism, registrar, route, tgt))

    def build(conv: Convention, f: str, role: str, export: str, line: Optional[int], mechanism: str,
              registrar: Optional[str], route: Dict[str, Any], tgt: Mapping[str, Any]) -> Dict[str, Any]:
        t = {k: v for k, v in tgt.items() if not k.startswith("_") and k not in ("wrapper", "resolver_reason", "note",
                                                                                  "anonymous")}
        attrs: Dict[str, Any] = {"route": route}
        if tgt.get("anonymous"):
            attrs["handler"] = {"anonymous": True}
        if tgt.get("wrapper"):
            attrs["handler"] = dict(attrs.get("handler") or {}, wrapper=tgt["wrapper"])
        return ff.make_registration(
            framework=conv.framework, language=LANG, kind="FILE_ROUTE", mechanism=mechanism,
            site={"file": f, "line": line, "registrar": registrar or f"{conv.framework}:{conv.name.split(':', 1)[1]}/{role}"},
            target=t, adapter=ADAPTER,
            # a route made by a config call is named after the config, not after the file convention
            rule=(f"{registrar.rsplit('/', 1)[0]}/{role}" if mechanism == "config_file" and registrar
                  else f"{conv.name}/{role}"),
            inputs=("ts.export_evidence", "ts.default_export", "npm.manifest", "file_path"),
            attributes=attrs, registrar_leaf=f"{role}:{export}")

    def missing(conv: Convention, f: str, role: str, what: str) -> None:
        diags.append({"framework": conv.framework, "language": LANG, "kind": "FILE_ROUTE", "status": ff.UNRESOLVED,
                      "reason": "export_missing", "site": {"file": f}, "raw": f"{role}:{what}", "rule": conv.name})

    later: List[Callable[[], None]] = []
    for scope in sorted(by_scope):
        deps = _manifest_deps(detection, scope)
        base = "" if scope == "." else scope.rstrip("/") + "/"
        for conv in CONVENTIONS:
            if conv.requires and not deps.intersection(conv.requires):
                continue
            if conv.excludes and deps.intersection(conv.excludes):
                continue
            if conv.grammar == "strapi":
                _strapi(conv, scope, base, by_scope[scope], ctx, emit, missing, read_text)
                continue
            if conv.grammar == "remix_flat":
                cfg = _react_router_config(conv, base, by_scope[scope], ctx, emit, regs, diags)
                if cfg is not None and not cfg.get("flat_routes"):
                    continue  # routes.ts present without flatRoutes(): config wins
            for root in conv.roots:
                rdir = base + root + "/"
                grammar = GRAMMARS[conv.grammar]
                for f in by_scope[scope]:
                    if not f.startswith(rdir):
                        continue
                    parts = f[len(rdir):].split("/")
                    spec = grammar(parts)
                    if spec is None:
                        continue
                    _emit_spec(conv, f, spec, ctx, emit, missing)
            if conv.grammar == "remix_flat":
                for ext in (".tsx", ".jsx", ".ts", ".js"):
                    rf = base + "app/root" + ext
                    if rf in by_scope[scope]:
                        spec = Spec(role="root", data=_REMIX_EXPORTS)
                        _emit_spec(conv, rf, spec, ctx, emit, missing)
    ctx.finish()
    for st in staged:
        regs.append(build(*st))
    return {"registrations": regs, "diagnostics": diags}


def _emit_spec(conv: Convention, f: str, spec: Spec, ctx: _Ctx, emit: Any, missing: Any) -> None:
    wrappers = _NITRO_WRAPPERS if conv.grammar == "nitro" else ()
    if spec.target == "default":
        tgt = ctx.default_target(f, wrappers=wrappers)
        if tgt is None:
            has_other = any(ctx.named_target(f, n) is not None for n, _r, _m in spec.data)
            if spec.role in ("page", "endpoint", "layout", "error", "app", "document", "root") and not has_other:
                missing(conv, f, spec.role, "default")
        else:
            emit(conv, f, spec, spec.role, spec.method, tgt, "default",
                 line=(ctx.default_exports.get(f) or {}).get("line"))
    elif spec.target == "verbs":
        found = False
        for v in spec.verbs:
            tgt = ctx.named_target(f, v)
            if tgt is not None:
                found = True
                m = "*" if v in ("ALL", "all", "fallback") else ("DELETE" if v == "del" else v.upper())
                emit(conv, f, spec, "endpoint", m, tgt, v)
        if not found:
            missing(conv, f, "endpoint", "verb_exports")
    elif spec.target == "tanstack":
        _tanstack(conv, f, spec, ctx, emit, missing)
        return
    for name, role, method in spec.data:
        tgt = ctx.named_target(f, name)
        if tgt is not None:
            emit(conv, f, spec, role, method, tgt, name)


def _tanstack(conv: Convention, f: str, spec: Spec, ctx: _Ctx, emit: Any, missing: Any) -> None:
    makers = {"createFileRoute": "file", "createLazyFileRoute": "lazy", "createRootRoute": "root",
              "createRootRouteWithContext": "root"}
    inner: Dict[int, Mapping[str, Any]] = {}
    for rec in ctx.call_sites.get(f) or ():
        callee = rec.get("callee") or {}
        if callee.get("kind") == "ident" and callee.get("name") in makers:
            imp = ctx.r.import_binding(f, str(callee["name"]))
            if imp is not None and not imp[3] and imp[0].startswith("@tanstack/"):
                inner[int(rec.get("site") or 0)] = rec
    hit = False
    calls: List[Tuple[Mapping[str, Any], Mapping[str, Any]]] = []
    for rec in ctx.call_sites.get(f) or ():
        callee = rec.get("callee") or {}
        site = int(rec.get("site") or 0)
        if callee.get("kind") == "other" and site in inner:
            calls.append((rec, inner[site]))
        elif site in inner and makers[str(callee.get("name"))] == "root" and (rec.get("args") or []) \
                and (rec.get("args") or [])[0].get("kind") == "object":
            calls.append((rec, rec))  # createRootRoute({...}) is not curried
    for rec, maker in calls:
        mk = makers[str((maker.get("callee") or {}).get("name"))]
        args = rec.get("args") or []
        opts = args[0].get("fields") if args and args[0].get("kind") == "object" else None
        if opts is None:
            continue
        hit = True
        extra: Dict[str, Any] = {}
        margs = maker.get("args") or []
        if mk in ("file", "lazy") and margs and margs[0].get("kind") == "string":
            declared = str(margs[0].get("value") or "")
            extra["declared_path"] = declared
            derived = route_path("", spec.pieces)
            # pathless (`_x`) and group segments are not URL segments
            kept = [x for x in declared.split("/") if x and not x.startswith("_") and not re.fullmatch(r"\([^()]+\)", x)]
            norm = re.sub(r"\$([A-Za-z_][\w]*)", r":\1", "/" + "/".join(kept))
            norm = re.sub(r"/\$$", "/*", norm)
            extra["path_cross_check"] = "match" if norm == derived else "mismatch"
        roles = (("component", "page", spec.method), ("pendingComponent", "pending", None),
                 ("errorComponent", "error", None), ("notFoundComponent", "not_found", None),
                 ("loader", "data", "GET"), ("beforeLoad", "data", None))
        for field_name, role, method in roles:
            fv = opts.get(field_name)
            if not isinstance(fv, Mapping):
                continue
            tgt = ctx.value(f, fv, line=rec.get("line"))
            r = spec.role if spec.role in ("root", "layout") and role == "page" else role
            emit(conv, f, spec, r, method if spec.role not in ("root", "layout") else None, tgt, f"Route.{field_name}",
                 line=rec.get("line"), extra_route=extra)
    if not hit:
        missing(conv, f, spec.role, "createFileRoute")


def _react_router_config(conv: Convention, base: str, scope_files: Sequence[str], ctx: _Ctx, emit: Any,
                         regs: List[Dict[str, Any]], diags: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    cfg_file = next((base + "app/routes" + e for e in (".ts", ".js", ".mjs", ".tsx") if base + "app/routes" + e in scope_files),
                    None)
    if cfg_file is None:
        return None
    sites = {int(r.get("site") or 0): r for r in ctx.call_sites.get(cfg_file) or ()}
    helpers: Dict[int, str] = {}
    flat = False
    for pos, rec in sites.items():
        callee = rec.get("callee") or {}
        if callee.get("kind") != "ident":
            continue
        imp = ctx.r.import_binding(cfg_file, str(callee.get("name")))
        if imp is None or imp[3]:
            continue
        nm = str(imp[2] or callee.get("name"))
        if imp[0] in ("@react-router/dev/routes",) and nm in ("route", "index", "layout", "prefix"):
            helpers[pos] = nm
        elif imp[0] in ("@react-router/fs-routes", "@remix-run/fs-routes") and nm == "flatRoutes":
            flat = True
    children: Set[int] = set()
    for pos in helpers:
        for a in sites[pos].get("args") or ():
            for it in a.get("items") or () if a.get("kind") == "array" else ():
                if it.get("kind") == "call" and it.get("site") is not None:
                    children.add(int(it["site"]))

    def file_of(rel: str) -> str:
        return base + "app/" + rel.lstrip("./")

    def visit(pos: int, prefix: List[str], depth: int) -> None:
        if depth > 16 or pos not in helpers:
            return
        rec, kind = sites[pos], helpers[pos]
        args = rec.get("args") or []
        strs = [a for a in args if a.get("kind") == "string"]
        kids = [int(it["site"]) for a in args if a.get("kind") == "array" for it in a.get("items") or ()
                if it.get("kind") == "call" and it.get("site") is not None]
        if kind == "prefix":
            p = prefix + ([str(strs[0]["value"])] if strs else ["{?}"])
            for k in kids:
                visit(k, p, depth + 1)
            return
        if kind == "route":
            p = prefix + ([str(strs[0]["value"])] if strs else [])
            target_rel = str(strs[1]["value"]) if len(strs) > 1 else None
            role = "page"
        elif kind == "index":
            p = prefix
            target_rel = str(strs[0]["value"]) if strs else None
            role = "page"
        else:
            p = prefix
            target_rel = str(strs[0]["value"]) if strs else None
            role = "layout"
        if target_rel is not None:
            tf = file_of(target_rel)
            spec = Spec(role=role, pieces=[x for x in p if x], method="GET" if role == "page" else None,
                        data=_REMIX_EXPORTS, segments=[_seg("config", x) for x in p if x])
            reg = f"react_router:routes.ts/{kind}"
            extra = {"config_file": cfg_file, "config_helper": kind}
            if tf.startswith(base + "app/routes/") and flat:
                extra["config_cross_check"] = "also_flat_routes"
            if tf not in ctx.sfc_ids and tf not in set(scope_files):
                emit(conv, cfg_file, spec, role, spec.method,
                     {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": target_rel}, "default",
                     line=rec.get("line"), mechanism="config_file", registrar=reg, extra_route=extra,
                     path_override=route_path("", spec.pieces) if role == "page" else None)
            else:
                tgt = ctx.default_target(tf)
                if tgt is None:
                    tgt = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": f"{target_rel}:no_default"}
                # the registration site is the config call (routes.ts and its line); the target is the route file
                emit(conv, cfg_file, spec, role, spec.method, tgt, "default", line=rec.get("line"),
                     mechanism="config_file", registrar=reg, extra_route=extra,
                     path_override=route_path("", spec.pieces) if role == "page" else None)
                for name, drole, method in _REMIX_EXPORTS:
                    t2 = ctx.named_target(tf, name)
                    if t2 is not None:
                        emit(conv, tf, spec, drole, method, t2, name, mechanism="config_file", registrar=reg,
                             extra_route=extra, path_override=route_path("", spec.pieces))
        for k in kids:
            visit(k, p, depth + 1)

    for pos in sorted(helpers):
        if pos not in children:
            visit(pos, [], 0)
    return {"flat_routes": flat, "file": cfg_file}


def _strapi(conv: Convention, scope: str, base: str, scope_files: Sequence[str], ctx: _Ctx, emit: Any,
            missing: Any, read_text: Callable[[str], Optional[str]]) -> None:
    root = base + "src/api/"
    fileset = set(scope_files)

    def controller(api: str, name: str) -> Optional[str]:
        for e in (".ts", ".js"):
            p = f"{root}{api}/controllers/{name}{e}"
            if p in fileset:
                return p
        return None

    for f in scope_files:
        if not f.startswith(root):
            continue
        parts = f[len(root):].split("/")
        if len(parts) != 3:
            continue
        api, kind, fname = parts
        stem, ext = _split_ext(fname)
        if ext not in (".ts", ".js"):
            continue
        if kind in ("controllers", "services", "policies", "middlewares"):
            spec = Spec(role=kind[:-1], attrs={"api": api})
            emit(conv, f, spec, spec.role, None,
                 {"status": ff.EXACT, "symbol": f, "target_kind": "file", "reason": "strapi_module_file"}, "module")
            continue
        if kind != "routes":
            continue
        # a route file exports its router: `export default ..` (TypeScript) or `module.exports = ..` (the
        # JavaScript that Strapi's own generator writes)
        d = ctx.default_exports.get(f) or ctx.cjs_exports.get(f) or {}
        if d.get("kind") == "call" and d.get("callee") == "createCoreRouter":
            rec = ctx.site(f, d.get("site"))
            args = (rec or {}).get("args") or []
            uid = str(args[0].get("value")) if args and args[0].get("kind") == "string" else None
            m = re.fullmatch(r"api::([\w-]+)\.([\w-]+)", uid or "")
            if m is None:
                missing(conv, f, "router", "uid")
                continue
            plural = None
            txt = read_text(f"{root}{m.group(1)}/content-types/{m.group(2)}/schema.json")
            if txt:
                try:
                    plural = (json.loads(txt).get("info") or {}).get("pluralName")
                except Exception as _exc:
                    swallowed("analyzer/framework/file_routes:_strapi", _exc)
                    plural = None
            ctl = controller(m.group(1), m.group(2))
            for action, method, pieces in (("find", "GET", []), ("findOne", "GET", [":id"]), ("create", "POST", []),
                                           ("update", "PUT", [":id"]), ("delete", "DELETE", [":id"])):
                spec = Spec(role="endpoint", pieces=[str(plural or "{?}")] + pieces,
                            segments=[_seg("content_type", str(plural or uid))] + [_seg("dynamic", p) for p in pieces])
                tgt = ({"status": ff.EXACT, "symbol": ctl, "target_kind": "file", "reason": "strapi_controller_file"}
                       if ctl else {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": f"{uid}.{action}"})
                emit(conv, f, spec, "endpoint", method, tgt, f"core:{action}", line=d.get("line"),
                     registrar="strapi:createCoreRouter",
                     extra_route={"handler": f"{uid}.{action}", "api": m.group(1)},
                     path_override=route_path("/api", spec.pieces))
            continue
        val = d.get("value") if d.get("kind") == "object" else None
        routes = ((val or {}).get("fields") or {}).get("routes") if isinstance(val, Mapping) else None
        if not isinstance(routes, Mapping) or routes.get("kind") != "array":
            continue
        for it in routes.get("items") or ():
            fields = it.get("fields") or {} if isinstance(it, Mapping) else {}
            mth, pth, hnd = fields.get("method") or {}, fields.get("path") or {}, fields.get("handler") or {}
            if mth.get("kind") != "string" or pth.get("kind") != "string":
                continue
            handler = str(hnd.get("value")) if hnd.get("kind") == "string" else None
            hm = re.fullmatch(r"(?:api::([\w-]+)\.)?([\w-]+)\.([\w-]+)", handler or "")
            ctl = controller(hm.group(1) or api, hm.group(2)) if hm else None
            spec = Spec(role="endpoint", segments=[_seg("config", str(pth.get("value")))])
            tgt = ({"status": ff.EXACT, "symbol": ctl, "target_kind": "file", "reason": "strapi_controller_file"}
                   if ctl else {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": str(handler)})
            emit(conv, f, spec, "endpoint", str(mth.get("value")).upper(), tgt, "routes", line=d.get("line"),
                 registrar="strapi:routes", extra_route={"handler": handler, "api": api},
                 path_override=route_path("/api", [str(pth.get("value"))]))
