# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/treesitter_structural/clang_worker.py
"""Worker process of the clang pass for C / C++ (2026-12-03): parses translation units with libclang and prints, per
call expression, the declaration clang binds it to. Run as a child process by clang_refine.py, never imported by the
analyzer (a crash, a hang or runaway memory in the compiler front end must not take the analysis down).

    python clang_worker.py REQUEST.json        (one JSON object per line on stdout)

REQUEST: {"root": "<scan root>", "units": [{"file": "<rel>", "language": "c"|"c++"}],
          "include_dirs": ["<rel dir>", ..], "system_dirs": ["<abs dir>", ..], "unit_seconds": 30,
          "memory_mb": 1024}

Nothing of the repository is built, configured or executed: the sources are parsed with include directories the
caller inferred from the repository's own layout. A header that is not found is an error clang reports and parsing
goes on (KeepGoing); what could not be typed is simply not bound.

One output line per unit: {"file": .., "seconds": .., "errors": n, "fatal": n, "rss_mb": n, "calls": [row, ..],
"defs": [[decl_file, decl_line, def_file, def_line, name], ..]} with
row = [file, line, name, kind, qualified, decl_file, decl_line, def_file, def_line, column]:
  line, column  where the callee's NAME is written (`Scale` in `other::Scale(x)`, the member in a chain over
             several lines), 1-based, the column in bytes; for a constructor or an operator, where the expression
             starts
  kind       "repo"      bound to a function / method declared in a file under the scan root
             "system"    bound to a declaration in a file outside the scan root (a system or toolchain header)
             "indirect"  a call through a value (function pointer, std::function, lambda): no named target
             "unbound"   clang names no declaration (a dependent call in a template, or an error)
  qualified  the declaration's qualified name (`ns::Class::method`); decl_file / decl_line: its first (canonical)
             declaration, def_file / def_line: its definition when this unit saw one (relative to the scan root;
             None outside it)
`defs` are the functions the unit's own file defines whose first declaration is elsewhere (a prototype in a header):
the caller joins them across units, since a unit that calls `f` sees only the prototype.
A call that clang binds only to an IMPLICIT declaration (C: `call to undeclared function`) has no file and is
reported "unbound": it says the header was not found, not that the function is outside the repository.
A call written in a macro's ARGUMENT is reported where it is written; a call the macro's own body makes is
reported at the line where the macro is used (clang's "file location").
"""
from __future__ import annotations

import json
import os
import sys
import time


def _limit(memory_mb: int) -> None:
    try:
        import resource

        size = int(memory_mb) * 1024 * 1024
        resource.setrlimit(resource.RLIMIT_AS, (size, size))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    except Exception:
        pass


def main(argv) -> int:
    req = json.load(open(argv[1], encoding="utf-8"))
    _limit(int(req.get("memory_mb") or 1024))
    import clang.cindex as ci

    root = os.path.realpath(req["root"])
    prefix = root.rstrip(os.sep) + os.sep
    rel_cache = {}

    def rel(file_obj):
        if file_obj is None:
            return None
        name = file_obj.name
        hit = rel_cache.get(name, 0)
        if hit != 0:
            return hit
        real = os.path.realpath(name)
        out = real[len(prefix):].replace(os.sep, "/") if real.startswith(prefix) else None
        rel_cache[name] = out
        return out

    import ctypes

    file_location = ci.conf.lib.clang_getFileLocation
    file_location.argtypes = [ci.SourceLocation, ctypes.POINTER(ci.c_object_p), ctypes.POINTER(ctypes.c_uint),
                              ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
    file_location.restype = None

    def place(loc):
        """(repository-relative file or None, line) of the location, macro arguments at their own text."""
        f, line, col = ci.c_object_p(), ctypes.c_uint(), ctypes.c_uint()
        file_location(loc, ctypes.byref(f), ctypes.byref(line), ctypes.byref(col), None)
        if not f:
            return None, 0, 0
        return rel(ci.File(f)), int(line.value), int(col.value)

    def qualified(c):
        parts = []
        while c is not None and c.kind != ci.CursorKind.TRANSLATION_UNIT:
            if c.spelling and c.kind != ci.CursorKind.LINKAGE_SPEC:
                parts.append(c.spelling)
            c = c.semantic_parent
        return "::".join(reversed(parts))

    wrappers = (ci.CursorKind.UNEXPOSED_EXPR, ci.CursorKind.PAREN_EXPR, ci.CursorKind.UNARY_OPERATOR)
    named = (ci.CursorKind.DECL_REF_EXPR, ci.CursorKind.MEMBER_REF_EXPR)
    pointers = (ci.TypeKind.POINTER, ci.TypeKind.BLOCKPOINTER, ci.TypeKind.MEMBERPOINTER)
    protos = (ci.TypeKind.FUNCTIONPROTO, ci.TypeKind.FUNCTIONNOPROTO)

    def callee_expr(call):
        e = next(iter(call.get_children()), None)
        for _ in range(8):
            if e is None or e.kind not in wrappers:
                break
            e = next(iter(e.get_children()), None)
        return e

    def callee_name(call):
        e = callee_expr(call)
        return (e.spelling or "") if e is not None and e.kind in named else ""

    def through_value(call):
        """The name of the value a call goes through, when its callee is a pointer to a function; else ''."""
        e = callee_expr(call)
        if e is None or e.kind not in named:
            return ""
        t = e.type.get_canonical()
        if t.kind in pointers:
            t = t.get_pointee().get_canonical()
        return (e.spelling or "") if t.kind in protos else ""

    functions = (ci.CursorKind.FUNCTION_DECL, ci.CursorKind.CXX_METHOD, ci.CursorKind.CONSTRUCTOR,
                 ci.CursorKind.DESTRUCTOR, ci.CursorKind.FUNCTION_TEMPLATE, ci.CursorKind.CONVERSION_FUNCTION)
    values = (ci.CursorKind.VAR_DECL, ci.CursorKind.PARM_DECL, ci.CursorKind.FIELD_DECL)
    common = ["-ferror-limit=0", "-w", "-fno-spell-checking", "-ftemplate-depth=128", "-fconstexpr-depth=64",
              "-fconstexpr-steps=100000", "-fbracket-depth=256", "-nobuiltininc"]
    common += [f"-isystem{d}" for d in req.get("system_dirs") or ()]
    common += [f"-I{os.path.join(root, d) if d else root}" for d in req.get("include_dirs") or ()]
    flags = {"c": ["-x", "c", "-std=gnu17"], "c++": ["-x", "c++", "-std=gnu++20"]}
    # KeepGoing (0x200): go on after a missing header; no detailed preprocessing record (not needed, and slower)
    options = 0x200
    index = ci.Index.create()
    unit_seconds = float(req.get("unit_seconds") or 30)
    for unit in req["units"]:
        started = time.time()
        path = os.path.join(root, unit["file"])
        out = {"file": unit["file"], "seconds": 0.0, "errors": 0, "fatal": 0, "calls": [], "defs": []}
        try:
            tu = index.parse(path, args=flags[unit["language"]] + common + [f"-I{os.path.dirname(path)}"],
                             options=options)
        except Exception as e:      # TranslationUnitLoadError: clang gave up on the unit
            out["error"] = f"{type(e).__name__}: {str(e)[:200]}"
            print(json.dumps(out), flush=True)
            continue
        for d in tu.diagnostics:
            if d.severity >= ci.Diagnostic.Fatal:
                out["fatal"] += 1
            elif d.severity >= ci.Diagnostic.Error:
                out["errors"] += 1
        seen = set()
        calls = out["calls"]
        defs = out["defs"]
        for cur in tu.cursor.walk_preorder():
            if cur.kind != ci.CursorKind.CALL_EXPR:
                if cur.kind in functions and cur.is_definition() and rel(cur.location.file) == unit["file"]:
                    first = cur.canonical
                    if first is not None and first.location.file is not None:
                        a, b = (rel(first.location.file), first.location.line), (unit["file"], cur.location.line)
                        if a[0] is not None and a != b:
                            defs.append([a[0], a[1], b[0], b[1], cur.spelling])
                continue
            name = cur.spelling or ""
            ref = cur.referenced
            callee = callee_expr(cur)
            if callee is not None and callee.kind in named and (ref is None or ref.kind in values
                                                                or callee.referenced == ref):
                f, line, col = place(callee.location)
            else:
                f, line, col = place(cur.location)
            if f is None:
                continue                      # a call inside a system header
            if ref is None or ref.kind in values:
                # no declaration: a call through a value when the callee expression is a pointer to a function
                # (reported under the value's name, as the source spells the call); anything else is a call clang
                # could not type (an error, a dependent expression) and stays unbound
                via = through_value(cur)
                row = (f, line, via or name, "indirect" if via else "unbound", None, None, None, None, None, col)
            elif name == "operator()" and (rel(ref.location.file) is None or not (ref.semantic_parent.spelling or "")):
                # `done()` with `done` a std::function or a lambda: a call through that value
                via = callee_name(cur)
                if not via:
                    continue
                row = (f, line, via, "indirect", None, None, None, None, None, col)
            else:
                first = ref.canonical
                first_loc = first.location if first is not None and first.location.file is not None else ref.location
                decl_file = rel(first_loc.file)
                definition = ref.get_definition()
                def_file = rel(definition.location.file) if definition is not None else None
                if ref.location.file is None:
                    row = (f, line, name, "unbound", None, None, None, None, None, col)   # an implicit declaration
                elif decl_file is None and def_file is None:
                    row = (f, line, name, "system", qualified(ref), None, None, None, None, col)
                else:
                    row = (f, line, name, "repo", qualified(ref), decl_file, first_loc.line if decl_file else None,
                           def_file, definition.location.line if def_file else None, col)
            if row not in seen:
                seen.add(row)
                calls.append(row)
            if time.time() - started > unit_seconds:
                out["truncated"] = True
                break
        out["seconds"] = round(time.time() - started, 2)
        try:
            import resource

            out["rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
        except Exception:
            pass
        del tu
        print(json.dumps(out), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
