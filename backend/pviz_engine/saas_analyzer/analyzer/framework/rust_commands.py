# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/rust_commands.py
"""
Rust commands and runtime tasks (FW-24, campaign PVIZ-FRAMEWORK-20261020,
pass F05): clap command trees (derive + builder), Tauri commands and their
`generate_handler!` registration, Tokio spawned tasks.

Registrar proof is `use` path resolution (the F02/F03 Rust adapters' rule):
a derive / attribute / call path is a registrar only when it expands through
the file's own `use` aliases (or is written fully qualified) to the
framework crate, AND the file's Cargo manifest scope detects the framework.

clap derive  `#[derive(Parser)] struct Cli { command: Commands }` +
             `#[derive(Subcommand)] enum Commands { Serve {..}, Migrate }`:
             one COMMAND_ENTRY per variant, target = the variant member id
             `<file>#<Enum>.<Variant>` (target_kind member: clap dispatches by
             constructing the variant; the user's `match` decides what runs).
             Name = the kebab-case variant name (clap's default) unless a
             literal `#[command(name = "..")]` / `#[clap(name = "..")]` sits
             on the variant (rustparser emits no variant attributes: a bounded
             scan of the enum body in the file text, comments stripped,
             `rust.source_text`). Root name = literal `#[command(name)]` on the
             Parser struct, else the Cargo package name. `dispatch` = the
             callee of the `Enum::Variant .. => f(..)` match arm when the Rust
             call graph resolved that very call (same file + line + callee).
clap builder `Command::new("x").subcommand(Command::new("y"))`: the tree from
             the helper's chain links; dispatch is by name at runtime, so the
             target is UNRESOLVED `unsupported_form` (path kept, EXACT when
             literal).
Tauri        `#[tauri::command]` / `#[command]` (use-proven) fns ->
             COMMAND_ENTRY (channel tauri_invoke, name = fn name, key
             `tauri:<name>`); `.invoke_handler(tauri::generate_handler![a,
             m::b])` lists the registered handlers (macro tokens: bounded scan
             of the call's own source line range); each path is resolved by the
             Rust resolver. A command not listed in any handler list of its crate
             is `registered: false` + an `tauri_command_unregistered` row; a
             listed path that is not a command fn is `tauri_handler_not_command`.
Tokio        `tokio::spawn(f(..))` / `tokio::task::spawn*` -> RUNTIME_ENTRY
             entry_kind `task`, target = the spawned future's fn (resolved by
             the Rust resolver) or the closure (`spawn_blocking(|| ..)`); an
             `async` block is UNRESOLVED `unsupported_form` (its calls are
             already attributed to the enclosing fn).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.events import EventFacts
from analyzer_store import framework_facts as ff

ADAPTER = "rust.commands@1"
_INPUTS = ("rustparser.attributes", "rustparser.call_args", "rust.use_paths")
_SPAWNS = {"tokio::spawn", "tokio::task::spawn", "tokio::task::spawn_blocking", "tokio::task::spawn_local",
           "tokio::task::spawn_blocking_on"}
_CLAP_NEW = {"clap::Command::new", "clap::App::new"}


def _kebab(name: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])([A-Z])", r"-\1", name)
    s = re.sub(r"(?<=[A-Z])([A-Z][a-z])", r"-\1", s)
    return s.lower().replace("_", "-")


def _strip_comments(text: str) -> str:
    out = re.sub(r"/\*.*?\*/", lambda m: re.sub(r"[^\n]", " ", m.group(0)), text, flags=re.S)
    return re.sub(r"//[^\n]*", lambda m: " " * len(m.group(0)), out)


def _block(text: str, start: int) -> Optional[Tuple[int, int]]:
    """(open, close) offsets of the brace block starting at/after `start`."""
    i = text.find("{", start)
    if i < 0:
        return None
    depth = 0
    in_str = False
    j = i
    while j < len(text):
        ch = text[j]
        if in_str:
            if ch == "\\":
                j += 2
                continue
            if ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return i, j
        j += 1
    return None


_NAME_ATTR = re.compile(r'#\s*\[\s*(?:command|clap)\s*\((?P<body>[^\]]*)\)\s*\]')
_NAME_KV = re.compile(r'\bname\s*=\s*"(?P<v>(?:[^"\\]|\\.)*)"')


def _attr_name(attrs_text: str) -> Tuple[Optional[str], bool]:
    """(literal name, had a non-literal name) from the attribute text."""
    for m in _NAME_ATTR.finditer(attrs_text):
        body = m.group("body")
        kv = _NAME_KV.search(body)
        if kv:
            return kv.group("v"), False
        if re.search(r"\bname\s*=", body):
            return None, True
    return None, False


def _variant_attrs(text: str, enum_name: str) -> Dict[str, str]:
    """variant -> attribute text preceding it inside `enum <enum_name> {..}`."""
    m = re.search(r"\benum\s+" + re.escape(enum_name) + r"\b[^{;]*", text)
    if not m:
        return {}
    blk = _block(text, m.end() - 1 if text[m.end() - 1:m.end()] == "{" else m.end())
    if blk is None:
        return {}
    body = text[blk[0] + 1:blk[1]]
    out: Dict[str, str] = {}
    depth = 0
    cur = []
    parts: List[str] = []
    for ch in body:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    for part in parts:
        mm = re.search(r"((?:\s*#\s*\[[^\]]*\]\s*)*)\s*([A-Za-z_][A-Za-z0-9_]*)", part)
        if mm:
            out[mm.group(2)] = mm.group(1) or ""
    return out


def _struct_attrs(text: str, name: str) -> str:
    m = re.search(r"((?:\s*#\s*\[[^\]]*\]\s*)*)\s*(?:pub(?:\([^)]*\))?\s+)?struct\s+" + re.escape(name) + r"\b", text)
    return m.group(1) if m else ""


def rust_commands(
    *,
    parse_cache: Mapping[str, Any],
    calls: Sequence[Any] = (),
    detection: Any = None,
    **_unused: Any,
) -> Dict[str, List[Any]]:
    from analyzer.framework.rust_adapter import _caller_symbol, _Resolver
    from analyzer_store.call_graph_types import make_symbol_id

    res = _Resolver(parse_cache)
    ev = EventFacts(language="rust", adapter=ADAPTER)
    first: Dict[Tuple[str, int, str, str], List[Any]] = {}
    by_line: Dict[Tuple[str, int, str], List[Any]] = {}
    for rc in calls or ():
        first.setdefault((rc.caller_file, int(rc.line or 0), rc.caller_symbol, str(rc.callee_name or "")), []).append(rc)
        by_line.setdefault((rc.caller_file, int(rc.line or 0), str(rc.callee_name or "")), []).append(rc)

    def detected(fw: str, rel: str) -> bool:
        return bool(detection is not None and detection.detected_for_file(fw, rel, "cargo"))

    def expand(fid: str, path: str) -> Optional[str]:
        return res.expand(fid, path.replace(" ", ""))

    def call_identity(fid: str, call: Any, csym: str, path: str, line: int) -> Optional[str]:
        hits = first.get((fid, line, csym, path)) or []
        if hits and not all(h.status == "EXTERNAL" for h in hits):
            return None
        if not hits:
            st, _r, _s, _p = res.resolve(fid, call, path)
            if st != "EXTERNAL":
                return None
        return res.expand(fid, path)

    texts: Dict[str, str] = {}

    def text_of(fid: str) -> str:
        if fid not in texts:
            path = getattr(parse_cache[fid], "file_path", None)
            try:
                raw = Path(str(path)).read_text(encoding="utf-8", errors="replace") if path else ""
            except Exception as _exc:
                swallowed("analyzer/framework/rust_commands:text_of", _exc)
                raw = ""
            texts[fid] = _strip_comments(raw)
        return texts[fid]

    manifests = getattr(detection, "manifests", None) if detection is not None else None

    def package_name(fid: str) -> Optional[str]:
        if manifests is None:
            return None
        scope = manifests.scope_for("cargo", fid)
        for m in manifests.for_ecosystem("cargo"):
            if m.scope == scope and m.entries.get("package"):
                return str(m.entries["package"])
        return None

    # ---------------------------------------------------------------- clap derive
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        if not getattr(pf, "ok", False) or not detected("clap", fid):
            continue
        enums = {str(e.name): e for e in getattr(pf, "enums", None) or () if not getattr(e, "in_fn", False)}

        def derives(item: Any, want: str) -> bool:
            for d in getattr(item, "derives", None) or ():
                full = expand(fid, str(d))
                if full in (f"clap::{want}", f"clap_derive::{want}"):
                    return True
            return False

        sub_enums = {n for n, e in enums.items() if derives(e, "Subcommand")}
        roots: List[Tuple[str, Any]] = [(str(s.name), s) for s in getattr(pf, "structs", None) or ()
                                        if not getattr(s, "in_fn", False) and derives(s, "Parser")]
        roots += [(n, e) for n, e in enums.items() if derives(e, "Parser")]
        text = text_of(fid)
        done: set = set()

        def emit_enum(enum_name: str, prefix: List[str], prefix_status: str, depth: int) -> None:
            if enum_name in done or depth > 4:
                return
            done.add(enum_name)
            e = enums[enum_name]
            vattrs = _variant_attrs(text, enum_name)
            for v in getattr(e, "variants_rich", None) or ():
                vname = str(getattr(v, "name", "") or "")
                if not vname:
                    continue
                lit, dyn = _attr_name(vattrs.get(vname, ""))
                name = lit if lit is not None else (None if dyn else _kebab(vname))
                st = ff.EXACT if (name is not None and prefix_status == ff.EXACT) else ff.PARTIAL
                path = " ".join(prefix + [name or "{?}"])
                dispatch = None
                m = re.search(r"\b" + re.escape(enum_name) + r"\s*::\s*" + re.escape(vname) +
                              r"\b(?:\s*\{[^}]*\}|\s*\([^)]*\))?\s*=>\s*([A-Za-z_][A-Za-z0-9_:]*)\s*\(", text)
                if m:
                    line = text.count("\n", 0, m.start(1)) + 1
                    callee = m.group(1).replace(" ", "")
                    hits = [h for h in by_line.get((fid, line, callee), ()) if h.status == "RESOLVED_INTERNAL"]
                    syms = sorted({h.callee_symbol for h in hits if h.callee_symbol})
                    if len(syms) == 1:
                        dispatch = {"symbol": syms[0], "status": ff.EXACT, "via": "match_arm_call"}
                cmd: Dict[str, Any] = {"channel": "cli", "name": name, "path": path, "path_status": st,
                                       "enum": enum_name, "variant": vname,
                                       "args": [str(f.name) for f in getattr(v, "fields", None) or () if f.name]}
                if dispatch:
                    cmd["dispatch"] = dispatch
                sym = make_symbol_id(fid, qualifier_chain=[enum_name], name=vname)
                ev.command(framework="clap", file=fid, line=None, caller=make_symbol_id(fid, name=enum_name),
                           registrar="clap::Subcommand", mechanism="attribute_macro",
                           target={"status": ff.EXACT, "symbol": sym, "target_kind": "member",
                                   "reason": "clap_subcommand_variant"},
                           command=cmd, rule="clap.derive.subcommand", inputs=_INPUTS + ("rust.source_text",),
                           registrar_leaf="Subcommand")
                # nested `Variant(SubEnum)` subcommands
                for f in getattr(v, "fields", None) or ():
                    ty = str(getattr(f, "ty", "") or "").strip()
                    if ty in sub_enums:
                        emit_enum(ty, prefix + [name or "{?}"], st, depth + 1)

        for rname, item in roots:
            lit, dyn = _attr_name(_struct_attrs(text, rname))
            root_name = lit if lit is not None else (None if dyn else package_name(fid))
            rst = ff.EXACT if root_name else ff.PARTIAL
            fields = getattr(item, "fields_rich", None) or ()
            for f in fields:
                ty = str(getattr(f, "ty", "") or "").strip()
                if ty in sub_enums:
                    emit_enum(ty, [root_name or "{?}"], rst, 0)
        for n in sorted(sub_enums - done):
            # a Subcommand enum not reached from a Parser root of this file
            emit_enum(n, ["{?}"], ff.PARTIAL, 0)

    # ---------------------------------------------------------------- calls: clap builder, tauri, tokio
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        if not getattr(pf, "ok", False):
            continue
        sites = {}
        for call in getattr(pf, "calls", None) or ():
            if getattr(call, "pos", None):
                sites[(int(call.pos[0]), int(call.pos[1]))] = call
        clap_nodes: Dict[Tuple[int, int], Dict[str, Any]] = {}
        for call in getattr(pf, "calls", None) or ():
            if not getattr(call, "pos", None):
                continue
            csym = _caller_symbol(fid, call)
            line = int(getattr(call, "line", 0) or 0)
            kind = str(getattr(call, "kind", "") or "")
            if kind == "call":
                ident = call_identity(fid, call, csym, str(getattr(call, "callee_path", "") or ""), line)
                if ident in _SPAWNS and detected("tokio", fid):
                    args = list(getattr(call, "args", None) or ())
                    a0 = args[0] if args else None
                    tgt: Dict[str, Any] = {"status": ff.UNRESOLVED, "reason": "unsupported_form",
                                           "raw": str((a0 or {}).get("value") or (a0 or {}).get("kind") or "")}
                    if isinstance(a0, Mapping) and a0.get("kind") == "call" and a0.get("value"):
                        st, reason, sym, possible = res.resolve(fid, call, str(a0["value"]))
                        if st == "RESOLVED_INTERNAL" and sym:
                            tgt = {"status": ff.EXACT, "symbol": sym, "reason": "rust_spawned_future_fn"}
                        elif st == "AMBIGUOUS" and len(possible) >= 2:
                            tgt = {"status": ff.AMBIGUOUS, "candidates": possible, "reason": reason}
                        elif st == "EXTERNAL":
                            full = res.expand(fid, str(a0["value"]))
                            tgt = ({"status": ff.EXTERNAL, "external_symbol": full, "reason": reason} if full else
                                   {"status": ff.UNRESOLVED, "reason": "external_unknown"})
                        else:
                            tgt = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": str(a0["value"])}
                    elif isinstance(a0, Mapping) and a0.get("kind") == "closure" and a0.get("closure"):
                        tgt = {"status": ff.EXACT, "symbol": f"{csym}.<closure#{a0['closure']}>",
                               "reason": "rust_spawned_closure", "anonymous": True}
                    ev.regs.append(ff.make_registration(
                        framework="tokio", language="rust", kind="RUNTIME_ENTRY", mechanism="imperative_call",
                        site={"file": fid, "line": int(call.pos[0]), "col": int(call.pos[1]), "caller_symbol": csym,
                              "registrar": ident},
                        target=tgt, adapter=ADAPTER, rule="tokio.spawn", inputs=_INPUTS,
                        attributes={"entry": {"entry_kind": "task", "runtime": "tokio", "spawner": ident}},
                        registrar_leaf=ident.rsplit("::", 1)[-1],
                    ))
                elif ident in _CLAP_NEW and detected("clap", fid):
                    a0 = next(iter(getattr(call, "args", None) or ()), None)
                    nm, st = (str(a0.get("value")), ff.EXACT) if isinstance(a0, Mapping) and a0.get("kind") == "str" \
                        else ("{?}", ff.PARTIAL)
                    clap_nodes[(int(call.pos[0]), int(call.pos[1]))] = {"name": nm, "status": st, "parent": None,
                                                                        "csym": csym, "line": int(call.pos[0]),
                                                                        "col": int(call.pos[1])}
            elif kind == "method_call" and str(getattr(call, "method_name", "")) == "invoke_handler":
                pass  # tauri: below (needs the command set)
        # builder tree: `.subcommand(Command::new(..))` -> parent = root of the receiver chain
        for call in getattr(pf, "calls", None) or ():
            if str(getattr(call, "kind", "")) != "method_call" or str(getattr(call, "method_name", "")) != "subcommand":
                continue
            a0 = next(iter(getattr(call, "args", None) or ()), None)
            if not isinstance(a0, Mapping) or a0.get("kind") not in ("call", "method_call") or not a0.get("col"):
                continue
            child = (int(a0.get("line") or 0), int(a0["col"]))
            # the usual spelling is a chain, `Command::new("stash").about(..).subcommand(..)`: the argument is the
            # last call of the chain, the child command is the `Command::new` at its root
            for _ in range(32):
                if child in clap_nodes:
                    break
                up = getattr(sites.get(child), "recv_call", None)
                if not isinstance(up, Mapping):
                    break
                child = (int(up.get("line") or 0), int(up.get("col") or 0))
            cur = getattr(call, "recv_call", None)
            parent = None
            for _ in range(32):
                if not isinstance(cur, Mapping):
                    break
                k = (int(cur.get("line") or 0), int(cur.get("col") or 0))
                if k in clap_nodes:
                    parent = k
                    break
                nxt = sites.get(k)
                cur = getattr(nxt, "recv_call", None) if nxt is not None else None
            if child in clap_nodes and parent is not None:
                clap_nodes[child]["parent"] = parent
        for key in sorted(clap_nodes):
            node = clap_nodes[key]
            if node["parent"] is None:
                continue
            names, st, cur, seen = [], ff.EXACT, key, set()
            while cur is not None and cur not in seen:
                seen.add(cur)
                names.insert(0, clap_nodes[cur]["name"])
                if clap_nodes[cur]["status"] != ff.EXACT:
                    st = ff.PARTIAL
                cur = clap_nodes[cur]["parent"]
            ev.command(framework="clap", file=fid, line=node["line"], col=node["col"], caller=node["csym"],
                       registrar="clap::Command::subcommand", mechanism="imperative_call",
                       target={"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": node["name"],
                               "note": "clap_builder_dispatch_by_name"},
                       command={"channel": "cli", "name": node["name"], "path": " ".join(names), "path_status": st,
                                "builder": True},
                       rule="clap.builder.subcommand", inputs=_INPUTS, registrar_leaf="subcommand")

    # ---------------------------------------------------------------- tauri
    commands: Dict[str, Dict[str, Any]] = {}       # fn symbol -> registration
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        if not getattr(pf, "ok", False):
            continue
        for fn in getattr(pf, "functions", None) or ():
            for a in getattr(fn, "attrs", None) or ():
                name = str(getattr(a, "name", "") or "").replace(" ", "")
                full = expand(fid, name)
                if full != "tauri::command":
                    if name == "command" and detected("tauri", fid):
                        ev.diags.append(ff.registrar_unproven_row(
                            framework="tauri", language="rust", kind="COMMAND_ENTRY",
                            site={"file": fid, "caller_symbol": make_symbol_id(fid, name=str(fn.name))},
                            raw="#[command]", rule=f"{ADAPTER}.attribute_unproven"))
                    continue
                if not detected("tauri", fid):
                    ev.diags.append(ff.registrar_unproven_row(
                        framework="tauri", language="rust", kind="COMMAND_ENTRY",
                        site={"file": fid, "caller_symbol": make_symbol_id(fid, name=str(fn.name))},
                        raw=f"#[{name}]", rule=f"{ADAPTER}.framework_not_detected"))
                    continue
                nested = getattr(fn, "in_fn", False) or tuple(getattr(fn, "lexical_module_path", ()) or ())
                sym = make_symbol_id(fid, name=str(fn.name))
                tgt = ({"status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": str(fn.name)} if nested else
                       {"status": ff.EXACT, "symbol": sym, "reason": "rust_attribute_item"})
                rec = ev.command(framework="tauri", file=fid, line=None, caller=sym, registrar="tauri::command",
                                 mechanism="attribute_macro", target=tgt,
                                 command={"channel": "tauri_invoke", "name": str(fn.name),
                                          "key": f"tauri:{fn.name}", "path": str(fn.name), "path_status": ff.EXACT},
                                 rule="tauri.command", inputs=_INPUTS, registrar_leaf="command")
                if not nested:
                    commands[sym] = rec
    handler_lists = 0
    registered: Dict[str, List[str]] = {}
    for fid in sorted(parse_cache):
        pf = parse_cache[fid]
        if not getattr(pf, "ok", False) or not detected("tauri", fid):
            continue
        text = text_of(fid)
        lines = text.split("\n")
        for call in getattr(pf, "calls", None) or ():
            if str(getattr(call, "kind", "")) != "method_call" or str(getattr(call, "method_name", "")) != "invoke_handler":
                continue
            a0 = next(iter(getattr(call, "args", None) or ()), None)
            if not isinstance(a0, Mapping) or a0.get("kind") != "macro" or \
                    expand(fid, str(a0.get("value") or "")) != "tauri::generate_handler":
                continue
            start = int(call.pos[0]) - 1 if getattr(call, "pos", None) else 0
            chunk = "\n".join(lines[start:start + 40])
            m = re.search(r"generate_handler\s*!\s*[\[(]([^\])]*)[\])]", chunk)
            if not m:
                continue
            handler_lists += 1
            csym = _caller_symbol(fid, call)
            for raw_path in [p.strip() for p in m.group(1).split(",") if p.strip()]:
                st, reason, sym, _possible = res.resolve(fid, call, raw_path.replace(" ", ""))
                if st == "RESOLVED_INTERNAL" and sym and sym in commands:
                    registered.setdefault(sym, []).append(csym)
                elif st == "RESOLVED_INTERNAL" and sym:
                    ev.diag(framework="tauri", kind="COMMAND_ENTRY", status=ff.UNRESOLVED,
                            reason="tauri_handler_not_command", file=fid, line=int(call.pos[0]), raw=raw_path,
                            rule="tauri.generate_handler", caller=csym, symbol=sym)
                else:
                    ev.diag(framework="tauri", kind="COMMAND_ENTRY", status=ff.UNRESOLVED,
                            reason="string_target_unmatched", file=fid, line=int(call.pos[0]), raw=raw_path,
                            rule="tauri.generate_handler", caller=csym, resolver_reason=reason)
    for sym, rec in sorted(commands.items()):
        cmd = rec["attributes"]["command"]
        cmd["registered"] = sym in registered
        if sym in registered:
            cmd["registered_by"] = sorted(set(registered[sym]))
        elif handler_lists:
            ev.diag(framework="tauri", kind="COMMAND_ENTRY", status=ff.UNRESOLVED, reason="tauri_command_unregistered",
                    file=str(rec["site"]["file"]), line=None, raw=cmd["name"], rule="tauri.generate_handler",
                    caller=sym)
    for r in ev.regs:
        t = r.get("target") or {}
        if t.get("anonymous"):
            r.setdefault("attributes", {})["handler"] = {"anonymous": True}
    return ev.finish()
