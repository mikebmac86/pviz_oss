# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/treesitter_structural/extract.py
"""Structural facts (`pviz.lang_facts@v1`, analyzer/structural) of C / C++, Swift and Scala files from tree-sitter
syntax trees (2026-12-02). Syntax mode: no type checker, so resolution is declaration-based in the shared builder
(this / self / static / class / new receivers through declared types; unqualified calls to a method of the
enclosing type or to a declared free function); everything else stays UNRESOLVED / EXTERNAL with its reason.

Two passes over the files of one bucket: the declarations of every file first (types, their members, free
functions), then each file's calls, so a call can name the enclosing type's methods and known type names.

Per language:
  cpp    (.c .h .cpp .cc .cxx .hpp .hh .hxx; `.c` with the C grammar, `.h` too when the repository has no C++
         source): `#include "x.h"` resolved to a repository file (relative to the including file, else a unique
         path suffix) -> a file edge; namespaces; class / struct / union / enum with bases, also nested in a class,
         inside `typedef` (an anonymous one named by the typedef) and inside a declaration; an all-caps export
         macro between `class` / `struct` and the name (`class LEVELDB_EXPORT DB {`) is blanked before parsing; a
         file that parses with errors is parsed again with `#if` lines and trailing attribute macros
         (`LOCKS_EXCLUDED(mu_)`) blanked, and that tree is used when it has fewer errors;
         a receiver that is a parameter, local variable or field with a declared type (`Foo* x`, `const Foo& x`,
         `std::unique_ptr<Foo> x`, `this->x_`) is typed by it; a member declared in a class with no body anywhere
         in the repository (pure virtual) is a method declaration calls bind to; an unqualified call to a name
         the repository declares nowhere (no function, type, member or #define) is external; `T(x)` with T a
         repository type constructs it, as `new T(x)`; inside a method, an unqualified call to a name a base may
         declare (some repository type does, no free function does) is a call on `this`; the body of a gtest
         `TEST_F(Fixture, Name)` is a method of the fixture; a call result (`v->current()->Ref()`, `auto x = f()`)
         is typed by the callee's declared return type when it has exactly one; functions, inline and
         out-of-class (`void A::f()`) methods; calls `f()`, `this->f()`, `A::f()`, `x.f()` / `x->f()`, `new A()`.
  swift  (.swift): class / struct / enum / actor / protocol, extensions merged into their type; methods, `init`,
         `static func`; calls `f()`, `self.f()`, `T.f()`, `T()`, `x.f()` (x a parameter, `let` / `var` or stored
         property with a written type or initialized by `T(..)`: typed by T; a local initialized by a call, a global
         (`let AF = Session.default`), a static property and a call chain are typed by the declared property and
         return types, `-> Self` by the receiver); a call whose argument labels fit no overload the type declares
         (`.receive(on:)` against `receive(subscriber:)`) is not bound to it; an unqualified call to a name a
         superclass or protocol extension may declare is a call on self, and one to a name the repository declares
         nowhere is external. A file the grammar cannot parse because of
         `#if` / `#else` / `#endif` lines inside a type body is parsed again with those lines blanked, and that tree
         is used when it has fewer errors (every branch's declarations are then kept).
  scala  (.scala .sc): package; class / object / trait (an object's members join its companion class, static);
         `def`; calls `f()`, `this.f()`, `T.f()`, `new T()`, `x.f()`. An unqualified call binds through the type's
         bases, mixed-in traits and self-type traits (`self: A with B =>`), then through objects imported with a
         wildcard (`import a.b.X._`); x.f() with x a parameter, class parameter, val / var or field with a written
         type or `new T` is typed by T, and a val initialized by a call, a call chain and a parameterless member
         (`repo.owner`) by the declared result types; a name the repository declares nowhere is external.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

SCHEMA = "pviz.lang_facts@v1"
CPP_EXT = (".c", ".h", ".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")
CXX_ONLY = (".cpp", ".cc", ".cxx", ".hpp", ".hh", ".hxx")
SWIFT_EXT = (".swift",)
SCALA_EXT = (".scala", ".sc")


def _text(src: bytes, n: Any) -> str:
    return src[n.start_byte():n.end_byte()].decode("utf-8", errors="replace")


def _kids(n: Any) -> List[Any]:
    return [n.child(i) for i in range(n.child_count())]


def _named(n: Any) -> List[Any]:
    return [c for c in _kids(n) if c.is_named()]


def _field(n: Any, name: str) -> Optional[Any]:
    try:
        return n.child_by_field_name(name)
    except Exception:
        return None


def _line(n: Any) -> int:
    return int(n.start_position().row) + 1


def _callee_col(f: Optional[Any]) -> int:
    """1-based byte column of the callee's name (`g` in `g(x)`, `Scale` in `a::Scale(x)`, `f` in `x.f()`); 0 when it
    is not one name."""
    if f is None:
        return 0
    k = f.kind()
    if k == "identifier":
        return int(f.start_position().column) + 1
    if k == "field_expression":
        fld = _field(f, "field")
        return int(fld.start_position().column) + 1 if fld is not None else 0
    if k == "qualified_identifier":
        name = _field(f, "name")
        for _ in range(8):
            if name is None or name.kind() != "qualified_identifier":
                break
            name = _field(name, "name")
        return int(name.start_position().column) + 1 if name is not None and name.kind() == "identifier" else 0
    return 0


def _end(n: Any) -> int:
    return int(n.end_position().row) + 1


def _first(n: Any, *kinds: str) -> Optional[Any]:
    for c in _kids(n):
        if c.kind() in kinds:
            return c
    return None


def _error_count(root: Any) -> int:
    """ERROR and MISSING nodes of a tree (an ERROR node's subtree counts once)."""
    count, stack = 0, [root]
    while stack:
        n = stack.pop()
        if n.kind() == "ERROR" or n.is_missing():
            count += 1
            continue
        stack.extend(_kids(n))
    return count


_SWIFT_DIRECTIVE = re.compile(rb"(?m)^[ \t]*#(?:if|elseif|else|endif)\b[^\n]*")


def _swift_without_directives(data: bytes) -> bytes:
    """The source with its conditional-compilation directive lines blanked (2026-12-03): the grammar parses `#if`
    between the members of a type as an error and drops the whole type (Alamofire's `Session`). Blanking keeps
    every branch's declarations, every byte offset and every line number."""
    return _SWIFT_DIRECTIVE.sub(lambda m: b" " * len(m.group(0)), data)


# Freestanding macros (`#expect(x)`, `#require(y)`, `#_sourceLocation`, `#Predicate { .. }`): the grammar does not read
# them, and one in a default argument (`sourceLocation: SourceLocation = #_sourceLocation`) turns the WHOLE file into one
# error, so none of its declarations exist (swift-argument-parser's test helpers: every call of `expectParse` was then
# "declared nowhere", i.e. external). Without the `#` they are an identifier or an ordinary call.
_SWIFT_MACRO = re.compile(rb"(?<![\w#])#(?=[A-Za-z_])(?!(?:if|elseif|else|endif|available|unavailable|selector|keyPath|sourceLocation|warning|error)\b)")


def _swift_without_macro_hashes(data: bytes) -> bytes:
    """The source with the `#` of every freestanding macro replaced by a space (2026-12-12): same byte offsets, same
    lines; the macro's name and arguments stay, read as an identifier or a call."""
    return _SWIFT_MACRO.sub(b" ", data)


# `class LEVELDB_EXPORT DB {` / `struct XYZ_API Range : Base {`: an all-caps attribute macro between the keyword and
# the type's name. The C++ grammar reads the whole type as a function definition (return type `class LEVELDB_EXPORT`,
# name `DB`) without reporting an error, so every exported type of a library is lost.
# 2026-12-03 (review): the macro must look like one (an underscore, or a name ending in EXPORT / API / DLL / ABI) and the
# word after it must not be `final`: `class URL final {` declared a type named `final`, and `struct POINT p{1, 2};`
# a type named `p`.
_CPP_TYPE_MACRO = re.compile(
    rb"\b(?:class|struct|union)[ \t]+([A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+|[A-Z][A-Z0-9]*(?:EXPORT|API|DLL|ABI))[ \t]+"
    rb"(?!final\b)(?=[A-Za-z_][\w:]*[ \t\n]*(?:final[ \t\n]*)?[:{])")


def _nearest_variant(fids: List[str], rel: str) -> Optional[str]:
    """Of several definitions `name@<file>`, the ONE whose file shares the longest directory prefix with `rel`, when that
    prefix is longer than the one all of them share (accuracy overhaul, C / C++ platform variants); None otherwise."""
    mine = rel.split("/")[:-1]

    def shared(fid: str) -> int:
        other = fid.rsplit("@", 1)[-1].split("/")[:-1] if "@" in fid else []
        n = 0
        for a, b in zip(mine, other):
            if a != b:
                break
            n += 1
        return n

    scores = {fid: shared(fid) for fid in fids}
    best = max(scores.values())
    top = [f for f, s in scores.items() if s == best]
    return top[0] if len(top) == 1 and best > min(scores.values()) else None


def _cpp_without_type_macros(data: bytes) -> bytes:
    """The source with those macros blanked (2026-12-03; offsets and line numbers kept)."""
    def rep(m: Any) -> bytes:
        a, b = m.span(1)
        return m.group(0)[: a - m.start()] + b" " * (b - a) + m.group(0)[b - m.start():]
    return _CPP_TYPE_MACRO.sub(rep, data)


# C / C++ (2026-12-03): two constructs the grammar cannot read and that drop a whole namespace or class into an error
# (leveldb's util/env_posix.cc lost PosixEnv and nine more classes): `#if` / `#else` / `#endif` inside a declaration (a
# constructor's initializer list), and attribute macros after a declarator (`bool Insert(..) LOCKS_EXCLUDED(mu_) {`,
# `std::set<std::string> files_ GUARDED_BY(mu_);`, Clang's thread-safety annotations).
_CPP_DEFINE = re.compile(rb"(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_][A-Za-z0-9_]*)")
# a `#define` with its (line-continued) body: name, then the body text, for "does the macro call functions itself"
_CPP_DEFINE_BODY = re.compile(rb"(?m)^[ \t]*#[ \t]*define[ \t]+([A-Za-z_][A-Za-z0-9_]*)(?:\([^)\n]*\))?((?:[^\n]*\\\r?\n)*[^\n]*)")
_BODY_CALL = re.compile(rb"\b([A-Za-z_][A-Za-z0-9_]*)[ \t]*\(")
# words that precede `(` without being a function call
_NOT_A_CALL = frozenset(b.decode() for b in (
    b"if", b"while", b"for", b"switch", b"return", b"sizeof", b"defined", b"typeof", b"__typeof__", b"__typeof",
    b"alignof", b"_Alignof", b"__alignof__", b"offsetof", b"__attribute__", b"__declspec", b"decltype", b"static_assert",
    b"_Static_assert", b"do", b"else", b"case", b"asm", b"__asm__", b"_Generic", b"__builtin_offsetof"))


def _macro_bodies_with_calls(data: bytes) -> Set[str]:
    """Names of the `#define`s in `data` whose body calls a function (an identifier followed by `(` that is not a keyword)."""
    out: Set[str] = set()
    for m in _CPP_DEFINE_BODY.finditer(data):
        if any(c.decode("ascii", "replace") not in _NOT_A_CALL for c in _BODY_CALL.findall(m.group(2))):
            out.add(m.group(1).decode("ascii", "replace"))
    return out
_CPP_DIRECTIVE = re.compile(rb"(?m)^[ \t]*#[ \t]*(?:if|ifdef|ifndef|elif|else|endif)\b[^\n]*")
# 2026-12-03 (review): the gap is written so that a long run of blanks is matched once (`[ \t]*\n?[ \t]+` took
# quadratic time: 3.5 s for 16,000 blanks), and `_trailing_macro` keeps what is a statement, not an annotation.
_CPP_TRAILING_MACRO = re.compile(rb"(?<=[)\w])([ \t]+(?:\n[ \t]+)?|\n[ \t]+)([A-Z][A-Z0-9_]{2,}\([^()\n]*\))(?=[ \t]*(?:[{;=,]|$))", re.M)
_CPP_STATEMENT_WORDS = frozenset((b"return", b"else", b"do", b"case", b"goto", b"throw", b"co_return", b"co_yield",
                                  b"new", b"delete", b"typedef", b"default", b"sizeof", b"using", b"namespace"))
_CPP_CONTROL_WORDS = frozenset((b"if", b"while", b"for", b"switch", b"catch", b"sizeof", b"return", b"alignof",
                                b"decltype", b"static_assert"))
_CPP_LAST_WORD = re.compile(rb"([A-Za-z_]\w*)[ \t\n]*$")
_CPP_MAX_TRAILING_MACROS = 20000


def _trailing_macro(m: Any, seen: List[int]) -> bytes:
    """Blank `MACRO(..)` after a declarator, or keep the text when it is a call statement: `return MAX(a, b);`,
    `if (ok) CHECK(x);`, `else\n  FAIL(msg);`, a macro on the line after a comment, a `TEST_F(..) {` header."""
    keep = m.group(0)
    seen[0] += 1
    if seen[0] > _CPP_MAX_TRAILING_MACROS:
        return keep
    data, start, gap = m.string, m.start(), m.group(1)
    line_start = data.rfind(b"\n", 0, start) + 1
    if b"//" in data[line_start:start]:
        return keep                                   # the text before it is a line comment
    if data[start - 1:start] == b")":
        depth, i, low = 0, start - 1, max(0, start - 400)
        while i >= low:
            ch = data[i]
            if ch == 41:
                depth += 1
            elif ch == 40:
                depth -= 1
                if depth == 0:
                    break
            i -= 1
        if i < low:
            return keep                               # no parameter list found close by
        word = _CPP_LAST_WORD.search(data[max(0, i - 40):i])
        if word is None or word.group(1) in _CPP_CONTROL_WORDS:
            return keep                               # `if (ok) CHECK(x);`
    else:
        word = _CPP_LAST_WORD.search(data[max(0, start - 40):start])
        if word is not None and word.group(1) in _CPP_STATEMENT_WORDS:
            return keep                               # `return MAX(a, b);`
        if b"\n" in gap and data[m.end():m.end() + 40].lstrip(b" \t")[:1] == b"{":
            return keep                               # a macro that opens a body on its own line (`TEST_F(..) {`)
    return gap + b" " * len(m.group(2))


def _cpp_relaxed(data: bytes) -> bytes:
    """The source with conditional-directive lines and trailing attribute macros blanked (offsets and lines kept)."""
    data = _CPP_DIRECTIVE.sub(lambda m: b" " * len(m.group(0)), data)
    seen = [0]
    return _CPP_TRAILING_MACRO.sub(lambda m: _trailing_macro(m, seen), data)


def _has_error(root: Any) -> bool:
    try:
        return bool(root.has_error())
    except Exception:
        return False


class _Decls:
    """Declarations of the whole bucket (pass 1)."""

    def __init__(self) -> None:
        self.types: Dict[str, Set[str]] = {}          # simple name -> type ids
        self.members: Dict[str, Set[str]] = {}        # type id -> member names
        self.functions: Dict[str, Set[str]] = {}      # simple name -> free-function ids
        self.fields: Dict[str, Dict[str, Set[str]]] = {}  # type id -> field name -> written types (2026-12-03)
        self.defined: Set[str] = set()                # method / function ids with a body (C / C++)
        self.macros: Set[str] = set()                 # macro names #define'd in the repository (C / C++)
        self.macro_calls: Set[str] = set()            # of those, the ones whose body calls a function (2026-12-12)
        self.static_functions: Set[str] = set()       # ids of `static` free functions (C / C++): visible in their file only
        self.bases: Dict[str, Tuple[List[str], List[str]]] = {}  # type id -> (written bases, scopes to resolve in)
        self.returns: Dict[Tuple[str, str], Set[str]] = {}  # (type id, member) -> written return types (2026-12-03)
        self.func_returns: Dict[str, Set[str]] = {}          # free function name -> written return types
        self.globals: Dict[str, Set[str]] = {}                # top-level variable -> written types (Swift)
        self.global_exprs: Dict[str, Tuple[Any, Any]] = {}    # top-level variable -> (file, initializer) to type later
        self._global_busy: Set[str] = set()
        self.generic_names: Set[str] = set()      # template / type parameter names declared anywhere (2026-12-03)
        self.generic_by_file: Dict[str, Set[str]] = {}    # the same, per file (2026-12-03, review)
        # Scala (2026-12-03, review): file -> the paths it imports by name; `foreign_names` (pass 2) are the simple
        # names such an import binds to something that is not a repository type
        self.import_paths: Dict[str, List[str]] = {}
        # 2026-12-03 (review): names the repository declares that are neither types, functions nor methods, so a call
        # of such a name is not "declared nowhere": variables and prototypes at file scope, fields and properties
        # (also function pointers), vals. And type aliases: alias -> written target types.
        self.value_names: Set[str] = set()
        self.aliases: Dict[str, Set[str]] = {}
        self.pass2 = False
        self._all_types: Optional[Set[str]] = None
        self._all_functions: Optional[Set[str]] = None
        self._suffixes: Optional[Dict[str, Optional[str]]] = None
        self._foreign: Dict[str, Set[str]] = {}
        self.passthrough: Dict[Tuple[str, str], int] = {}  # (owner or "", function) -> argument whose type it returns
        # C / C++ (2026-12-03): type ids defined (with a body) in more than one source file, i.e. separate programs'
        # own classes of the same name (leveldb's three benchmark binaries each define leveldb::Benchmark): each
        # file's copy gets the id `<id>@<file>`, and a name resolves to the copy of the file being read first
        self.defined_in: Dict[str, Set[str]] = {}
        self.file_local: Set[str] = set()
        self.current_file: Optional[str] = None
        # Swift (2026-12-03): (owner or "", name) -> each overload's parameters as (argument label, has a default)
        self.labels: Dict[Tuple[str, str], List[List[Tuple[str, bool]]]] = {}
        self._lineage: Dict[str, List[str]] = {}
        self._member_names: Optional[Set[str]] = None

    def type_ids(self, name: str) -> Set[str]:
        return self.types.get(name.rsplit("::", 1)[-1].rsplit(".", 1)[-1], set())

    # 2026-12-03 (review): sets that were rebuilt from every declaration at each call site (a qualified C++ call, a
    # Scala unqualified call, an include): built once when every file is declared (pass 2)
    def all_type_ids(self) -> Set[str]:
        if not self.pass2:
            return {i for ids in self.types.values() for i in ids}
        if self._all_types is None:
            self._all_types = {i for ids in self.types.values() for i in ids}
        return self._all_types

    def all_function_ids(self) -> Set[str]:
        if not self.pass2:
            return {i for ids in self.functions.values() for i in ids}
        if self._all_functions is None:
            self._all_functions = {i for ids in self.functions.values() for i in ids}
        return self._all_functions

    def suffix_hit(self, inc: str, files: Set[str]) -> Optional[str]:
        """The one file whose path ends with the include's path (`db/x.h` -> `src/db/x.h`), else None."""
        if self._suffixes is None:
            index: Dict[str, Optional[str]] = {}
            for f in sorted(files):
                parts = f.split("/")
                for i in range(len(parts)):
                    tail = "/".join(parts[i:])
                    index[tail] = f if tail not in index else None      # None: several files end so
            self._suffixes = index
        return self._suffixes.get(_normpath(inc))

    def foreign_names(self, rel: Optional[str]) -> Set[str]:
        """Simple names the file imports from outside the repository (`import org.eclipse.jgit.lib.Repository`): in
        that file the name is the imported type, also when a repository type has the same simple name."""
        if not self.pass2 or not rel or rel not in self.import_paths:
            return set()
        if rel not in self._foreign:
            ids = {i.split("@", 1)[0] for group in self.types.values() for i in group}
            self._foreign[rel] = {path.rsplit(".", 1)[-1] for path in self.import_paths[rel]
                                  if "." in path and path not in ids}
        return self._foreign[rel]

    def resolve_type(self, name: str, prefer: Iterable[str] = ()) -> Optional[str]:
        """The one type id a written name denotes: an exact id, the candidate in a preferred scope, else the
        unique candidate of that simple name."""
        if "." not in name and "::" not in name and name in self.foreign_names(self.current_file):
            return None
        cands = self.type_ids(name)
        cur = f"@{self.current_file}" if self.current_file else None
        if name in cands:
            return name
        if cur and name + cur in cands:
            return name + cur
        for scope in prefer:
            for sep in ("::", "."):
                hit = f"{scope}{sep}{name}" if scope else name
                if hit in cands:
                    return hit
                if cur and hit + cur in cands:
                    return hit + cur
        if len(cands) > 1 and cur:
            local = [c for c in cands if c.endswith(cur)]
            if len(local) == 1:
                return local[0]
        if len(cands) != 1:
            return None
        only = next(iter(cands))
        written = name.lstrip(":.")
        if ("::" in written or "." in written) and not any(
                only.split("@", 1)[0].endswith(sep + written) for sep in ("::", ".")):
            # 2026-12-03 (review): a qualified name that is not this type's own (`grpc::Status` beside the repository's
            # `leveldb::Status`, `java.util.Date` beside `app.model.Date`, `Swift.Result`) names another type
            return None
        return only

    def receiver_of(self, written: Set[str], prefer: Iterable[str] = ()) -> Optional[str]:
        """The receiver type of a variable declared with these written types (2026-12-03): the repository type they
        denote, else the written name when the repository declares no type of that name (the builder reports the
        call EXTERNAL), else None (declared with different types, or a name several repository types share)."""
        if len(written) != 1:
            return None
        name = next(iter(written))
        if name in self.generic_by_file.get(self.current_file or "", ()):
            # 2026-12-03 (review): a template / type parameter of this file, even when a repository type has its name
            # (`template <typename Iterator> void Advance(Iterator it)` beside `class Iterator`)
            return None
        tid = self.resolve_type(name, list(prefer))
        if tid:
            return tid
        if name in self.generic_names:
            return None      # a template / type parameter (`T* x`): unknown, not a type outside the repository
        if self.type_ids(name):
            return None
        if name in self.aliases:
            # 2026-12-03 (review): `typedef struct conn_s conn_t;`, `using Table = HashTable;`, `typealias`, Scala
            # `type`: the alias is the repository's own name. It denotes its target when that is one repository
            # type; else the type is unknown, not a type outside the repository.
            seen, cur = {name}, name
            for _ in range(4):
                targets = self.aliases.get(cur, set())
                if len(targets) != 1:
                    return None
                cur = next(iter(targets))
                tid = self.resolve_type(cur, list(prefer))
                if tid:
                    return tid
                if cur in seen or cur not in self.aliases:
                    return None
                seen.add(cur)
            return None
        return name

    def declared_anywhere(self, name: str) -> bool:
        """Whether the repository declares anything of this simple name: a function, a type, a member of a type or
        a macro (pass 2 only: the declarations of every file are known)."""
        if self._member_names is None:
            self._member_names = {m for ms in self.members.values() for m in ms}
        return (name in self.functions or name in self.types or name in self._member_names or name in self.macros
                or name in self.value_names or name in self.aliases)

    def inherited_candidate(self, owner: Optional[str], name: str) -> bool:
        """An unqualified call inside a type's method to a name the type does not declare but some repository type
        does, with no free function of that name (2026-12-03): most likely a member of a base or mixed-in type. It is
        passed as a call on this / self; the builder then looks through the type's bases only, so a name the bases
        do not declare stays unresolved."""
        if not owner or name in self.functions:
            return False
        if self._member_names is None:
            self._member_names = {m for ms in self.members.values() for m in ms}
        return name in self._member_names

    def lineage(self, tid: str) -> List[str]:
        """The type and its repository bases (also mixed-in and self-type traits), breadth-first (pass 2 only)."""
        if tid not in self._lineage:
            out, queue, seen = [], [tid], set()
            while queue:
                t = queue.pop(0)
                if t in seen:
                    continue
                seen.add(t)
                out.append(t)
                written, prefer = self.bases.get(t, ([], []))
                queue.extend(b for b in (self.resolve_type(w, prefer) for w in written) if b)
            self._lineage[tid] = out
        return self._lineage[tid]

    def returns_of(self, tid: Optional[str], name: str) -> Optional[str]:
        """The one written return type of `name` at the first level of the type's lineage that declares it, else None
        (no declared return type there, or overloads that return different types)."""
        for t in self.lineage(str(tid)) if tid else []:
            if name in self.members.get(t, ()):
                got = self.returns.get((t, name), set())
                r = next(iter(got)) if len(got) == 1 else None
                return None if r in self.generic_names and not self.type_ids(r) else r
        return None

    def function_returns(self, name: str) -> Optional[str]:
        got = self.func_returns.get(name, set())
        r = next(iter(got)) if len(got) == 1 else None
        return None if r in self.generic_names and not self.type_ids(r) else r

    def global_types(self, name: str) -> Set[str]:
        """The written type of a top-level variable, typing its initializer on first use (pass 2 only)."""
        if name not in self.globals and name in self.global_exprs and name not in self._global_busy:
            self._global_busy.add(name)
            f, init = self.global_exprs[name]
            saved, f._vars = f._vars, {}
            try:
                t = f._expr_type(init, None)
            finally:
                f._vars = saved
            self.globals[name] = {t} if t else set()
        return self.globals.get(name, set())

    def lineage_declares(self, tid: Optional[str], name: str) -> bool:
        return bool(tid) and any(name in self.members.get(t, ()) for t in self.lineage(str(tid)))

    def field_types(self, owner: Optional[str], name: str) -> Set[str]:
        return self.fields.get(owner or "", {}).get(name, set())


# ---------------------------------------------------------------------------------------------- C / C++
def _cpp_decl_name(decl: Optional[Any], src: bytes) -> Tuple[Optional[str], Optional[str]]:
    """(owner written, name) of a function declarator: `f`, `A::f`, `ns::A::f`, `~A`, `operator==`."""
    d = decl
    while d is not None and d.kind() in ("pointer_declarator", "reference_declarator", "function_declarator",
                                         "parenthesized_declarator"):
        inner = _field(d, "declarator")
        if inner is None:
            break
        if d.kind() == "function_declarator":
            d = inner
            break
        d = inner
    if d is None:
        return None, None
    if d.kind() == "qualified_identifier":
        t = _text(src, d)
        owner, _, name = t.rpartition("::")
        return owner or None, name
    if d.kind() in ("identifier", "field_identifier", "destructor_name", "operator_name"):
        return None, _text(src, d)
    return None, None


_GTEST_FIXTURE_MACROS = ("TEST_F", "TEST_P", "TYPED_TEST", "TYPED_TEST_P")
_CPP_SMART_POINTERS = ("unique_ptr", "shared_ptr", "weak_ptr", "scoped_ptr", "auto_ptr")


def _cpp_type_name(t: Optional[Any], src: bytes) -> Optional[str]:
    """The class a declared type names (2026-12-03): `Foo`, `ns::Foo`, `const Foo&` (the qualifiers and the declarator
    carry the rest), `struct foo`, a smart pointer's pointee; None for primitives, `auto` and other templates' arguments."""
    if t is None:
        return None
    k = t.kind()
    if k in ("type_identifier", "qualified_identifier"):
        text = _text(src, t)
        if "<" not in text:
            return text
        base, _, rest = text.partition("<")
        if base.rsplit("::", 1)[-1] in _CPP_SMART_POINTERS:
            inner = rest.rsplit(">", 1)[0].strip()
            return inner if inner.replace("::", "").replace("_", "").isalnum() else None
        return base
    if k == "template_type":
        base = _text(src, _field(t, "name") or t).split("<", 1)[0]
        if base in _CPP_SMART_POINTERS:
            args = _field(t, "arguments")
            first = _named(args)[0] if args is not None and _named(args) else None
            return _cpp_type_name(_field(first, "type") if first is not None and first.kind() == "type_descriptor" else first, src)
        return base
    if k in ("struct_specifier", "class_specifier", "union_specifier") and _field(t, "body") is None:
        n = _field(t, "name")
        return _text(src, n) if n is not None else None
    return None


def _cpp_declared_name(d: Optional[Any], src: bytes) -> Optional[str]:
    """The variable a declarator declares: `x`, `*x`, `&x`, `x = ..`, `x(..)`, `x[3]`."""
    while d is not None and d.kind() in ("init_declarator", "pointer_declarator", "reference_declarator",
                                         "array_declarator", "parenthesized_declarator"):
        inner = _field(d, "declarator")
        if inner is None:
            inner = next((c for c in _named(d) if c.kind() in ("identifier", "field_identifier", "pointer_declarator",
                                                                 "reference_declarator")), None)
        d = inner
    if d is not None and d.kind() in ("identifier", "field_identifier"):
        return _text(src, d)
    return None


def _cpp_function_pointer_name(d: Optional[Any], src: bytes) -> Optional[str]:
    """The name a function-pointer declarator declares: `(*cb)(int)`, `int (*fn)(jv) = ..`."""
    while d is not None and d.kind() in ("init_declarator", "function_declarator", "parenthesized_declarator",
                                         "pointer_declarator"):
        d = _field(d, "declarator") or next((c for c in _named(d) if c.kind() in (
            "identifier", "parenthesized_declarator", "pointer_declarator", "function_declarator")), None)
    return _text(src, d) if d is not None and d.kind() in ("identifier", "field_identifier") else None


def _cpp_declarators(n: Any) -> List[Any]:
    return [c for c in _named(n) if c.kind() in ("init_declarator", "pointer_declarator", "reference_declarator",
                                                 "array_declarator", "identifier", "field_identifier",
                                                 "function_declarator", "parenthesized_declarator")]


def _function_declarator(n: Any) -> Optional[Any]:
    d = _field(n, "declarator")
    while d is not None and d.kind() != "function_declarator":
        d = _field(d, "declarator")
    return d


_CPP_HEADERS = (".h", ".hpp", ".hh", ".hxx", ".inc", ".ipp", ".tpp")
_CPP_SPECIFIERS = {"class_specifier": "class", "struct_specifier": "struct", "union_specifier": "struct",
                   "enum_specifier": "enum"}


class _CppFile:
    def __init__(self, rel: str, src: bytes, root: Any, decls: _Decls) -> None:
        self.rel, self.src, self.root, self.d = rel, src, root, decls
        self.types: List[Dict[str, Any]] = []
        self.methods: List[Dict[str, Any]] = []
        self.calls: List[Dict[str, Any]] = []
        self.refs: List[Dict[str, Any]] = []
        self.includes: List[Tuple[str, int]] = []
        self._vars: Dict[str, Set[str]] = {}
        self._bound: Set[str] = set()
        self._params: Set[str] = set()
        self.declared: List[Dict[str, Any]] = []      # members declared in a class body without a body

    def declare(self) -> None:
        self._walk_decl(self.root, ns=[], owner=None)

    def _walk_decl(self, n: Any, ns: List[str], owner: Optional[str]) -> None:
        for c in _kids(n):
            k = c.kind()
            if k == "preproc_include":
                p = _field(c, "path") or _first(c, "string_literal", "system_lib_string")
                if p is not None and p.kind() == "string_literal":
                    content = _first(p, "string_content")
                    self.includes.append((_text(self.src, content) if content is not None else _text(self.src, p).strip('"'),
                                          _line(c)))
                continue
            if k in ("preproc_def", "preproc_function_def"):
                mn = _field(c, "name")
                if mn is not None:
                    self.d.macros.add(_text(self.src, mn))
                continue
            if k == "namespace_definition":
                name = _field(c, "name")
                body = _field(c, "body")
                nm = _text(self.src, name) if name is not None else ""
                if body is not None:
                    self._walk_decl(body, ns + ([nm] if nm else []), None)
                continue
            if k in _CPP_SPECIFIERS:
                self._type(c, ns, owner, None)
                continue
            if k in ("field_declaration", "declaration", "type_definition"):
                # 2026-12-03: a type defined inside a declaration: nested in a class (`struct Stats {..};` in a class
                # body), `typedef struct block {..} block;`, `typedef struct {..} jv;` (named by the typedef), or
                # `static const struct entry {..} table[] = ..;`
                spec = _field(c, "type")
                if spec is not None and spec.kind() in _CPP_SPECIFIERS and _field(spec, "body") is not None:
                    alias = None
                    if k == "type_definition" and _field(spec, "name") is None:
                        d = _field(c, "declarator")
                        alias = _text(self.src, d) if d is not None and d.kind() == "type_identifier" else None
                    self._type(spec, ns, owner, alias)
                continue
            if k == "function_definition":
                fd = _function_declarator(c)
                own_w, name = _cpp_decl_name(fd, self.src) if fd is not None else (None, None)
                test_body = False
                if not name:
                    continue
                if name in _GTEST_FIXTURE_MACROS and own_w is None and owner is None:
                    # 2026-12-03: `TEST_F(DBTest, Empty) {..}`: gtest makes the body a method of a subclass of the
                    # fixture, so its unqualified calls (`Put(..)`, `Reopen()`) are calls on the fixture
                    args = [_text(self.src, a).strip() for a in _named(_field(fd, "parameters") or fd)
                            if a.kind() != "comment"]
                    fixture = self.d.resolve_type(args[0], ["::".join(ns)]) if len(args) == 2 else None
                    if fixture:
                        # 2026-12-03 (review): the body is `<Fixture>_<Name>_Test::TestBody`, not a member of the
                        # fixture named after the test. As `Fixture::<Name>` it shared its id with a helper of that
                        # name (`TEST_F(CacheTest, Erase)` beside `CacheTest::Erase`) and other tests' calls to a
                        # free function `<Name>` bound to it. It is named `<Name>_Test` and is no member.
                        own_w, name, test_body = fixture, f"{args[1]}_Test", True
                mowner = owner
                if own_w:
                    mowner = self.d.resolve_type(own_w, ["::".join(ns)]) or ("::".join(ns + [own_w]) if ns else own_w)
                rt = _cpp_type_name(_field(c, "type"), self.src)
                if mowner:
                    mid = f"{mowner}::{name}"
                    if not test_body:
                        self.d.defined.add(mid)
                        if rt:
                            self.d.returns.setdefault((mowner, name), set()).add(rt)
                        self.d.members.setdefault(mowner, set()).add(name)
                    kind = "constructor" if name == mowner.rsplit("::", 1)[-1] else "method"
                else:
                    mid = "::".join(ns + [name])
                    if not self.rel.endswith(_CPP_HEADERS):
                        # a free function defined in several source files (`static Slice TrimSpace(..)` in each
                        # benchmark program) is each file's own, like a class (see _Decls.file_local)
                        self.d.defined_in.setdefault(mid, set()).add(self.rel)
                        if mid in self.d.file_local:
                            mid = f"{mid}@{self.rel}"
                    self.d.functions.setdefault(name, set()).add(mid)
                    kind = "function"
                    if rt:
                        self.d.func_returns.setdefault(name, set()).add(rt)
                static = any(_text(self.src, s) == "static" for s in _kids(c) if s.kind() == "storage_class_specifier")
                if static and kind == "function":
                    self.d.static_functions.add(mid)
                self.methods.append({"id": mid, "name": name, "owner": mowner, "kind": kind, "line": _line(c),
                                     "end_line": _end(c), "static": static, "visibility": None, "attributes": [],
                                     "_node": c, "_ns": list(ns)})
                continue
            if k in ("declaration_list", "field_declaration_list", "template_declaration", "linkage_specification",
                     "preproc_ifdef", "preproc_if", "preproc_else", "preproc_elif"):
                self._walk_decl(c, ns, owner)

    def _type(self, c: Any, ns: List[str], owner: Optional[str], alias: Optional[str]) -> None:
        name = _field(c, "name")
        body = _field(c, "body")
        if body is None or (name is None and alias is None):
            return
        simple = _text(self.src, name) if name is not None else str(alias)
        tid = "::".join(ns + [simple]) if owner is None else f"{owner}::{simple}"
        if not self.rel.endswith(_CPP_HEADERS):
            self.d.defined_in.setdefault(tid, set()).add(self.rel)
            if tid in self.d.file_local:
                tid = f"{tid}@{self.rel}"
        bases = []
        bc = _first(c, "base_class_clause")
        for b in _named(bc) if bc is not None else ():
            if b.kind() in ("type_identifier", "qualified_identifier", "template_type"):
                bases.append(_text(self.src, b).split("<", 1)[0])
        self.types.append({"id": tid, "name": simple, "kind": _CPP_SPECIFIERS[c.kind()], "line": _line(c),
                           "end_line": _end(c), "_bases": bases, "_ns": list(ns)})
        self.d.bases[tid] = (bases, ["::".join(ns[:i]) for i in range(len(ns), -1, -1)])
        self.d.types.setdefault(simple, set()).add(tid)
        self.d.members.setdefault(tid, set())
        for m in _kids(body):
            if m.kind() == "field_declaration":
                fd = _function_declarator(m)
                if fd is not None:
                    _o, nm = _cpp_decl_name(fd, self.src)
                    if nm:
                        self.d.members[tid].add(nm)
                        rt = _cpp_type_name(_field(m, "type"), self.src)
                        if rt:
                            self.d.returns.setdefault((tid, nm), set()).add(rt)
                        static = any(_text(self.src, x) == "static" for x in _kids(m)
                                     if x.kind() == "storage_class_specifier")
                        self.declared.append({"id": f"{tid}::{nm}", "name": nm, "owner": tid,
                                              "kind": "constructor" if nm == simple else "method", "line": _line(m),
                                              "end_line": _end(m), "static": static, "visibility": None,
                                              "attributes": []})
                    continue
                tn = _cpp_type_name(_field(m, "type"), self.src)
                for dcl in _cpp_declarators(m):
                    vn = _cpp_declared_name(dcl, self.src) or _cpp_function_pointer_name(dcl, self.src)
                    if vn:
                        written = self.d.fields.setdefault(tid, {}).setdefault(vn, set())
                        if tn:
                            written.add(tn)
        self._walk_decl(body, ns, tid)

    def emit_calls(self) -> None:
        for m in self.methods:
            body = _field(m["_node"], "body")
            if body is not None:
                self._vars = self._variables(m["_node"])
                prefer = ["::".join(m["_ns"][:i]) for i in range(len(m["_ns"]), -1, -1)]
                for name, init in self._inits:
                    if name not in self._vars:
                        t = self._expr_type(init, m["owner"], prefer)
                        if t:
                            self._vars[name] = {t}
                self._calls_in(body, m["id"], m["owner"], m["_ns"])

    def _variables(self, fn: Any) -> Dict[str, Set[str]]:
        """name -> written types of the parameters and local variables of a function (2026-12-03)."""
        out: Dict[str, Set[str]] = {}
        self._bound = set()
        self._params = set()   # accuracy overhaul (2026-12-11): parameters of the function and of its lambdas
        _locals: Set[str] = set()
        self._inits: List[Tuple[str, Any]] = []
        fd = _function_declarator(fn)
        params = _field(fd, "parameters") if fd is not None else None
        for p in _named(params) if params is not None else ():
            if p.kind() in ("parameter_declaration", "optional_parameter_declaration"):
                tn = _cpp_type_name(_field(p, "type"), self.src)
                dcl = _field(p, "declarator")
                vn = _cpp_declared_name(dcl, self.src) or _cpp_function_pointer_name(dcl, self.src)
                if vn:
                    self._bound.add(vn)
                    self._params.add(vn)
                if tn and vn:
                    out.setdefault(vn, set()).add(tn)
        stack = [_field(fn, "body")] if _field(fn, "body") is not None else []
        while stack:
            x = stack.pop()
            if x.kind() == "declaration":
                tn = _cpp_type_name(_field(x, "type"), self.src)
                for dcl in _cpp_declarators(x):
                    vn = _cpp_declared_name(dcl, self.src) or _cpp_function_pointer_name(dcl, self.src)
                    if vn:
                        self._bound.add(vn)
                        _locals.add(vn)
                    if vn and tn:
                        out.setdefault(vn, set()).add(tn)
                    elif vn and dcl.kind() == "init_declarator" and _field(x, "type") is not None \
                            and _field(x, "type").kind() == "placeholder_type_specifier":
                        self._inits.append((vn, _field(dcl, "value")))     # `auto x = <call>`
            elif x.kind() == "for_range_loop":
                # 2026-12-03 (review): `for (auto& cb : callbacks_) cb();` binds `cb`
                vn = _cpp_declared_name(_field(x, "declarator"), self.src)
                if vn:
                    self._bound.add(vn)
                    _locals.add(vn)
            elif x.kind() == "lambda_expression":
                # the names a lambda binds are bound for the calls inside it, which belong to this function
                inner = list(_kids(x))
                while inner:
                    y = inner.pop()
                    if y.kind() in ("parameter_declaration", "optional_parameter_declaration", "declaration"):
                        for dcl in _cpp_declarators(y):
                            vn = _cpp_declared_name(dcl, self.src) or _cpp_function_pointer_name(dcl, self.src)
                            if vn:
                                self._bound.add(vn)
                                (_locals if y.kind() == "declaration" else self._params).add(vn)
                    elif y.kind() == "for_range_loop":
                        vn = _cpp_declared_name(_field(y, "declarator"), self.src)
                        if vn:
                            self._bound.add(vn)
                            _locals.add(vn)
                    inner.extend(_kids(y))
                continue
            elif x.kind() in ("class_specifier", "struct_specifier"):
                continue
            stack.extend(_kids(x))
        self._params -= _locals   # a name the body also declares may hold anything: not claimed
        return out

    def _expr_type(self, e: Optional[Any], owner: Optional[str], prefer: List[str], depth: int = 0) -> Optional[str]:
        """The written type of an expression (2026-12-03): a typed variable or field, `this->x`, `new T`, `T(..)`, or a
        call whose callee's declared return type is known (`v->current()`, `Lookup(k)`, `A::Make()`); else None."""
        if e is None or depth > 6:
            return None
        k = e.kind()
        if k == "identifier":
            got = self._vars.get(_text(self.src, e)) or self._field_types(owner, _text(self.src, e))
            return next(iter(got)) if len(got) == 1 else None
        if k == "parenthesized_expression":
            return self._expr_type(next(iter(_named(e)), None), owner, prefer, depth + 1)
        if k == "pointer_expression":   # *p / &x: the same class
            return self._expr_type(_field(e, "argument"), owner, prefer, depth + 1)
        if k == "new_expression":
            return _cpp_type_name(_field(e, "type"), self.src)
        if k == "field_expression":
            arg, fld = _field(e, "argument"), _field(e, "field")
            if arg is not None and fld is not None and _text(self.src, arg) == "this":
                got = self._field_types(owner, _text(self.src, fld))
                return next(iter(got)) if len(got) == 1 else None
            return None
        if k != "call_expression":
            return None
        f = _field(e, "function")
        if f is None:
            return None
        if f.kind() == "identifier":
            name = _text(self.src, f)
            if name not in self.d.functions and self.d.resolve_type(name, prefer):
                return name
            if owner and self.d.lineage_declares(owner, name):
                return self.d.returns_of(owner, name)
            return self.d.function_returns(name) if len(self.d.functions.get(name, ())) == 1 else None
        if f.kind() == "qualified_identifier":
            scope, _, name = _text(self.src, f).rpartition("::")
            tid = self.d.resolve_type(scope, prefer) if scope else None
            if tid:
                return self.d.returns_of(tid, name)
            return self.d.function_returns(name) if len(self.d.functions.get(name, ())) == 1 else None
        if f.kind() == "field_expression":
            arg, fld = _field(f, "argument"), _field(f, "field")
            if arg is None or fld is None:
                return None
            rt = "this" if _text(self.src, arg) == "this" else self._expr_type(arg, owner, prefer, depth + 1)
            tid = owner if rt == "this" else (self.d.resolve_type(rt, prefer) if rt else None)
            return self.d.returns_of(tid, _text(self.src, fld)) if tid else None
        return None

    def _field_types(self, owner: Optional[str], name: str) -> Set[str]:
        for t in self.d.lineage(owner) if owner else []:
            got = self.d.field_types(t, name)
            if got:
                return got
        return set()

    def _calls_in(self, n: Any, caller: str, owner: Optional[str], ns: List[str]) -> None:
        stack = [n]
        prefer = ["::".join(ns[:i]) for i in range(len(ns), -1, -1)]
        while stack:
            x = stack.pop()
            k = x.kind()
            if k == "call_expression":
                n0 = len(self.calls)
                self._call(x, caller, owner, prefer)
                if len(self.calls) > n0:
                    # where the callee's name is written, for the clang pass (clang_refine.py)
                    col = _callee_col(_field(x, "function"))
                    for row in self.calls[n0:]:
                        row["col"] = col
            elif k == "new_expression":
                t = _field(x, "type")
                if t is not None:
                    tn = _text(self.src, t).split("<", 1)[0]
                    tid = self.d.resolve_type(tn, prefer)
                    self.calls.append({"caller": caller, "name": tn.rsplit("::", 1)[-1], "line": _line(x),
                                       "receiver": f"new {tn}", "receiver_kind": "new", "receiver_type": tid or tn,
                                       "candidates": []})
                    if tid:
                        self.refs.append({"id": tid, "line": _line(x)})
            stack.extend(reversed(_kids(x)))

    def _call(self, x: Any, caller: str, owner: Optional[str], prefer: List[str]) -> None:
        f = _field(x, "function")
        if f is None:
            return
        line = _line(x)
        k = f.kind()
        if k == "identifier":
            name = _text(self.src, f)
            ctor = None if self.rel.endswith(".c") or name in self.d.functions else self.d.resolve_type(name, prefer)
            if name in self._bound:
                # 2026-12-03 (review): a parameter or local of the enclosing function has this name, so the call is on
                # that value (`void Run(std::function<void()> done) { done(); }`), not on a same-named member, type
                # or function. Its target is not known from the syntax.
                row = {"caller": caller, "name": name, "line": line, "receiver": None,
                       "receiver_kind": "function", "receiver_type": None, "candidates": []}
                if name in self._params:
                    row.update(hint="dynamic", dynamic_kind="parameter")  # whatever the caller passed runs (2026-12-11)
                self.calls.append(row)
            elif ctor:
                # 2026-12-03: `Slice(key)`: a repository type's name called like a function constructs it (as `new`)
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": name,
                                   "receiver_kind": "new", "receiver_type": ctor, "candidates": []})
                self.refs.append({"id": ctor, "line": line})
            elif owner and (name in self.d.members.get(owner, ()) or self.d.inherited_candidate(owner, name)):
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": None,
                                   "receiver_kind": "this", "receiver_type": None, "candidates": []})
            else:
                every = sorted(self.d.functions.get(name, ()))
                local = [fid for fid in every if fid.endswith(f"@{self.rel}")]
                in_scope = local or [fid for fid in every if fid in {"::".join([p, name]) if p else name for p in prefer}]
                # the functions of that name in an enclosing namespace, else the repository's only one of that name
                cands = in_scope or (every if len(every) == 1 else [])
                hint = None
                if not cands and len(every) > 1:
                    # accuracy overhaul (C / C++, 2026-12-11): a function defined in several source files -- one per
                    # platform (libuv's uv_close in src/unix/core.c, src/win/handle.c, src/rtos/freertos.c). The `static`
                    # ones are their file's own and never reachable from here. The definition nearest the caller by
                    # directory (src/unix/stream.c -> src/unix/core.c) is the likely one: an edge at lower confidence; a
                    # caller no nearer to one than the others (src/uv-common.c, test/) gets them all as possible callees.
                    extern = [fid for fid in every if fid not in self.d.static_functions]
                    if len(extern) > 1:
                        pick = _nearest_variant(extern, self.rel)
                        cands, hint = ([pick], "platform_variant") if pick else (extern, "platform_variants")
                    elif len(extern) == 1:
                        cands = extern  # the others are `static`: this is the one other files can link to
                if not cands and name in self.d.macros and name not in self._bound:
                    # a function-like `#define` of the repository: no function to point at; `repository_macro_calls`
                    # when its body itself calls functions (2026-12-12: the part of the macro a reader cannot see from here)
                    hint = "repository_macro_calls" if name in self.d.macro_calls else "repository_macro"
                row = {"caller": caller, "name": name, "line": line, "receiver": None,
                       "receiver_kind": "function", "receiver_type": None, "candidates": cands}
                if hint:
                    row["hint"] = hint
                if not cands and name not in self._bound and name not in self.d.fields.get(owner or "", {}) \
                        and not self.d.declared_anywhere(name):
                    # 2026-12-03: no function, type, member or macro of the repository has this name (libc's fprintf,
                    # a test framework's ASSERT_EQ, a system macro): the call can only reach code outside it
                    row["external"] = name
                self.calls.append(row)
        elif k == "qualified_identifier":
            t = _text(self.src, f)
            scope, _, name = t.rpartition("::")
            tid = self.d.resolve_type(scope, prefer) if scope else None
            if tid:
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": scope,
                                   "receiver_kind": "class", "receiver_type": tid, "candidates": []})
            else:
                row = {"caller": caller, "name": name, "line": line, "receiver": scope or None,
                       "receiver_kind": "function", "receiver_type": None,
                       "candidates": [t] if t in self.d.all_function_ids() else []}
                if not row["candidates"] and not self.d.declared_anywhere(name):
                    row["external"] = t      # 2026-12-03: `std::snprintf(..)`, as for an unqualified name
                self.calls.append(row)
        elif k == "field_expression":
            arg = _field(f, "argument")
            fld = _field(f, "field")
            if fld is None:
                return
            name = _text(self.src, fld)
            line = _line(fld)   # 2026-12-03: a chain over several lines: the member's line, not the chain's first
            recv = _text(self.src, arg) if arg is not None else ""
            if recv == "this":
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": "this",
                                   "receiver_kind": "this", "receiver_type": None, "candidates": []})
                return
            # 2026-12-03: a parameter, local variable or field of the enclosing class with a declared type
            written: Set[str] = set()
            if arg is not None and arg.kind() == "identifier":
                written = self._vars.get(recv) or self._field_types(owner, recv)
            elif arg is not None:
                # 2026-12-03: `this->x_`, `v->current()->Ref()`, `Make().Run()`: the receiver expression's type
                t = self._expr_type(arg, owner, prefer)
                written = {t} if t else set()
            rtype = self.d.receiver_of(written, prefer) if written else None
            if rtype:
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": "typed", "receiver_type": rtype, "candidates": []})
            else:
                rk = "variable" if arg is not None and arg.kind() == "identifier" else "expression"
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": rk, "receiver_type": None, "candidates": []})

    def facts(self, files: Set[str]) -> Dict[str, Any]:
        imports = []
        here = Path(self.rel).parent
        for inc, line in self.includes:
            target = (here / inc).as_posix()
            target = str(Path(target)).replace("\\", "/")
            norm = _normpath(target)
            hit = norm if norm in files else self.d.suffix_hit(inc, files)
            imports.append({"name": inc, "alias": None, "kind": "include", "line": line, "target": None,
                            "file": hit})
        types = []
        for t in self.types:
            bases = []
            for b in t["_bases"]:
                bid = self.d.resolve_type(b, ["::".join(t["_ns"][:i]) for i in range(len(t["_ns"]), -1, -1)])
                bases.append({"name": b, "id": bid, "relation": "extends", "status": "RESOLVED" if bid else "EXTERNAL"})
            types.append({k: v for k, v in t.items() if not k.startswith("_")} | {"partial": False, "bases": bases,
                                                                                  "attributes": []})
        return {"parse_status": "recovered" if _has_error(self.root) else "ok", "error": None, "namespace": None,
                "imports": imports, "types": types,
                "methods": [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.methods]
                # 2026-12-03: a member declared in the class without a body anywhere in the repository (a pure virtual
                # or interface method, leveldb's Iterator::Next): the declaration a call through the type binds to
                + [m for m in self.declared if m["id"] not in self.d.defined],
                "calls": self.calls, "references": self.refs}


def _normpath(p: str) -> str:
    parts: List[str] = []
    for seg in p.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if parts:
                parts.pop()
            continue
        parts.append(seg)
    return "/".join(parts)


# ---------------------------------------------------------------------------------------------- Swift
_GENERIC_LISTS = {"template_parameter_list", "type_parameters", "associatedtype_declaration"}


_VALUE_SCOPES = ("translation_unit", "declaration_list", "linkage_specification", "preproc_ifdef", "preproc_if",
                 "preproc_else", "preproc_elif", "namespace_definition")


def _declared_values(root: Any, src: bytes, language: str, values: Set[str], aliases: Dict[str, Set[str]]) -> None:
    """Adds the file's value names and type aliases (see `_Decls.value_names`). One walk of the tree."""
    stack = [(root, None)]
    while stack:
        n, parent = stack.pop()
        k = n.kind()
        if language == "cpp":
            if k == "field_declaration" or (k == "declaration" and parent in _VALUE_SCOPES):
                for d in _cpp_declarators(n):
                    name = _cpp_declared_name(d, src) or _cpp_function_pointer_name(d, src)
                    if name:
                        values.add(name)
            elif k == "type_definition":
                kids = _named(n)
                spec = _field(n, "type")
                if len(kids) >= 2 and kids[-1].kind() == "type_identifier" \
                        and not (spec is not None and _field(spec, "body") is not None):
                    target = _cpp_type_name(spec, src)
                    if target:
                        aliases.setdefault(_text(src, kids[-1]), set()).add(target)
            elif k == "alias_declaration":
                name, tdesc = _field(n, "name"), _field(n, "type")
                target = _cpp_type_name(_field(tdesc, "type") if tdesc is not None else None, src)
                if name is not None and target:
                    aliases.setdefault(_text(src, name), set()).add(target)
            if k in ("compound_statement", "parameter_list", "argument_list"):
                continue        # locals and parameters are the function's own (`_bound`)
        elif language == "swift":
            if k == "property_declaration":
                for pat in _named(n):
                    if pat.kind() == "pattern":
                        ident = _first(pat, "simple_identifier")
                        if ident is not None:
                            values.add(_text(src, ident))
            elif k == "typealias_declaration":
                kids = _named(n)
                name = next((c for c in kids if c.kind() == "type_identifier"), None)
                target = next((c for c in kids if c.kind() == "user_type"), None)
                if name is not None and target is not None:
                    aliases.setdefault(_text(src, name), set()).add(_text(src, target).split("<", 1)[0].strip())
        else:
            if k in ("val_definition", "var_definition", "val_declaration", "var_declaration"):
                ident = _field(n, "pattern") or _first(n, "identifier")
                if ident is not None and ident.kind() == "identifier":
                    values.add(_text(src, ident))
            elif k == "type_definition":
                kids = [c for c in _named(n) if c.kind() == "type_identifier"]
                if len(kids) == 2:
                    aliases.setdefault(_text(src, kids[0]), set()).add(_text(src, kids[1]))
        for c in _kids(n):
            stack.append((c, k))


def _review_rows(calls: List[Dict[str, Any]], d: "_Decls", sep: str) -> None:
    """2026-12-03 (review), after a file's calls are emitted:
    - a call whose receiver has no known type and whose name is a field / variable of the repository and no method
      (`self->ops->read(x)`, the C function-table idiom) is a call through that value: `dynamic`, so the builder
      does not report it as a name the repository declares nowhere;
    - a receiver typed by a name that is no repository type but that the repository extends (Swift
      `extension URLRequest { func asCurl() }`) reaches that extension's member when it declares the name."""
    members = d._member_names if d._member_names is not None else {m for ms in d.members.values() for m in ms}
    for row in calls:
        if row.get("external") or row.get("candidates") or row.get("target"):
            continue
        kind, name, rt = row.get("receiver_kind"), row.get("name"), row.get("receiver_type")
        if kind == "expression" and name in d.value_names and name not in members:
            row["hint"] = "dynamic"
            row["dynamic_kind"] = "field"  # a member holding a function value (`self->ops->read(x)`)
        elif kind in ("typed", "class") and rt and not d.type_ids(rt) and name in d.members.get(rt, ()):
            row["target"] = f"{rt}{sep}{name}"


def _generic_names(root: Any, src: bytes) -> Set[str]:
    """Names declared as template / type parameters in a file: C++ `template <typename T>`, Swift `<T: P>` and
    `associatedtype Value`, Scala `[A, B]`."""
    out: Set[str] = set()
    stack = [root]
    while stack:
        n = stack.pop()
        if n.kind() in _GENERIC_LISTS:
            for c in [n] + _named(n):
                for x in [c] + _named(c):
                    if x.kind() in ("type_identifier", "identifier") and x is not n:
                        out.add(_text(src, x))
            continue
        stack.extend(_kids(n))
    return out


def _swift_type_name(t: Optional[Any], src: bytes) -> Optional[str]:
    """The type a Swift type annotation names (2026-12-03): `Foo`, `Foo?`, `Foo!`, `any Foo`, `some Foo`, `Outer.Foo`,
    `Foo<T>` -> Foo; None for arrays, dictionaries, tuples and function types."""
    while t is not None and t.kind() in ("type_annotation", "optional_type", "implicitly_unwrapped_type",
                                         "existential_type", "opaque_type"):
        t = next((c for c in _named(t) if c.kind() in ("user_type", "optional_type", "existential_type", "opaque_type",
                                                       "implicitly_unwrapped_type")), None)
    if t is None or t.kind() != "user_type":
        return None
    return _text(src, t).split("<", 1)[0].strip() or None


def _swift_initialized_type(v: Optional[Any], src: bytes) -> Optional[str]:
    """`Foo(..)` / `Foo<T>(..)` as a value: the type it constructs (a capitalized callee is an initializer)."""
    if v is None or v.kind() != "call_expression" or not v.child_count():
        return None
    f = v.child(0)
    if f.kind() == "simple_identifier":
        name = _text(src, f)
        return name if name[:1].isupper() else None
    return None


_SWIFT_TYPE_KINDS = ("user_type", "optional_type", "implicitly_unwrapped_type", "existential_type", "opaque_type",
                     "array_type", "dictionary_type", "tuple_type", "function_type")


def _swift_parameters(fn: Any, src: bytes) -> List[Tuple[str, bool]]:
    """(argument label, has a default value) of each parameter of a Swift function or initializer: `_ x: T` has no
    label (`_`), `x: T` the label x, `at x: T` the label at."""
    kids = _kids(fn)
    out: List[Tuple[str, bool]] = []
    for i, k in enumerate(kids):
        if k.kind() != "parameter":
            continue
        names = [c for c in _named(k) if c.kind() == "simple_identifier"]
        if not names:
            continue
        default = i + 1 < len(kids) and _text(src, kids[i + 1]) == "="
        out.append((_text(src, names[0]), default))
    return out


def _swift_call_labels(call: Any, src: bytes) -> Tuple[List[str], bool]:
    """(the argument labels of a call, `_` for an unlabelled argument; whether a trailing closure follows)."""
    suffix = _first(call, "call_suffix")
    if suffix is None:
        return [], False
    args = _first(suffix, "value_arguments")
    labels = []
    for a in _named(args) if args is not None else ():
        if a.kind() == "value_argument":
            lab = _first(a, "value_argument_label")
            labels.append(_text(src, lab).strip() if lab is not None else "_")
    return labels, _first(suffix, "lambda_literal") is not None


def _swift_labels_fit(params: List[Tuple[str, bool]], labels: List[str], trailing: bool) -> bool:
    """Whether a call with these labels can bind to a function with these parameters: each argument matches the
    next parameter of its label in order; a parameter the call skips must have a default, or be filled by
    the trailing closure(s) at the end."""
    i = 0
    for j, (label, default) in enumerate(params):
        if i < len(labels) and labels[i] == label:
            i += 1
        elif default or (trailing and i == len(labels)):
            continue
        else:
            return False
    return i == len(labels)


def _swift_value(prop: Any) -> Optional[Any]:
    """The initializer expression of a `let` / `var` declaration."""
    vals = [c for c in _named(prop) if c.kind() not in ("value_binding_pattern", "pattern", "type_annotation", "modifiers",
                                                         "attribute", "comment", "computed_property", "willset_didset_block")]
    return vals[-1] if vals else None


def _swift_binding(prop: Any, src: bytes) -> Tuple[Optional[str], Optional[str]]:
    """(name, written type) of a `let` / `var` declaration with one simple name."""
    pat = _first(prop, "pattern")
    ident = _first(pat, "simple_identifier") if pat is not None else None
    if ident is None or len(_named(pat)) != 1:
        return None, None
    ident_text = _text(src, ident).strip("`")
    written = _swift_type_name(_first(prop, "type_annotation"), src)
    if written is None:
        written = _swift_initialized_type(next((c for c in _named(prop) if c.kind() == "call_expression"), None), src)
    return ident_text, written


_SWIFT_TYPE_WORDS = {"class": "class", "struct": "struct", "enum": "enum", "actor": "class", "extension": "extension"}


class _SwiftFile:
    def __init__(self, rel: str, src: bytes, root: Any, decls: _Decls) -> None:
        self.rel, self.src, self.root, self.d = rel, src, root, decls
        self.types: List[Dict[str, Any]] = []
        self.methods: List[Dict[str, Any]] = []
        self.calls: List[Dict[str, Any]] = []
        self.refs: List[Dict[str, Any]] = []
        self.imports: List[Dict[str, Any]] = []
        self._vars: Dict[str, Set[str]] = {}
        self._bound: Set[str] = set()
        self._params: Set[str] = set()

    def declare(self) -> None:
        for c in _kids(self.root):
            k = c.kind()
            if k == "import_declaration":
                ident = _first(c, "identifier")
                if ident is not None:
                    self.imports.append({"name": _text(self.src, ident), "alias": None, "kind": "import",
                                         "line": _line(c), "target": None})
            elif k in ("class_declaration", "protocol_declaration"):
                self._type(c, None)
            elif k == "function_declaration":
                self._func(c, None)
            elif k == "property_declaration":
                # 2026-12-03: a top-level `let AF = Session.default`, typed by its annotation or (pass 2) its initializer
                name, written = _swift_binding(c, self.src)
                if name and written:
                    self.d.globals.setdefault(name, set()).add(written)
                elif name and _swift_value(c) is not None:
                    self.d.global_exprs[name] = (self, _swift_value(c))

    def _type(self, c: Any, outer: Optional[str]) -> None:
        word = next((_text(self.src, x) for x in _kids(c) if not x.is_named()
                     and _text(self.src, x) in _SWIFT_TYPE_WORDS), "class")
        if c.kind() == "protocol_declaration":
            word = "protocol"
        name_node = _first(c, "type_identifier", "user_type")
        if name_node is None:
            return
        simple = _text(self.src, name_node).split("<", 1)[0].strip()
        tid = f"{outer}.{simple}" if outer else simple
        conformances = [_text(self.src, s).split("<", 1)[0].strip() for s in _kids(c) if s.kind() == "inheritance_specifier"]
        prev = self.d.bases.get(tid if word != "extension" else (self.d.resolve_type(simple) or simple), ([], []))[0]
        if word == "extension":
            tid = self.d.resolve_type(simple) or simple
            self.d.bases[tid] = (prev + [b for b in conformances if b not in prev], [])
        else:
            self.d.bases[tid] = (prev + [b for b in conformances if b not in prev], [outer] if outer else [])
            bases = conformances
            self.types.append({"id": tid, "name": simple, "kind": "interface" if word == "protocol" else
                               _SWIFT_TYPE_WORDS.get(word, "class"), "line": _line(c), "end_line": _end(c),
                               "_bases": bases})
            self.d.types.setdefault(simple, set()).add(tid)
        self.d.members.setdefault(tid, set())
        body = _first(c, "class_body", "protocol_body", "enum_class_body")
        for m in _kids(body) if body is not None else ():
            if m.kind() in ("function_declaration", "init_declaration", "protocol_function_declaration"):
                self._func(m, tid)
            elif m.kind() in ("class_declaration", "protocol_declaration"):
                self._type(m, tid)
            elif m.kind() in ("property_declaration", "protocol_property_declaration"):
                fname, written = _swift_binding(m, self.src)
                if fname and written:
                    self.d.fields.setdefault(tid, {}).setdefault(fname, set()).add(written)

    def _func(self, c: Any, owner: Optional[str]) -> None:
        if c.kind() == "init_declaration":
            name, kind = "init", "constructor"
        else:
            nn = _first(c, "simple_identifier")
            if nn is None:
                return
            name, kind = _text(self.src, nn), ("method" if owner else "function")
        mods = _first(c, "modifiers")
        static = mods is not None and any(w in _text(self.src, mods).split() for w in ("static", "class"))
        mid = f"{owner}.{name}" if owner else name
        self.d.labels.setdefault((owner or "", name), []).append(_swift_parameters(c, self.src))
        body = _first(c, "function_body")
        ret = next((x for x in _named(c) if x.kind() in _SWIFT_TYPE_KINDS
                    and (body is None or x.start_byte() < body.start_byte())), None) if kind != "constructor" else None
        rt = _swift_type_name(ret, self.src)
        tps = _first(c, "type_parameters")
        own_generics = {_text(self.src, x) for tp in (_named(tps) if tps is not None else ()) for x in _named(tp)
                        if x.kind() == "type_identifier"}
        if rt and rt in own_generics:
            params = [x for x in _named(c) if x.kind() == "parameter"]
            hits = [i for i, x in enumerate(params)
                    if _swift_type_name(next((y for y in _named(x) if y.kind() != "simple_identifier"), None), self.src) == rt]
            if len(hits) == 1:
                self.d.passthrough[(owner or "", name)] = hits[0]
            rt = None
        if owner:
            self.d.members.setdefault(owner, set()).add(name)
            if rt:
                self.d.returns.setdefault((owner, name), set()).add(rt)
        else:
            self.d.functions.setdefault(name, set()).add(mid)
            if rt:
                self.d.func_returns.setdefault(name, set()).add(rt)
        self.methods.append({"id": mid, "name": name, "owner": owner, "kind": kind, "line": _line(c),
                             "end_line": _end(c), "static": bool(static), "visibility": None, "attributes": [],
                             "_node": c})

    def _variables(self, fn: Any) -> Dict[str, Set[str]]:
        """name -> written types of a function's parameters and `let` / `var` declarations (2026-12-03)."""
        out: Dict[str, Set[str]] = {}
        self._bound = set()
        self._params = set()   # accuracy overhaul (2026-12-11): parameters of the function and of its closures
        _locals: Set[str] = set()
        self._inits: List[Tuple[str, Any]] = []
        for p in _kids(fn):
            if p.kind() == "parameter":
                names = [c for c in _named(p) if c.kind() == "simple_identifier"]
                if names:
                    self._bound.add(_text(self.src, names[-1]))
                    self._params.add(_text(self.src, names[-1]))
                written = _swift_type_name(next((c for c in _named(p) if c.kind() != "simple_identifier"), None), self.src)
                if names and written:
                    out.setdefault(_text(self.src, names[-1]), set()).add(written)
        stack = [_first(fn, "function_body")] if _first(fn, "function_body") is not None else []
        while stack:
            x = stack.pop()
            if x.kind() == "property_declaration":
                name, written = _swift_binding(x, self.src)
                if name and written:
                    out.setdefault(name, set()).add(written)
                elif name and _swift_value(x) is not None:
                    self._inits.append((name, _swift_value(x)))
            if x.kind() in ("pattern", "lambda_parameter", "function_declaration"):
                # every name the function binds (closure parameters, `if let`, nested functions): a call to one of them
                # is a call to a local closure, never to code outside the repository
                for ident in ([x] if x.kind() == "simple_identifier" else _named(x)):
                    if ident.kind() == "simple_identifier":
                        self._bound.add(_text(self.src, ident))
                        (self._params if x.kind() == "lambda_parameter" else _locals).add(_text(self.src, ident))
            if x.kind() in ("lambda_literal", "class_declaration", "function_declaration"):
                if x.kind() == "lambda_literal":
                    stack.extend(_kids(x))      # its parameters and lets bind names, but type nothing outside it
                continue
            stack.extend(_kids(x))
        self._params -= _locals   # a name the body also binds (`if let`, a nested function) may be known code: not claimed
        return out

    def emit_calls(self) -> None:
        for m in self.methods:
            body = _first(m["_node"], "function_body")
            if body is None:
                continue
            self._vars = self._variables(m["_node"])
            for name, init in self._inits:
                # 2026-12-03: `let r = session.request(..)`: typed by the callee's declared return type
                if name not in self._vars:
                    t = self._expr_type(init, m["owner"])
                    if t:
                        self._vars[name] = {t}
            stack = [body]
            while stack:
                x = stack.pop()
                if x.kind() == "call_expression":
                    self._call(x, m["id"], m["owner"])
                stack.extend(reversed(_kids(x)))

    def _field_types(self, owner: Optional[str], name: str) -> Set[str]:
        for t in self.d.lineage(owner) if owner else []:
            got = self.d.field_types(t, name)
            if got:
                return got
        return set()

    def _labels_fit(self, tid: Optional[str], name: str, call: Any) -> bool:
        """Whether the call's argument labels fit an overload of `name` at the first level of tid's lineage that
        declares it (2026-12-03): `.receive(on:)` is Combine's operator, not a repository type's
        `receive(subscriber:)`. True when nothing is known (no such declaration with parameters recorded)."""
        labels, trailing = _swift_call_labels(call, self.src)
        for t in self.d.lineage(tid) if tid else []:
            if name in self.d.members.get(t, ()):
                overloads = self.d.labels.get((t, name))
                if not overloads:
                    return True
                return any(_swift_labels_fit(ps, labels, trailing) for ps in overloads)
        return True

    def _is_type_name(self, n: Any) -> Optional[str]:
        """A capitalized identifier that names a repository type and no variable in scope."""
        if n.kind() != "simple_identifier":
            return None
        t = _text(self.src, n)
        if not t[:1].isupper() or t in self._vars or t in self._bound:
            return None
        return self.d.resolve_type(t)

    def _expr_type(self, e: Optional[Any], owner: Optional[str], depth: int = 0) -> Optional[str]:
        """The type of a Swift expression from declarations (2026-12-03): a typed variable, stored or static property,
        global, `T(..)`, or a call whose callee's declared return type is known (`-> Self` is the receiver's type)."""
        if e is None or depth > 8:
            return None
        k = e.kind()
        if k == "self_expression":
            return owner
        if k == "simple_identifier":
            n = _text(self.src, e).strip("`")
            if n == "self":
                return owner
            got = self._vars.get(n) or self._field_types(owner, n) or (set() if n in self._bound else self.d.global_types(n))
            return next(iter(got)) if len(got) == 1 else None
        if k in ("parenthesized_expression", "postfix_expression", "try_expression", "await_expression"):
            inner = next((c for c in _named(e) if c.kind() not in ("try", "await")), None)
            return self._expr_type(inner, owner, depth + 1)
        if k == "navigation_expression":
            parts = _named(e)
            if len(parts) < 2:
                return None
            target, name = parts[0], _text(self.src, parts[-1]).lstrip(".").strip().strip("`")
            tid = self._is_type_name(target)
            if not tid:
                rt = self._expr_type(target, owner, depth + 1)
                tid = self.d.resolve_type(rt, [owner] if owner else []) if rt else None
            got = self._field_types(tid, name) if tid else set()
            return next(iter(got)) if len(got) == 1 else None
        if k != "call_expression" or not e.child_count():
            return None
        f = e.child(0)
        if f.kind() == "simple_identifier":
            name = _text(self.src, f)
            ctor = self._is_type_name(f)
            if ctor:
                return ctor
            if owner and self.d.lineage_declares(owner, name):
                r = self.d.returns_of(owner, name)
                return owner if r == "Self" else r
            if len(self.d.functions.get(name, ())) == 1 and ("", name) in self.d.passthrough:
                # `stored(Session())`: a generic function that returns its argument's type
                args = _first(_first(e, "call_suffix") or e, "value_arguments")
                vals = [a for a in _named(args) if a.kind() == "value_argument"] if args is not None else []
                i = self.d.passthrough[("", name)]
                if i < len(vals) and _named(vals[i]):
                    return self._expr_type(_named(vals[i])[-1], owner, depth + 1)
                return None
            return self.d.function_returns(name) if len(self.d.functions.get(name, ())) == 1 else None
        if f.kind() == "navigation_expression":
            parts = _named(f)
            if len(parts) < 2:
                return None
            target, name = parts[0], _text(self.src, parts[-1]).lstrip(".").strip().strip("`")
            tid = self._is_type_name(target)
            if not tid:
                rt = self._expr_type(target, owner, depth + 1)
                tid = self.d.resolve_type(rt, [owner] if owner else []) if rt else None
            if not tid:
                return None
            if name == "init":
                return tid
            r = self.d.returns_of(tid, name)
            return tid if r == "Self" else r
        return None

    def _call(self, x: Any, caller: str, owner: Optional[str]) -> None:
        f = x.child(0) if x.child_count() else None
        if f is None:
            return
        line = _line(x)
        if f.kind() == "simple_identifier":
            name = _text(self.src, f)
            tid = self.d.resolve_type(name) if name[:1].isupper() else None
            if name in self._bound:
                # 2026-12-03 (review): a parameter or local of the enclosing function has this name, so the call is on
                # that value (`func load(completion: () -> Void) { completion() }`), not on a same-named member, type
                # or function. Its target is not known from the syntax.
                row = {"caller": caller, "name": name, "line": line, "receiver": None,
                       "receiver_kind": "function", "receiver_type": None, "candidates": []}
                if name in self._params:
                    row.update(hint="dynamic", dynamic_kind="parameter")  # whatever the caller passed runs (2026-12-11)
                self.calls.append(row)
            elif tid and not self._labels_fit(tid, "init", x):
                self.calls.append({"caller": caller, "name": "init", "line": line, "receiver": name,
                                   "receiver_kind": "expression", "receiver_type": None, "candidates": []})
            elif tid:
                self.calls.append({"caller": caller, "name": "init", "line": line, "receiver": name,
                                   "receiver_kind": "new", "receiver_type": tid, "candidates": []})
                self.refs.append({"id": tid, "line": line})
            elif owner and (name in self.d.members.get(owner, ()) or self.d.inherited_candidate(owner, name)) \
                    and not self._labels_fit(owner, name, x):
                # the labels fit no overload the type declares: not that method (a closure property, a global, ..)
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": None,
                                   "receiver_kind": "expression", "receiver_type": None, "candidates": []})
            elif owner and (name in self.d.members.get(owner, ()) or self.d.inherited_candidate(owner, name)):
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": None,
                                   "receiver_kind": "self", "receiver_type": None, "candidates": []})
            else:
                fids = sorted(self.d.functions.get(name, ()))
                row = {"caller": caller, "name": name, "line": line, "receiver": None,
                       "receiver_kind": "function", "receiver_type": None, "candidates": fids}
                if not fids and name not in self._bound and not self.d.declared_anywhere(name):
                    row["external"] = name      # 2026-12-03: `print(..)`, `min(..)`: declared nowhere in the repository
                self.calls.append(row)
        elif f.kind() == "navigation_expression":
            parts = _named(f)
            if len(parts) < 2:
                return
            target, suffix = parts[0], parts[-1]
            name = _text(self.src, suffix).lstrip(".").strip()
            recv = _text(self.src, target)
            line = _line(suffix)   # 2026-12-03: `session\n .request(..)\n .validate()`: the member's own line
            if recv == "self":
                fit = self._labels_fit(owner, name, x)
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": "self",
                                   "receiver_kind": "self" if fit else "expression", "receiver_type": None,
                                   "candidates": []})
                return
            if recv == "super":
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": "super",
                                   "receiver_kind": "parent", "receiver_type": None, "candidates": []})
                return
            local = recv in self._vars or recv in self._bound or bool(self._field_types(owner, recv))
            tid = self.d.resolve_type(recv) if recv[:1].isupper() and recv.isidentifier() and not local else None
            written: Set[str] = set()
            if not tid:
                # 2026-12-03: a variable, property, global, `self.x`, or a call / property chain typed by declarations
                t = self._expr_type(target, owner)
                written = {t} if t else set()
            rtype = self.d.receiver_of(written, [owner] if owner else []) if written and not tid else None
            if (tid and not self._labels_fit(tid, name, x)) or (rtype and not self._labels_fit(rtype, name, x)):
                # 2026-12-03: the argument labels fit no overload the type declares (`.receive(on:)` on a Publisher)
                tid = rtype = None
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": "expression", "receiver_type": None, "candidates": []})
                return
            if tid:
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv,
                                   "receiver_kind": "class", "receiver_type": tid, "candidates": []})
            elif rtype:
                # 2026-12-03: a parameter, `let` / `var` or stored property with a written or initialized type
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": "typed", "receiver_type": rtype, "candidates": []})
            else:
                rk = "variable" if target.kind() == "simple_identifier" else "expression"
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": rk, "receiver_type": None, "candidates": []})

    def facts(self, files: Set[str]) -> Dict[str, Any]:
        types = []
        for t in self.types:
            bases = []
            for b in t["_bases"]:
                bid = self.d.resolve_type(b)
                bases.append({"name": b, "id": bid, "relation": "extends", "status": "RESOLVED" if bid else "EXTERNAL"})
            types.append({k: v for k, v in t.items() if not k.startswith("_")} | {"partial": False, "bases": bases,
                                                                                  "attributes": []})
        return {"parse_status": "recovered" if _has_error(self.root) else "ok", "error": None, "namespace": None,
                "imports": self.imports, "types": types,
                "methods": [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.methods],
                "calls": self.calls, "references": self.refs}


# ---------------------------------------------------------------------------------------------- Scala
_SCALA_TYPE_NODES = ("type_identifier", "generic_type", "stable_type_identifier")


def _scala_type_name(t: Optional[Any], src: bytes) -> Optional[str]:
    """The class a Scala type names (2026-12-03): `Foo`, `a.b.Foo`, `Foo[T]` -> Foo; None for function, tuple and
    compound types."""
    if t is None:
        return None
    if t.kind() == "generic_type":
        t = _first(t, "type_identifier", "stable_type_identifier")
    if t is None or t.kind() not in ("type_identifier", "stable_type_identifier"):
        return None
    return _text(src, t)


def _scala_binding(d: Any, src: bytes) -> Tuple[Optional[str], Optional[str]]:
    """(name, written type) of a `val` / `var` / class parameter / parameter: `x: Foo`, `x = new Foo(..)`."""
    names = [c for c in _named(d) if c.kind() == "identifier"]
    if not names:
        return None, None
    written = _scala_type_name(next((c for c in _named(d) if c.kind() in _SCALA_TYPE_NODES), None), src)
    if written is None:
        inst = _first(d, "instance_expression")
        written = _scala_type_name(_first(inst, *_SCALA_TYPE_NODES), src) if inst is not None else None
    if written is None:
        gf = _first(d, "generic_function")
        fn = _first(gf, "identifier") if gf is not None else None
        written = _text(src, fn) if fn is not None and _text(src, fn)[:1].isupper() else None
    return _text(src, names[0]), written


def _scala_type_refs(n: Any) -> List[Any]:
    """The type identifiers of `A with B`, `A & B` (not their type arguments)."""
    if n.kind() in _SCALA_TYPE_NODES:
        return [n]
    if n.kind() in ("compound_type", "infix_type", "annotated_type"):
        return [r for c in _named(n) for r in _scala_type_refs(c)]
    return []


class _ScalaFile:
    def __init__(self, rel: str, src: bytes, root: Any, decls: _Decls) -> None:
        self.rel, self.src, self.root, self.d = rel, src, root, decls
        self.pkg = ""
        self.types: List[Dict[str, Any]] = []
        self.methods: List[Dict[str, Any]] = []
        self.calls: List[Dict[str, Any]] = []
        self.refs: List[Dict[str, Any]] = []
        self.imports: List[Dict[str, Any]] = []
        self.wildcards: List[str] = []                # `import a.b.X._` / `.*`: X's members are in scope
        self._vars: Dict[str, Set[str]] = {}
        self._bound: Set[str] = set()
        self._params: Set[str] = set()

    def declare(self) -> None:
        self._walk(self.root, None)

    def _walk(self, n: Any, owner: Optional[str]) -> None:
        for c in _kids(n):
            k = c.kind()
            if k == "package_clause":
                pid = _first(c, "package_identifier")
                if pid is not None:
                    self.pkg = ".".join(_text(self.src, i) for i in _named(pid))
                body = _first(c, "template_body")
                if body is not None:
                    self._walk(body, None)
            elif k == "import_declaration":
                path = ".".join(_text(self.src, i) for i in _named(c) if i.kind() == "identifier")
                if path:
                    self.imports.append({"name": path, "alias": None, "kind": "import", "line": _line(c),
                                         "_path": path})
                    if _first(c, "namespace_wildcard") is not None:
                        self.wildcards.append(path)
                    elif _first(c, "namespace_selectors") is None:
                        self.d.import_paths.setdefault(self.rel, []).append(path)
            elif k in ("class_definition", "object_definition", "trait_definition", "enum_definition"):
                name = _field(c, "name") or _first(c, "identifier")
                if name is None:
                    continue
                simple = _text(self.src, name)
                tid = f"{owner}.{simple}" if owner else (f"{self.pkg}.{simple}" if self.pkg else simple)
                ext = _first(c, "extends_clause")
                bases = [_text(self.src, b).split("[", 1)[0] for b in _named(ext)
                         if b.kind() in ("type_identifier", "generic_type", "stable_type_identifier")] \
                    if ext is not None else []
                body = _first(c, "template_body")
                # 2026-12-03: a self-type (`self: RepositoryService with AccountService =>`) puts those traits' members
                # in scope of the body, like mixed-in ones
                st = _first(body, "self_type") if body is not None else None
                uses = [_text(self.src, r).split("[", 1)[0] for x in (_named(st) if st is not None else ())
                        for r in _scala_type_refs(x)]
                if k != "object_definition" or not any(t["id"] == tid for t in self.types):
                    self.types.append({"id": tid, "name": simple,
                                       "kind": {"trait_definition": "trait", "enum_definition": "enum"}.get(k, "class"),
                                       "line": _line(c), "end_line": _end(c), "_bases": bases, "_uses": uses})
                    self.d.types.setdefault(simple, set()).add(tid)
                else:
                    t0 = next(t for t in self.types if t["id"] == tid)
                    t0["_bases"] = t0["_bases"] + [b for b in bases if b not in t0["_bases"]]
                prev = self.d.bases.get(tid, ([], []))[0]
                self.d.bases[tid] = (prev + [b for b in bases + uses if b not in prev], [self.pkg])
                self.d.members.setdefault(tid, set())
                cps = _first(c, "class_parameters")
                for cp in _named(cps) if cps is not None else ():
                    if cp.kind() == "class_parameter":
                        fname, written = _scala_binding(cp, self.src)
                        if fname:
                            self.d.fields.setdefault(tid, {}).setdefault(fname, set()).update([written] if written else [])
                for m in _named(body) if body is not None else ():
                    if m.kind() in ("val_definition", "var_definition", "val_declaration", "var_declaration"):
                        fname, written = _scala_binding(m, self.src)
                        if fname:
                            self.d.fields.setdefault(tid, {}).setdefault(fname, set()).update([written] if written else [])
                if body is not None:
                    for m in _kids(body):
                        if m.kind() in ("function_definition", "function_declaration"):
                            self._def(m, tid, static=k == "object_definition")
                    self._walk(body, tid)
            elif k in ("function_definition", "function_declaration") and owner is None:
                self._def(c, None, static=True)

    def _def(self, c: Any, owner: Optional[str], *, static: bool) -> None:
        nn = _field(c, "name") or _first(c, "identifier")
        if nn is None:
            return
        name = _text(self.src, nn)
        # 2026-12-03: the declared result type (`def repo(n: String): Repo`), the node after the parameters
        params = _first(c, "parameters")
        ret = None
        for x in _named(c):
            if params is not None and x.start_byte() <= params.start_byte():
                continue
            if x.kind() in _SCALA_TYPE_NODES:
                ret = x
            break
        rt = _scala_type_name(ret, self.src) if params is not None else None
        if owner:
            mid = f"{owner}.{name}"
            self.d.members.setdefault(owner, set()).add(name)
            if rt:
                self.d.returns.setdefault((owner, name), set()).add(rt)
        else:
            mid = f"{self.pkg}.{name}" if self.pkg else name
            self.d.functions.setdefault(name, set()).add(mid)
            if rt:
                self.d.func_returns.setdefault(name, set()).add(rt)
        if any(m["id"] == mid and m["line"] == _line(c) for m in self.methods):
            return
        self.methods.append({"id": mid, "name": name, "owner": owner, "kind": "method" if owner else "function",
                             "line": _line(c), "end_line": _end(c), "static": static, "visibility": None,
                             "attributes": [], "_node": c})

    def _scopes(self, owner: Optional[str]) -> List[str]:
        """The types whose members an unqualified name can denote: the lineage, then wildcard-imported objects'."""
        return (self.d.lineage(owner) if owner else []) + [t for i in self._imported_types() for t in self.d.lineage(i)]

    def _member_type(self, tid: Optional[str], name: str) -> Optional[str]:
        """`x.name` on a value of type tid: a field's written type, else a parameterless method's result type."""
        if not tid:
            return None
        for t in self.d.lineage(tid):
            got = self.d.field_types(t, name)
            if got:
                return next(iter(got)) if len(got) == 1 else None
            if name in self.d.members.get(t, ()):
                return self.d.returns_of(t, name)
        return None

    def _expr_type(self, e: Optional[Any], owner: Optional[str], depth: int = 0) -> Optional[str]:
        """The type of a Scala expression from declarations (2026-12-03): a typed variable, field, `new T`, `T(..)`,
        a call or parameterless member whose declared result type is known."""
        if e is None or depth > 8:
            return None
        k = e.kind()
        if k == "identifier":
            n = _text(self.src, e)
            if n == "this":
                return owner
            got = self._vars.get(n)
            if got:
                return next(iter(got)) if len(got) == 1 else None
            if n in self._bound:
                return None
            for t in self._scopes(owner):
                if self.d.field_types(t, n) or n in self.d.members.get(t, ()):
                    return self._member_type(t, n)
            return None
        if k in ("parenthesized_expression", "block") and _named(e):
            return self._expr_type(_named(e)[-1], owner, depth + 1)
        if k == "instance_expression":
            return _scala_type_name(_first(e, *_SCALA_TYPE_NODES), self.src)
        if k == "field_expression":
            parts = _named(e)
            if len(parts) < 2:
                return None
            target, name = parts[0], _text(self.src, parts[-1])
            tid = self._type_target(target, owner, depth)
            return self._member_type(tid, name)
        if k != "call_expression":
            return None
        f = _field(e, "function") or (e.child(0) if e.child_count() else None)
        if f is None:
            return None
        if f.kind() == "identifier":
            name = _text(self.src, f)
            if name[:1].isupper() and name not in self._bound:
                ctor = self.d.resolve_type(name, [self.pkg])
                if ctor:
                    r = self.d.returns_of(ctor, "apply") if self.d.lineage_declares(ctor, "apply") else None
                    return r or ctor
            for t in self._scopes(owner):
                if name in self.d.members.get(t, ()):
                    return self.d.returns_of(t, name)
            return self.d.function_returns(name) if len(self.d.functions.get(name, ())) == 1 else None
        if f.kind() == "field_expression":
            parts = _named(f)
            if len(parts) < 2:
                return None
            target, name = parts[0], _text(self.src, parts[-1])
            tid = self._type_target(target, owner, depth)
            return self.d.returns_of(tid, name) if tid else None
        return None

    def _type_target(self, target: Any, owner: Optional[str], depth: int) -> Optional[str]:
        """The repository type a member access's left side denotes: an object / class name, or a typed value."""
        t = _text(self.src, target)
        if target.kind() == "identifier" and t[:1].isupper() and t not in self._vars and t not in self._bound \
                and not any(t in self.d.fields.get(x, {}) for x in self._scopes(owner)):
            obj = self.d.resolve_type(t, [self.pkg])
            if obj:
                return obj
        rt = self._expr_type(target, owner, depth + 1)
        return self.d.resolve_type(rt, [self.pkg]) if rt else None

    def _imported_types(self) -> List[str]:
        """The repository types (objects) imported with a wildcard: `import gitbucket.core.model.Profile._`."""
        known = self.d.all_type_ids()
        return [path for path in self.wildcards if path in known]

    def _variables(self, fn: Any) -> Dict[str, Set[str]]:
        """name -> written types of a method's parameters and `val` / `var`s; every name it binds in `_bound`."""
        out: Dict[str, Set[str]] = {}
        self._bound = set()
        self._params = set()   # accuracy overhaul (2026-12-11): parameters of the method and of its lambdas
        _locals: Set[str] = set()
        self._inits: List[Tuple[str, Any]] = []
        stack = list(_kids(fn))
        while stack:
            x = stack.pop()
            k = x.kind()
            if k in ("parameter", "val_definition", "var_definition", "class_parameter", "binding"):
                name, written = _scala_binding(x, self.src)
                if name:
                    self._bound.add(name)
                    if k == "parameter":
                        self._params.add(name)
                    elif k != "class_parameter":
                        _locals.add(name)
                    if written:
                        out.setdefault(name, set()).add(written)
                    elif k in ("val_definition", "var_definition") and _named(x) and _named(x)[-1].kind() not in (
                            "identifier",) + _SCALA_TYPE_NODES:
                        self._inits.append((name, _named(x)[-1]))
            elif k in ("function_definition", "function_declaration") and x is not fn:
                nn = _field(x, "name") or _first(x, "identifier")
                if nn is not None:
                    self._bound.add(_text(self.src, nn))
                    _locals.add(_text(self.src, nn))
            if k == "lambda_expression":
                for b in _named(x)[:-1]:
                    for ident in ([b] if b.kind() == "identifier" else [i for i in _named(b) if i.kind() == "identifier"]):
                        self._bound.add(_text(self.src, ident))
                        self._params.add(_text(self.src, ident))
            if k in ("case_clause",):
                pat = _named(x)[0] if _named(x) else None
                stack.extend([pat] if pat is not None else [])
            if k in ("class_definition", "object_definition", "trait_definition"):
                continue
            stack.extend(_kids(x))
        self._params -= _locals   # a name the body also binds may hold known code: not claimed
        return out

    def emit_calls(self) -> None:
        for m in self.methods:
            node = m["_node"]
            self._vars = self._variables(node)
            for name, init in self._inits:
                # 2026-12-03: `val r = getRepository(n)`: typed by the callee's declared result type
                if name not in self._vars:
                    t = self._expr_type(init, m["owner"])
                    if t:
                        self._vars[name] = {t}
            stack = [x for x in _kids(node) if x.kind() not in ("identifier", "parameters")]
            while stack:
                x = stack.pop()
                k = x.kind()
                if k == "call_expression":
                    self._call(x, m["id"], m["owner"])
                elif k == "instance_expression":
                    t = _first(x, "type_identifier", "generic_type", "stable_type_identifier")
                    if t is not None:
                        tn = _text(self.src, t).split("[", 1)[0]
                        tid = self.d.resolve_type(tn, [self.pkg])
                        self.calls.append({"caller": m["id"], "name": tn.rsplit(".", 1)[-1], "line": _line(x),
                                           "receiver": f"new {tn}", "receiver_kind": "new",
                                           "receiver_type": tid or tn, "candidates": []})
                        if tid:
                            self.refs.append({"id": tid, "line": _line(x)})
                stack.extend(reversed(_kids(x)))

    def _call(self, x: Any, caller: str, owner: Optional[str]) -> None:
        f = _field(x, "function") or (x.child(0) if x.child_count() else None)
        if f is None:
            return
        line = _line(x)
        if f.kind() == "identifier":
            name = _text(self.src, f)
            if name in self._bound:
                # 2026-12-03 (review): a parameter or local of the enclosing function has this name, so the call is on
                # that value (`def f(handler: Int => Unit) = handler(1)`), not on a same-named member, type
                # or function. Its target is not known from the syntax.
                row = {"caller": caller, "name": name, "line": line, "receiver": None,
                       "receiver_kind": "function", "receiver_type": None, "candidates": []}
                if name in self._params:
                    row.update(hint="dynamic", dynamic_kind="parameter")  # whatever the caller passed runs (2026-12-11)
                self.calls.append(row)
                return
            imported = None
            if not (owner and self.d.lineage_declares(owner, name)):
                for tid in self._imported_types():
                    if self.d.lineage_declares(tid, name):
                        imported = tid
                        break
            ctor = None
            if name[:1].isupper() and name not in self._bound and not (owner and self.d.lineage_declares(owner, name)):
                ctor = self.d.resolve_type(name, [self.pkg])
            if ctor:
                # 2026-12-03: `ApiUser(..)`: a type's name applied constructs it through the companion's `apply`
                self.calls.append({"caller": caller, "name": "apply", "line": line, "receiver": name,
                                   "receiver_kind": "class", "receiver_type": ctor, "candidates": []})
                self.refs.append({"id": ctor, "line": line})
            elif owner and self.d.lineage_declares(owner, name):
                # 2026-12-03: also a member of a mixed-in or self-type trait
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": None,
                                   "receiver_kind": "this", "receiver_type": None, "candidates": []})
            elif imported:
                # 2026-12-03: `import gitbucket.core.util.StringUtil._` then `urlEncode(x)`
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": imported,
                                   "receiver_kind": "class", "receiver_type": imported, "candidates": []})
            else:
                row = {"caller": caller, "name": name, "line": line, "receiver": None,
                       "receiver_kind": "function", "receiver_type": None,
                       "candidates": sorted(self.d.functions.get(name, ()))}
                if not row["candidates"] and name not in self._bound and name not in self.d.fields.get(owner or "", {}) \
                        and not self.d.declared_anywhere(name):
                    row["external"] = name      # 2026-12-03: Scala / library code (println, Some, redirect)
                self.calls.append(row)
        elif f.kind() == "field_expression":
            parts = _named(f)
            if len(parts) < 2:
                return
            recv_n, name_n = parts[0], parts[-1]
            recv, name = _text(self.src, recv_n), _text(self.src, name_n)
            line = _line(name_n)   # 2026-12-03: a chain over several lines: the member's line
            if recv == "this":
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": "this",
                                   "receiver_kind": "this", "receiver_type": None, "candidates": []})
                return
            if recv == "super":
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": "super",
                                   "receiver_kind": "parent", "receiver_type": None, "candidates": []})
                return
            # a val of the type's lineage named like a class (Slick's `val AccessTokens = TableQuery[AccessTokens]`)
            # is that value, not the class
            scopes = (self.d.lineage(owner) if owner else []) + [t for i in self._imported_types() for t in self.d.lineage(i)]
            local = recv in self._vars or recv in self._bound or any(recv in self.d.fields.get(t, {}) for t in scopes)
            tid = self.d.resolve_type(recv, [self.pkg]) if recv[:1].isupper() and recv.replace(".", "").isidentifier() \
                and not local else None
            written: Set[str] = set()
            if not tid:
                # 2026-12-03: a variable, field, `this.x`, or a call / member chain typed by declared result types
                t = self._expr_type(recv_n, owner)
                written = {t} if t else set()
            rtype = self.d.receiver_of(written, [self.pkg]) if written and not tid else None
            if not tid and not rtype and recv_n.kind() == "identifier" and recv[:1].isupper() and not local \
                    and not self.d.type_ids(recv) and recv not in self.d.generic_names:
                # 2026-12-03: `Git.open(dir)`: a capitalized name that is no local, field or repository type is a
                # library class or object
                rtype = recv
            if tid:
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv,
                                   "receiver_kind": "class", "receiver_type": tid, "candidates": []})
            elif rtype:
                # 2026-12-03: a parameter, class parameter, val / var or field with a written type or `new T`
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": "typed", "receiver_type": rtype, "candidates": []})
            else:
                rk = "variable" if recv_n.kind() == "identifier" else "expression"
                self.calls.append({"caller": caller, "name": name, "line": line, "receiver": recv[:120],
                                   "receiver_kind": rk, "receiver_type": None, "candidates": []})

    def facts(self, files: Set[str]) -> Dict[str, Any]:
        imports = []
        for i in self.imports:
            path = i.pop("_path")
            tid = path if path in self.d.all_type_ids() else None
            imports.append({**i, "target": tid})
        types = []
        for t in self.types:
            bases = []
            for rel, names in (("extends", t["_bases"]), ("uses", t.get("_uses") or [])):
                for b in names:
                    bid = self.d.resolve_type(b, [self.pkg])
                    bases.append({"name": b, "id": bid, "relation": rel, "status": "RESOLVED" if bid else "EXTERNAL"})
            types.append({k: v for k, v in t.items() if not k.startswith("_")} | {"partial": False, "bases": bases,
                                                                                  "attributes": []})
        return {"parse_status": "recovered" if _has_error(self.root) else "ok", "error": None,
                "namespace": self.pkg or None, "imports": imports, "types": types,
                "methods": [{k: v for k, v in m.items() if not k.startswith("_")} for m in self.methods],
                "calls": self.calls, "references": self.refs}


# ---------------------------------------------------------------------------------------------- driver
def build_facts(language: str, sources: Mapping[str, Path], *, max_bytes: int = 2_000_000) -> Dict[str, Any]:
    """The facts document of one bucket: `sources` = repo-relative path -> absolute path."""
    import tree_sitter_language_pack as tslp

    decls = _Decls()
    files: Dict[str, Any] = {}
    out: Dict[str, Dict[str, Any]] = {}
    cxx_repo = any(r.endswith(CXX_ONLY) for r in sources)
    parsers: Dict[str, Any] = {}

    def parser(grammar: str) -> Any:
        if grammar not in parsers:
            parsers[grammar] = tslp.get_parser(grammar)
        return parsers[grammar]

    # 2026-12-03 (review): C / C++ headers are declared before source files. A source file's declarations look types
    # up while they are read (a gtest fixture, the class of `void Bar::f() {..}` under `using namespace`), and in
    # plain path order `db_test.cc` came before the `testutil.h` that declares its fixture.
    def order(rels: Iterable[str]) -> List[str]:
        return sorted(rels, key=lambda r: (language == "cpp" and not r.endswith(_CPP_HEADERS), r))

    parsed: Dict[str, Tuple[Any, bytes, Any]] = {}
    for rel in order(sources):
        path = sources[rel]
        try:
            data = path.read_bytes()
        except OSError as e:
            swallowed("analyzer/treesitter_structural/extract:build_facts", e)
            out[rel] = {"parse_status": "error", "error": f"unreadable: {type(e).__name__}"}
            continue
        if len(data) > max_bytes:
            out[rel] = {"parse_status": "error", "error": f"file larger than {max_bytes} bytes"}
            continue
        if language == "cpp":
            grammar = "c" if rel.endswith(".c") or (rel.endswith(".h") and not cxx_repo) else "cpp"
            cls = _CppFile
        elif language == "swift":
            grammar, cls = "swift", _SwiftFile
        else:
            grammar, cls = "scala", _ScalaFile
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            # 2026-12-03 (review): the parser is given text, and its byte offsets are those of the text's UTF-8 form.
            # A Latin-1 byte becomes U+FFFD (three bytes), so slicing the file's own bytes read every later name two
            # bytes early. The replaced text is the source from here on (lines are unchanged).
            data = data.decode("utf-8", errors="replace").encode("utf-8")
        if language == "cpp" and _CPP_TYPE_MACRO.search(data):
            data = _cpp_without_type_macros(data)
        try:
            root = parser(grammar).parse(data.decode("utf-8", errors="replace")).root_node()
            if language == "cpp" and _has_error(root):
                alt = _cpp_relaxed(data)
                if alt != data:
                    alt_root = parser(grammar).parse(alt.decode("utf-8", errors="replace")).root_node()
                    if _error_count(alt_root) < _error_count(root):
                        data, root = alt, alt_root
            if language == "swift" and _has_error(root) and _SWIFT_DIRECTIVE.search(data):
                alt = _swift_without_directives(data)
                alt_root = parser(grammar).parse(alt.decode("utf-8", errors="replace")).root_node()
                if _error_count(alt_root) < _error_count(root):
                    data, root = alt, alt_root
            if language == "swift" and _has_error(root) and _SWIFT_MACRO.search(data):
                alt = _swift_without_macro_hashes(data)
                alt_root = parser(grammar).parse(alt.decode("utf-8", errors="replace")).root_node()
                if _error_count(alt_root) < _error_count(root):
                    data, root = alt, alt_root
            f = cls(rel, data, root, decls)
            decls.generic_by_file[rel] = _generic_names(root, data)
            if language == "cpp":
                # 2026-12-03 (review): every `#define NAME`, read from the text. The tree gives the macros of the
                # parts it could parse; a macro defined in a region the grammar gave up on (generated parser code)
                # was "declared nowhere", so calls of jq's own `FAIL` / `YYPOPSTACK` were reported as external.
                decls.macros.update(m.decode("ascii", "replace") for m in _CPP_DEFINE.findall(data))
                decls.macro_calls |= _macro_bodies_with_calls(data)
            _declared_values(root, data, language, decls.value_names, decls.aliases)
            decls.generic_names |= decls.generic_by_file[rel]
            decls.current_file = rel
            f.declare()
            files[rel] = f
            parsed[rel] = (cls, data, root)
        except Exception as e:   # one file never takes the bucket down
            swallowed("analyzer/treesitter_structural/extract:build_facts", e)
            out[rel] = {"parse_status": "error", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    dup = {t for t, fs in decls.defined_in.items() if len(fs) > 1}
    if language == "cpp" and dup:
        generic, generic_by_file = decls.generic_names, decls.generic_by_file
        values, aliases, macros, macro_calls = decls.value_names, decls.aliases, decls.macros, decls.macro_calls
        decls = _Decls()
        decls.file_local, decls.generic_names, decls.generic_by_file = dup, generic, generic_by_file
        decls.value_names, decls.aliases, decls.macros = values, aliases, set(macros)
        decls.macro_calls = set(macro_calls)
        for rel in order(parsed):
            cls, data, root = parsed[rel]
            try:
                f = cls(rel, data, root, decls)
                decls.current_file = rel
                f.declare()
                files[rel] = f
            except Exception as e:
                files.pop(rel, None)
                out[rel] = {"parse_status": "error", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    names = set(sources)
    decls.pass2 = True
    for rel in sorted(files):
        f = files[rel]
        decls.current_file = rel
        try:
            f.emit_calls()
            _review_rows(f.calls, decls, "::" if language == "cpp" else ".")
            out[rel] = f.facts(names)
        except Exception as e:
            out[rel] = {"parse_status": "error", "error": f"{type(e).__name__}: {str(e)[:200]}"}
    doc = {"schema": SCHEMA, "language": language,
           "helper": {"name": "pviz-treesitter-structural", "version": "1"},
           "analysis": {"mode": "syntax", "grammar": "tree-sitter-language-pack 1.8.1"},
           "files": out}
    if language == "cpp":
        doc["_macros"] = sorted(decls.macros)       # for the clang pass (run.py); not part of the facts
    return doc
