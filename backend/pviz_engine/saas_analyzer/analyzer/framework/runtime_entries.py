# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/runtime_entries.py
"""
Language runtime entries (FP02 `RUNTIME_ENTRY`, FW-05, pass F01; closes
canonical PVIZ-254 for Kotlin).

Each rule names its target by the language's own call-graph identity
(never a bare name) and is a language convention, so its registrar is the
language runtime itself (`registrar_status` EXACT by definition):

  Kotlin  top-level `fun main()` / `fun main(args: Array<String>)` /
          `fun main(vararg args: String)` (suspend allowed, not private, not
          an extension), and `@JvmStatic fun main(args: Array<String>)` in an
          `object` / `companion object`. Controls: `fun main(x: Int)`, a
          member `main` of a class, a companion `main` without @JvmStatic.
          id = analyzer_store.kotlin_symbol_identity.function_symbol_name
          (the dead-code / call-graph id) or the ownership record id.
  Java    `static void main(String[] | String...)` that is not private.
          id = the method_ownership_java record id (overload-aware).
  Rust    `fn main` at module scope of a Cargo BIN target file
          (src/main.rs, src/bin/*.rs, src/bin/*/main.rs, [[bin]] path);
          never in a lib target. `#[tokio::main]` / `#[actix_web::main]` /
          `#[actix_rt::main]` additionally produce a framework RUNTIME_ENTRY
          when the crate's manifest scope detects that framework EXACTLY
          (Cargo dependency + use; registrar proof); otherwise a
          registrar_unproven diagnostics row.
  Node    package.json `main` and `bin` targets: a FILE target (repo-relative
          file id) when the literal path names a file of the run; a path
          naming no analyzed file (built `dist/` output) is UNRESOLVED
          `string_target_unmatched`.
"""
from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer_store import framework_facts as ff

ADAPTER = "runtime_entries@1"

_KOTLIN_ARRAY_STRING = {"Array<String>", "kotlin.Array<kotlin.String>", "Array<kotlin.String>", "kotlin.Array<String>"}
_JAVA_ARGS = {"String[]", "String...", "java.lang.String[]", "java.lang.String..."}


def _s(x: Any) -> str:
    return "" if x is None else str(x)


def _entry(
    *, framework: str, language: str, file: str, line: Optional[int], symbol: str, registrar: str,
    entry_kind: str, rule: str, inputs: Sequence[str], mechanism: str = "language_convention",
    runtime: Optional[str] = None, target_kind: str = "callable", raw: Optional[str] = None,
) -> Dict[str, Any]:
    attrs: Dict[str, Any] = {"entry": {"entry_kind": entry_kind}}
    if runtime:
        attrs["entry"]["runtime"] = runtime
    return ff.make_registration(
        framework=framework, language=language, kind="RUNTIME_ENTRY", mechanism=mechanism,
        site={"file": file, "line": line, "caller_symbol": symbol, "registrar": registrar},
        target={"status": ff.EXACT, "symbol": symbol, "target_kind": target_kind, "raw": raw},
        adapter=ADAPTER, rule=rule, inputs=inputs, attributes=attrs,
        registrar_leaf=registrar.rsplit(":", 1)[-1],
    )


# ---------------------------------------------------------------- Kotlin

def _kotlin_main_params_ok(fn: Any) -> bool:
    types = [t for t in (getattr(fn, "value_parameter_types", None) or getattr(fn, "parameter_types", None) or [])]
    count = int(getattr(fn, "parameter_count", len(types)) or 0)
    if count == 0 and not types:
        return True
    if len(types) != 1:
        return False
    t = _s(types[0]).replace(" ", "")
    if t in _KOTLIN_ARRAY_STRING:
        return True
    return bool(getattr(fn, "has_vararg", False)) and t in ("String", "kotlin.String")


def kotlin_runtime_entries(parse_cache: Mapping[str, Any], ownership_records: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    from analyzer_store.kotlin_symbol_identity import function_symbol_name, overloaded_groups

    by_owner: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    for rec in ownership_records or ():
        if isinstance(rec, Mapping):
            by_owner.setdefault((_s(rec.get("file")), _s(rec.get("owner_id"))), []).append(rec)
    out: List[Dict[str, Any]] = []
    for file_id in sorted(parse_cache or {}):
        pf = parse_cache[file_id]
        functions = list(getattr(pf, "functions", None) or ())
        package = _s(getattr(pf, "package_name", None))
        overloaded = overloaded_groups(functions)
        object_owners = {
            _s(getattr(o, "fq_name", None))
            for o in getattr(pf, "objects", None) or ()
            if _s(getattr(o, "kind", None)) in ("object", "companion_object")
        }
        for fn in functions:
            simple = _s(getattr(fn, "simple_name", None)) or _s(getattr(fn, "name", None))
            if simple != "main" or _s(getattr(fn, "receiver_type", None)):
                continue
            if _s(getattr(fn, "visibility", "public")) == "private" or not _kotlin_main_params_ok(fn):
                continue
            fq = _s(getattr(fn, "fq_name", None))
            if getattr(fn, "is_top_level", False) and not getattr(fn, "is_member", False):
                name = function_symbol_name(fn, package, overloaded)
                if not name:
                    continue
                out.append(_entry(
                    framework="jvm_runtime", language="kotlin", file=file_id, line=None,
                    symbol=f"{file_id}#{name}", registrar="kotlin:top_level_main",
                    entry_kind="main", rule="kotlin.top_level_main",
                    inputs=["kotlinparser.functions"],
                    runtime="coroutines" if getattr(fn, "is_suspend", False) else None,
                ))
                continue
            owner = fq.rsplit(".", 1)[0] if "." in fq else ""
            if (
                getattr(fn, "is_member", False) and owner in object_owners
                and "JvmStatic" in [_s(a).rsplit(".", 1)[-1] for a in getattr(fn, "annotations", None) or ()]
            ):
                recs = [r for r in by_owner.get((file_id, owner), ()) if _s(r.get("method_name")).split("(", 1)[0] == "main"]
                if len(recs) != 1:
                    continue
                out.append(_entry(
                    framework="jvm_runtime", language="kotlin", file=file_id, line=None,
                    symbol=_s(recs[0].get("method_symbol_id")), registrar="kotlin:jvmstatic_object_main",
                    entry_kind="main", rule="kotlin.jvmstatic_object_main",
                    inputs=["kotlinparser.functions", "method_ownership_kotlin"],
                ))
    return out


# ------------------------------------------------------------------ Java

def java_runtime_entries(parse_cache: Mapping[str, Any], ownership_records: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    by_owner: Dict[Tuple[str, str], List[Mapping[str, Any]]] = {}
    for rec in ownership_records or ():
        if isinstance(rec, Mapping):
            by_owner.setdefault((_s(rec.get("file")), _s(rec.get("owner_id"))), []).append(rec)
    out: List[Dict[str, Any]] = []
    for file_id in sorted(parse_cache or {}):
        pf = parse_cache[file_id]
        for decl in getattr(pf, "method_decls", None) or ():
            if not isinstance(decl, Mapping) or _s(decl.get("name")) != "main":
                continue
            if not decl.get("is_static") or decl.get("is_private") or decl.get("is_abstract"):
                continue
            ptypes = [_s(t).replace(" ", "") for t in decl.get("param_types") or ()]
            if len(ptypes) != 1:
                continue
            if not (ptypes[0] in _JAVA_ARGS or (decl.get("is_vararg") and ptypes[0] in ("String", "java.lang.String"))):
                continue
            owner = _s(decl.get("owner_fq"))
            recs = [r for r in by_owner.get((file_id, owner), ()) if _s(r.get("method_name")).split("(", 1)[0] == "main"]
            if len(recs) > 1:
                sig = f"{owner}.main({','.join(_s(t) for t in decl.get('param_types') or ())})"
                recs = [r for r in recs if _s(r.get("method_symbol_id")).split("#", 1)[-1] == sig]
            if len(recs) != 1:
                continue
            out.append(_entry(
                framework="jvm_runtime", language="java", file=file_id, line=None,
                symbol=_s(recs[0].get("method_symbol_id")), registrar="java:static_main",
                entry_kind="main", rule="java.static_main",
                inputs=["javaparser.method_decls", "method_ownership_java"],
            ))
    return out


# ------------------------------------------------------------------ Rust

_RUST_RUNTIME_ATTRS = {
    "tokio::main": ("tokio", "tokio"),
    "actix_web::main": ("actix_web", "actix"),
    "actix_rt::main": ("actix_web", "actix"),
}


def rust_bin_targets(manifests: Any) -> Tuple[Set[str], Set[str]]:
    """(bin target files, lib target files) of every Cargo package,
    repo-relative."""
    bins: Set[str] = set()
    libs: Set[str] = set()
    if manifests is None:
        return bins, libs
    root = Path(manifests.root)
    for m in manifests.for_ecosystem("cargo"):
        if not m.entries.get("package") and "bins" not in m.entries:
            continue
        base = "" if m.scope == "." else m.scope + "/"
        lib = _s(m.entries.get("lib")) or "src/lib.rs"
        libs.add(str(PurePosixPath(base + lib)))
        for b in m.entries.get("bins") or ():
            bins.add(str(PurePosixPath(base + _s(b))))
        if m.entries.get("autobins", True):
            if (root / (base + "src/main.rs")).is_file():
                bins.add(base + "src/main.rs")
            bin_dir = root / (base + "src/bin")
            if bin_dir.is_dir():
                for p in sorted(bin_dir.iterdir()):
                    if p.is_file() and p.suffix == ".rs":
                        bins.add(base + "src/bin/" + p.name)
                    elif p.is_dir() and (p / "main.rs").is_file():
                        bins.add(base + "src/bin/" + p.name + "/main.rs")
    return bins - libs, libs


def rust_runtime_entries(parse_cache: Mapping[str, Any], manifests: Any, detection: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    regs: List[Dict[str, Any]] = []
    diags: List[Dict[str, Any]] = []
    bins, _libs = rust_bin_targets(manifests)
    for file_id in sorted(parse_cache or {}):
        if file_id not in bins:
            continue
        pf = parse_cache[file_id]
        for fn in getattr(pf, "functions", None) or ():
            if _s(getattr(fn, "name", None)) != "main" or getattr(fn, "in_fn", False):
                continue
            if tuple(getattr(fn, "lexical_module_path", ()) or ()):
                continue
            span = getattr(fn, "span", None)
            line = getattr(span, "start_line", None) if span is not None else None
            symbol = f"{file_id}#main"
            regs.append(_entry(
                framework="rust_runtime", language="rust", file=file_id, line=line, symbol=symbol,
                registrar="rust:bin_main", entry_kind="main", rule="rust.bin_target_main",
                inputs=["rustparser.functions", "Cargo.toml"],
            ))
            for attr in getattr(fn, "attrs", None) or ():
                name = _s(getattr(attr, "name", None))
                if name not in _RUST_RUNTIME_ATTRS:
                    continue
                fw, runtime = _RUST_RUNTIME_ATTRS[name]
                # The attribute path is itself the only import evidence, so it
                # cannot prove its own registrar: the crate's manifest scope
                # must declare the framework too (EXACT detection).
                if detection is not None and detection.detected_for_file(fw, file_id, "cargo") == ff.EXACT:
                    regs.append(_entry(
                        framework=fw, language="rust", file=file_id, line=line, symbol=symbol,
                        registrar=f"{name}", entry_kind="async_main", rule=f"rust.{fw}.main_attribute",
                        inputs=["rustparser.attrs", "Cargo.toml"], mechanism="attribute_macro", runtime=runtime,
                    ))
                else:
                    diags.append(ff.registrar_unproven_row(
                        framework=fw, language="rust", kind="RUNTIME_ENTRY",
                        site={"file": file_id, "line": line, "caller_symbol": symbol, "registrar": name},
                        raw=f"#[{name}]", rule=f"rust.{fw}.main_attribute",
                    ))
    return regs, diags


# ------------------------------------------------------------------ Node

_JS_EXTS = (".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts")


def _resolve_node_target(base: str, raw: str, known: Set[str]) -> Optional[str]:
    rel = PurePosixPath(base) / raw if base not in ("", ".") else PurePosixPath(raw)
    parts: List[str] = []
    for part in rel.parts:
        if part in ("", "."):
            continue
        if part == "..":
            if parts:
                parts.pop()
            continue
        parts.append(part)
    cand = "/".join(parts)
    options = [cand] + [cand + e for e in _JS_EXTS] + [cand + "/index" + e for e in _JS_EXTS]
    for o in options:
        if o in known:
            return o
    return None


def node_package_entries(manifests: Any, known_files: Iterable[str]) -> List[Dict[str, Any]]:
    known = set(known_files)
    out: List[Dict[str, Any]] = []
    if manifests is None:
        return out
    for m in manifests.for_ecosystem("npm"):
        targets: List[Tuple[str, str, str]] = []
        if isinstance(m.entries.get("main"), str):
            targets.append(("main", "main", m.entries["main"]))
        for name, path in sorted((m.entries.get("bin") or {}).items()):
            targets.append(("bin", f"bin:{name}", path))
        for entry_kind, leaf, raw in targets:
            resolved = _resolve_node_target(m.scope, raw, known)
            # A config-file registration has no calling symbol: the anchor of
            # its id is the target file (or the manifest when unresolved).
            site = {"file": m.file, "registrar": f"package.json:{entry_kind}"}
            attrs = {"entry": {"entry_kind": "package_" + entry_kind, "name": leaf.split(":", 1)[-1]}}
            if resolved:
                target = {"status": ff.EXACT, "symbol": resolved, "target_kind": "file", "raw": raw}
            else:
                target = {"status": ff.UNRESOLVED, "target_kind": "file", "raw": raw, "reason": "string_target_unmatched"}
            out.append(ff.make_registration(
                framework="node_runtime", language="typescript_javascript", kind="RUNTIME_ENTRY",
                mechanism="config_file", site=site, target=target, adapter=ADAPTER,
                rule=f"node.package_json.{entry_kind}", inputs=["package.json"], attributes=attrs,
                registrar_leaf=leaf,
            ))
    return out
