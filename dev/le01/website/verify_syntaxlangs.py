# SPDX-License-Identifier: AGPL-3.0-only
"""Independent source checks for the C, C++, Swift and Scala demos (read-only; no analyzer code is used).

usage: python3 -I verify_syntaxlangs.py c|cpp|swift|scala SOURCE_TREE BUNDLE_JSON [INCLUDE_DIRS] > OUT.json
       INCLUDE_DIRS (c, cpp): the project's own include path from its build files, comma-separated and relative to
       the tree (jq: `src,vendor`, its sources and the bundled libraries they include; leveldb's CMakeLists.txt:
       `.,include`)

What this check is and is not (2026-12-03, review). It uses no analyzer code, but it starts from the analyzer's own
list of files (the bundle's nodes): a file the analyzer never found is not checked here, so `files_on_disk_only`
lists the files of the language's extensions that are on disk and not in the bundle (vendored and ignored ones
among them). Types are compared per file by their own name, without namespace or enclosing class, and a name counts
once per file: a type under the wrong namespace, or declared twice, still compares as equal. `files_identical`
counts files; `only_in_source` / `only_in_analyzer` count the names that differ, which is the measure of how much
is missed (one file can hide many).

The analyzer reads these languages with tree-sitter. This script uses regular expressions over the source with
comments and string contents blanked, so a difference points at one of the two methods, and the page says which.

c, cpp  Includes: every `#include "x"` of an analyzed file, resolved the way the project's build does: the including
        file's directory first, then each directory of INCLUDE_DIRS (the build's -I path). Compared, per file,
        with the analyzer's resolved includes.
        Includes come from the analyzer's include edges (`cpp:import:internal`).
        Types: named `class` / `struct` / `union` / `enum` definitions (a body follows; forward declarations and
        uses do not count; `struct A::B {` is B; `typedef struct { .. } Name;` is Name), compared per file with
        the analyzer's declared types (last name segment).
        Functions (c only): definitions that start at column 0 (`type name(args) {`, or the name at the start of
        a line under its return type), compared per file with the analyzer's free functions.
swift   Types: `class` / `struct` / `enum` / `actor` / `protocol` declarations (`class func`, `class var` and
        other uses of `class` as a modifier excluded). Extensions declare no type.
scala   Types: `class` / `object` / `trait` / `enum` declarations; a companion object and its class are one type.
"""
import json, re, sys
from collections import Counter
from pathlib import Path

mode, src, bundle_path = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
BUILD_INCLUDES = [d.strip().strip("/") for d in (sys.argv[4] if len(sys.argv) > 4 else ".").split(",") if d.strip()]
B = json.load(open(bundle_path, encoding="utf-8"))
nodes = B["nodes"]
# every extension the analyzer's C / C++ bucket reads, in both modes: a C project may hold a few C++ files and the
# other way round (2026-12-03, review: jq's two .cpp files and leveldb's one .c file were left out of the count)
_CFAMILY = (".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx")
EXT = {"c": _CFAMILY, "cpp": _CFAMILY, "swift": (".swift",), "scala": (".scala", ".sc")}[mode]
LANG = {"c": "cpp", "cpp": "cpp", "swift": "swift", "scala": "scala"}[mode]

TOKEN = re.compile(r'"""(?:.|\n)*?"""' + r'|"(?:\\.|[^"\\\n])*"' + r"|'(?:\\.|[^'\\\n])*'" + r"|//[^\n]*|/\*.*?\*/", re.S)


def blank(text, keep_strings=False):
    """comments removed and string contents blanked (newlines and lengths kept)"""
    def rep(m):
        t = m.group(0)
        if t.startswith(("//", "/*")):
            return re.sub(r"[^\n]", " ", t)
        if keep_strings or t.startswith("'") and mode in ("swift", "scala"):
            return t
        q = 3 if t.startswith('"""') else 1
        return t[:q] + re.sub(r"[^\n]", " ", t[q:-q]) + t[-q:]
    return TOKEN.sub(rep, text)


def facts(n):
    return (n.get("language_facts") or {}).get(LANG) or {}


files = sorted(f for f, n in nodes.items() if f.endswith(EXT) and n.get("lang") == LANG)
on_disk = sorted(p.relative_to(src).as_posix() for p in src.rglob("*")
                 if p.is_file() and p.name.endswith(EXT) and ".git" not in p.parts)
disk_only = [f for f in on_disk if f not in nodes]
out = {"mode": mode, "files": len(files), "include_path": BUILD_INCLUDES if mode in ("c", "cpp") else None,
       "files_on_disk": len(on_disk), "files_on_disk_only": len(disk_only), "files_on_disk_only_examples": disk_only[:40]}
texts = {f: (src / f).read_text(encoding="utf-8", errors="replace") for f in files}


def compare(src_by_file, an_by_file):
    same = sum(1 for f in files if src_by_file[f] == an_by_file[f])
    diffs = [[f, sorted((src_by_file[f] - an_by_file[f]).elements()), sorted((an_by_file[f] - src_by_file[f]).elements())]
             for f in files if src_by_file[f] != an_by_file[f]]
    return {"files_identical": same, "files_different": len(diffs),
            "source_total": sum(sum(c.values()) for c in src_by_file.values()),
            "analyzer_total": sum(sum(c.values()) for c in an_by_file.values()),
            "only_in_source": sum(len(d[1]) for d in diffs), "only_in_analyzer": sum(len(d[2]) for d in diffs),
            "differences": diffs[:500], "differences_truncated": len(diffs) > 500}


def last(name):
    return re.split(r"::|\.", name)[-1]


if mode in ("c", "cpp"):
    repo_files = {p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file() and ".git" not in p.parts}
    inc_dirs = ["" if d == "." else d for d in BUILD_INCLUDES]
    inc_re = re.compile(r'^[ \t]*#[ \t]*include[ \t]*"([^"]+)"', re.M)
    s_inc, a_inc = {}, {}
    inc_edges = {}
    for e in B["edges"]:
        if e.get("kind") == "cpp:import:internal":
            inc_edges.setdefault(e["src"], []).append(e)
    for f in files:
        here = f.rsplit("/", 1)[0] if "/" in f else ""
        got = Counter()
        for name in inc_re.findall(blank(texts[f], keep_strings=True)):
            for base in [here] + inc_dirs:
                cand = (base + "/" + name if base else name)
                parts = []
                for seg in cand.split("/"):
                    if seg == "..":
                        parts = parts[:-1]
                    elif seg not in ("", "."):
                        parts.append(seg)
                cand = "/".join(parts)
                if cand in repo_files:
                    if cand in nodes:
                        got[cand] = 1
                    break
        s_inc[f] = got
        a_inc[f] = Counter({e["dst"]: 1 for e in inc_edges.get(f, [])})
    out["includes"] = compare(s_inc, a_inc)
    type_re = re.compile(r"\b(?:class|struct|union|enum(?:\s+class|\s+struct)?)\s+(?:[A-Z_]+\s+)*([A-Za-z_][\w:]*)\s*(?:final\s*)?(?::[^;{()]*)?\{")
    anon_re = re.compile(r"\btypedef\s+(?:struct|union|enum)\s*\{")

    def anonymous_typedefs(text):
        """`typedef struct { .. } Name;`: the name after the matching closing brace"""
        names = []
        for m in anon_re.finditer(text):
            depth, i = 0, m.end() - 1
            while i < len(text):
                depth += {"{": 1, "}": -1}.get(text[i], 0)
                if depth == 0:
                    break
                i += 1
            after = re.match(r"\s*([A-Za-z_]\w*)\s*;", text[i + 1:])
            if after:
                names.append(after.group(1))
        return names

    s_t, a_t = {}, {}
    for f in files:
        body = blank(texts[f])
        names = Counter(last(m) for m in type_re.findall(body)) + Counter(anonymous_typedefs(body))
        s_t[f] = Counter({k: 1 for k in names})
        a_t[f] = Counter({last(t): 1 for t in nodes[f].get("declared_types") or []})
    out["types"] = compare(s_t, a_t)
    macro_re = re.compile(r"^[ \t]*#[ \t]*define[ \t]+([A-Za-z_]\w*)\(", re.M)
    out["function_macros"] = sorted({m for f in files for m in macro_re.findall(texts[f])})
    if mode == "c":
        fn_re = re.compile(r"(?m)^(?:[A-Za-z_][\w \t\*]*?[\s\*])?([A-Za-z_]\w*)[ \t]*\(([^;{}()]*(?:\([^;{}()]*\)[^;{}()]*)*)\)[ \t\n]*\{")
        kw = {"if", "while", "for", "switch", "return", "sizeof", "else"}
        s_f, a_f = {}, {}
        for f in files:
            names = {m[0] for m in fn_re.findall(blank(texts[f])) if m[0] not in kw}
            s_f[f] = Counter({k: 1 for k in names})
            a_f[f] = Counter({k: 1 for k in nodes[f].get("functions") or []})
        out["functions"] = compare(s_f, a_f)
elif mode == "swift":
    type_re = re.compile(r"\b(class|struct|enum|actor|protocol)\s+([A-Za-z_]\w*)")
    modifier_next = {"func", "var", "let", "override", "final", "subscript", "init", "deinit", "static", "private", "fileprivate",
                     "public", "internal", "open", "required", "convenience", "dynamic", "lazy", "weak", "unowned", "nonisolated"}
    s_t, a_t = {}, {}
    for f in files:
        got = Counter()
        for kind, name in type_re.findall(blank(texts[f])):
            if kind == "class" and name in modifier_next:
                continue
            got[name] = 1
        s_t[f] = got
        a_t[f] = Counter({last(t): 1 for t in nodes[f].get("declared_types") or []})
    out["types"] = compare(s_t, a_t)
elif mode == "scala":
    type_re = re.compile(r"\b(?:class|object|trait|enum)\s+([A-Za-z_]\w*)")
    s_t, a_t = {}, {}
    for f in files:
        s_t[f] = Counter({n: 1 for n in type_re.findall(blank(texts[f]))})
        a_t[f] = Counter({last(t): 1 for t in nodes[f].get("declared_types") or []})
    out["types"] = compare(s_t, a_t)

out["parse_status"] = dict(Counter(nodes[f].get("parse_status") for f in files))
print(json.dumps(out, indent=1))
