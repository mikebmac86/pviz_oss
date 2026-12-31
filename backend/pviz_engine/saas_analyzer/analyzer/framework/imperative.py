# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/imperative.py
"""
Imperative registration engine + route composition (FW-11, campaign
PVIZ-FRAMEWORK-20261020, pass F02; FRAMEWORK_SEMANTIC_MODEL.md sec. 7
`imperative_registration` + `route_compose`).

Language adapters (go_adapter, ts_adapter, rust_adapter, jvm_adapter)
translate their helper facts into normalized `Site`s; this module turns
sites plus a data-only registrar table into ROUTE_HANDLER / ROUTE_SCOPE
registrations. Nothing here is framework-specific.

Site
  one call (or DSL block) of the language's own call evidence: its file /
  line / col, the exact caller id, the callee leaf, the PROVEN registrar
  identity when the language resolver proves it (Go `external_symbol`,
  Rust `use`-resolved path, JVM import-proven fq), the receiver value link
  and the argument facts (FW-08/FW-09) with each callable argument already
  resolved by the language's own resolver (`Arg.target`).

Values (registration chain / scope facts)
  A site may PRODUCE a value: an application root (`gin.Default()`,
  `express()`), a scope (`r.Group("/v1")`, `express.Router()` mounted with
  `app.use('/api', router)`, `Router::new().nest(..)`, Ktor `route("/x")
  {}`) or a route builder (`app.route('/x')`, Vert.x `router.get("/x")`).
  A site's receiver is linked to the producing site through the helper's
  chain facts (the receiver is itself a call: `Recv`/receiver site key),
  an assigned-once binding (`x := r.Group(..)`, `const r = Router()`), a
  callback parameter of a scope site (`r.Route("/x", func(r chi.Router))`,
  `.group('/x', app => ..)`) or a DSL block nesting. Anything else is an
  unknown receiver.

Registrar proof
  `Site.registrar` set: proven by the language resolver. Otherwise (TS/JS)
  the registrar is `<value type>.<leaf>` where the receiver value type was
  produced by a proven constructor (import binding of the package
  specifier). An unknown receiver never proves a registrar: such sites are
  `registrar_unproven` diagnostics when the leaf is a known registrar leaf.

Route keys
  path = scope prefixes + own path; a segment from a non-literal argument
  renders `{?}` (path_status PARTIAL, join key `http:<M>:~<path>`, excluded
  from exact joins); no path argument at all -> UNRESOLVED. A route is exact
  only if target EXACT, path EXACT and every scope in its chain EXACT. A
  scope reached through an unknown receiver contributes `{?}` (PARTIAL).
  Duplicate exact (method, path) keys give `route_conflict` diagnostics.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

DYN = "{?}"


def ordering_unknown() -> str:
    from analyzer.framework.ordering import UNKNOWN_LEVEL

    return UNKNOWN_LEVEL

# Arg kinds that carry a literal / constant string value.
_STRING_KINDS = ("string", "const_ref", "template_static")
_PARTIAL_KINDS = ("concat", "template", "format")


# Fork patch 0038 (EC03 T1): slotted. The imperative adapters build one Site per call site of the repository and
# one Arg per argument (cal.com: 180k Site, 282k Arg alive at the framework stage's peak); no code assigns an
# attribute outside these fields, so the per-instance __dict__ is dropped.
@dataclass(slots=True)
class Arg:
    """One normalized argument fact (FW-08/FW-09)."""
    index: int
    kind: str                       # string|const_ref|concat|template|int|...|callable|func_lit|call|object|dynamic|other
    value: Optional[str] = None     # literal / constant / folded text (`{?}` for dynamic parts)
    partial: bool = False
    name: Optional[str] = None      # identifier / member / callee leaf
    raw: Optional[str] = None       # source-ish rendering for diagnostics
    target: Optional[Dict[str, Any]] = None   # resolved callable: {status, symbol|candidates|reason, external_symbol}
    fields: Dict[str, "Arg"] = field(default_factory=dict)   # object / composite keys
    args: List["Arg"] = field(default_factory=list)          # nested call args (depth 1)
    params: Tuple[str, ...] = ()    # callback parameter names (func_lit / arrow)
    span: Optional[Tuple[int, int]] = None                    # callback body range (lexical scoping)
    callee: Optional[str] = None    # nested call: proven identity of the callee (registrar/external symbol)


@dataclass(slots=True)  # fork patch 0038 (EC03 T1)
class Site:
    language: str
    file: str
    line: int
    col: int
    caller_symbol: str
    leaf: str
    args: List[Arg] = field(default_factory=list)
    registrar: Optional[str] = None      # proven registrar identity (language resolver)
    recv_site: Optional[Tuple[str, int, int]] = None   # receiver is the value produced by that site
    recv_var: Optional[Tuple[str, str]] = None         # (binding scope key, name)
    recv_param: Optional[Tuple[Tuple[str, int, int], int]] = None  # (scope site key, callback arg index)
    recv_unknown: Optional[str] = None   # reason the receiver value is not known
    produces_var: Optional[Tuple[str, str]] = None     # (binding scope key, name) assigned once
    block_of: Optional[Tuple[str, int, int]] = None    # DSL nesting: enclosing scope site (Ktor route{})
    static_root: bool = False            # a package-level registrar function (no receiver): the default root
    escapes: bool = False                # a root value that may leave its function (returned): mountable
    method_override: Optional[str] = None  # method proven by a method-router spec (`get(h)`, `web::post().to(h)`)
    raw: Optional[str] = None
    inputs: Tuple[str, ...] = ()
    # Set by the Rust adapter. They were assigned as ad hoc attributes, which a slotted class refuses: every
    # Rust repository with an Axum / Poem `.route(path, get(h))`, an Actix `.route(..)` or an
    # `OpenApiService::new(..)` lost ALL its imperative Rust routes to an AttributeError (reported only in the log).
    record_root: bool = False            # a root whose constructor arguments are recorded (poem-openapi service)
    _spec: bool = False                  # a synthetic site standing for a method-router spec (`get(h)`)
    _raw_args: Tuple[Any, ...] = ()      # the constructor arguments of a `record_root` site

    @property
    def key(self) -> Tuple[str, int, int]:
        return (self.file, self.line, self.col)


@dataclass(frozen=True)
class Rule:
    """One registrar-table row (data only)."""
    framework: str
    kind: str                 # route | scope | mount | root | builder | builder_route
    method: Optional[str] = None          # fixed HTTP method ("*" = any)
    method_arg: Optional[int] = None      # method taken from this arg (string literal)
    method_from_pattern: bool = False     # Go 1.22 `"GET /x"` patterns
    path_arg: Optional[int] = None
    handler: str = "last"                 # "last" | "<i>" | "none"
    prefix_arg: Optional[int] = None      # scope / mount prefix
    value_arg: Optional[int] = None       # mount: the mounted router value
    callback_arg: Optional[int] = None    # scope callback (receives the scope)
    returns: Optional[str] = None         # value type produced (TS registrar typing); "same" = receiver's type
    block: bool = False                   # DSL scope with a trailing block (Ktor)
    style: str = "colon"                  # path parameter syntax (documentation only)
    path_partial: bool = False            # route keys are PARTIAL by design (Warp filters)
    sub_router: bool = False              # root: a mountable router that is never an application root
    prefix_field: Optional[str] = None    # prefix from an options object field (`{prefix: '/v1'}`) of arg prefix_arg
    prefix_optional: bool = False         # mount: the prefix argument is present only with >= 2 arguments
    object_fields: Optional[Tuple[str, str, str]] = None  # route from one options object: (method, path, handler) keys
    prefix_from_builder: bool = False     # mount: the prefix is the receiver route builder's path (`route("/v1/*").subRouter(r)`)
    rule: str = ""
    # FW-22 (pass F05): middleware registration. kind "middleware": every
    # argument from `mw_from` (minus the matcher / phase arguments) is one
    # MIDDLEWARE registration on the receiver's scope; `returns` makes the
    # site a value producer (`same`: the receiver value, chained layers;
    # `mw_new_scope`: a new scope level whose routes get the middleware,
    # chi `With`). Mount rules with `mw_on_value` record proven function
    # values as middleware (Express / Koa / h3 `use(fn)`). `route_mw`: where
    # a route rule's own middleware arguments sit relative to the handler.
    mw_from: int = 0
    matcher_arg: Optional[int] = None
    matcher_kind: str = "prefix"
    matcher_optional: bool = False        # the matcher argument is present only with >= 2 arguments and is a string
    phase_arg: Optional[int] = None       # Fastify `addHook(name, fn)`: the hook name
    mw_on_value: bool = False
    mw_new_scope: bool = False
    mw_phase: Optional[str] = None
    route_mw: Optional[str] = None        # "before" | "after" | None (default: before for handler "last")


@dataclass
class _Value:
    framework: str
    vtype: Optional[str]
    prefix: Tuple[str, ...]           # composed prefix segments (already joined text pieces)
    exact: bool                       # every prefix piece literal / constant and every scope EXACT
    chain: Tuple[str, ...]            # ROUTE_SCOPE ref tokens (outermost first)
    method: Optional[str] = None      # route builder method
    path: Optional[str] = None        # route builder path
    path_exact: bool = True
    # FW-22 (pass F05): scope levels outermost first: (scope key, entry) --
    # entry = (file, line, col, 0, body) of the site attaching the next level
    # (None: the consuming route / middleware site itself)
    levels: Tuple[Tuple[str, Optional[Tuple[Any, ...]]], ...] = ()


def _arg_at(site: Site, index: Optional[int]) -> Optional[Arg]:
    if index is None:
        return None
    if index < 0:
        return site.args[index] if len(site.args) >= -index else None
    return next((a for a in site.args if a.index == index), None)


def _prefix(site: Site, rule: Rule) -> Tuple[Optional[str], str]:
    """(prefix text, status) a scope / mount / root site contributes."""
    if rule.prefix_field:
        opts = _arg_at(site, rule.prefix_arg if rule.prefix_arg is not None else 0)
        if opts is None or opts.kind != "object":
            return None, ff.EXACT
        f = opts.fields.get(rule.prefix_field)
        return arg_text(f) if f is not None else (None, ff.EXACT)
    if rule.prefix_arg is None:
        return None, ff.EXACT
    if rule.prefix_optional and len(site.args) < 2:
        return None, ff.EXACT
    a = _arg_at(site, rule.prefix_arg)
    if a is None:
        return None, ff.EXACT
    return arg_text(a)


def _ref(site: Site) -> str:
    return f"<ref:{site.file}:{site.line}:{site.col}>"


def _entry(site: Site) -> Tuple[Any, ...]:
    return (site.file, site.line, site.col, 0, site.caller_symbol)


def _enter(levels: Tuple[Tuple[str, Optional[Tuple[Any, ...]]], ...], site: Site) -> Tuple[Tuple[str, Optional[Tuple[Any, ...]]], ...]:
    """`levels` with the innermost level entered by `site` (scope / builder
    / mount sites attach the next level there)."""
    if not levels:
        return levels
    key, ent = levels[-1]
    return levels[:-1] + ((key, ent if ent is not None else _entry(site)),)


def _root_levels(site: Site) -> Tuple[Tuple[str, Optional[Tuple[Any, ...]]], ...]:
    return ((f"body:{site.caller_symbol}", _entry(site)), (_ref(site), None))


def arg_text(arg: Optional[Arg]) -> Tuple[Optional[str], str]:
    """(text, status) of a path-like argument: EXACT for a literal /
    single-binding constant, PARTIAL for a template / concatenation with
    dynamic parts (rendered `{?}`), UNRESOLVED otherwise."""
    if arg is None:
        return None, ff.UNRESOLVED
    if arg.kind in _STRING_KINDS and arg.value is not None and not arg.partial:
        return arg.value, ff.EXACT
    if (arg.kind in _PARTIAL_KINDS or arg.partial) and arg.value is not None:
        return arg.value, ff.PARTIAL if DYN in arg.value or arg.partial else ff.EXACT
    return DYN, ff.PARTIAL if arg.kind not in ("", "none") else ff.UNRESOLVED


def join_path(*parts: Optional[str]) -> str:
    segs: List[str] = []
    for p in parts:
        if not p:
            continue
        for s in str(p).split("/"):
            if s:
                segs.append(s)
    trailing = bool(parts) and bool(parts[-1]) and str(parts[-1]).endswith("/") and len(str(parts[-1])) > 1
    out = "/" + "/".join(segs)
    return out + "/" if trailing and out != "/" else out


def route_join(method: Optional[str], path: str, exact: bool) -> str:
    from core.build_pipeline.py_crosstalk_contract import join_http

    m = (method or "*").upper()
    key = join_http(m if m != "*" else None, path.replace(DYN, "{dyn}"), canon_params=True)
    if not exact:
        head = key.split(":", 2)
        key = f"{head[0]}:{head[1]}:~{head[2]}" if len(head) == 3 else key
    return key


def go_pattern(pattern: str) -> Tuple[Optional[str], str, bool]:
    """Go 1.22 ServeMux pattern `[METHOD ][HOST]/[PATH]` -> (method, path,
    host_qualified). `{$}` (exact match) is dropped; `{name...}` kept."""
    p = pattern.strip()
    method = None
    if " " in p:
        head, rest = p.split(" ", 1)
        if head.isupper() and head.isalpha():
            method, p = head, rest.strip()
    host = False
    if not p.startswith("/") and "/" in p:
        host = True
        p = p[p.index("/"):]
    p = p.replace("{$}", "")
    return method, (p or "/"), host


def _target_of(arg: Optional[Arg]) -> Dict[str, Any]:
    if arg is None:
        return {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": None}
    t = dict(arg.target or {})
    if not t:
        t = {"status": ff.UNRESOLVED, "reason": "parameter_value" if arg.kind == "param" else "dynamic_expression"}
    t.setdefault("raw", arg.raw or arg.name or arg.value)
    st = t.get("status")
    if st == ff.AMBIGUOUS and len(set(t.get("candidates") or ())) < 2:
        t = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": t.get("raw")}
    if st == ff.EXTERNAL and not t.get("external_symbol"):
        t = {"status": ff.UNRESOLVED, "reason": "external_unknown", "raw": t.get("raw")}
    if st == ff.UNRESOLVED and t.get("reason") not in ff.UNRESOLVED_REASONS:
        t["reason"] = "dynamic_expression"
    return t


class Engine:
    """One language run's imperative registration pass."""

    def __init__(
        self,
        *,
        language: str,
        adapter: str,
        rules: Mapping[str, Rule],
        constructors: Optional[Mapping[str, Rule]] = None,
        registrar_leaves: Optional[Mapping[str, Sequence[str]]] = None,
        detected: Optional[Callable[[str, str], bool]] = None,
        file_frameworks: Optional[Callable[[str], Iterable[str]]] = None,
    ) -> None:
        self.language = language
        self.adapter = adapter
        self.rules = dict(rules)
        self.constructors = dict(constructors or {})
        # framework -> leaves that look like registrars (unproven diagnostics)
        self.registrar_leaves = {k: frozenset(v) for k, v in (registrar_leaves or {}).items()}
        self.detected = detected or (lambda fw, f: True)
        # frameworks evidenced in a file (imports): attribution of unproven rows
        self.file_frameworks = file_frameworks
        self.sites: Dict[Tuple[str, int, int], Site] = {}
        self.by_var: Dict[Tuple[str, str], List[Site]] = {}
        self._values: Dict[Tuple[str, int, int], Optional[_Value]] = {}
        self._busy: set = set()
        # pass F03 (FW-16): mounts of a PROVEN function value (Actix
        # `.service(handler)` of an attribute-route fn) with the composed
        # prefix of the receiver, and the mount prefix of root sites flagged
        # `record_root` (poem-openapi `OpenApiService::new(..)`). Consumed by
        # the declarative adapters; never records of their own.
        self.value_mounts: List[Dict[str, Any]] = []
        self.root_prefixes: Dict[Tuple[str, int, int], Tuple[Tuple[str, ...], bool, Tuple[str, ...]]] = {}
        self._recv_walking: List[Tuple[str, int, int]] = []  # sites on the current _recv_value walk

    # -- inputs ---------------------------------------------------------
    def add(self, site: Site) -> None:
        self.sites[site.key] = site
        if site.produces_var:
            self.by_var.setdefault(site.produces_var, []).append(site)

    def rule_for(self, site: Site, recv: Optional[_Value]) -> Optional[Rule]:
        if site.registrar:
            r = self.rules.get(site.registrar) or self.constructors.get(site.registrar)
            if r is not None:
                return r
        if recv is not None and recv.vtype:
            return self.rules.get(f"{recv.vtype}.{site.leaf}")
        return None

    # -- value flow -----------------------------------------------------
    # 2026-12-11: prometheus hit RecursionError here -- the receiver-site walk had no cycle guard of its own (`_busy` only
    # covers value_of), so a cycle among receiver sites, or a very long chain, recursed without bound and the whole Go
    # imperative stage failed. A site already on the walk, or a walk deeper than this, has no provable receiver value.
    _RECV_MAX_DEPTH = 200

    def _recv_value(self, site: Site) -> Optional[_Value]:
        walking = self._recv_walking
        if site.key in walking or len(walking) >= self._RECV_MAX_DEPTH:
            return None
        walking.append(site.key)
        try:
            return self._recv_value_inner(site)
        finally:
            walking.pop()

    def _recv_value_inner(self, site: Site) -> Optional[_Value]:
        if site.recv_site is not None and site.recv_site in self.sites:
            prod = self.sites[site.recv_site]
            prule = self.rule_for(prod, self._recv_value(prod)) if prod.key not in self._busy else None
            if prule is not None and prule.kind == "scope" and prule.callback_arg is not None and prule.returns == "same":
                # `.group('/v1', cb).get(..)`: the chain continues on the receiver
                return self._recv_value(prod)
            return self.value_of(prod)
        if site.recv_var is not None:
            producers = self.by_var.get(site.recv_var) or []
            if len(producers) == 1:
                return self.value_of(producers[0])
            return None
        if site.recv_param is not None:
            scope_key, cb_index = site.recv_param
            scope_site = self.sites.get(scope_key)
            if scope_site is None:
                return None
            outer = self.value_of(scope_site)
            return outer
        if site.block_of is not None and site.block_of in self.sites:
            return self.value_of(self.sites[site.block_of])
        return None

    def value_of(self, site: Site) -> Optional[_Value]:
        if site.key in self._values:
            return self._values[site.key]
        if site.key in self._busy:
            return None
        self._busy.add(site.key)
        try:
            recv = self._recv_value(site)
            rule = self.rule_for(site, recv)
            val: Optional[_Value] = None
            if rule is not None and rule.kind == "root":
                text, st = _prefix(site, rule)
                val = _Value(rule.framework, rule.returns, (text,) if text else (), st == ff.EXACT, (),
                             levels=_root_levels(site))
            elif rule is not None and rule.kind in ("scope", "builder"):
                base = recv or self._unknown_base(site, rule)
                text, st = _prefix(site, rule)
                vtype = base.vtype if rule.returns == "same" else (rule.returns or base.vtype)
                if rule.kind == "builder":
                    val = _Value(rule.framework, vtype, base.prefix, base.exact, base.chain,
                                 method=rule.method, path=text, path_exact=st == ff.EXACT,
                                 levels=_enter(base.levels, site))
                else:
                    val = _Value(rule.framework, vtype, base.prefix + ((text,) if text else ()),
                                 base.exact and st == ff.EXACT, base.chain + (_ref(site),),
                                 levels=_enter(base.levels, site) + ((_ref(site), None),))
            elif rule is not None and rule.kind == "route" and rule.returns:
                # fluent registration returning the same scope (`app.get(..).post(..)`)
                base = recv or (_Value(rule.framework, None, (), True, (), levels=self._static_levels(site))
                                if site.static_root else self._unknown_base(site, rule))
                vtype = base.vtype if rule.returns == "same" else rule.returns
                val = _Value(base.framework, vtype, base.prefix, base.exact, base.chain, base.method, base.path,
                             base.path_exact, levels=base.levels)
            elif rule is not None and rule.kind == "passthrough":
                val = recv
            elif rule is not None and rule.kind == "middleware" and rule.returns:
                # FW-22: chained layers keep the value; chi `With` opens a level
                base = recv or self._unknown_base(site, rule)
                if rule.mw_new_scope:
                    val = _Value(base.framework, base.vtype, base.prefix, base.exact, base.chain, base.method,
                                 base.path, base.path_exact, levels=_enter(base.levels, site) + ((_ref(site), None),))
                elif rule.returns == "same":
                    val = recv
                else:
                    val = _Value(rule.framework, rule.returns, base.prefix, base.exact, base.chain,
                                 levels=base.levels)
            elif rule is not None and rule.kind == "mount" and rule.returns:
                base = recv or self._unknown_base(site, rule)
                vtype = base.vtype if rule.returns == "same" else rule.returns
                val = _Value(base.framework, vtype, base.prefix, base.exact, base.chain, levels=base.levels)
            self._values[site.key] = val
            return val
        finally:
            self._busy.discard(site.key)

    def _unknown_base(self, site: Site, rule: Rule) -> _Value:
        return _Value(rule.framework, None, (DYN,), False, (), levels=((ordering_unknown(), None),))

    @staticmethod
    def _static_levels(site: Site) -> Tuple[Tuple[str, Optional[Tuple[Any, ...]]], ...]:
        """A package-level registrar (no receiver): the default root of its
        registering body."""
        return ((f"body:{site.caller_symbol}", None),)

    # -- mounts -----------------------------------------------------------
    def _mounts(self) -> Dict[Tuple[str, int, int], List[Tuple[Site, Optional[_Value], str, str]]]:
        """root site key of a mounted router -> [(mount site, outer
        receiver value, prefix text, prefix status)]."""
        out: Dict[Tuple[str, int, int], List[Tuple[Site, Optional[_Value], str, str]]] = {}
        for site in self._ordered():
            recv = self._recv_value(site)
            rule = self.rule_for(site, recv)
            if rule is None or rule.kind != "mount" or rule.value_arg is None:
                continue
            mounted = _arg_at(site, rule.value_arg)
            producer = self._mounted_site(mounted) if mounted is not None else None
            if producer is None:
                continue
            text, st = self._builder_prefix(recv) if rule.prefix_from_builder else _prefix(site, rule)
            root = self._root_site(producer) or producer
            out.setdefault(root.key, []).append((site, recv, text or "", st))
        return out

    @staticmethod
    def _builder_prefix(recv: Optional[_Value]) -> Tuple[Optional[str], str]:
        if recv is None or recv.path is None:
            return DYN, ff.PARTIAL
        p = recv.path
        while p.endswith("*") or (p.endswith("/") and len(p) > 1):
            p = p[:-1]
        return p, ff.EXACT if recv.path_exact else ff.PARTIAL

    def _mounted_site(self, arg: Arg) -> Optional[Site]:
        t = arg.target or {}
        sk = t.get("value_site")
        if isinstance(sk, tuple) and sk in self.sites:
            return self.sites[sk]
        return None

    # -- output -----------------------------------------------------------
    def _ordered(self) -> List[Site]:
        return [self.sites[k] for k in sorted(self.sites)]

    def run(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        regs: List[Dict[str, Any]] = []
        diags: List[Dict[str, Any]] = []
        mounts = self._mounts()
        memo: Dict[Tuple[str, int, int], Tuple[Tuple[str, ...], bool, Tuple[str, ...], Tuple[Any, ...]]] = {}
        busy: set = set()
        unknown_lv = ((ordering_unknown(), None),)

        def root_prefix(root: Site) -> Tuple[Tuple[str, ...], bool, Tuple[str, ...], Tuple[Any, ...]]:
            """Prefix / exactness / scope chain / outer scope levels (FW-22) a
            root value is mounted under."""
            if root.key in memo:
                return memo[root.key]
            if root.key in busy:
                return (DYN,), False, (), unknown_lv
            busy.add(root.key)
            try:
                rows = mounts.get(root.key) or []
                if len(rows) == 1:
                    msite, outer, text, st = rows[0]
                    o = rooted(msite, outer) if outer is not None else self._unknown_base(msite, Rule(framework="", kind="mount"))
                    res = (o.prefix + ((text,) if text else ()), o.exact and st == ff.EXACT, o.chain + (_ref(msite),),
                           _enter(o.levels, msite))
                elif rows or self._is_router_root(root) or root.escapes:
                    # mounted more than once, or a sub-router never mounted here
                    res = (DYN,), False, (), unknown_lv
                else:
                    res = (), True, (), ()
                memo[root.key] = res
                return res
            finally:
                busy.discard(root.key)

        def rooted(site: Site, val: _Value) -> _Value:
            root = self._root_site(site)
            if root is None:
                return val
            pre, ex, ch, lv = root_prefix(root)
            if not pre and not ch and ex and not lv:
                return val
            return _Value(val.framework, val.vtype, pre + val.prefix, ex and val.exact, ch + val.chain,
                          val.method, val.path, val.path_exact, levels=tuple(lv) + val.levels)

        exact_keys: Dict[str, List[str]] = {}
        for site in self._ordered():
            recv = self._recv_value(site)
            rule = self.rule_for(site, recv)
            if rule is None:
                fw = self._unproven_framework(site)
                if fw:
                    diags.append(ff.registrar_unproven_row(
                        framework=fw, language=self.language, kind="ROUTE_HANDLER",
                        site={"file": site.file, "line": site.line, "caller_symbol": site.caller_symbol},
                        raw=site.raw or site.leaf, rule=f"{self.adapter}.unproven_receiver",
                    ))
                continue
            if rule.kind == "middleware":
                if self.detected(rule.framework, site.file):
                    regs.extend(self._middleware_records(site, rule, rooted(site, recv) if recv is not None else None, recv))
                continue
            if rule.kind in ("root", "builder", "passthrough", "route_method"):
                continue  # value producers / modifiers: no record of their own
            if not self.detected(rule.framework, site.file):
                diags.append(ff.registrar_unproven_row(
                    framework=rule.framework, language=self.language, kind="ROUTE_HANDLER",
                    site={"file": site.file, "line": site.line, "caller_symbol": site.caller_symbol},
                    raw=site.raw or site.leaf, rule=f"{self.adapter}.framework_not_detected",
                ))
                continue
            if rule.kind in ("scope", "builder"):
                val = self.value_of(site)
                if val is None:
                    continue
                if rule.kind == "scope":
                    regs.append(self._scope_record(site, rule, rooted(site, val), recv))
                    if rule.mw_from:
                        regs.extend(self._middleware_records(site, rule, rooted(site, val), recv))
                continue
            if rule.kind == "mount" and rule.mw_on_value:
                # FW-22: `use(fn)` / `use('/p', fn, ..)` -- proven function
                # values (not mounted routers) are middleware
                regs.extend(self._middleware_records(site, rule, rooted(site, recv) if recv is not None else None, recv))
            if rule.kind == "mount":
                mv = _arg_at(site, rule.value_arg)
                mt = (mv.target or {}) if mv is not None else {}
                if mv is not None and mt.get("status") == ff.EXACT and mt.get("symbol") and self._mounted_site(mv) is None:
                    base_m = rooted(site, recv) if recv is not None else self._unknown_base(site, rule)
                    text_m, st_m = _prefix(site, rule)
                    self.value_mounts.append({
                        "framework": rule.framework, "symbol": str(mt["symbol"]), "file": site.file, "line": site.line,
                        "prefix": base_m.prefix + ((text_m,) if text_m else ()),
                        "exact": base_m.exact and st_m == ff.EXACT, "chain": base_m.chain,
                    })
                rec_m = self._mount_record(site, rule, rooted(site, recv) if recv is not None else None)
                if rec_m is not None:
                    regs.append(rec_m)
                continue
            if rule.kind != "route":
                continue
            if recv is not None:
                base = rooted(site, recv)
            elif site.static_root:
                base = _Value(rule.framework, None, (), True, ())
            else:
                base = self._unknown_base(site, rule)
            rec = self._route_record(site, rule, base)
            if rec is None:
                continue
            # FW-22: chain context (scope levels) + route-local middleware
            lv = base.levels if (recv is not None or not site.static_root) else self._static_levels(site)
            rec["_mwctx"] = {"levels": [list(x) for x in lv], "unknown": recv is None and not site.static_root}
            regs.extend(self._route_local_middleware(site, rule, rec))
            regs.append(rec)
            route = rec["attributes"]["route"]
            if rec["status"] == ff.EXACT and route.get("path_status") == ff.EXACT and route.get("scopes_exact"):
                exact_keys.setdefault((rule.framework, f"{route.get('method')} {route.get('path')}"), []).append(
                    site.file + ":" + str(site.line))
        for site in self._ordered():
            if getattr(site, "record_root", False):
                pre_, ex_, ch_, _lv = root_prefix(site)
                self.root_prefixes[site.key] = (pre_, ex_, ch_)
        for fw, key in sorted(exact_keys):
            where = exact_keys[(fw, key)]
            if len(where) > 1:
                diags.append({
                    "framework": fw, "language": self.language, "kind": "ROUTE_HANDLER",
                    "status": ff.AMBIGUOUS, "reason": "route_conflict", "raw": key,
                    "site": {"file": where[0].rsplit(":", 1)[0], "line": int(where[0].rsplit(":", 1)[1])},
                    "sites": sorted(where), "rule": f"{self.adapter}.route_conflict",
                })
        return regs, diags

    # -- FW-22 middleware ---------------------------------------------------------
    def _middleware_records(self, site: Site, rule: Rule, val: Optional[_Value], recv: Optional[_Value]) -> List[Dict[str, Any]]:
        from analyzer.framework import ordering

        out: List[Dict[str, Any]] = []
        skip = {rule.phase_arg}
        matcher = None
        m_arg = None
        if rule.matcher_arg is not None:
            cand = _arg_at(site, rule.matcher_arg)
            ok = cand is not None and (not rule.matcher_optional or (len(site.args) >= 2 and cand.kind in
                                                                     _STRING_KINDS + _PARTIAL_KINDS))
            if ok:
                m_arg = cand
                text, st = arg_text(cand)
                matcher = (text, st, rule.matcher_kind)
                skip.add(cand.index)
        if rule.kind == "mount" and rule.prefix_arg is not None and m_arg is None:
            cand = _arg_at(site, rule.prefix_arg)
            if cand is not None and len(site.args) >= 2 and cand.kind in _STRING_KINDS + _PARTIAL_KINDS:
                text, st = arg_text(cand)
                matcher = (text, st, rule.matcher_kind)
                skip.add(cand.index)
        phase: Optional[Tuple[str, int]] = (rule.mw_phase, ordering.PHASE_RANKS.get(rule.mw_phase, 0)) if rule.mw_phase else None
        relation = None
        if rule.phase_arg is not None:
            pa = _arg_at(site, rule.phase_arg)
            ptext, pst = arg_text(pa)
            hook = ordering.FASTIFY_HOOKS.get(str(ptext)) if pst == ff.EXACT else None
            phase = (str(ptext), hook[0]) if hook else (str(ptext if pst == ff.EXACT else DYN), 0)
            relation = hook[1] if hook else None
        if rule.mw_new_scope or rule.kind == "scope":
            # chi `With` / gin / echo / fiber `Group(prefix, mw..)`: the new scope
            scope, scope_kind = _ref(site), "scope"
            skip.update({rule.prefix_arg, rule.callback_arg})
        elif recv is not None and recv.levels:
            scope = recv.levels[-1][0]
            scope_kind = ("unknown" if scope == ordering.UNKNOWN_LEVEL else "body" if scope.startswith("body:")
                          else "scope" if recv.chain and scope == recv.chain[-1] else "app_root")
        elif site.static_root:
            scope, scope_kind = f"body:{site.caller_symbol}", "body"
        else:
            scope, scope_kind = ordering.UNKNOWN_LEVEL, "unknown"
        for a in site.args:
            if a.index < rule.mw_from or a.index in skip:
                continue
            if rule.kind == "mount":
                if self._mounted_site(a) is not None:
                    continue  # a mounted router: the mount record
                t = a.target or {}
                # an unresolved `use(x)` value may be a router: it stays the
                # F02 mount scope (mount_status UNRESOLVED), never middleware
                if not t or a.kind in _STRING_KINDS + _PARTIAL_KINDS or t.get("status") == ff.UNRESOLVED:
                    continue
            if a.kind in ("number", "int", "bool", "null", "undefined"):
                continue
            target, expands = self._middleware_target(a)
            attrs = {"middleware": {"registrar_rule": rule.rule or f"{rule.framework}.middleware", "arg_index": a.index}}
            rec = ff.make_registration(
                framework=rule.framework, language=self.language, kind="MIDDLEWARE", mechanism="imperative_call",
                site=self._site(site), target=target, adapter=self.adapter, rule=rule.rule or f"{rule.framework}.middleware",
                inputs=site.inputs, attributes=attrs, registrar_leaf=site.leaf,
                scope_chain=list(val.chain) if val is not None else [],
            )
            rec["_mw"] = ordering.mw_facts(
                framework=rule.framework, scope=scope, body=site.caller_symbol, seq=(site.file, site.line, site.col, a.index),
                phase=phase, relation=relation, matcher=matcher, scope_kind=scope_kind, expands=expands,
                scope_site=self._scope_site(scope) if scope_kind == "app_root" else None)
            out.append(rec)
        return out

    def _middleware_target(self, a: Arg) -> Tuple[Dict[str, Any], Optional[str]]:
        """(target, expands) of one middleware argument: a value produced by
        a stack builder site (Tower `ServiceBuilder`) expands to that stack's
        own middleware; adapter hints from the language adapters
        (`mw_wrapped`: `from_fn(f)` -> f; `mw_external`: an external layer
        constructor) refine an otherwise UNRESOLVED value."""
        raw_t = dict(a.target or {})
        expands = None
        vs = raw_t.get("value_site")
        if isinstance(vs, tuple) and vs in self.sites:
            v = self.value_of(self.sites[vs])
            if v is not None and v.levels and v.vtype and self.rules.get(f"{v.vtype}.layer") is not None \
                    and self.rules[f"{v.vtype}.layer"].kind == "middleware" and not v.chain:
                expands = v.levels[-1][0]
        if isinstance(raw_t.get("mw_wrapped"), Mapping):
            target = dict(raw_t["mw_wrapped"])
            target.setdefault("raw", a.raw)
        elif raw_t.get("mw_external") and raw_t.get("status") == ff.UNRESOLVED:
            target = {"status": ff.EXTERNAL, "external_symbol": str(raw_t["mw_external"]), "raw": a.raw,
                      "reason": "external_middleware_value"}
        elif expands is not None:
            target = {"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": a.raw, "note": "middleware_stack"}
        else:
            target = _target_of(a)
        for k in ("value_site", "mw_wrapped", "mw_external"):
            target.pop(k, None)
        return target, expands

    def _scope_site(self, scope: str) -> Optional[Dict[str, Any]]:
        """{file, line, registrar} of the root site a `<ref:f:l:c>` scope names."""
        if not hasattr(self, "_ref_sites"):
            self._ref_sites = {_ref(s_): s_ for s_ in self.sites.values()}
        s_ = self._ref_sites.get(scope)
        return {"file": s_.file, "line": s_.line, "registrar": s_.registrar or s_.leaf} if s_ is not None else None

    def _route_local_middleware(self, site: Site, rule: Rule, rec: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Middleware arguments of a route registration itself (`app.get(p,
        auth, h)`, Gin `GET(p, mw, h)`; Echo `GET(p, h, mw..)`)."""
        from analyzer.framework import ordering

        side = rule.route_mw or ("before" if rule.handler == "last" else None)
        if side is None or rule.object_fields:
            return []
        handler = self._handler_arg(site, rule)
        if handler is None:
            return []
        fixed = {rule.path_arg, rule.method_arg}
        if side == "before":
            args = [a for a in site.args if a.index < handler.index and a.index not in fixed]
        else:
            args = [a for a in site.args if a.index > handler.index and a.index not in fixed]
        out: List[Dict[str, Any]] = []
        token = f"<local:{site.file}:{site.line}:{site.col}>"
        for a in args:
            if a.kind in _STRING_KINDS + _PARTIAL_KINDS or a.kind in ("number", "int", "bool", "object", "array"):
                continue
            target = _target_of(a)
            target.pop("value_site", None)
            r = ff.make_registration(
                framework=rule.framework, language=self.language, kind="MIDDLEWARE", mechanism="imperative_call",
                site=self._site(site), target=target, adapter=self.adapter,
                rule=(rule.rule or f"{rule.framework}.route") + ".route_middleware", inputs=site.inputs,
                attributes={"middleware": {"registrar_rule": rule.rule or f"{rule.framework}.route", "route_local": True,
                                           "arg_index": a.index}},
                registrar_leaf=site.leaf, scope_chain=list(rec.get("scope_chain") or ()),
            )
            r["_mw"] = ordering.mw_facts(framework=rule.framework, scope=token, body=site.caller_symbol,
                                         seq=(site.file, site.line, site.col, a.index), route_local=token,
                                         scope_kind="route")
            out.append(r)
        if out:
            rec["_mwlocal"] = token
        return out

    def _root_site(self, site: Site) -> Optional[Site]:
        seen = set()
        cur: Optional[Site] = site
        last: Optional[Site] = None
        while cur is not None and cur.key not in seen:
            seen.add(cur.key)
            last = cur
            nxt: Optional[Site] = None
            if cur.recv_site is not None:
                nxt = self.sites.get(cur.recv_site)
            elif cur.recv_var is not None:
                prods = self.by_var.get(cur.recv_var) or []
                nxt = prods[0] if len(prods) == 1 else None
            elif cur.recv_param is not None:
                nxt = self.sites.get(cur.recv_param[0])
            elif cur.block_of is not None:
                nxt = self.sites.get(cur.block_of)
            cur = nxt
        return last

    def _is_router_root(self, site: Site) -> bool:
        rule = self.rule_for(site, None)
        return rule is not None and rule.kind == "root" and rule.sub_router

    def _unproven_framework(self, site: Site) -> Optional[str]:
        allowed = set(self.file_frameworks(site.file)) if self.file_frameworks is not None else None
        for fw in sorted(self.registrar_leaves):
            if allowed is not None and fw not in allowed:
                continue
            if site.leaf in self.registrar_leaves[fw] and site.registrar is None and self.detected(fw, site.file) \
                    and site.recv_unknown is not None:
                return fw
        return None

    def _site(self, site: Site) -> Dict[str, Any]:
        return {"file": site.file, "line": site.line, "col": site.col, "caller_symbol": site.caller_symbol,
                "registrar": site.registrar or site.leaf}

    def _scope_record(self, site: Site, rule: Rule, val: _Value, recv: Optional[_Value]) -> Dict[str, Any]:
        text, st = _prefix(site, rule)
        prefix = join_path(*val.prefix) if val.prefix != (DYN,) or text else join_path(DYN)
        attrs = {"scope": {"prefix": text, "prefix_status": st, "full_prefix": prefix,
                           "full_prefix_status": ff.EXACT if val.exact else ff.PARTIAL}}
        if recv is None:
            attrs["scope"]["receiver_status"] = ff.UNRESOLVED
        cb = _arg_at(site, rule.callback_arg)
        if cb is not None and cb.target and cb.target.get("status") == ff.EXACT:
            target = dict(cb.target, target_kind="callable")
        else:
            target = {"status": ff.EXACT, "symbol": ff.SCOPE_SELF, "target_kind": "scope"}
        rec = ff.make_registration(
            framework=rule.framework, language=self.language, kind="ROUTE_SCOPE", mechanism="imperative_call",
            site=self._site(site), target=target, adapter=self.adapter, rule=rule.rule or f"{rule.framework}.scope",
            inputs=site.inputs, attributes=attrs, registrar_leaf=site.leaf, liveness="none",
            scope_chain=list(val.chain[:-1]),
        )
        rec["_ref"] = _ref(site)
        return rec

    def _mount_record(self, site: Site, rule: Rule, recv: Optional[_Value]) -> Optional[Dict[str, Any]]:
        text, st = self._builder_prefix(recv) if rule.prefix_from_builder else _prefix(site, rule)
        text = text or ""
        mounted = _arg_at(site, rule.value_arg)
        producer = self._mounted_site(mounted) if mounted is not None else None
        if mounted is None:
            return None
        if producer is None and (mounted.target or {}).get("status") in (ff.EXACT, ff.EXTERNAL, ff.AMBIGUOUS):
            # a proven function / package value (`app.use(express.json())`,
            # `app.use('/x', handler)`): middleware or a handler, not a router
            # mount (FW-22 owns middleware)
            return None
        attrs = {"scope": {"prefix": text, "prefix_status": st,
                           "mount_status": ff.EXACT if producer is not None else ff.UNRESOLVED}}
        if mounted is not None and producer is None:
            attrs["scope"]["mounted_raw"] = mounted.raw or mounted.name
        base = recv or self._unknown_base(site, rule)
        rec = ff.make_registration(
            framework=rule.framework, language=self.language, kind="ROUTE_SCOPE", mechanism="imperative_call",
            site=self._site(site), target={"status": ff.EXACT, "symbol": ff.SCOPE_SELF, "target_kind": "scope"},
            adapter=self.adapter, rule=rule.rule or f"{rule.framework}.mount", inputs=site.inputs, attributes=attrs,
            registrar_leaf=site.leaf, liveness="none", scope_chain=list(base.chain),
        )
        rec["_ref"] = _ref(site)
        return rec

    def _handler_arg(self, site: Site, rule: Rule) -> Optional[Arg]:
        if rule.handler == "none":
            return None
        if rule.handler == "last":
            cands = [a for a in site.args if rule.path_arg is None or a.index != rule.path_arg]
            cands = [a for a in cands if rule.method_arg is None or a.index != rule.method_arg]
            return cands[-1] if cands else None
        i = int(rule.handler)
        return next((a for a in site.args if a.index == i), None)

    def _route_record(self, site: Site, rule: Rule, base: _Value) -> Optional[Dict[str, Any]]:
        if rule.object_fields:
            opts = _arg_at(site, 0)
            if opts is None or opts.kind != "object":
                return None
            mk, pk, hk = rule.object_fields
            m_arg, p_arg, h_arg = opts.fields.get(mk), opts.fields.get(pk), opts.fields.get(hk)
            if m_arg is not None:
                m_arg = Arg(index=-2, kind=m_arg.kind, value=m_arg.value, partial=m_arg.partial)
            if p_arg is not None:
                p_arg = Arg(index=-3, kind=p_arg.kind, value=p_arg.value, partial=p_arg.partial)
            synthetic = Site(language=site.language, file=site.file, line=site.line, col=site.col,
                             caller_symbol=site.caller_symbol, leaf=site.leaf,
                             args=[a for a in (m_arg, p_arg) if a is not None] + ([h_arg] if h_arg is not None else []),
                             registrar=site.registrar, inputs=site.inputs)
            if h_arg is not None:
                h_arg.index = 99
            rule = Rule(rule.framework, "route", method=None if m_arg is not None else "*",
                        method_arg=-2 if m_arg is not None else None, path_arg=-3 if p_arg is not None else None,
                        handler="99" if h_arg is not None else "none", rule=rule.rule)
            site = synthetic
        method = rule.method
        if rule.method_arg is not None:
            m_arg = next((a for a in site.args if a.index == rule.method_arg), None) if rule.method_arg >= -3 else None
            mt, ms = arg_text(m_arg)
            method = mt.upper() if ms == ff.EXACT and mt else DYN
        if base.method and method in (None, "*"):
            method = base.method
        if site.method_override:
            method = site.method_override
        path_text: Optional[str]
        if rule.path_arg is not None:
            p_arg = next((a for a in site.args if a.index == rule.path_arg), None)
            path_text, pst = arg_text(p_arg)
        elif base.path is not None:
            path_text, pst = base.path, ff.EXACT if base.path_exact else ff.PARTIAL
        else:
            path_text, pst = "", ff.EXACT
        host = False
        if rule.method_from_pattern and pst == ff.EXACT and path_text is not None:
            pm, path_text, host = go_pattern(path_text)
            method = pm or method or "*"
        if pst == ff.UNRESOLVED:
            full, full_status = None, ff.UNRESOLVED
        else:
            full = join_path(*(base.prefix + ((path_text,) if path_text else ())))
            full_status = ff.EXACT if (pst == ff.EXACT and base.exact and not rule.path_partial) else ff.PARTIAL
        handler = self._handler_arg(site, rule)
        target = _target_of(handler)
        route: Dict[str, Any] = {"protocol": "http", "method": (method or "*").upper() if method != DYN else DYN,
                                 "path": full, "path_status": full_status, "scopes_exact": base.exact}
        if path_text is not None and rule.path_arg is not None:
            route["local_path"] = path_text
        if full is not None and route["method"] != DYN:
            route["join"] = route_join(route["method"], full, full_status == ff.EXACT)
        if host:
            route["host_qualified"] = True
        others = [a for a in site.args if handler is not None and a.index < handler.index and a.index not in (rule.path_arg, rule.method_arg)]
        if others:
            route["route_middleware_args"] = len(others)
        return ff.make_registration(
            framework=rule.framework, language=self.language, kind="ROUTE_HANDLER", mechanism="imperative_call",
            site=self._site(site), target=target, adapter=self.adapter, rule=rule.rule or f"{rule.framework}.route",
            inputs=site.inputs, attributes={"route": route}, registrar_leaf=site.leaf,
            scope_chain=list(base.chain),
        )
