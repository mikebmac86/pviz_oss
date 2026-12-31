# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/go_di.py
"""
Go imperative DI adapters (FW-18, campaign PVIZ-FRAMEWORK-20261020, pass
F03): Uber Fx and Google Wire.

Registrar proof is the call's own go/types identity (go_adapter
`_registrar_of`: `go.uber.org/fx.Provide`, `(go.uber.org/fx.Lifecycle).Append`
through interface dispatch, `github.com/google/wire.NewSet` / `.Build`);
function values are resolved by the Go call resolver itself (go_adapter pass
2), so a provider is always an exact declaration id, never a bare name.

  fx.Provide(NewA, ..) / wire.NewSet(NewA, ..) / wire.Build(NewA, ..)
        DI_PROVIDER per EXACT constructor; the provided type is the
        constructor's first non-error result from goextract `func_results`
        (FuncResultRef): own-package `{T}` -> the declaring file's type id
        (`<file>#T`), `{=import/path.T}` -> `ext:import/path.T`; DI_PROVIDES
        relations for internal types. AMBIGUOUS / UNRESOLVED / EXTERNAL
        function values are registrations of their own status.
  fx.Invoke(f, ..)
        RUNTIME_ENTRY (entry_kind fx_invoke): Fx calls it while starting
        the application.
  lc.Append(fx.Hook{OnStart: f, OnStop: g})
        LIFECYCLE_HOOK per hook field (phase start / stop); func literals
        are their `<closure#N>` identities.
  wire.Build(..) in a function of a file constrained `//go:build
        wireinject` (or `// +build wireinject`): the injector declaration;
        its generated twin -- the same function name in a file of the same
        package directory constrained `!wireinject` (wire_gen.go) -- gets a
        GENERATED_BINDING relation injector -> generated function. No
        generated file in the tree: diagnostics row `generated_absent`.

Constructor PARAMETERS (Fx / Wire injection points) are not typed by any
goextract fact (func_results carries results only): no DI_INJECTS rows for
Go (LIMITATION, pass note).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path, PurePosixPath
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer.framework.declarative import Provider, di_records
from analyzer_store import framework_facts as ff

ADAPTER = "go.di@1"
FX = "go.uber.org/fx"
WIRE = "github.com/google/wire"
_BUILD_TAG = re.compile(r"^\s*//\s*(?:go:build|\+build)\s+(.*)$")


def _constraint(path: Path) -> Optional[str]:
    """The file's build constraint expression (header comments only)."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for _ in range(60):
                line = fh.readline()
                if not line:
                    break
                if line.strip().startswith("package "):
                    break
                m = _BUILD_TAG.match(line)
                if m:
                    return m.group(1).strip()
    except Exception as _exc:
        swallowed("analyzer/framework/go_di:_constraint", _exc)
        return None
    return None


def _is_wireinject(expr: Optional[str]) -> Optional[bool]:
    if not expr:
        return None
    toks = re.findall(r"!?\w+", expr)
    if "wireinject" in toks:
        return True
    if "!wireinject" in toks:
        return False
    return None


def go_di_records(
    *,
    raw_sites: Sequence[Tuple[str, Mapping[str, Any], Optional[str], Any]],
    facts: Any,
    target_of: Callable[[str, Tuple[Any, ...]], Optional[Dict[str, Any]]],
    caller_symbol: Callable[[str, Mapping[str, Any]], Tuple[str, str]],
    detected: Callable[[str, str], bool],
    repo_root: Path,
    module_path: Optional[str] = None,
) -> Dict[str, List[Any]]:
    from analyzer.framework.go_adapter import DI_REGISTRARS
    from analyzer_store.call_graph_types import make_symbol_id

    regs: List[Dict[str, Any]] = []
    rels: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    providers: List[Provider] = []
    inputs = ("goextract.call_args", "go.external_symbol", "goextract.func_results")

    def dir_of(rel: str) -> str:
        return str(PurePosixPath(rel).parent)

    types_by_dir: Dict[Tuple[str, str], List[str]] = {}
    funcs_by_dir: Dict[Tuple[str, str], List[str]] = {}
    for rel, gp in facts.files.items():
        for td in getattr(gp, "type_decls", None) or ():
            if isinstance(td, Mapping) and td.get("name"):
                types_by_dir.setdefault((dir_of(rel), str(td["name"])), []).append(rel)
        for fn in getattr(gp, "functions", None) or ():
            if isinstance(fn, str) and fn.isidentifier():
                funcs_by_dir.setdefault((dir_of(rel), fn), []).append(rel)

    def provided_type(sym: str) -> Tuple[Tuple[str, ...], str, Optional[str]]:
        rel, _, name = sym.partition("#")
        gp = facts.files.get(rel)
        if gp is None or not name.isidentifier():
            return (), ff.UNRESOLVED, None
        for fr in getattr(gp, "func_results", None) or ():
            if not isinstance(fr, Mapping) or fr.get("name") != name:
                continue
            rts = [str(t) for t in fr.get("result_types") or () if str(t).strip("*") != "{error}"]
            if not rts:
                return (), ff.UNRESOLVED, None
            t = rts[0].lstrip("*")
            if t.startswith("{=") and t.endswith("}"):
                return (f"ext:{t[2:-1]}",), ff.EXACT, t
            if t.startswith("{") and t.endswith("}") and t[1:-1].isidentifier():
                files = sorted(types_by_dir.get((dir_of(rel), t[1:-1]), []))
                if len(files) == 1:
                    return (make_symbol_id(files[0], name=t[1:-1]),), ff.EXACT, t
            # `{q.T}`: a type of another package, named through this file's import of it
            # (`func OpenDB() (*sql.DB, error)`): external by its import path, or a type of this module
            q, _, tname = t[1:-1].partition(".") if t.startswith("{") and t.endswith("}") else ("", "", "")
            spec = (getattr(facts, "imports", None) or {}).get(rel, {}).get(q) if q.isidentifier() and tname.isidentifier() else None
            if spec:
                if module_path and (spec == module_path or spec.startswith(module_path + "/")):
                    pkg_dir = spec[len(module_path):].strip("/") or "."
                    files = sorted(types_by_dir.get((pkg_dir, tname), []))
                    if len(files) == 1:
                        return (make_symbol_id(files[0], name=tname),), ff.EXACT, t
                else:
                    return (f"ext:{spec}.{tname}",), ff.EXACT, t
            return (), ff.UNRESOLVED, t
        return (), ff.UNRESOLVED, None

    injector_seen: set = set()
    for rel, rec, reg, _rc in raw_sites:
        role = DI_REGISTRARS.get(reg or "")
        if role is None:
            continue
        fw = "fx" if (reg or "").find(FX) >= 0 else "wire"
        line, col = int(rec.get("line") or 0), int(rec.get("col") or 0)
        csym, named = caller_symbol(rel, rec)
        if not detected(fw, rel):
            diags.append(ff.registrar_unproven_row(framework=fw, language="go", kind="DI_PROVIDER",
                                                   site={"file": rel, "line": line, "caller_symbol": csym},
                                                   raw=str(reg), rule=f"{ADAPTER}.framework_not_detected"))
            continue
        site = {"file": rel, "line": line, "col": col, "caller_symbol": csym, "registrar": reg}
        leaf = str(reg).rsplit(".", 1)[-1]
        for a in rec.get("args") or ():
            if not isinstance(a, Mapping):
                continue
            idx = int(a.get("index") or 0)
            if role == "lifecycle":
                for f in a.get("fields") or ():
                    if not isinstance(f, Mapping) or not isinstance(f.get("value"), Mapping):
                        continue
                    key = str(f.get("key") or "")
                    if key not in ("OnStart", "OnStop"):
                        continue
                    v = f["value"]
                    if v.get("kind") == "func_lit" and v.get("closure"):
                        t = {"status": ff.EXACT, "symbol": f"{named}.{v['closure']}", "reason": "go_function_literal"}
                    else:
                        t = target_of(rel, (rel, line, col, idx, "di", key)) or {"status": ff.UNRESOLVED,
                                                                                 "reason": "dynamic_expression"}
                    regs.append(ff.make_registration(
                        framework="fx", language="go", kind="LIFECYCLE_HOOK", mechanism="imperative_call", site=site,
                        target=_clean(t), adapter=ADAPTER, rule=f"fx.hook.{key}", inputs=inputs,
                        attributes={"lifecycle": {"phase": "start" if key == "OnStart" else "stop", "owner": "fx.App"}},
                        registrar_leaf=leaf))
                continue
            if a.get("kind") == "func_lit" and a.get("closure"):
                t = {"status": ff.EXACT, "symbol": f"{named}.{a['closure']}", "reason": "go_function_literal"}
            elif a.get("kind") in ("ident", "selector"):
                t = target_of(rel, (rel, line, col, idx, "di")) or {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}
            elif fw == "fx" and a.get("kind") not in ("call", "composite", "addr_composite"):
                t = {"status": ff.UNRESOLVED, "reason": "dynamic_expression"}  # `table["x"]`, a parameter ...
            else:
                continue  # nested options (fx.Module / fx.Annotate / wire.Bind): own call sites / FUTURE
            if fw == "wire" and t.get("status") != ff.EXACT:
                # a provider SET / value variable (`wire.Build(Set)`): its own
                # `wire.NewSet(..)` site registers the providers
                diags.append({"framework": "wire", "language": "go", "kind": "DI_PROVIDER", "status": t.get("status"),
                              "reason": "dynamic_expression", "raw": str(a.get("name") or a.get("kind")),
                              "site": {"file": rel, "line": line}, "rule": f"{ADAPTER}.wire_set_or_value"})
                continue
            if t.get("status") == ff.EXACT and "<closure#" not in str(t.get("symbol")) and \
                    not _is_function_symbol(facts, str(t.get("symbol"))):
                continue  # a package variable (a provider set / an option value), not a function
            t = _clean(t)
            if role == "invoke":
                regs.append(ff.make_registration(
                    framework="fx", language="go", kind="RUNTIME_ENTRY", mechanism="imperative_call", site=site,
                    target=t, adapter=ADAPTER, rule="fx.Invoke", inputs=inputs,
                    attributes={"entry": {"entry_kind": "fx_invoke", "runtime": "fx"}}, registrar_leaf=leaf))
                continue
            if t["status"] == ff.EXACT:
                prov, pst, raw_t = provided_type(str(t["symbol"]))
                providers.append(Provider(
                    framework=fw, language="go", mechanism="imperative_call", file=str(t["symbol"]).split("#", 1)[0],
                    line=None, symbol=str(t["symbol"]), target_kind="callable", provided=prov, provided_status=pst,
                    registrar=str(reg), rule=f"{fw}.{leaf}", inputs=inputs, adapter=ADAPTER, caller_symbol=csym,
                    site_line=line, site_file=rel, extra={"result_type": raw_t} if raw_t else {}))
            else:
                regs.append(ff.make_registration(
                    framework=fw, language="go", kind="DI_PROVIDER", mechanism="imperative_call", site=site, target=t,
                    adapter=ADAPTER, rule=f"{fw}.{leaf}", inputs=inputs, attributes={"di": {"provided_type_status": ff.UNRESOLVED}},
                    registrar_leaf=leaf))
        if role == "build":
            key = (rel, csym)
            if key in injector_seen:
                continue
            injector_seen.add(key)
            is_inj = _is_wireinject(_constraint(Path(repo_root) / rel))
            if is_inj is not True or "<closure#" in csym:
                diags.append({"framework": "wire", "language": "go", "kind": "GENERATED_BINDING",
                              "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": csym,
                              "site": {"file": rel, "line": line}, "rule": f"{ADAPTER}.build_outside_wireinject"})
                continue
            fname = csym.split("#", 1)[1]
            gens = sorted(f for f in funcs_by_dir.get((dir_of(rel), fname), [])
                          if f != rel and _is_wireinject(_constraint(Path(repo_root) / f)) is False)
            if len(gens) == 1:
                rels.append({"kind": "GENERATED_BINDING", "src": csym, "dst": make_symbol_id(gens[0], name=fname),
                             "status": ff.EXACT, "framework": "wire", "language": "go",
                             "attributes": {"generator": "wire", "generated_file": gens[0],
                                            "binding_status": ff.EXACT}})
            else:
                diags.append({"framework": "wire", "language": "go", "kind": "GENERATED_BINDING",
                              "status": ff.UNRESOLVED if not gens else ff.AMBIGUOUS,
                              "reason": "generated_absent" if not gens else "string_target_ambiguous",
                              "raw": csym, "site": {"file": rel, "line": line}, "rule": f"{ADAPTER}.wire_gen",
                              **({"candidates": gens} if gens else {})})
    pregs, prels, decls, _res = di_records(providers, [])
    return {"registrations": regs + pregs, "relations": rels + prels, "declarations": decls, "diagnostics": diags}


def _is_function_symbol(facts: Any, sym: str) -> bool:
    rel, _, name = sym.partition("#")
    gp = facts.files.get(rel)
    return gp is not None and name in set(getattr(gp, "functions", None) or ())


def _clean(t: Mapping[str, Any]) -> Dict[str, Any]:
    out = {k: v for k, v in dict(t).items() if k not in ("value_site", "dispatch_owner")}
    if out.get("status") == ff.UNRESOLVED and out.get("reason") not in ff.UNRESOLVED_REASONS:
        out["reason"] = "dynamic_expression"
    return out
