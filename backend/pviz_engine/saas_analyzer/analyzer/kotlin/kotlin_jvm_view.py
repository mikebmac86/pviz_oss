# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/kotlin/kotlin_jvm_view.py
"""What Java code can see of the repository's Kotlin declarations (recorded gap: Java <-> Kotlin calls).

Java and Kotlin compile to the same class files and call each other freely, but each analyzer knew only its
own language: a Java call of a Kotlin method was UNRESOLVED (the receiver's type was declared nowhere the Java
resolver looked), and nothing connected the two call graphs.

This module turns the Kotlin index into the JVM's view of it, in the terms the Java resolver uses (types,
methods with an arity, constructors), each with the Kotlin symbol id the Kotlin call graph gives that
declaration, so an edge from Java lands on the same node a Kotlin caller would reach:

  class / interface / enum / object   a type of the same fq name
  member function                     an instance method of its owner
  `object O`                          `O.INSTANCE` is the instance: (O, "INSTANCE") -> O
  companion object of C               `C.Companion` (or its name) is the instance; a member marked
                                      `@JvmStatic` is ALSO a static method of C
  `@JvmStatic` in an object           also a static method of the object's class
  top-level function in `Foo.kt`      a static method of the facade class `<package>.FooKt`
                                      (`@file:JvmName("X")`: `<package>.X`); an extension takes its
                                      receiver as the first parameter
  `@JvmName("x")`                     the method is called `x`
  default arguments                   Java must pass every parameter, unless `@JvmOverloads` (then each
                                      shorter arity down to the required parameters exists too)
  constructors                        a class has constructors, but the Kotlin facts do not list their
                                      parameters: one constructor entry of unknown arity, under the
                                      `<init>` symbol Kotlin constructor calls resolve to

Kotlin Multiplatform declares a class once as `expect` (in a common source set) and once more as `actual`
per platform. They are one class; the static target is the `expect` declaration, as for Kotlin's own calls
(kotlin_call_graph: "the static target of every source set"). A type declared in several files is exposed
from the one file under a `common*` source-set directory when there is exactly one; otherwise from every
file, and the Java resolver sees several declarations (not one identity).

Not exposed: private declarations, member extensions, local classes, and property accessors (`getX()` /
`setX()`): properties have no symbol of their own in the Kotlin call graph, so there is no node to point at.

The view is data for the Java resolver, never a guess: a Kotlin declaration that the facts do not describe
exactly (no fq name, no owner) is left out.
"""
from __future__ import annotations

import re
from pathlib import PurePosixPath
from typing import Any, Dict, List, Mapping, Optional, Tuple

from analyzer_store.call_graph_types import make_symbol_id

SCHEMA = "pviz.jvm_view_kotlin/1"
ARTIFACT_NAME = "jvm_view_kotlin.json"

_ANNOTATION_RE = re.compile(r"^@?(?:[A-Za-z_]\w*:)?([\w.]+)\s*(?:\((.*)\))?\s*$", re.S)
_STRING_ARG_RE = re.compile(r"""^\s*(?:name\s*=\s*)?["']([^"']+)["']""")


def _annotation(annotations: Any, simple: str) -> Optional[str]:
    """The argument text of annotation `simple` ("" when it has none), or None when absent. Accepts
    `JvmStatic`, `@JvmStatic`, `kotlin.jvm.JvmStatic`, `@file:JvmName("X")`."""
    for raw in annotations or ():
        m = _ANNOTATION_RE.match(str(raw or "").strip())
        if m and m.group(1).rsplit(".", 1)[-1] == simple:
            return m.group(2) or ""
    return None


def _jvm_name(annotations: Any) -> Optional[str]:
    args = _annotation(annotations, "JvmName")
    if not args:
        return None
    m = _STRING_ARG_RE.match(args)
    return m.group(1) if m else None


def _facade_simple_name(file_id: str, file_annotations: Any) -> str:
    explicit = _jvm_name(file_annotations)
    if explicit:
        return explicit
    stem = PurePosixPath(str(file_id).replace("\\", "/")).name
    stem = stem[:-3] if stem.endswith(".kt") else stem.rsplit(".", 1)[0]
    stem = re.sub(r"[^A-Za-z0-9_$]", "_", stem)
    return (stem[:1].upper() + stem[1:] + "Kt") if stem else ""


def build_kotlin_jvm_view(parse_cache: Mapping[str, Any], idx: Any) -> Dict[str, Any]:
    """The JVM view (see the module docstring) of every parsed Kotlin file, from the parser facts and the
    Kotlin call-graph index (`kotlin_call_graph._build_index`), which owns the symbol names."""
    types: Dict[str, Dict[str, Any]] = {}
    methods: List[Dict[str, Any]] = []
    ctors: List[Dict[str, Any]] = []
    instances: List[Dict[str, Any]] = []
    files: Dict[str, Dict[str, Any]] = {}
    fq_kind: Mapping[str, str] = getattr(getattr(idx, "scope", None), "fq_kind", None) or {}

    # symbol name per declaration, as the call graph names it
    member_symbols: Dict[Tuple[str, str, str], List[Any]] = {}       # (file, owner fq, name) -> callables
    for owner_fq, by_name in (getattr(idx, "class_methods", None) or {}).items():
        for name, callables in by_name.items():
            for c in callables:
                member_symbols.setdefault((c.file_id, owner_fq, name), []).append(c)
    free_symbols: Dict[Tuple[str, str, str], List[Any]] = {}         # (file, package, name) -> callables
    for pkg, by_name in (getattr(idx, "package_free_funcs", None) or {}).items():
        for name, callables in by_name.items():
            for c in callables:
                free_symbols.setdefault((c.file_id, pkg, name), []).append(c)
    ext_symbols: Dict[Tuple[str, str, str], List[Any]] = {}          # (file, package, simple name) -> callables
    for (pkg, simple), callables in (getattr(idx, "extensions_by_pkg_name", None) or {}).items():
        for c in callables:
            ext_symbols.setdefault((c.file_id, pkg, simple), []).append(c)

    # expect / actual: the one declaring file under a `common*` source set stands for the type
    fq_files: Mapping[str, Any] = getattr(getattr(idx, "scope", None), "fq_files", None) or {}
    expect_file: Dict[str, str] = {}
    for fq, declaring in fq_files.items():
        declaring = sorted(str(f) for f in declaring or ())
        if len(declaring) > 1:
            common = [f for f in declaring if any(seg.startswith("common") for seg in f.split("/")[:-1])]
            if len(common) == 1:
                expect_file[str(fq)] = common[0]

    def _stands_for(fq: str, file_id: str) -> bool:
        """This file's declaration of `fq` is the one the view exposes."""
        return expect_file.get(fq, file_id) == file_id

    def _pick(cands: List[Any], fn: Any) -> Optional[Any]:
        """The callable of declaration `fn` among same-named ones (overloads differ in their signature)."""
        if len(cands) == 1:
            return cands[0]
        sig = getattr(fn, "signature", None)
        hits = [c for c in cands if c.signature == sig]
        return hits[0] if len(hits) == 1 else None

    def _method(owner_fq: str, name: str, fn: Any, c: Any, *, static: bool, extra: int = 0) -> None:
        count = int(getattr(fn, "parameter_count", 0) or 0) + extra
        required = int(getattr(fn, "required_parameter_count", 0) or 0) + extra
        low = required if _annotation(getattr(fn, "annotations", None), "JvmOverloads") is not None else count
        vararg = bool(getattr(fn, "has_vararg", False))
        for n in range(min(low, count), count + 1):
            methods.append({
                "owner_fq": owner_fq, "name": name, "param_count": n, "is_vararg": vararg and n == count,
                "is_static": static, "file": c.file_id, "symbol": make_symbol_id(c.file_id, name=c.symbol_name),
                "return_type": str(getattr(fn, "return_type", None) or "") or None,
            })

    for file_id in sorted(parse_cache):
        pf = parse_cache[file_id]
        if not getattr(pf, "ok", False):
            continue
        pkg = str(getattr(pf, "package_name", None) or "")
        imports = {}
        for imp in getattr(pf, "imports", None) or ():
            path = str(getattr(imp, "path", "") or "")
            if path and not getattr(imp, "is_wildcard", False):
                imports[str(getattr(imp, "alias", None) or path.rsplit(".", 1)[-1])] = path
        files[file_id] = {"package": pkg, "imports": imports}

        local_kinds: Dict[str, str] = {}
        for attr, default in (("classes", "class"), ("interfaces", "interface"), ("objects", "object"),
                              ("enums", "enum")):
            for decl in getattr(pf, attr, None) or ():
                fq = str(getattr(decl, "fq_name", None) or "")
                if not fq or getattr(decl, "is_local", False) or str(getattr(decl, "visibility", "")) == "private":
                    continue
                if not _stands_for(fq, file_id):
                    continue                                   # an `actual` of a type exposed from its `expect`
                kind = str(fq_kind.get(fq) or getattr(decl, "kind", None) or default)
                local_kinds[fq] = kind
                types.setdefault(fq, {"fq": fq, "file": file_id, "kind": kind,
                                      "super_types": [str(s) for s in getattr(decl, "super_types", None) or ()]})
                if kind == "object":
                    instances.append({"owner_fq": fq, "field": "INSTANCE", "type_fq": fq})
                elif kind == "companion_object":
                    outer, _, simple = fq.rpartition(".")
                    if outer:
                        instances.append({"owner_fq": outer, "field": simple, "type_fq": fq})
                elif kind in ("class", "enum", "data_class", "sealed_class", "abstract_class", "open_class"):
                    ctors.append({"owner_fq": fq, "file": file_id, "symbol": make_symbol_id(file_id, name=f"{fq}.<init>")})

        facade = _facade_simple_name(file_id, getattr(pf, "annotations", None))
        facade_fq = f"{pkg}.{facade}" if pkg else facade
        facade_used = False
        for fn in getattr(pf, "functions", None) or ():
            name = str(getattr(fn, "name", "") or "")
            fq_name = str(getattr(fn, "fq_name", None) or "")
            if not name or not fq_name or str(getattr(fn, "visibility", "")) == "private":
                continue
            jvm = _jvm_name(getattr(fn, "annotations", None))
            receiver = str(getattr(fn, "receiver_type", None) or "").strip()
            if getattr(fn, "is_member", False):
                if receiver:
                    continue                                   # member extension: not exposed
                owner_fq = fq_name[: -len(name) - 1] if fq_name.endswith("." + name) else ""
                c = _pick(member_symbols.get((file_id, owner_fq, name), []), fn)
                if not owner_fq or c is None or owner_fq not in local_kinds:
                    continue
                _method(owner_fq, jvm or name, fn, c, static=False)
                if _annotation(getattr(fn, "annotations", None), "JvmStatic") is not None:
                    kind = local_kinds[owner_fq]
                    if kind == "object":
                        _method(owner_fq, jvm or name, fn, c, static=True)
                    elif kind == "companion_object":
                        outer = owner_fq.rpartition(".")[0]
                        if outer in local_kinds:
                            _method(outer, jvm or name, fn, c, static=True)
            elif getattr(fn, "is_top_level", False) and facade:
                if receiver:
                    simple = str(getattr(fn, "simple_name", None) or "").strip() or name.rsplit(".", 1)[-1]
                    c = _pick(ext_symbols.get((file_id, pkg, simple), []), fn)
                    if c is not None:
                        _method(facade_fq, jvm or simple, fn, c, static=True, extra=1)
                        facade_used = True
                else:
                    c = _pick(free_symbols.get((file_id, pkg, name), []), fn)
                    if c is not None:
                        _method(facade_fq, jvm or name, fn, c, static=True)
                        facade_used = True
        if facade_used:
            types.setdefault(facade_fq, {"fq": facade_fq, "file": file_id, "kind": "file_facade", "super_types": []})

    return {
        "schema": SCHEMA,
        "files": files,
        "types": [types[k] for k in sorted(types)],
        "methods": sorted(methods, key=lambda m: (m["owner_fq"], m["name"], m["param_count"], m["is_static"], m["symbol"])),
        "constructors": sorted(ctors, key=lambda c: c["owner_fq"]),
        "instances": sorted(instances, key=lambda i: (i["owner_fq"], i["field"])),
    }
