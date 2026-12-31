# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/go_commands.py
"""
Cobra command trees (FW-24, campaign PVIZ-FRAMEWORK-20261020, pass F05).

goextract emits keyed composite-literal fields only for call ARGUMENTS
(FW-09), while Cobra commands are usually package-level variables
(`var serveCmd = &cobra.Command{Use: "serve", RunE: runServe}`). The
literal is therefore read by a bounded scan of the Go source (comments and
strings respected; `go.source_text`): a `&q.Command{..}` / `q.Command{..}`
literal whose qualifier `q` is the file's import of
`github.com/spf13/cobra` (the registrar proof; a local `Command` type never
matches), bound to a package-level `var x = ..` / `x = ..` or a local
`x := ..`. Fields: `Use` (literal -> the command name = its first word),
`Run` / `RunE` (a function value `f` / `pkg.f` resolved by the Go resolver
itself through `build_go_call_graph(calls_override)` in the variable's own
caller context; a function literal -> its `<closure#N>` identity, N = the
literal's ordinal among the owner's top-level function literals).

Tree: `parent.AddCommand(child, ..)` call sites whose registrar is proven
`(*github.com/spf13/cobra.Command).AddCommand` (external symbol) link
variables of the same package (or the same function for locals); roots are
commands whose `Execute()` / `ExecuteC()` is called. COMMAND_ENTRY per
command with a Run / RunE handler: attributes.command {channel cli, name,
path (root .. leaf), path_status (EXACT: literal names, one parent chain to an
executed root), parents}. A handler command attached to no executed root is
an `cobra_command_unattached` diagnostics row (no liveness credit).

Factories. The other common spelling builds each command in a function and returns it
(`func newDoctorCmd() *cobra.Command { cmd := &cobra.Command{..}; ..; return cmd }`, or
`return &cobra.Command{..}`), attached with `root.AddCommand(newDoctorCmd())` or through a variable
(`doctor := newDoctorCmd()`). A literal that its function returns is that function's command when it is the
only one the function returns; a call of the function (same package by name, another package through the Go
resolver) then stands for it, as an `AddCommand` argument, as the value of a variable, and as the receiver
variable of `AddCommand` / `Execute`.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

COBRA = "github.com/spf13/cobra"
ADD = f"(*{COBRA}.Command).AddCommand"
EXECUTE = {f"(*{COBRA}.Command).Execute", f"(*{COBRA}.Command).ExecuteC", f"(*{COBRA}.Command).ExecuteContext"}
ADAPTER = "go.commands@1"
_HANDLER_FIELDS = ("Run", "RunE")


def _mask(text: str) -> str:
    """Comments -> spaces (newlines kept); string contents kept."""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == "/" and i + 1 < n and text[i + 1] == "/":
            j = text.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and i + 1 < n and text[i + 1] == "*":
            j = text.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append(re.sub(r"[^\n]", " ", text[i:j]))
            i = j
        elif c in "\"'`":
            j = i + 1
            while j < n and text[j] != c:
                if c != "`" and text[j] == "\\":
                    j += 1
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _match_brace(text: str, i: int) -> int:
    """Offset of the `}` closing the `{` at i (strings skipped); -1."""
    depth = 0
    n = len(text)
    j = i
    while j < n:
        c = text[j]
        if c in "\"'`":
            k = j + 1
            while k < n and text[k] != c:
                if c != "`" and text[k] == "\\":
                    k += 1
                k += 1
            j = k + 1
            continue
        if c in "{([":
            depth += 1
        elif c in "})]":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def _split_top(body: str) -> List[Tuple[int, str]]:
    out: List[Tuple[int, str]] = []
    depth = 0
    start = 0
    j = 0
    n = len(body)
    while j < n:
        c = body[j]
        if c in "\"'`":
            k = j + 1
            while k < n and body[k] != c:
                if c != "`" and body[k] == "\\":
                    k += 1
                k += 1
            j = k + 1
            continue
        if c in "{([":
            depth += 1
        elif c in "})]":
            depth -= 1
        elif c == "," and depth == 0:
            out.append((start, body[start:j]))
            start = j + 1
        j += 1
    if body[start:].strip():
        out.append((start, body[start:]))
    return out


_FUNC_LIT = re.compile(r"(?<![\w.])func\s*\(")


def _top_func_lits(text: str, start: int, end: int) -> List[int]:
    """Offsets of the top-level function literals in text[start:end] (a
    literal inside another literal's body is not top-level)."""
    out: List[int] = []
    i = start
    while True:
        m = _FUNC_LIT.search(text, i, end)
        if not m:
            return out
        out.append(m.start())
        # skip this literal's body
        b = text.find("{", m.end(), end)
        if b < 0:
            return out
        close = _match_brace(text, b)
        if close < 0:
            return out
        i = close + 1


class CobraScan:
    def __init__(self, *, facts: Any, repo_root: Path, detected: Callable[[str, str], bool]) -> None:
        self.facts = facts
        self.root = Path(repo_root)
        self.detected = detected
        self.nodes: List[Dict[str, Any]] = []
        self.tags: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    def scan(self) -> None:
        for rel in sorted(self.facts.files):
            quals = [q for q, spec in (self.facts.imports.get(rel) or {}).items() if spec == COBRA]
            if not quals or not self.detected("cobra", rel):
                continue
            try:
                raw = (self.root / rel).read_text(encoding="utf-8", errors="replace")
            except Exception as _exc:
                swallowed("analyzer/framework/go_commands:scan", _exc)
                continue
            text = _mask(raw)
            funcs = [(m.start(), m.group(2), m.group(1)) for m in
                     re.finditer(r"^func\s*(?:\(\s*\w*\s*\*?\s*(\w+)[^)]*\)\s*)?(\w+)\s*\(", text, re.M)]
            for q in quals:
                for m in re.finditer(r"(&?)\b" + re.escape(q) + r"\s*\.\s*Command\s*\{", text):
                    brace = m.end() - 1
                    close = _match_brace(text, brace)
                    if close < 0:
                        continue
                    line = text.count("\n", 0, m.start()) + 1
                    head = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
                    var = None
                    owner_kind = "pkgvar"
                    vm = re.search(r"(?:\bvar\s+)?(\w+)\s*(:?=)\s*$", head)
                    fn = None
                    for off, name, recv in funcs:
                        if off < m.start():
                            fn = (off, name, recv)
                    in_fn = False
                    if fn is not None:
                        fb = text.find("{", fn[0])
                        fclose = _match_brace(text, fb) if fb >= 0 else -1
                        in_fn = fb >= 0 and fb < m.start() < fclose
                    if vm:
                        var = vm.group(1)
                    returned = False
                    if in_fn and fn is not None:
                        owner_kind = "func"
                        fn_body = text[fb:fclose]
                        returned = bool(re.search(r"\breturn\s*$", head)) or bool(
                            vm and re.search(r"\breturn\s+" + re.escape(vm.group(1)) + r"\s*(?:$|[\n;}])", fn_body))
                    fields: Dict[str, Tuple[int, str]] = {}
                    body = text[brace + 1:close]
                    for off, part in _split_top(body):
                        km = re.match(r"\s*(\w+)\s*:\s*(.*)$", part, re.S)
                        if km:
                            fields[km.group(1)] = (brace + 1 + off + km.start(2), km.group(2).strip())
                    node: Dict[str, Any] = {"rel": rel, "line": line, "var": var, "owner_kind": owner_kind,
                                            "fn": fn[1] if owner_kind == "func" and fn else None,
                                            "recv": fn[2] if owner_kind == "func" and fn else None,
                                            "pkg_dir": str(Path(rel).parent.as_posix()), "fields": {}, "start": m.start(),
                                            "end": close, "returned": returned}
                    use = fields.get("Use")
                    if use is not None:
                        sm = re.fullmatch(r'"((?:[^"\\]|\\.)*)"|`([^`]*)`', use[1])
                        if sm:
                            node["use"] = (sm.group(1) if sm.group(1) is not None else sm.group(2)), ff.EXACT
                        else:
                            node["use"] = ("{?}", ff.PARTIAL)
                    else:
                        node["use"] = ("{?}", ff.UNRESOLVED)
                    for h in _HANDLER_FIELDS:
                        if h not in fields:
                            continue
                        off, val = fields[h]
                        hline = text.count("\n", 0, off) + 1
                        if val.startswith("func"):
                            if owner_kind == "pkgvar":
                                # the initializer of the variable owns the literal
                                init_start = m.start()
                                lits = _top_func_lits(text, init_start, close + 1)
                            else:
                                fb = text.find("{", fn[0]) if fn else -1
                                lits = _top_func_lits(text, fb + 1, _match_brace(text, fb)) if fb >= 0 else []
                            ordn = next((i + 1 for i, o in enumerate(lits) if o == off), None)
                            node["fields"][h] = {"kind": "func_lit", "ordinal": ordn, "line": hline}
                        elif re.fullmatch(r"\w+", val):
                            node["fields"][h] = {"kind": "ident", "name": val, "line": hline}
                        elif re.fullmatch(r"(\w+)\.(\w+)", val):
                            a, b = val.split(".")
                            node["fields"][h] = {"kind": "selector", "qualifier": a, "name": b, "line": hline}
                        else:
                            node["fields"][h] = {"kind": "other", "raw": val[:80], "line": hline}
                    self.nodes.append(node)

    def owner_ctx(self, node: Mapping[str, Any]) -> Dict[str, Any]:
        if node["owner_kind"] == "pkgvar" and node.get("var"):
            return {"caller_name": f"<pkgvar:{node['var']}>", "caller_recv": None, "closure": None}
        return {"caller_name": node.get("fn") or "", "caller_recv": node.get("recv"), "closure": None}

    def requests(self, want: Callable[..., None]) -> None:
        for i, node in enumerate(self.nodes):
            ctx = self.owner_ctx(node)
            for h, v in node["fields"].items():
                tag = ("cobra", i, h)
                if v["kind"] == "ident":
                    want(node["rel"], ctx, v, v["line"], {"kind": "call", "name": v["name"]}, tag)
                elif v["kind"] == "selector":
                    want(node["rel"], ctx, v, v["line"], {"kind": "method_call", "qualifier": v["qualifier"],
                                                          "name": v["name"]}, tag)

    def records(self, *, target_of: Callable[[str, Tuple[Any, ...]], Optional[Dict[str, Any]]],
                caller_symbol: Callable[[str, Mapping[str, Any]], Tuple[str, str]],
                resolved: Callable[..., Any]) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        from analyzer.framework.go_adapter import _registrar_of

        regs: List[Dict[str, Any]] = []
        diags: List[Dict[str, Any]] = []
        by_var: Dict[Tuple[str, Optional[str], str], List[int]] = {}
        for i, n in enumerate(self.nodes):
            if n.get("var"):
                key = (n["pkg_dir"], n.get("fn") if n["owner_kind"] == "func" else None, n["var"])
                by_var.setdefault(key, []).append(i)

        # factories: (package dir, function) -> the one command literal the function returns
        made_by: Dict[Tuple[str, str], List[int]] = {}
        for i, n in enumerate(self.nodes):
            if n.get("returned") and n["owner_kind"] == "func" and n.get("fn") and not n.get("recv"):
                made_by.setdefault((n["pkg_dir"], str(n["fn"])), []).append(i)

        def factory_node(rel: str, ctx: Mapping[str, Any], name: str, qualifier: str, line: int) -> Optional[int]:
            """The command a call `name(..)` / `q.name(..)` returns, when the callee is a command factory."""
            key: Optional[Tuple[str, str]] = None
            if not qualifier:
                key = (str(Path(rel).parent.as_posix()), name)
            else:
                rc = resolved(rel, {"caller_name": ctx.get("caller_name"), "caller_recv": ctx.get("caller_recv"),
                                    "closure": ctx.get("closure"), "name": name, "qualifier": qualifier}, line)
                sym = str(getattr(rc, "callee_symbol", "") or "") if rc is not None else ""
                if sym and getattr(rc, "status", "") == "RESOLVED_INTERNAL" and "#" in sym:
                    f, _, fname = sym.partition("#")
                    key = (str(Path(f).parent.as_posix()), fname)
            hits = made_by.get(key) if key else None
            return hits[0] if hits and len(hits) == 1 else None

        # variables holding a factory's result: `doctor := newDoctorCmd()`, `var rootCmd = newRootCmd()`
        alias: Dict[Tuple[str, Optional[str], str], List[int]] = {}
        for rel in sorted(self.facts.files):
            for rec in getattr(self.facts.files[rel], "calls", None) or ():
                if not isinstance(rec, Mapping) or rec.get("kind") not in ("call", "method_call") or not rec.get("name"):
                    continue
                caller = str(rec.get("caller_name") or "")
                var = str(rec.get("assigned_to") or "") or (caller[8:-1] if caller.startswith("<pkgvar:") else "")
                if not var:
                    continue
                node_i = factory_node(rel, rec, str(rec["name"]), str(rec.get("qualifier") or ""), int(rec.get("line") or 0))
                if node_i is not None:
                    scope = None if caller.startswith("<pkgvar:") else (caller or None)
                    alias.setdefault((str(Path(rel).parent.as_posix()), scope, var), []).append(node_i)

        def lookup(rel: str, fn: Optional[str], name: str) -> Optional[int]:
            pkg = str(Path(rel).parent.as_posix())
            for k in ((pkg, fn, name), (pkg, None, name)):
                hits = by_var.get(k) or alias.get(k) or []
                if len(hits) == 1:
                    return hits[0]
            return None

        parents: Dict[int, List[int]] = {}
        executed: set = set()
        for rel in sorted(self.facts.files):
            gp = self.facts.files[rel]
            for rec in getattr(gp, "calls", None) or ():
                if not isinstance(rec, Mapping) or rec.get("name") not in ("AddCommand", "Execute", "ExecuteC",
                                                                             "ExecuteContext"):
                    continue
                reg = _registrar_of(resolved(rel, rec))
                q = str(rec.get("qualifier") or "")
                fn = str(rec.get("caller_name") or "") or None
                p = lookup(rel, fn, q) if q else None
                if p is None:
                    continue
                if reg in EXECUTE:
                    executed.add(p)
                elif reg == ADD:
                    for a in rec.get("args") or ():
                        c = None
                        if isinstance(a, Mapping) and a.get("kind") == "ident" and a.get("name"):
                            c = lookup(rel, fn, str(a["name"]))
                        elif isinstance(a, Mapping) and a.get("kind") == "call" and a.get("name"):
                            # `root.AddCommand(newDoctorCmd())`: the command its factory returns
                            c = factory_node(rel, rec, str(a["name"]), str(a.get("qualifier") or ""),
                                             int(a.get("line") or rec.get("line") or 0))
                        if c is not None and c != p and p not in parents.setdefault(c, []):
                            parents[c].append(p)

        def paths(i: int, seen: Tuple[int, ...] = ()) -> List[Tuple[List[str], bool, bool]]:
            """[(names root..i, exact, rooted at an executed command)]"""
            n = self.nodes[i]
            name, st = n["use"]
            word = name.split()[0] if name and name.split() else "{?}"
            ps = [x for x in parents.get(i, []) if x not in seen]
            if not ps:
                return [([word], st == ff.EXACT, i in executed)]
            out = []
            for p in ps:
                for names, ex, rooted in paths(p, seen + (i,)):
                    out.append((names + [word], ex and st == ff.EXACT, rooted))
            return out

        for i, n in enumerate(self.nodes):
            hs = [h for h in _HANDLER_FIELDS if h in n["fields"]]
            if not hs:
                continue
            ctx = self.owner_ctx(n)
            csym, named = caller_symbol(n["rel"], ctx)
            h = hs[0]
            v = n["fields"][h]
            if v["kind"] == "func_lit":
                target = ({"status": ff.EXACT, "symbol": f"{named}.<closure#{v['ordinal']}>", "reason": "go_function_literal",
                           "anonymous": True} if v.get("ordinal") else {"status": ff.UNRESOLVED, "reason": "unsupported_form"})
            elif v["kind"] in ("ident", "selector"):
                target = target_of(n["rel"], ("cobra", i, h)) or {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
            else:
                target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": v.get("raw")}
            ps = paths(i)
            rooted = [p for p in ps if p[2]]
            if not rooted:
                diags.append({"framework": "cobra", "language": "go", "kind": "COMMAND_ENTRY",
                              "status": ff.UNRESOLVED, "reason": "cobra_command_unattached",
                              "site": {"file": n["rel"], "line": n["line"], "caller_symbol": csym},
                              "raw": n["use"][0], "rule": f"{ADAPTER}.unattached"})
                continue
            names, exact, _r = rooted[0]
            cmd: Dict[str, Any] = {"channel": "cli", "name": names[-1], "path": " ".join(names),
                                   "path_status": ff.EXACT if exact and len(rooted) == 1 else ff.PARTIAL,
                                   "handler_field": h}
            if len(rooted) > 1:
                cmd["paths"] = sorted(" ".join(p[0]) for p in rooted)
            if n.get("var"):
                cmd["variable"] = n["var"]
            if n.get("returned") and n.get("fn"):
                cmd["factory"] = n["fn"]   # the function that builds and returns this command
            t = {k: val for k, val in target.items() if k not in ("anonymous", "dispatch_owner")}
            rec = ff.make_registration(
                framework="cobra", language="go", kind="COMMAND_ENTRY", mechanism="dsl_call",
                site={"file": n["rel"], "line": n["line"], "caller_symbol": csym,
                      "registrar": f"{COBRA}.Command{{{h}}}"},
                target=t, adapter=ADAPTER, rule="cobra.command", inputs=("go.source_text", "goextract.call_args",
                                                                          "go.external_symbol", "go.call_graph"),
                attributes={"command": cmd}, registrar_leaf="Command",
            )
            if target.get("anonymous"):
                rec["attributes"]["handler"] = {"anonymous": True}
            regs.append(rec)
        return regs, diags
