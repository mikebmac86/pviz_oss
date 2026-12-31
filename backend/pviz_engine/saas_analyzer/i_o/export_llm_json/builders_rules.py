# SPDX-License-Identifier: AGPL-3.0-only
# i_o/export_llm_json/builders_rules.py
"""Architecture rules and coupling metrics (2026-12-02), added to the bundle's `architecture` section.

coupling   one row per directory that holds analyzed files, over the structural file graph (the edges cycle
           detection uses):
             files          analyzed files directly in the directory
             afferent (Ca)  files OUTSIDE the directory that depend on a file in it
             efferent (Ce)  files outside the directory that a file in it depends on
             instability    Ce / (Ca + Ce)  (0: only depended on; 1: only depends; null without either)
rules      read from the analyzed repository's `.pviz/rules.yml` (`.yaml`, `.json`), when present:

    rules:
      - name: ui-does-not-touch-db
        forbid: {from: "src/ui/**", to: "src/db/**"}
      - name: domain-is-self-contained
        allow_only: {from: "src/domain/**", to: ["src/domain/**", "src/shared/**"]}
      - name: core-is-acyclic
        no_cycles: "src/core/**"
      - name: no-god-module
        max_fan_in: {path: "src/**", limit: 40}

           Patterns are repository-relative paths; `*` matches within one path segment, `**` across segments.
           `forbid`: a dependency from a `from` file to a `to` file is a violation. `allow_only`: a dependency from a
           `from` file to an analyzed file matching none of `to` is a violation (external packages are not files of
           the graph and never count). `no_cycles`: each import cycle among the matching files is one violation per
           member. `max_fan_in`: a matching file with more importing files than `limit`.
           The section reports `rules.source` (the file read), `rules.declared`, `violations` (sorted), and
           `rules.errors` for a rule it could not read; a broken rules file never fails the analysis.

Limits (2026-12-03; the rules file is written by the repository's author, so it is untrusted input): the file is
read up to 256 KB and never through a symbolic link; at most 100 rules, 32 patterns per rule side, 256 characters and
32 path segments per pattern; `**` must be a whole path segment (`src/**/x.py`, not `src**x`). Patterns are matched
segment by segment without regular expressions, so no pattern can make matching slow. A rule's `spec` is recorded in
the bundle as plain JSON values of bounded size (a YAML date, set or deeply nested alias is an error of that rule),
and each rule keeps at most 2,000 violations in memory (the totals stay exact). Rule evaluation stops after 30
seconds; the rules not evaluated by then are listed in `rules.errors`.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import json
import math
import time
from functools import lru_cache
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Set, Tuple

RULE_FILES = (".pviz/rules.yml", ".pviz/rules.yaml", ".pviz/rules.json")
RULE_KINDS = ("forbid", "allow_only", "no_cycles", "max_fan_in")
_MAX_VIOLATIONS = 2000


_MAX_FILE_BYTES = 256 * 1024
_MAX_RULES = 100
_MAX_PATTERNS = 32
_MAX_PATTERN_CHARS = 256
_MAX_PATTERN_SEGMENTS = 32
_MAX_SPEC_NODES = 200
_EVAL_BUDGET_SECONDS = 30.0


def _normal(pattern: str) -> str:
    """The pattern as a repository-relative path: surrounding blanks, a leading `./` and outer slashes removed
    (`.github/**` keeps its dot; 2026-12-03: `lstrip("./")` removed it and the rule matched nothing)."""
    p = pattern.strip()
    while p.startswith("./"):
        p = p[2:]
    return p.strip("/")


@lru_cache(maxsize=512)
def _segments(pattern: str) -> Tuple[str, ...]:
    p = _normal(pattern)
    if not p:
        raise ValueError("an empty pattern")
    if len(p) > _MAX_PATTERN_CHARS:
        raise ValueError(f"a pattern longer than {_MAX_PATTERN_CHARS} characters")
    segs = tuple(p.split("/"))
    if len(segs) > _MAX_PATTERN_SEGMENTS:
        raise ValueError(f"a pattern with more than {_MAX_PATTERN_SEGMENTS} path segments")
    for seg in segs:
        if "**" in seg and seg != "**":
            raise ValueError(f"`**` must be a whole path segment (in `{p[:80]}`)")
    return segs


def _segment_matches(pat: str, text: str) -> bool:
    """`*` any run of characters, `?` one character, within one path segment. The usual two-pointer wildcard match:
    at most len(pat) * len(text) steps, no regular expression."""
    i = j = 0
    star = mark = -1
    while j < len(text):
        if i < len(pat) and (pat[i] == "?" or (pat[i] != "*" and pat[i] == text[j])):
            i += 1
            j += 1
        elif i < len(pat) and pat[i] == "*":
            star, mark = i, j
            i += 1
        elif star != -1:
            i, mark = star + 1, mark + 1
            j = mark
        else:
            return False
    while i < len(pat) and pat[i] == "*":
        i += 1
    return i == len(pat)


def _glob_matches(segs: Sequence[str], path: str) -> bool:
    """`**` (a whole segment) matches any number of directories, and at the end of a pattern everything below.
    Reachable pattern positions are carried along the path's segments, so the work is segments x segments."""
    parts = path.split("/")
    n = len(segs)

    def close(states: Set[int]) -> Set[int]:
        # a `**` that is not the last segment may match no directory at all
        out = set(states)
        for i in sorted(states):
            while i < n - 1 and segs[i] == "**":
                i += 1
                out.add(i)
        return out

    states = close({0})
    for part in parts:
        nxt: Set[int] = set()
        for i in states:
            if i >= n:
                continue
            if segs[i] == "**":
                nxt.add(i)          # one more directory (or, at the end, the rest of the path)
                if i == n - 1:
                    nxt.add(n)
            elif _segment_matches(segs[i], part):
                nxt.add(i + 1)
        states = close(nxt)
        if not states:
            return False
    return n in states


def path_matches(path: str, patterns: Iterable[str]) -> bool:
    """`src/ui/**` matches `src/ui/a.ts` and `src/ui/x/b.ts`; a pattern without a wildcard also matches everything
    under it as a directory. A pattern outside the limits raises ValueError (reported as the rule's error)."""
    for pat in patterns:
        segs = _segments(str(pat))
        if _glob_matches(segs, path):
            return True
        plain = "/".join(segs)
        if not any(c in plain for c in "*?") and path.startswith(plain + "/"):
            return True
    return False


def structural_graph(nodes: Mapping[str, Any], edges: Iterable[Mapping[str, Any]]) -> Dict[str, Set[str]]:
    out: Dict[str, Set[str]] = {str(n): set() for n in nodes}
    for e in edges:
        if not isinstance(e, Mapping) or e.get("structural") is False:
            continue
        s, d = str(e.get("src") or ""), str(e.get("dst") or "")
        if s in out and d in out and s != d:
            out[s].add(d)
    return out


def build_coupling(graph: Mapping[str, Set[str]]) -> List[Dict[str, Any]]:
    def parent(f: str) -> str:
        return str(PurePosixPath(f).parent) if "/" in f else "."

    files_in: Dict[str, int] = {}
    ca: Dict[str, Set[str]] = {}
    ce: Dict[str, Set[str]] = {}
    for f, deps in graph.items():
        d = parent(f)
        files_in[d] = files_in.get(d, 0) + 1
        for t in deps:
            td = parent(t)
            if td != d:
                ce.setdefault(d, set()).add(t)
                ca.setdefault(td, set()).add(f)
    rows = []
    for d in sorted(files_in):
        a, e = len(ca.get(d, ())), len(ce.get(d, ()))
        rows.append({"directory": d, "files": files_in[d], "afferent": a, "efferent": e,
                     "instability": round(e / (a + e), 3) if a + e else None})
    return rows


def _sccs(graph: Mapping[str, Set[str]], keep: Set[str]) -> List[List[str]]:
    """Strongly connected components (size > 1) of the subgraph on `keep` (iterative Tarjan)."""
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on: Set[str] = set()
    stack: List[str] = []
    out: List[List[str]] = []
    counter = [0]
    for root in sorted(keep):
        if root in index:
            continue
        work = [(root, iter(sorted(d for d in graph.get(root, ()) if d in keep)))]
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        on.add(root)
        while work:
            v, it = work[-1]
            nxt = next(it, None)
            if nxt is not None:
                if nxt not in index:
                    index[nxt] = low[nxt] = counter[0]
                    counter[0] += 1
                    stack.append(nxt)
                    on.add(nxt)
                    work.append((nxt, iter(sorted(d for d in graph.get(nxt, ()) if d in keep))))
                elif nxt in on:
                    low[v] = min(low[v], index[nxt])
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    out.append(sorted(comp))
    return sorted(out)


def load_rules(repo_root: Optional[Path]) -> Tuple[Optional[str], List[Dict[str, Any]], List[str]]:
    """(source file, rules, errors) of the repository's rules file."""
    if repo_root is None:
        return None, [], []
    for rel in RULE_FILES:
        p = Path(repo_root) / rel
        if p.is_symlink():
            return rel, [], [f"{rel}: a symbolic link is not read"]
        if not p.is_file():
            continue
        try:
            if p.stat().st_size > _MAX_FILE_BYTES:
                return rel, [], [f"{rel}: larger than {_MAX_FILE_BYTES // 1024} KB"]
            text = p.read_text(encoding="utf-8")
            if rel.endswith(".json"):
                data = json.loads(text)
            else:
                import yaml  # PyYAML (constraints.txt)

                data = yaml.safe_load(text)
        except Exception as e:
            swallowed("i_o/export_llm_json/builders_rules:load_rules", e)
            return rel, [], [f"{rel}: {type(e).__name__}: {str(e)[:200]}"]
        raw = data.get("rules") if isinstance(data, Mapping) else None
        if not isinstance(raw, list):
            return rel, [], [f"{rel}: expected a top-level `rules:` list"]
        rules, errors = [], []
        if len(raw) > _MAX_RULES:
            errors.append(f"{rel}: {len(raw)} rules; the first {_MAX_RULES} are read")
        for i, r in enumerate(raw[:_MAX_RULES]):
            if not isinstance(r, Mapping):
                errors.append(f"rule {i}: not a mapping")
                continue
            given = r.get("name")
            name = (str(given)[:120] if isinstance(given, (str, int)) and not isinstance(given, bool) and str(given)
                    else f"rule-{i + 1}")
            kinds = [k for k in RULE_KINDS if k in r]
            if len(kinds) != 1:
                errors.append(f"rule {i} ({name}): exactly one of {', '.join(RULE_KINDS)} expected")
                continue
            try:
                spec = _plain(r[kinds[0]], [_MAX_SPEC_NODES], 0)
            except ValueError as e:
                errors.append(f"rule {name}: {e}")
                continue
            rules.append({"name": name, "kind": kinds[0], "spec": spec})
        return rel, rules, errors
    return None, [], []


def _plain(v: Any, budget: List[int], depth: int) -> Any:
    """The value as plain JSON (strings, integers, booleans, null, lists and string-keyed mappings of them), at most
    three levels deep and `_MAX_SPEC_NODES` values in all. Anything else (a YAML date, set or binary, a float that
    is not finite, an alias nested deeper) is a ValueError: the spec is written into the bundle, and a value JSON
    cannot hold would fail the whole export (2026-12-03)."""
    budget[0] -= 1
    if budget[0] < 0:
        raise ValueError("the rule is too large")
    if v is None or isinstance(v, (bool, int)):
        return v
    if isinstance(v, str):
        if len(v) > 1024:
            raise ValueError("a value longer than 1024 characters")
        return v
    if isinstance(v, float):
        if not math.isfinite(v):
            raise ValueError("a number that is not finite")
        return v
    if depth >= 3:
        raise ValueError("values nested more than three levels deep")
    if isinstance(v, (list, tuple)):
        return [_plain(x, budget, depth + 1) for x in v]
    if isinstance(v, Mapping):
        out = {}
        for k, x in v.items():
            if not isinstance(k, str):
                raise ValueError("a key that is not a string")
            out[k] = _plain(x, budget, depth + 1)
        return out
    raise ValueError(f"a value of type {type(v).__name__} (strings, integers and lists of strings are expected)")


def _as_list(v: Any) -> List[str]:
    if isinstance(v, str):
        out = [v]
    elif isinstance(v, (list, tuple)):
        if not all(isinstance(x, str) for x in v):
            raise ValueError("patterns must be strings")
        out = list(v)
    else:
        out = []
    if len(out) > _MAX_PATTERNS:
        raise ValueError(f"more than {_MAX_PATTERNS} patterns")
    for pat in out:
        _segments(pat)          # raises for a pattern outside the limits
    return out


def _field(spec: Any, key: str) -> Any:
    if not isinstance(spec, Mapping):
        raise ValueError("a mapping is expected")
    return spec.get(key)


def evaluate_rules(graph: Mapping[str, Set[str]], rules: Sequence[Mapping[str, Any]]
                   ) -> Tuple[List[Dict[str, Any]], List[str], Dict[str, int]]:
    """(violations kept, errors, exact violation count by rule). Each rule keeps its first `_MAX_VIOLATIONS`
    violations in (file, target) order, which holds every row of the first `_MAX_VIOLATIONS` overall."""
    violations: List[Dict[str, Any]] = []
    errors: List[str] = []
    totals: Dict[str, int] = {}
    importers: Dict[str, Set[str]] = {}
    for f, deps in graph.items():
        for t in deps:
            importers.setdefault(t, set()).add(f)
    files = sorted(graph)
    started = time.monotonic()
    for r in rules:
        name, kind, spec = r["name"], r["kind"], r["spec"]
        if time.monotonic() - started > _EVAL_BUDGET_SECONDS:
            errors.append(f"rule {name}: not evaluated (the rules took longer than {int(_EVAL_BUDGET_SECONDS)} s)")
            continue
        kept: List[Dict[str, Any]] = []
        count = 0

        def add(row: Dict[str, Any]) -> None:
            nonlocal count
            count += 1
            if len(kept) < _MAX_VIOLATIONS:
                kept.append(row)

        try:
            if kind in ("forbid", "allow_only"):
                src, dst = _as_list(_field(spec, "from")), _as_list(_field(spec, "to"))
                if not src or not dst:
                    raise ValueError("`from` and `to` are required")
                targets = {f for f in files if path_matches(f, dst)}
                shown = ", ".join(dst[:5]) + (", ..." if len(dst) > 5 else "")
                verb = "must not depend on" if kind == "forbid" else f"may only depend on {shown}; it depends on"
                for f in files:
                    if not graph[f] or not path_matches(f, src):
                        continue
                    for t in sorted(graph[f]):
                        if (t in targets) == (kind == "forbid"):
                            add({"rule": name, "kind": kind, "file": f, "target": t,
                                 "message": f"[{name}] {f} {verb} {t}"})
            elif kind == "no_cycles":
                pats = _as_list(spec)
                if not pats:
                    raise ValueError("a path pattern is required")
                keep = {f for f in files if path_matches(f, pats)}
                rows = []
                for comp in _sccs(graph, keep):
                    for f in comp:
                        rows.append({"rule": name, "kind": kind, "file": f, "target": None, "cycle": comp,
                                     "message": f"[{name}] {f} is in an import cycle of {len(comp)} files: "
                                                + ", ".join(comp[:8]) + (", ..." if len(comp) > 8 else "")})
                for row in sorted(rows, key=lambda v: v["file"]):
                    add(row)
            elif kind == "max_fan_in":
                pats, limit = _as_list(_field(spec, "path")), _field(spec, "limit")
                if not pats or not isinstance(limit, int) or isinstance(limit, bool):
                    raise ValueError("`path` and an integer `limit` are required")
                for f in files:
                    n = len(importers.get(f, ()))
                    if n > limit and path_matches(f, pats):
                        add({"rule": name, "kind": kind, "file": f, "target": None, "fan_in": n,
                             "message": f"[{name}] {f} is imported by {n} files (limit {limit})"})
        except Exception as e:
            swallowed("i_o/export_llm_json/builders_rules:evaluate_rules", e)
            errors.append(f"rule {name}: {str(e)[:200]}")
            continue
        violations.extend(kept)
        if count:
            totals[name] = totals.get(name, 0) + count
    violations.sort(key=lambda v: (v["rule"], v["file"], str(v.get("target") or "")))
    return violations, errors, totals


def build_rules_and_coupling(*, nodes: Mapping[str, Any], edges: Iterable[Mapping[str, Any]],
                             repo_root: Optional[Path]) -> Dict[str, Any]:
    graph = structural_graph(nodes, edges)
    source, rules, load_errors = load_rules(repo_root)
    violations, eval_errors, by_rule = evaluate_rules(graph, rules)
    total = sum(by_rule.values())
    return {
        "coupling": build_coupling(graph),
        "rules": {"source": source, "declared": [{"name": r["name"], "kind": r["kind"], "spec": r["spec"]} for r in rules],
                  "errors": load_errors + eval_errors, "violations_total": total,
                  "violations_by_rule": dict(sorted(by_rule.items()))},
        "violations": violations[:_MAX_VIOLATIONS],
        **({"violations_truncated": True} if total > _MAX_VIOLATIONS else {}),
    }
