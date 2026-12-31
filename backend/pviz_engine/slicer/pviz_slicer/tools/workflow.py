# SPDX-License-Identifier: AGPL-3.0-only
"""Bundles in the development loop (2026-12-03): what a change touches, which tests to run for it, whether a
revision made the structure worse, and compact lookups for coding agents. Standard library only.

    parse_changes(text)                      a unified diff, `git diff --name-status` output or a list of paths
    build_change_review(graph, changes)      schema pviz.slice.change_review.v1    (`review`)
    build_test_selection(graph, changes)     schema pviz.slice.test_selection.v1   (`select-tests`)
    build_revision_check(base, head)         schema pviz.slice.revision_check.v1   (`check`)
    build_agent_map(graph)                   schema pviz.slice.agent_map.v1        (`agent-map`)
    find_symbols / symbol_neighbors / file_card                                     (`find`, `callers`, `callees`, `file`)
    find_routes / dependency_path / cycle_card / unused_code                        (`routes`, `path`, `cycle`, `unused`)
    render_markdown(result)                  the same result as a short Markdown report

The bundle is of the tree AFTER the change (the revision being reviewed). What each answer rests on:

Changed symbols. A bundle records where a function starts for some languages only, and where its calls are for all
of them. A changed line is attributed to a symbol when a call site of that symbol is inside the changed lines
(basis `call_site`) or, where start lines are recorded, to the nearest declaration above it (basis `start_line`,
approximate: code after the last function of a file is attributed to that function). Both are leads for a reader.
Nothing that must be complete is derived from them.

Tests. Selection is by file, which over-approximates: every symbol of a changed file is taken as changed.
  call_graph / framework_relation / import_binding   a chain of resolved calls or framework hops from the test
  candidate                                          the chain crosses a call whose receiver type is unknown
  imports                                            the test file imports a changed file, directly or through
                                                     other files (no call is known)
  changed                                            the test file itself changed
  runtime_launch                                     the test reaches code that starts a process or loads a module
                                                     by name at run time (2026-12-04; see below)
`safe` mode (the default) returns all of them and says `run_all` when the bundle cannot bound the change: a changed
file the analysis does not know (build or configuration files, a language it does not read), a deleted source file,
a truncated graph, or a language whose tests the bundle does not see. `precise` mode returns the first group, the
tests that import a changed file by name, and the changed tests; it never says run_all: it is a ranking, not a
guarantee. What it leaves out is counted, never silent: `import_reach` lists the test files that reach the change
only through other files' imports (2026-12-05: on this repository a change to an engine file selected nothing in
precise mode while 202 test files reach it that way, and the output did not say so).

Run-time launches. A test that runs the code under test in a child process, or through a loader that finds a module
by name, reaches it by no call and no import the analysis can follow (this repository's own engine tests do: on
2026-12-04 safe mode selected one test file for a change to an engine file that 166 test files exercise). The
bundle does record the launching call itself, as a call to something outside the repository. `_launch_sites` reads
those rows, and safe mode adds every test file that holds one or reaches one, for any changed code file, since the
bundle cannot say what a launched process runs. Recognised: Python `subprocess`, `os.system` / `exec*` / `spawn*`,
`importlib`, `runpy`, `multiprocessing`, `asyncio.create_subprocess_*`, `__import__`, `exec`; Node's
`child_process` functions imported by name or through a namespace; Go `os/exec` and `plugin`; Ruby `system`,
`spawn`, `exec`, `fork` and `Open3`. Not recognised: a launcher imported under another name
(`from subprocess import run as r`), JavaScript `import(..)` and `new Worker(..)`, Ruby backticks, and the other
languages; a launch through a helper the test framework provides is not seen either.

Files and nodes. A node of the bundle is a file, except for Go, where it is a package that lists its member files.
Every member file is known here (`_View.file_node`); importers and cycles are then those of its package, and the
package's own test files count as importing it.

Revision check. Two bundles of the same repository are compared (symbol_diff.py); a finding is something the head
has and the base had not: a dependency cycle (new, or an existing one that grew), a violated architecture rule, a
cross-runtime call that lost its server, an unused-code candidate, a language analysed with lower fidelity.
"""
from __future__ import annotations

import re
from collections import Counter, deque
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

from ._test_paths import is_test_path
from .framework_app import AppIndex, _symbol_file
from .symbol_diff import _cycles, _file_edges, _violations, build_symbol_diff

REVIEW_SCHEMA = "pviz.slice.change_review.v1"
SELECTION_SCHEMA = "pviz.slice.test_selection.v1"
CHECK_SCHEMA = "pviz.slice.revision_check.v1"
MAP_SCHEMA = "pviz.slice.agent_map.v1"

# files whose change no static graph bounds: dependency manifests and locks, build and CI configuration,
# test configuration. Matched on the file name (lower-cased) or a path fragment.
_BUILD_NAMES = {
    "package.json", "package-lock.json", "yarn.lock", "pnpm-lock.yaml", "tsconfig.json", "requirements.txt",
    "constraints.txt", "pyproject.toml", "setup.py", "setup.cfg", "pipfile", "pipfile.lock", "poetry.lock", "tox.ini",
    "pytest.ini", "conftest.py", "go.mod", "go.sum", "cargo.toml", "cargo.lock", "pom.xml", "build.gradle",
    "build.gradle.kts", "settings.gradle", "settings.gradle.kts", "gradle.properties", "gemfile", "gemfile.lock",
    "composer.json", "composer.lock", "makefile", "cmakelists.txt", "dockerfile", "docker-compose.yml",
    "docker-compose.yaml", "jest.config.js", "jest.config.ts", "vitest.config.ts", "vitest.config.js",
    "babel.config.js", ".babelrc", "webpack.config.js", "vite.config.ts", "vite.config.js", "directory.build.props",
    "directory.packages.props", "nuget.config", "global.json", "phpunit.xml", "phpunit.xml.dist", ".rspec",
    "rakefile", "build.sbt", "package.swift", "meson.build", "configure.ac", "makefile.am",
}
_BUILD_SUFFIXES = (".csproj", ".fsproj", ".vbproj", ".sln", ".gradle", ".gradle.kts", ".cmake", ".mk", ".bazel", ".bzl")
_BUILD_FRAGMENTS = (".github/workflows/", ".circleci/", ".gitlab-ci")
# files a change of which runs no test: prose, images, licences
_INERT_SUFFIXES = (".md", ".mdx", ".rst", ".txt", ".adoc", ".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp",
                   ".pdf", ".woff", ".woff2", ".ttf", ".eot", ".mp4", ".mov")
_INERT_NAMES = {"license", "licence", "notice", "authors", "contributors", "changelog", "codeowners", ".gitignore",
                ".gitattributes", ".editorconfig", ".dockerignore", ".prettierignore", ".eslintignore"}

_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
_STATUS = re.compile(r"^([ACDMRTU])(\d*)\t(.+)$")


# ---------------------------------------------------------------------------------------------------- changes
def _clean_path(p: str) -> str:
    p = p.strip()
    if len(p) >= 2 and p[0] == '"' and p[-1] == '"':
        p = p[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return p.replace("\\", "/")


def _strip_prefix(p: str) -> Optional[str]:
    p = _clean_path(p.split("\t", 1)[0])
    if p == "/dev/null":
        return None
    return p[2:] if p[:2] in ("a/", "b/") else p


def parse_changes(text: str) -> Dict[str, Dict[str, Any]]:
    """path -> {"status": added | modified | deleted | renamed, "old_path": str | None, "lines": [[start, end], ..]}.
    `lines` are line ranges of the new file (empty when the input has no hunks: then the whole file changed).
    Accepts a unified diff (`git diff`, any context), `git diff --name-status` lines, or one path per line."""
    out: Dict[str, Dict[str, Any]] = {}
    lines = text.replace("\r\n", "\n").split("\n")
    if not any(ln.startswith(("diff --git ", "+++ ", "--- ")) for ln in lines):
        for ln in lines:
            if not ln.strip():
                continue
            m = _STATUS.match(ln)
            if m:
                code, parts = m.group(1), [_clean_path(x) for x in m.group(3).split("\t")]
                if code == "R" and len(parts) == 2:
                    out[parts[1]] = {"status": "renamed", "old_path": parts[0], "lines": []}
                elif code == "C" and len(parts) == 2:
                    out[parts[1]] = {"status": "added", "old_path": None, "lines": []}
                else:
                    out[parts[0]] = {"status": {"A": "added", "D": "deleted"}.get(code, "modified"),
                                     "old_path": None, "lines": []}
            else:
                out[_clean_path(ln)] = {"status": "modified", "old_path": None, "lines": []}
        return dict(sorted(out.items()))
    old: Optional[str] = None
    cur: Optional[Dict[str, Any]] = None
    rename_from: Optional[str] = None

    def start(path: Optional[str], old_path: Optional[str]) -> Optional[Dict[str, Any]]:
        if path is None and old_path is None:
            return None
        if path is None:
            return out.setdefault(str(old_path), {"status": "deleted", "old_path": None, "lines": []})
        status = "added" if old_path is None else "renamed" if old_path != path else "modified"
        rec = out.setdefault(path, {"status": status, "old_path": old_path if status == "renamed" else None,
                                    "lines": []})
        return rec

    for ln in lines:
        if ln.startswith("diff --git "):
            old, cur, rename_from = None, None, None
            continue
        if ln.startswith("rename from "):
            rename_from = _clean_path(ln[len("rename from "):])
            continue
        if ln.startswith("rename to "):
            new = _clean_path(ln[len("rename to "):])
            cur = out.setdefault(new, {"status": "renamed", "old_path": rename_from, "lines": []})
            continue
        if ln.startswith("--- "):
            old = _strip_prefix(ln[4:])
            if rename_from is None:
                cur = None
            continue
        if ln.startswith("+++ "):
            new_path = _strip_prefix(ln[4:])
            if cur is None or cur.get("status") != "renamed":
                cur = start(new_path, old)
            continue
        m = _HUNK.match(ln)
        if m and cur is not None and cur["status"] != "deleted":
            first, count = int(m.group(1)), int(m.group(2)) if m.group(2) is not None else 1
            # a hunk that only removes lines sits between two lines of the new file
            cur["lines"].append([first, first + count - 1] if count else [max(1, first), max(1, first) + 1])
    return dict(sorted(out.items()))


def _kind(path: str) -> str:
    """inert | build | other, for a changed file the bundle does not hold."""
    name = path.rsplit("/", 1)[-1].lower()
    if name in _BUILD_NAMES or name.endswith(_BUILD_SUFFIXES) or any(f in path.lower() for f in _BUILD_FRAGMENTS) \
            or name.startswith("dockerfile") or name.startswith("requirements"):
        return "build"
    if name.endswith(_INERT_SUFFIXES) or name in _INERT_NAMES or name.split(".", 1)[0] in _INERT_NAMES:
        return "inert"
    return "other"


# ---------------------------------------------------------------------------------------------------- shared views
class _View:
    """What the functions below read of a bundle, computed once."""

    def __init__(self, graph: Any, index: Optional[AppIndex] = None) -> None:
        self.graph = graph
        self.idx = index or AppIndex(graph)
        # file -> node (a Go node is a package listing its member files) and back
        self.file_node: Dict[str, str] = dict(self.idx.file_to_node)
        for nid, rec in graph.nodes.items():
            self.file_node.setdefault(str(rec.file or nid), nid)
        self.node_files: Dict[str, List[str]] = {}
        for f, nid in sorted(self.file_node.items()):
            self.node_files.setdefault(nid, []).append(f)
        groups: Dict[str, List[str]] = {}
        for nid, rec in graph.nodes.items():
            if (rec.scc_size or 0) > 1 and rec.scc_id:
                groups.setdefault(str(rec.scc_id), []).append(nid)
        # node -> the files (one per node) of its dependency cycle
        self.cycle_of: Dict[str, List[str]] = {}
        for members in groups.values():
            names = sorted(str(graph.nodes[n].file or n) for n in members)
            for n in members:
                self.cycle_of[n] = names
        cg = graph.call_graph if isinstance(graph.call_graph, Mapping) else {}
        self.edges = [e for e in cg.get("edges") or () if isinstance(e, Mapping)
                      and e.get("caller_symbol") and e.get("callee_symbol")]
        self.symbols_of: Dict[str, Set[str]] = {}
        self.sites_of: Dict[str, Dict[str, List[int]]] = {}       # file -> caller symbol -> call lines
        for e in self.edges:
            a, b = str(e["caller_symbol"]), str(e["callee_symbol"])
            for s in (a, b):
                self.symbols_of.setdefault(_symbol_file(s), set()).add(s)
            self.sites_of.setdefault(_symbol_file(a), {}).setdefault(a, []).extend(
                int(x) for x in e.get("lines") or () if isinstance(x, int))
        for known in (self.idx.calls_in, self.idx.calls_out, self.idx.regs_by_target, self.idx.site_rows):
            for s in known:
                if s and "#" in str(s) and not str(s).startswith("fw:"):
                    self.symbols_of.setdefault(_symbol_file(str(s)), set()).add(str(s))
        for f in list(self.symbols_of):
            self.symbols_of[f] = {s for s in self.symbols_of[f] if not s.endswith(("#<file>", "#<module>"))}

    def starts(self, path: str) -> List[Tuple[int, str]]:
        """(start line, symbol id) of the declarations whose start the bundle records (Python today)."""
        rec = self.graph.nodes.get(self.file_node.get(path, ""))
        raw = getattr(rec, "_raw", None) or {}
        out: List[Tuple[int, str]] = []
        for fn in raw.get("functions_detailed") or ():
            if isinstance(fn, Mapping) and isinstance(fn.get("lineno"), int) and fn.get("name"):
                out.append((fn["lineno"], f"{path}#{fn['name']}"))
        for cls in raw.get("classes_detailed") or ():
            if not isinstance(cls, Mapping) or not cls.get("name"):
                continue
            if isinstance(cls.get("lineno"), int):
                out.append((cls["lineno"], f"{path}#{cls['name']}"))
            for m in cls.get("methods") or ():
                if isinstance(m, Mapping) and isinstance(m.get("lineno"), int) and m.get("name"):
                    out.append((m["lineno"], f"{path}#{cls['name']}.{m['name']}"))
        return sorted(out)

    def touched(self, path: str, ranges: Sequence[Sequence[int]]) -> List[Dict[str, str]]:
        if not ranges:
            return []
        found: Dict[str, str] = {}
        for sym, lines in sorted(self.sites_of.get(path, {}).items()):
            if any(a <= ln <= b for ln in lines for a, b in ranges):
                found[sym] = "call_site"
        starts = self.starts(path)
        if starts:
            for a, b in ranges:
                inside = [s for ln, s in starts if a <= ln <= b]
                above = [s for ln, s in starts if ln < a]
                for s in inside + above[-1:]:
                    found.setdefault(s, "start_line")
        return [{"symbol": s, "basis": b} for s, b in sorted(found.items())]

    def import_closure(self, files: Iterable[str]) -> Dict[str, int]:
        """file -> distance, for every file that imports one of `files`, directly or through other files. The
        other files of a changed file's own node (a Go package's tests) are at distance 1."""
        start = set(files)
        dist: Dict[str, int] = {}
        q: deque = deque()
        for f in sorted(start):
            nid = self.file_node.get(f)
            if nid is not None and nid not in dist:
                dist[nid] = 0
                q.append(nid)
        while q:
            cur = q.popleft()
            for src in self.graph.edges_in.get(cur, ()):
                if src not in dist and src in self.graph.nodes:
                    dist[src] = dist[cur] + 1
                    q.append(src)
        out: Dict[str, int] = {}
        for n, d in dist.items():
            for f in self.node_files.get(n, ()):
                if f not in start:
                    out[f] = max(d, 1)
        return out


def _lang(rec: Any) -> str:
    return str(getattr(rec, "language", "") or "")


# ---------------------------------------------------------------------------------------------------- tests
_BASIS_RANK = {"changed": 0, "seed_is_test": 0, "call_graph": 1, "framework_relation": 1, "import_binding": 1,
               "import_binding_owner": 1, "file_import": 2, "possible": 2, "candidate": 3, "imports": 4,
               "runtime_launch": 5}

_PY_LAUNCH_MODULES = {"subprocess", "importlib", "importlib.util", "importlib.machinery", "runpy", "multiprocessing"}
_PY_OS_LAUNCH = ("system", "popen", "startfile", "exec", "spawn", "posix_spawn")
_PY_LAUNCH_NAMES = {"__import__", "exec", "spec_from_file_location", "import_module", "find_spec", "exec_module",
                    "run_path", "run_module", "Popen", "check_output", "check_call", "create_subprocess_exec",
                    "create_subprocess_shell"}
_JS_LAUNCH_NAMES = {"spawn", "spawnSync", "exec", "execSync", "execFile", "execFileSync", "fork"}
_RUBY_LAUNCH_NAMES = {"system", "spawn", "exec", "fork"}


def _is_launch(row: Mapping[str, Any]) -> Optional[str]:
    """What an EXTERNAL call row launches or loads at run time, as text for a reader; None when it does neither."""
    lang = str(row.get("language") or "")
    name = str(row.get("callee_name") or "")
    recv = row.get("receiver")
    recv = str(recv) if recv else ""
    reason = str(row.get("reason") or "")
    if lang == "python":
        if recv in _PY_LAUNCH_MODULES:
            return f"{recv}.{name}"
        if recv == "os" and name.startswith(_PY_OS_LAUNCH):
            return f"os.{name}"
        if recv == "asyncio" and name.startswith("create_subprocess"):
            return f"asyncio.{name}"
        if not recv and name in _PY_LAUNCH_NAMES and not reason.startswith("python_attribute_not_declared"):
            return name
        if not recv and name in ("spec_from_file_location", "find_spec", "exec_module", "import_module"):
            return name
        return None
    if lang == "typescript_javascript":
        if name in _JS_LAUNCH_NAMES and reason in ("ts_js_external_named_import_call",
                                                   "ts_js_external_namespace_import_call"):
            return f"{recv}.{name}" if recv else name
        return None
    if lang == "go":
        ext = str(row.get("external_symbol") or "")
        if ext.startswith(("os/exec.", "(*os/exec.", "plugin.", "(*plugin.")):
            return ext
        return None
    if lang == "ruby":
        if recv == "Open3" or (not recv and name in _RUBY_LAUNCH_NAMES):
            return f"{recv}.{name}" if recv else name
        return None
    return None


def _launch_sites(view: _View) -> Dict[str, str]:
    """caller symbol -> what it launches, for every call the bundle records that starts a process or loads a module
    by name at run time."""
    out: Dict[str, str] = {}
    for caller, rows in view.idx.site_rows.items():
        if not caller:
            continue
        for row in rows:
            if row.get("status") != "EXTERNAL":
                continue
            what = _is_launch(row)
            if what:
                out.setdefault(caller, what)
                break
    return out


def _launching_tests(view: _View, *, depth: int, max_nodes: int) -> Dict[str, Any]:
    """Test files that hold a run-time launch or reach one through calls: test file -> (depth, launching symbol,
    what it launches)."""
    sites = _launch_sites(view)
    tests: Dict[str, Tuple[int, str, str]] = {}
    for sym, what in sorted(sites.items()):
        f = _symbol_file(sym)
        if is_test_path(f):
            tests.setdefault(f, (0, sym, what))
    truncated = False
    product = sorted(s for s in sites if not is_test_path(_symbol_file(s)))
    if product:
        res = view.idx.affected_tests(product, depth=depth, max_nodes=max_nodes, include_candidates=True)
        truncated = bool(res["truncated"])
        for r in sorted(res["tests"], key=lambda r: (int(r["depth"]), str(r["test_file"]))):
            seed = str(r["seed"])
            tests.setdefault(str(r["test_file"]), (int(r["depth"]), seed, sites.get(seed, "")))
    return {"tests": tests, "sites_total": len(sites), "truncated": truncated,
            "examples": [{"symbol": s, "launches": w} for s, w in sorted(sites.items())[:10]]}


def _tests_for(view: _View, changes: Mapping[str, Mapping[str, Any]], *, depth: int, max_nodes: int,
               include_candidates: bool) -> Dict[str, Any]:
    code = [f for f, c in changes.items() if c["status"] != "deleted" and f in view.file_node and not is_test_path(f)]
    changed_tests = sorted(f for f, c in changes.items() if c["status"] != "deleted" and f in view.file_node
                           and is_test_path(f))
    seeds = sorted({s for f in code for s in view.symbols_of.get(f, ())})
    res = view.idx.affected_tests(seeds, depth=depth, max_nodes=max_nodes, include_candidates=include_candidates)
    best: Dict[str, Tuple[str, int, str]] = {}                # test file -> (basis, depth, through)

    def offer(test_file: str, basis: str, d: int, through: str) -> None:
        cur = best.get(test_file)
        if cur is None or (_BASIS_RANK.get(basis, 9), d) < (_BASIS_RANK.get(cur[0], 9), cur[1]):
            best[test_file] = (basis, d, through)

    for f in changed_tests:
        offer(f, "changed", 0, f)
    for r in res["tests"]:
        offer(str(r["test_file"]), str(r["basis"]), int(r["depth"]), str(r["seed"]))
    for r in res["import_bindings"]:
        offer(str(r["test_file"]), str(r["basis"]), int(r["depth"]), str(r["seed"]))
    for r in res["file_level"]:
        offer(str(r["test_file"]), "file_import", 1, str(r["imports_file"]))
    for f, d in sorted(view.import_closure(code).items()):
        if is_test_path(f):
            offer(f, "imports", d, "file imports")
    return {"best": best, "code": code, "changed_tests": changed_tests, "seeds": seeds,
            "truncated": bool(res["truncated"]), "unproven": dict(res["unproven_test_sites"])}


_RUNNERS: Dict[str, Tuple[str, ...]] = {
    "paths": (), "pytest": (".py",), "jest": (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"),
    "vitest": (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"), "go": (".go",), "gradle": (".java", ".kt", ".kts", ".scala"),
    "maven": (".java", ".kt", ".scala"), "rspec": (".rb",), "phpunit": (".php",), "dotnet": (".cs",),
    "cargo": (".rs",),
}


def _command(runner: str, files: Sequence[str]) -> Optional[List[str]]:
    if not files:
        return None
    stems = sorted({f.rsplit("/", 1)[-1].rsplit(".", 1)[0] for f in files})
    if runner == "pytest":
        return ["pytest", *files]
    if runner in ("jest", "vitest"):
        return (["npx", "jest", *files] if runner == "jest" else ["npx", "vitest", "run", *files])
    if runner == "go":
        return ["go", "test", *sorted({"./" + (f.rsplit("/", 1)[0] if "/" in f else ".") for f in files})]
    if runner == "gradle":
        return ["./gradlew", "test", *[x for s in stems for x in ("--tests", f"*{s}")]]
    if runner == "maven":
        return ["mvn", "test", "-Dtest=" + ",".join(stems)]
    if runner == "rspec":
        return ["bundle", "exec", "rspec", *files]
    if runner == "phpunit":
        return ["vendor/bin/phpunit", *files]
    if runner == "dotnet":
        return ["dotnet", "test", "--filter", "|".join(f"FullyQualifiedName~{s}" for s in stems)]
    if runner == "cargo":
        return ["cargo", "test"]
    return None


def build_test_selection(graph: Any, changes: Mapping[str, Mapping[str, Any]], *, mode: str = "safe",
                         runner: str = "paths", depth: int = 8, max_nodes: int = 20000,
                         index: Optional[AppIndex] = None, view: Optional[_View] = None) -> Dict[str, Any]:
    if mode not in ("safe", "precise"):
        raise ValueError("mode must be safe or precise")
    if runner not in _RUNNERS:
        raise ValueError(f"runner must be one of {', '.join(sorted(_RUNNERS))}")
    v = view or _View(graph, index)
    t = _tests_for(v, changes, depth=depth, max_nodes=max_nodes, include_candidates=(mode == "safe"))
    reasons: List[str] = []
    ignored: List[str] = []
    for f, c in sorted(changes.items()):
        if c["status"] == "deleted":
            if _kind(f) == "inert":
                ignored.append(f)
            elif not is_test_path(f):
                reasons.append(f"{f}: deleted; the bundle of the new tree cannot say what used it")
            continue
        if f in v.file_node:
            continue
        kind = _kind(f)
        if kind == "inert":
            ignored.append(f)
        elif kind == "build":
            reasons.append(f"{f}: a build, dependency or test configuration file")
        else:
            reasons.append(f"{f}: not a file this analysis reads")
    if t["truncated"]:
        reasons.append("the reverse reach hit its node limit: the tests found are a lower bound")
    launch = _launching_tests(v, depth=depth, max_nodes=max_nodes)
    launched: List[str] = []
    if t["code"]:
        launched = sorted(f for f in launch["tests"] if f not in t["best"])
        if mode == "safe":
            for f in launched:
                d, sym, what = launch["tests"][f]
                t["best"][f] = ("runtime_launch", d, sym)
            if launch["truncated"]:
                reasons.append("the reach of the tests that launch code at run time hit its node limit")
    if not v.idx.call_graph_complete:
        reasons.append("call_graph.edges is truncated in this bundle")
    changed_langs = {_lang(graph.nodes[v.file_node[f]]) for f in t["code"]}
    for lang in sorted(x for x in changed_langs if x):
        if not v.idx.test_files_by_language.get(lang):
            reasons.append(f"no test files of language {lang} are in the bundle: its tests cannot be mapped")
    keep = {"changed", "seed_is_test", "call_graph", "framework_relation", "import_binding", "import_binding_owner",
            "file_import"} if mode == "precise" else None
    rows = [{"test_file": f, "basis": b, "depth": d, "through": through}
            for f, (b, d, through) in sorted(t["best"].items(), key=lambda kv: (_BASIS_RANK.get(kv[1][0], 9), kv[1][1], kv[0]))
            if keep is None or b in keep]
    files = [r["test_file"] for r in rows]
    import_only: List[str] = []
    if mode == "precise":
        launched = sorted(f for f in launch["tests"] if f not in set(files)) if t["code"] else []
        import_only = sorted(f for f, (b, _d, _through) in t["best"].items() if b == "imports")
    exts = _RUNNERS[runner]
    for_runner = [f for f in files if not exts or f.endswith(exts)]
    run_all = bool(reasons) and mode == "safe"
    lang_of = lambda f: _lang(graph.nodes[v.file_node[f]]) if f in v.file_node else ""
    unproven = {f: n for f, n in sorted(t["unproven"].items()) if f not in t["best"] and lang_of(f) in changed_langs}
    return {
        "schema": SELECTION_SCHEMA, "mode": mode, "runner": runner, "run_all": run_all,
        "run_all_reasons": reasons if mode == "safe" else [],
        "not_bounded": reasons if mode == "precise" else [],
        "tests": rows, "test_files": files, "test_files_total": len(files),
        "by_basis": dict(sorted(Counter(r["basis"] for r in rows).items())),
        "runner_files": for_runner, "other_runner_files": [f for f in files if f not in for_runner],
        "command": None if run_all else _command(runner, for_runner),
        "changed_code_files": t["code"], "changed_test_files": t["changed_tests"], "ignored_files": sorted(ignored),
        "test_files_with_unproven_calls": dict(list(unproven.items())[:50]),
        "test_files_with_unproven_calls_total": len(unproven),
        "runtime_launch": {
            "launch_sites_total": launch["sites_total"], "launch_sites": launch["examples"],
            "test_files_total": len(launch["tests"]),
            "test_files_added": len(launched) if mode == "safe" else 0,
            "test_files_not_selected": launched[:50] if mode == "precise" else [],
            "test_files_not_selected_total": len(launched) if mode == "precise" else 0,
        },
        "import_reach": {"test_files_not_selected": import_only[:50], "test_files_not_selected_total": len(import_only)},
        "notes": [
            "Selection is by file: every symbol of a changed file is taken as changed.",
            "runtime_launch: test files that hold, or reach, a call that starts a process or loads a module by name "
            "at run time. What such a call runs is not in the bundle, so safe mode selects them for any changed "
            "code file; precise mode lists them as not selected.",
            "test_files_with_unproven_calls are test files of the changed languages, not selected, that hold calls "
            "the analysis could not resolve (anywhere in the file, not necessarily near the change); they may reach "
            "the change. safe mode does not add them: an unresolved call names no target.",
            "import_reach: test files that reach a changed file only through the imports of other files, with no "
            "resolved call. safe mode selects them (basis imports); precise mode lists them as not selected.",
        ],
    }


# ---------------------------------------------------------------------------------------------------- review
def build_change_review(graph: Any, changes: Mapping[str, Mapping[str, Any]], *, depth: int = 8,
                        max_rows: int = 25, max_nodes: int = 20000, index: Optional[AppIndex] = None) -> Dict[str, Any]:
    v = _View(graph, index)
    changed = set(changes)
    violations: Dict[str, List[Dict[str, str]]] = {}
    for rule, f, target in sorted(_violations(graph)):
        violations.setdefault(f, []).append({"rule": rule, "target": target or None})
    regs_by_file: Dict[str, List[Dict[str, Any]]] = {}
    for rid in sorted(v.idx.regs):
        r = v.idx.regs[rid]
        f = _symbol_file(str(r.get("target") or "")) or str(r.get("site_file") or "")
        if f in changed:
            row = r.get("row") if isinstance(r.get("row"), Mapping) else {}
            regs_by_file.setdefault(f, []).append({
                "kind": r.get("kind"), "framework": r.get("framework"), "status": r.get("status"),
                "target": r.get("target"),
                "key": row.get("key") or row.get("route") or (r.get("attributes") or {}).get("key") or r.get("raw")})
    files: List[Dict[str, Any]] = []
    flags: List[Dict[str, Any]] = []
    for f, c in sorted(changes.items()):
        row: Dict[str, Any] = {"file": f, "status": c["status"], "in_bundle": f in v.file_node}
        if c.get("old_path"):
            row["old_path"] = c["old_path"]
        if not row["in_bundle"]:
            row["kind"] = "deleted" if c["status"] == "deleted" else _kind(f)
            files.append(row)
            continue
        rec = graph.nodes[v.file_node[f]]
        symbols = sorted(v.symbols_of.get(f, ()))
        outside: Dict[str, Set[str]] = {}
        for s in symbols:
            for caller, _reason in v.idx.calls_in.get(s, ()):
                if _symbol_file(caller) not in changed:
                    outside.setdefault(s, set()).add(caller)
        ranked = sorted(outside.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        importers = sorted({str(graph.nodes[s].file or s) for s in graph.edges_in.get(v.file_node[f], ())
                            if s in graph.nodes} - {f})
        row.update({
            "language": _lang(rec), "test": is_test_path(f), "sloc": rec.sloc,
            "importers_total": len(importers), "importers": importers[:max_rows],
            "importers_outside_change_total": len([x for x in importers if x not in changed]),
            "symbols_total": len(symbols),
            "touched_symbols": v.touched(f, c.get("lines") or ())[:max_rows],
            "called_from_outside_change": [{"symbol": s, "callers_total": len(cs), "callers": sorted(cs)[:5]}
                                           for s, cs in ranked[:max_rows]],
            "called_from_outside_change_total": len(ranked),
            "registrations": regs_by_file.get(f, [])[:max_rows],
            "registrations_total": len(regs_by_file.get(f, [])),
            "rule_violations": violations.get(f, [])[:max_rows],
        })
        cyc = v.cycle_of.get(v.file_node[f])
        if cyc:
            row["cycle_size"] = len(cyc)
            flags.append({"flag": "in_dependency_cycle", "file": f, "detail": f"cycle of {len(cyc)} files"})
        if len(importers) >= 10 and not row["test"]:
            flags.append({"flag": "widely_imported", "file": f, "detail": f"{len(importers)} files import it"})
        if row["registrations_total"]:
            kinds = Counter(str(r["kind"]) for r in regs_by_file[f])
            flags.append({"flag": "framework_surface", "file": f,
                          "detail": ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))})
        if row["rule_violations"]:
            flags.append({"flag": "violates_architecture_rule", "file": f,
                          "detail": ", ".join(sorted({x["rule"] for x in violations[f]}))})
        if rec.parse_status not in ("ok", "", None):
            flags.append({"flag": "not_fully_parsed", "file": f, "detail": f"parse status {rec.parse_status}"})
        files.append(row)
    t = _tests_for(v, changes, depth=depth, max_nodes=max_nodes, include_candidates=True)
    tests = [{"test_file": f, "basis": b, "depth": d, "through": through}
             for f, (b, d, through) in sorted(t["best"].items(), key=lambda kv: (_BASIS_RANK.get(kv[1][0], 9), kv[1][1], kv[0]))]
    proven = {r["test_file"] for r in tests if r["basis"] not in ("imports", "candidate", "changed")}
    reached_seeds = {r["through"] for r in tests}
    for f in t["code"]:
        mine = v.symbols_of.get(f, set())
        if (mine and not (mine & reached_seeds) and not any(r["through"] == f for r in tests)
                and not any(is_test_path(x) for x in v.import_closure([f]))):
            flags.append({"flag": "no_test_reaches", "file": f,
                          "detail": "no test reaches a symbol of this file through resolved calls or imports"})
    known = [r for r in files if r["in_bundle"]]
    return {
        "schema": REVIEW_SCHEMA,
        "summary": {
            "files_changed": len(files), "files_in_bundle": len(known),
            "files_not_in_bundle": len(files) - len(known),
            "code_files": len(t["code"]), "test_files_changed": len(t["changed_tests"]),
            "symbols_called_from_outside_change": sum(r["called_from_outside_change_total"] for r in known),
            "files_importing_the_change": len({i for r in known for i in r["importers"] if i not in changed}),
            "tests_reaching_the_change": len(tests), "tests_through_resolved_calls": len(proven),
            "flags": dict(sorted(Counter(x["flag"] for x in flags).items())),
        },
        "flags": flags, "files": files,
        "tests": tests[:max_rows * 4], "tests_total": len(tests), "tests_truncated": len(tests) > max_rows * 4,
        "reverse_reach_truncated": t["truncated"],
        "notes": [
            "The bundle must be of the tree after the change.",
            "touched_symbols are leads (basis call_site: a call of the symbol is on a changed line; start_line: the "
            "nearest declaration above it, where the bundle records start lines). Callers and tests are computed "
            "for every symbol of a changed file.",
            "A caller or a test is listed when a resolved call chain or an import reaches the change; an unresolved "
            "call names no target, so absence here is not proof of independence.",
        ],
    }


# ---------------------------------------------------------------------------------------------------- revision check
DEFAULT_FAIL_ON = ("cycles", "rules", "cross_runtime")
CHECK_KINDS = ("cycles", "rules", "cross_runtime", "dead_code", "fidelity")


def _fidelity(graph: Any) -> Dict[str, str]:
    meta = graph.meta if isinstance(graph.meta, Mapping) else {}
    return {str(e.get("language")): str(e.get("fidelity")) for e in meta.get("language_analysis") or ()
            if isinstance(e, Mapping) and e.get("language")}


def build_revision_check(base: Any, head: Any, *, fail_on: Sequence[str] = DEFAULT_FAIL_ON,
                         max_rows: int = 50) -> Dict[str, Any]:
    unknown = sorted(set(fail_on) - set(CHECK_KINDS))
    if unknown:
        raise ValueError(f"unknown check: {', '.join(unknown)} (known: {', '.join(CHECK_KINDS)})")
    diff = build_symbol_diff(base, head, max_rows=max_rows)
    findings: List[Dict[str, Any]] = []

    def add(kind: str, title: str, rows: List[Any], total: int) -> None:
        if total:
            findings.append({"check": kind, "severity": "fail" if kind in fail_on else "warn", "title": title,
                             "count": total, "rows": rows[:max_rows], "rows_truncated": total > len(rows[:max_rows])})

    old_cycles = [set(c) for c in _cycles(base)]
    old_edges, head_edges = _file_edges(base), _file_edges(head)
    new_rows, grown_rows = [], []
    for c in sorted(_cycles(head) - _cycles(base)):
        inside = [o for o in old_cycles if o < set(c)]
        # the dependencies between its members that the base did not have: what closed (or widened) the cycle
        fresh = sorted(f"{a} -> {b}" for a, b in head_edges - old_edges if a in c and b in c)[:20]
        if inside:
            before = max(len(o) for o in inside)
            grown_rows.append({"files": len(c), "was": before, "added": sorted(set(c) - set().union(*inside))[:20],
                               "new_dependencies": fresh})
        elif not any(set(c) < o for o in old_cycles):
            new_rows.append({"files": len(c), "members": list(c)[:20], "new_dependencies": fresh})
    add("cycles", "new dependency cycles", new_rows, len(new_rows))
    add("cycles", "dependency cycles that grew", grown_rows, len(grown_rows))
    arch = diff["architecture"]
    add("rules", "new architecture-rule violations", list(arch["added"]), int(arch["added_total"]))
    xr = diff["cross_runtime"]
    add("cross_runtime", "cross-runtime calls that lost their server", list(xr["broken"]), int(xr["broken_total"]))
    dead = diff["dead_code"]
    add("dead_code", "new unused-code candidates", list(dead["added"]), int(dead["added_total"]))
    rank = {"full": 2, "reduced": 1, "unavailable": 0}
    fb, fh = _fidelity(base), _fidelity(head)
    worse = [{"language": lang, "was": fb[lang], "now": fh[lang]} for lang in sorted(set(fb) & set(fh))
             if rank.get(fh[lang], 2) < rank.get(fb[lang], 2)]
    add("fidelity", "languages analysed with lower fidelity than the base", worse, len(worse))
    status = "fail" if any(f["severity"] == "fail" for f in findings) else "warn" if findings else "pass"
    improved = {"cycles_resolved": diff["summary"]["cycles"]["resolved"],
                "rule_violations_fixed": diff["summary"]["architecture"]["fixed"],
                "dead_code_gone": diff["summary"]["dead_code"]["gone"]}
    return {"schema": CHECK_SCHEMA, "status": status, "fail_on": sorted(fail_on), "findings": findings,
            "improved": improved, "change": diff["summary"], "notes": list(diff.get("notes") or [])}


# ---------------------------------------------------------------------------------------------------- lookups
def find_symbols(graph: Any, query: str, *, limit: int = 30, view: Optional[_View] = None) -> Dict[str, Any]:
    """Symbols whose name contains `query` (case-insensitive); exact names first, then by number of callers."""
    v = view or _View(graph)
    q = query.strip().lower()
    hits: List[Tuple[int, int, str]] = []
    for f, syms in v.symbols_of.items():
        for s in syms:
            if "#<pkgvar:" in s:
                continue                    # a package-level variable's initializer, not a declaration to look up
            qual = s.split("#", 1)[1].lower()
            leaf = re.split(r"\.|::", qual)[-1]
            if q == qual or q == leaf:
                rank = 0
            elif leaf.startswith(q):
                rank = 1
            elif q in qual:
                rank = 2
            elif q in s.lower():
                rank = 3
            else:
                continue
            hits.append((rank, -len(v.idx.calls_in.get(s, ())), s))
    hits.sort()
    rows = [{"symbol": s, "file": _symbol_file(s), "callers": -n, "callees": len(v.idx.calls_out.get(s, ())),
             "test": is_test_path(_symbol_file(s))} for _r, n, s in hits[:limit]]
    return {"schema": "pviz.slice.find.v1", "query": query, "matches": rows, "matches_total": len(hits),
            "matches_truncated": len(hits) > limit,
            "note": "symbols that call or are called (or hold an unresolved call) are known; a declaration nothing "
                    "calls and that calls nothing is not listed"}


def _resolve_symbol(v: _View, symbol: str) -> List[str]:
    known = {s for syms in v.symbols_of.values() for s in syms}
    if symbol in known:
        return [symbol]
    q = symbol.lower()
    exact = sorted(s for s in known if s.split("#", 1)[1].lower() == q or s.lower().endswith("#" + q))
    if exact:
        return exact
    return sorted(s for s in known if re.split(r"\.|::", s.split("#", 1)[1].lower())[-1] == q)


def symbol_neighbors(graph: Any, symbol: str, *, direction: str = "callers", depth: int = 1, limit: int = 50,
                     view: Optional[_View] = None) -> Dict[str, Any]:
    """Callers or callees of a symbol through resolved calls, breadth first up to `depth`, with the call lines of
    the direct ones. `symbol` is an id (`file#Name`), a qualified name or a bare name; several matches are
    listed and none is expanded."""
    if direction not in ("callers", "callees"):
        raise ValueError("direction must be callers or callees")
    v = view or _View(graph)
    matches = _resolve_symbol(v, symbol)
    out: Dict[str, Any] = {"schema": "pviz.slice.neighbors.v1", "query": symbol, "direction": direction,
                           "depth": depth, "resolved": matches[:20], "resolved_total": len(matches)}
    if len(matches) != 1:
        out["rows"] = []
        out["note"] = "no symbol of that name" if not matches else "several symbols match: ask again with one id"
        return out
    start = matches[0]
    step = v.idx.calls_in if direction == "callers" else v.idx.calls_out
    lines: Dict[str, List[int]] = {}
    for e in v.edges:
        a, b = str(e["caller_symbol"]), str(e["callee_symbol"])
        if direction == "callers" and b == start:
            lines.setdefault(a, []).extend(x for x in e.get("lines") or () if isinstance(x, int))
        elif direction == "callees" and a == start:
            lines.setdefault(b, []).extend(x for x in e.get("lines") or () if isinstance(x, int))
    seen = {start: 0}
    q: deque = deque([start])
    rows: List[Dict[str, Any]] = []
    while q:
        cur = q.popleft()
        if seen[cur] >= depth:
            continue
        for other, reason in sorted(step.get(cur, ())):
            if other in seen:
                continue
            seen[other] = seen[cur] + 1
            q.append(other)
            row = {"symbol": other, "file": _symbol_file(other), "depth": seen[other], "reason": reason,
                   "test": is_test_path(_symbol_file(other))}
            if seen[other] == 1 and lines.get(other):
                row["lines"] = sorted(set(lines[other]))[:10]
            rows.append(row)
    rows.sort(key=lambda r: (r["depth"], r["symbol"]))
    unresolved = [r for r in v.idx.site_rows.get(start, ()) if r.get("status") in ("UNRESOLVED", "AMBIGUOUS", "DYNAMIC")]
    out.update({"symbol": start, "rows": rows[:limit], "rows_total": len(rows), "rows_truncated": len(rows) > limit})
    if direction == "callees":
        out["unresolved_call_sites_in_symbol"] = len(unresolved)
    else:
        out["note"] = ("resolved calls only: a call through an untyped receiver, an interface's other "
                       "implementations, reflection or a framework is not an edge (the change review lists framework "
                       "registrations and tests)")
    return out


def file_card(graph: Any, path: str, *, limit: int = 40, view: Optional[_View] = None) -> Dict[str, Any]:
    """One file in brief: what it is, what it holds, who uses it, what it uses, which tests reach it."""
    v = view or _View(graph)
    path = path.replace("\\", "/")
    if path not in v.file_node:
        near = sorted(f for f in v.file_node if f.endswith("/" + path) or f.rsplit("/", 1)[-1] == path)[:10]
        return {"schema": "pviz.slice.file.v1", "file": path, "in_bundle": False, "did_you_mean": near}
    nid = v.file_node[path]
    rec = graph.nodes[nid]
    files = lambda ids: sorted({str(graph.nodes[i].file or i) for i in ids if i in graph.nodes} - {path})
    symbols = sorted(v.symbols_of.get(path, ()))
    t = _tests_for(v, {path: {"status": "modified", "old_path": None, "lines": []}}, depth=6, max_nodes=5000,
                   include_candidates=False)
    tests = sorted(t["best"].items(), key=lambda kv: (_BASIS_RANK.get(kv[1][0], 9), kv[1][1], kv[0]))
    importers, deps = files(graph.edges_in.get(nid, ())), files(graph.edges_out.get(nid, ()))
    cyc = v.cycle_of.get(nid)
    return {
        "schema": "pviz.slice.file.v1", "file": path, "in_bundle": True, "language": _lang(rec), "sloc": rec.sloc,
        "parse_status": rec.parse_status, "test": is_test_path(path),
        "cycle": {"files": len(cyc), "members": list(cyc)[:15]} if cyc else None,
        "node": nid if nid != path else None,
        "symbols": [{"symbol": s.split("#", 1)[1], "callers": len(v.idx.calls_in.get(s, ())),
                     "callees": len(v.idx.calls_out.get(s, ()))}
                    for s in [x for x in symbols if "#<pkgvar:" not in x][:limit]],
        "symbols_total": len(symbols),
        "imported_by": importers[:limit], "imported_by_total": len(importers),
        "imports": deps[:limit], "imports_total": len(deps),
        "tests": [{"test_file": f, "basis": b} for f, (b, _d, _s) in tests[:limit]], "tests_total": len(tests),
    }


# ---------------------------------------------------------------------------------------------------- agent map
def build_agent_map(graph: Any, *, budget_tokens: int = 3000, index: Optional[AppIndex] = None) -> Dict[str, Any]:
    """A map of the repository an agent reads once: where the code is, what is central, what is risky to touch,
    where the tests are, and what the analysis could not see. `markdown` fits `budget_tokens` (4 characters to a
    token): sections are added in order of use and lists cut to fit."""
    v = _View(graph, index)
    nodes = graph.nodes
    code = {f: nodes[n] for f, n in v.file_node.items()}
    by_lang: Counter = Counter()
    sloc_by_lang: Counter = Counter()
    for f, rec in code.items():
        by_lang[_lang(rec) or "other"] += 1
    dirs: Dict[str, Dict[str, int]] = {}
    for nid, rec in nodes.items():
        # lines are recorded per node (for Go, per package): counted once, under the node's own file
        sloc_by_lang[_lang(rec) or "other"] += int(rec.sloc or 0)
        own = str(rec.file or nid)
        parts = own.split("/")
        top = "/".join(parts[:2]) if len(parts) > 2 else (parts[0] if len(parts) > 1 else ".")
        d = dirs.setdefault(top, {"files": 0, "sloc": 0, "tests": 0})
        members = v.node_files.get(nid) or [own]
        d["files"] += len(members)
        d["sloc"] += int(rec.sloc or 0)
        d["tests"] += sum(1 for m in members if is_test_path(m))
    hubs = sorted(((len({s for s in graph.edges_in.get(n, ()) if s in nodes and s != n}), str(nodes[n].file or n))
                   for n in nodes if not is_test_path(str(nodes[n].file or n))), key=lambda x: (-x[0], x[1]))
    hubs = [(n, f) for n, f in hubs if n >= 3]
    called = sorted(((len(c), s) for s, c in v.idx.calls_in.items()
                     if "#" in str(s) and not is_test_path(_symbol_file(str(s)))), key=lambda x: (-x[0], x[1]))
    cycles = sorted({tuple(c) for c in v.cycle_of.values()}, key=lambda c: (-len(c), c))
    regs: Counter = Counter()
    for r in v.idx.regs.values():
        regs[(str(r.get("framework")), str(r.get("kind")))] += 1
    meta = graph.meta if isinstance(graph.meta, Mapping) else {}
    analysis = [e for e in meta.get("language_analysis") or () if isinstance(e, Mapping)]
    cg = graph.call_graph if isinstance(graph.call_graph, Mapping) else {}
    by_language = ((cg.get("summary") or {}).get("by_language") or {}) if isinstance(cg.get("summary"), Mapping) else {}
    calls = {lang: c for lang, c in sorted(by_language.items()) if isinstance(c, Mapping) and c.get("call_sites_total")}
    # the index counts test files per language (a Go node is a package and holds several)
    tests_total = sum(v.idx.test_files_by_language.values()) or sum(1 for f in code if is_test_path(f))
    data = {
        "repository": graph.repo_name, "files": len(code), "sloc": sum(sloc_by_lang.values()),
        "languages": [{"language": k, "files": by_lang[k], "sloc": sloc_by_lang[k]} for k, _ in sloc_by_lang.most_common()],
        "directories": [dict(dir=k, **d) for k, d in sorted(dirs.items(), key=lambda kv: (-kv[1]["sloc"], kv[0]))],
        "hubs": [{"file": f, "imported_by": n} for n, f in hubs[:40]],
        "most_called": [{"symbol": s, "callers": n} for n, s in called[:40]],
        "cycles": [{"files": len(c), "members": list(c)[:12]} for c in cycles[:20]], "cycles_total": len(cycles),
        "framework": [{"framework": fw, "kind": kind, "count": n} for (fw, kind), n in sorted(regs.items())],
        "tests": {"test_files": tests_total, "by_language": dict(sorted(v.idx.test_files_by_language.items()))},
        "analysis": [{"language": e.get("language"), "fidelity": e.get("fidelity"),
                      "degraded": bool(e.get("degraded"))} for e in analysis],
        "calls": {lang: {"sites": c.get("call_sites_total"), "resolved": c.get("RESOLVED_INTERNAL"),
                         "unresolved": c.get("UNRESOLVED"), "external": c.get("EXTERNAL"),
                         "dynamic": c.get("DYNAMIC") or 0} for lang, c in calls.items()},
        "engine": (meta.get("pviz_engine") or {}).get("version") if isinstance(meta.get("pviz_engine"), Mapping) else None,
        "analysis_health": meta.get("analysis_health"),
        "degradations": [{"stage": d.get("stage"), "component": d.get("component"), "reason": str(d.get("reason"))[:160]}
                         for d in meta.get("pipeline_degradations") or () if isinstance(d, Mapping)][:20],
    }
    budget = max(400, int(budget_tokens)) * 4
    parts: List[str] = []

    def room() -> int:
        return budget - sum(len(p) + 1 for p in parts)

    def section(title: str, intro: str, rows: Sequence[str], least: int = 3) -> None:
        head = f"\n## {title}\n{intro}\n" if intro else f"\n## {title}\n"
        if room() < len(head) + sum(len(r) + 1 for r in rows[:least]):
            return
        kept: List[str] = []
        used = len(head)
        share = max(400, budget // 4)        # no list takes more than a quarter of the map
        for r in rows:
            if used + len(r) + 1 > min(room() - 60, share):
                break
            kept.append(r)
            used += len(r) + 1
        if not kept:
            return
        more = f"\n- ({len(rows) - len(kept)} more: ask the bundle)" if len(kept) < len(rows) else ""
        parts.append(head + "\n".join(kept) + more)

    langs = ", ".join(f"{d['language']} {d['files']} files / {d['sloc']:,} lines" for d in data["languages"][:6])
    parts.append(f"# Repository map: {data['repository']}\n\n"
                 f"Generated by PViz from a static analysis (engine {data['engine'] or 'unknown'}). "
                 f"{data['files']:,} files, {data['sloc']:,} source lines: {langs}. "
                 "Paths are relative to the repository root. This is a map, not the code: read the files before "
                 "changing them, and ask the bundle (`pviz query`, or the PViz MCP tools) for callers, tests and "
                 "the effect of a change.")
    section("Where the code is", "Directory, files, source lines, test files.",
            [f"- `{d['dir']}/`: {_n(d['files'], 'file')}, {d['sloc']:,} lines"
             + (f", {_n(d['tests'], 'test file')}" if d["tests"] else "")
             for d in data["directories"]])
    section("Tests", "",
            [f"- {tests_total} test files" + (": " + ", ".join(f"{k} {n}" for k, n in data["tests"]["by_language"].items() if n)
                                              if tests_total else "")], least=1)
    limits = []
    for lang, c in data["calls"].items():
        inrepo = (c["resolved"] or 0) + (c["unresolved"] or 0)
        if inrepo:
            limits.append(f"- {lang}: {round(100 * (c['resolved'] or 0) / inrepo)}% of the calls that can reach "
                          f"repository code are resolved ({c['unresolved']:,} are not)"
                          + (f"; {c['dynamic']:,} more call a function value or computed name decided at run time"
                             if c.get("dynamic") else ""))
    for e in data["analysis"]:
        if e["fidelity"] != "full" or e["degraded"]:
            limits.append(f"- {e['language']}: analysed with {e['fidelity']} fidelity")
    for d in data["degradations"]:
        limits.append(f"- part of the analysis did not complete ({d['stage']}: {d['component']}): {d['reason']}")
    section("What the analysis does not see",
            "An unresolved call names no target: a missing caller or test in an answer is not proof there is none.",
            limits, least=1)
    section("Change with care: files many others import",
            "A change here reaches every importer.",
            [f"- `{h['file']}`: imported by {h['imported_by']} files" for h in data["hubs"]])
    if cycles:
        section("Dependency cycles", f"{_n(len(cycles), 'group')} of files that import each other; a change to one "
                                     "can affect all of its group.",
                [f"- {c['files']} files: " + ", ".join(f"`{m}`" for m in c["members"][:6])
                 + (" ..." if c["files"] > 6 else "") for c in data["cycles"]], least=1)
    section("Most-called functions", "By number of distinct callers (resolved calls).",
            [f"- `{m['symbol']}`: {m['callers']} callers" for m in data["most_called"]])
    if data["framework"]:
        section("Framework wiring", "Routes, handlers, jobs and hooks the frameworks register (not visible as calls).",
                [f"- {r['framework']}: {r['count']} {r['kind']}" for r in data["framework"]], least=1)
    markdown = "\n".join(parts).strip() + "\n"
    return {"schema": MAP_SCHEMA, "budget_tokens": budget_tokens, "markdown_chars": len(markdown),
            "markdown": markdown, **data}


# ---------------------------------------------------------------------------------------------------- markdown
def _n(count: int, one: str, many: Optional[str] = None) -> str:
    return f"{count:,} {one if count == 1 else (many or one + 's')}"


def _review_markdown(r: Mapping[str, Any]) -> str:
    s = r["summary"]
    out = ["## PViz change review", "",
           f"{_n(s['files_changed'], 'file')} changed ({_n(s['code_files'], 'analysed code file')}, "
           f"{_n(s['test_files_changed'], 'test file')}, {s['files_not_in_bundle']} not in the analysis). "
           f"{_n(s['symbols_called_from_outside_change'], 'symbol')} of the change "
           f"{'is' if s['symbols_called_from_outside_change'] == 1 else 'are'} called from outside it, "
           f"{_n(s['files_importing_the_change'], 'other file')} "
           f"import{'s' if s['files_importing_the_change'] == 1 else ''} it, and "
           f"{_n(s['tests_reaching_the_change'], 'test file')} "
           f"reach{'es' if s['tests_reaching_the_change'] == 1 else ''} it "
           f"({s['tests_through_resolved_calls']} through resolved calls)."]
    if r["flags"]:
        out += ["", "### Look at these first", ""]
        out += [f"- **{x['flag'].replace('_', ' ')}**: `{x['file']}` ({x['detail']})" for x in r["flags"][:30]]
    rows = [f for f in r["files"] if f["in_bundle"] and f["called_from_outside_change_total"]]
    if rows:
        out += ["", "### Callers outside the change", "", "| Symbol | Callers | Examples |", "|---|---|---|"]
        shown = 0
        for f in rows:
            for c in f["called_from_outside_change"][:6]:
                if shown >= 30:
                    break
                shown += 1
                out.append(f"| `{c['symbol']}` | {c['callers_total']} | "
                           + ", ".join(f"`{x}`" for x in c["callers"][:2]) + " |")
    touched = [(f["file"], t) for f in r["files"] if f["in_bundle"] for t in f["touched_symbols"]]
    if touched:
        out += ["", "### Symbols on changed lines (leads)", ""]
        out += [f"- `{t['symbol']}` ({t['basis'].replace('_', ' ')})" for _f, t in touched[:30]]
    if r["tests"]:
        out += ["", "### Tests that reach the change", "", "| Test file | How |", "|---|---|"]
        out += [f"| `{t['test_file']}` | {t['basis'].replace('_', ' ')} |" for t in r["tests"][:40]]
        if r["tests_total"] > 40:
            out.append(f"| ... {r['tests_total'] - 40} more | |")
    unknown = [f for f in r["files"] if not f["in_bundle"]]
    if unknown:
        out += ["", "### Not in the analysis", ""]
        out += [f"- `{f['file']}` ({f['kind']})" for f in unknown[:30]]
    out += ["", "<sub>Static analysis of the tree after the change. A caller or test is listed when a resolved call "
                "chain or an import reaches the change; calls the analysis could not resolve name no target.</sub>"]
    return "\n".join(out) + "\n"


def _selection_markdown(r: Mapping[str, Any]) -> str:
    out = ["## PViz test selection", ""]
    if r["run_all"]:
        out += ["**Run the whole suite.** The change is not bounded by the analysis:", ""]
        out += [f"- {x}" for x in r["run_all_reasons"]]
        out.append("")
    out.append(f"{_n(r['test_files_total'], 'test file')} reach{'es' if r['test_files_total'] == 1 else ''} the "
               f"{_n(len(r['changed_code_files']), 'changed code file')} (mode `{r['mode']}`): " + ", ".join(f"{n} {b.replace('_', ' ')}" for b, n in r["by_basis"].items()) + ".")
    rl = r.get("runtime_launch") or {}
    if rl.get("test_files_added"):
        out += ["", f"{_n(rl['test_files_added'], 'test file')} of these {'is' if rl['test_files_added'] == 1 else 'are'} "
                    "selected because "
                    f"{'it starts' if rl['test_files_added'] == 1 else 'they start'} a process or load"
                    f"{'s' if rl['test_files_added'] == 1 else ''} a module by name at run time: the analysis cannot "
                    "see what that runs."]
    elif rl.get("test_files_not_selected_total"):
        out += ["", f"Not selected: {_n(rl['test_files_not_selected_total'], 'test file')} that "
                    f"start{'s' if rl['test_files_not_selected_total'] == 1 else ''} a process or "
                    f"load{'s' if rl['test_files_not_selected_total'] == 1 else ''} a module by name at run time "
                    "(safe mode selects them)."]
    ir = (r.get("import_reach") or {}).get("test_files_not_selected_total")
    if ir:
        out += ["", f"Not selected: {_n(ir, 'test file')} that reach{'es' if ir == 1 else ''} the change only "
                    "through the imports of other files, with no resolved call (safe mode selects "
                    f"{'it' if ir == 1 else 'them'})."]
    if r["command"]:
        out += ["", "```", " ".join(r["command"]), "```"]
    if r["tests"]:
        out += ["", "| Test file | How |", "|---|---|"]
        out += [f"| `{t['test_file']}` | {t['basis'].replace('_', ' ')} |" for t in r["tests"][:60]]
    return "\n".join(out) + "\n"


_SINGULAR = {
    "new dependency cycles": "new dependency cycle", "dependency cycles that grew": "dependency cycle that grew",
    "new architecture-rule violations": "new architecture-rule violation",
    "cross-runtime calls that lost their server": "cross-runtime call that lost its server",
    "new unused-code candidates": "new unused-code candidate",
    "languages analysed with lower fidelity than the base": "language analysed with lower fidelity than the base",
}


def _check_markdown(r: Mapping[str, Any]) -> str:
    mark = {"pass": "passed", "warn": "passed with warnings", "fail": "failed"}[r["status"]]
    c = r["change"]
    out = [f"## PViz revision check: {mark}", "",
           f"Files: {c['files']['added']} added, {c['files']['removed']} removed, {c['files']['changed']} changed. "
           f"Symbols: {c['symbols']['added']} added, {c['symbols']['removed']} removed. "
           f"Calls: {c['call_edges']['added']} added, {c['call_edges']['removed']} removed."]
    for f in r["findings"]:
        title = f["title"] if f["count"] != 1 else _SINGULAR.get(f["title"], f["title"])
        out += ["", f"### {'FAIL' if f['severity'] == 'fail' else 'Warning'}: {f['count']} {title}", ""]
        for row in f["rows"][:15]:
            if "members" in row:
                out.append(f"- {row['files']} files: " + ", ".join(f"`{m}`" for m in row["members"][:8]))
            elif "added" in row and "was" in row:
                out.append(f"- grew from {row['was']} to {row['files']} files; added: "
                           + ", ".join(f"`{m}`" for m in row["added"][:8]))
            if row.get("new_dependencies"):
                out.append("  - new in this revision: " + "; ".join(f"`{e}`" for e in row["new_dependencies"][:6]))
            else:
                out.append("- " + ", ".join(f"{k}: `{v}`" for k, v in row.items() if v is not None))
        if f["count"] > 15:
            out.append(f"- ... {f['count'] - 15} more")
    good = [f"{n} {k.replace('_', ' ')}" for k, n in r["improved"].items() if n]
    if good:
        out += ["", "Improved: " + ", ".join(good) + "."]
    if r["notes"]:
        out += ["", "<sub>" + " ".join(str(n) for n in r["notes"]) + "</sub>"]
    return "\n".join(out) + "\n"


def render_markdown(result: Mapping[str, Any]) -> str:
    schema = result.get("schema")
    if schema == REVIEW_SCHEMA:
        return _review_markdown(result)
    if schema == SELECTION_SCHEMA:
        return _selection_markdown(result)
    if schema == CHECK_SCHEMA:
        return _check_markdown(result)
    if schema == MAP_SCHEMA:
        return str(result["markdown"])
    raise ValueError(f"no Markdown form for {schema}")


# ---------------------------------------------------------------------------------------------------- more lookups
def find_routes(graph: Any, query: str = "", *, limit: int = 40, view: Optional[_View] = None) -> Dict[str, Any]:
    """What the frameworks register (routes, commands, jobs, hooks, providers), filtered by `query` on the route,
    the handler, the kind or the file (case-insensitive; empty lists everything). A single match also gets what
    its handler calls and the tests that reach it."""
    v = view or _View(graph)
    q = query.strip().lower()
    rows: List[Dict[str, Any]] = []
    for rid in sorted(v.idx.regs):
        r = v.idx.regs[rid]
        attrs = r.get("attributes") if isinstance(r.get("attributes"), Mapping) else {}
        route = attrs.get("route") if isinstance(attrs.get("route"), Mapping) else {}
        flat = r.get("row") if isinstance(r.get("row"), Mapping) else {}
        method, path = route.get("method") or flat.get("method"), route.get("path") or flat.get("path")
        row = {"kind": r.get("kind"), "framework": r.get("framework"), "status": r.get("status"),
               "route": f"{method} {path}".strip() if (method or path) else None,
               "key": None if (method or path) else (flat.get("key") or attrs.get("key") or r.get("raw")),
               "handler": r.get("target"),
               "site": f"{r.get('site_file')}:{r.get('site_line')}" if r.get("site_file") else None, "id": rid}
        text = " ".join(str(x) for x in row.values() if x).lower()
        if not q or q in text:
            rows.append({k: val for k, val in row.items() if val is not None})
    rows.sort(key=lambda x: (str(x.get("kind")), str(x.get("route") or x.get("key") or ""), str(x.get("site"))))
    out: Dict[str, Any] = {"schema": "pviz.slice.routes.v1", "query": query, "matches": rows[:limit],
                           "matches_total": len(rows), "matches_truncated": len(rows) > limit,
                           "by_kind": dict(sorted(Counter(str(x["kind"]) for x in rows).items())),
                           "rows_complete": bool(v.idx.framework_complete)}
    if len(rows) == 1 and rows[0].get("handler"):
        handler = str(rows[0]["handler"])
        out["handler_calls"] = sorted({c for c, _reason in v.idx.calls_out.get(handler, ())})[:limit]
        res = v.idx.affected_tests([handler, rows[0]["id"]], depth=8, max_nodes=5000)
        out["tests"] = sorted({str(t["test_file"]) for t in res["tests"]} | {str(t["test_file"]) for t in res["import_bindings"]})[:limit]
    out["note"] = ("status EXACT: the handler is a known function; UNRESOLVED / AMBIGUOUS: the registration was seen "
                   "and its handler could not be bound")
    return out


def dependency_path(graph: Any, source: str, target: str, *, view: Optional[_View] = None) -> Dict[str, Any]:
    """The shortest chain of file dependencies from `source` to `target` (source imports .. imports target), and
    the other way round when there is none: why one file depends on another."""
    v = view or _View(graph)
    a, b = source.replace("\\", "/"), target.replace("\\", "/")
    out: Dict[str, Any] = {"schema": "pviz.slice.path.v1", "source": a, "target": b}
    missing = [f for f in (a, b) if f not in v.file_node]
    if missing:
        out.update({"found": False, "not_in_bundle": missing})
        return out

    def walk(src: str, dst: str) -> Optional[List[str]]:
        start, goal = v.file_node[src], v.file_node[dst]
        prev: Dict[str, Optional[str]] = {start: None}
        q: deque = deque([start])
        while q:
            cur = q.popleft()
            if cur == goal:
                chain = []
                node: Optional[str] = cur
                while node is not None:
                    chain.append(str(graph.nodes[node].file or node))
                    node = prev[node]
                return chain[::-1]
            for nxt in sorted(graph.edges_out.get(cur, ())):
                if nxt not in prev and nxt in graph.nodes:
                    prev[nxt] = cur
                    q.append(nxt)
        return None

    forward, backward = walk(a, b), walk(b, a)
    out.update({"found": bool(forward or backward), "depends_on": forward, "is_depended_on_by": backward})
    if forward and backward:
        out["note"] = "each depends on the other: the two files are in one dependency cycle"
    return out


def cycle_card(graph: Any, path: str, *, limit: int = 60, view: Optional[_View] = None) -> Dict[str, Any]:
    """The dependency cycle a file is in: its members and the dependencies between them (what to cut)."""
    v = view or _View(graph)
    path = path.replace("\\", "/")
    nid = v.file_node.get(path)
    out: Dict[str, Any] = {"schema": "pviz.slice.cycle.v1", "file": path, "in_bundle": nid is not None}
    members = v.cycle_of.get(nid or "")
    if not members:
        out["cycle"] = None
        return out
    inside = set(members)
    edges: Dict[Tuple[str, str], Set[str]] = {}
    for e in graph.edges:
        s, d = graph.nodes.get(e.src), graph.nodes.get(e.dst)
        if s is None or d is None or e.src == e.dst:
            continue
        sf, df = str(s.file or e.src), str(d.file or e.dst)
        if sf in inside and df in inside:
            edges.setdefault((sf, df), set()).add(str(getattr(e, "kind", "") or ""))
    rows = [{"from": a, "to": b, "kinds": sorted(k for k in kinds if k)} for (a, b), kinds in sorted(edges.items())]
    fan = Counter(r["to"] for r in rows)
    out["cycle"] = {"files": len(members), "members": members[:limit], "dependencies": rows[:limit],
                    "dependencies_total": len(rows), "dependencies_truncated": len(rows) > limit,
                    "most_depended_on": [f for f, _n in fan.most_common(5)]}
    out["note"] = ("a cycle ends when every chain of dependencies that leads back is cut; `dependencies` are the "
                   "candidates, each with the kinds of edge (import, call, type reference) that make it")
    return out


def unused_code(graph: Any, prefix: str = "", *, limit: int = 40) -> Dict[str, Any]:
    """Unused-code candidates under a path prefix, most confident first. Candidates, not proof."""
    cq = graph.code_quality if isinstance(graph.code_quality, Mapping) else {}
    dead = cq.get("dead_code") if isinstance(cq.get("dead_code"), Mapping) else {}
    prefix = prefix.replace("\\", "/").strip()
    rows = [d for d in dead.get("top_candidates") or () if isinstance(d, Mapping)
            and str(d.get("file") or "").startswith(prefix)]
    rows.sort(key=lambda d: (-float(d.get("confidence") or 0), str(d.get("file")), str(d.get("symbol"))))
    modules = [m for m in dead.get("dead_module_candidates") or () if isinstance(m, Mapping)
               and str(m.get("file") or m.get("node_id") or "").startswith(prefix)]
    return {"schema": "pviz.slice.unused.v1", "prefix": prefix,
            "candidates": [{"file": d.get("file"), "symbol": d.get("symbol"), "type": d.get("finding_type"),
                            "confidence": d.get("confidence"), "why": str(d.get("reason") or "")[:160]}
                           for d in rows[:limit]],
            "candidates_total": len(rows), "candidates_truncated": len(rows) > limit,
            "bundle_list_truncated": bool(dead.get("top_candidates_truncated")),
            "unused_files": [str(m.get("file") or m.get("node_id")) for m in modules[:limit]],
            "unused_files_total": len(modules),
            "caveat": str(dead.get("caveat") or "candidates with evidence, not confirmed dead code")[:400]}
