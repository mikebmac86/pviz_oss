#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""pviz_flow: a bundle in the development loop (2026-12-03). Standard library only; prints to stdout.

    pviz_flow.py review  BUNDLE --diff FILE|-  [--format md|json]
    pviz_flow.py tests   BUNDLE --diff FILE|-  [--mode safe|precise] [--runner NAME] [--format paths|command|json|md]
    pviz_flow.py check   BASE_BUNDLE HEAD_BUNDLE [--fail-on cycles,rules,..] [--format md|json]      exit 1 on fail, 2 on a usage error
    pviz_flow.py map     BUNDLE [--budget TOKENS] [--format md|json]
    pviz_flow.py find    BUNDLE NAME [--limit N]
    pviz_flow.py callers BUNDLE SYMBOL [--depth N] [--limit N]
    pviz_flow.py callees BUNDLE SYMBOL [--depth N] [--limit N]
    pviz_flow.py file    BUNDLE PATH
    pviz_flow.py routes  BUNDLE [TEXT]             what the frameworks register: routes, commands, jobs, hooks
    pviz_flow.py path    BUNDLE FROM_FILE TO_FILE  why one file depends on another
    pviz_flow.py cycle   BUNDLE PATH               the dependency cycle a file is in, and what makes it
    pviz_flow.py unused  BUNDLE [PATH_PREFIX]      unused-code candidates

`--diff` takes a unified diff (`git diff`), `git diff --name-status` output or one path per line; `-` reads stdin.
The bundle is of the tree after the change. See pviz_slicer/tools/workflow.py for what each answer rests on.

`tests --format paths` prints one test file per line, or the single line `ALL` when the change is not bounded by
the analysis and the whole suite should run (safe mode); nothing when no test reaches the change.
`-o FILE` writes the output to a file instead.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

sys.path.insert(0, str(Path(__file__).resolve().parent))

from pviz_slicer.loader import load_bundle  # noqa: E402
from pviz_slicer.tools import workflow as W  # noqa: E402


def _die(message: str) -> None:
    """A usage or input error: exit 2 (exit 1 is a failed revision check)."""
    sys.stderr.write(f"pviz_flow: {message}\n")
    raise SystemExit(2)


def _load(path: str):
    try:
        return load_bundle(path)
    except FileNotFoundError:
        _die(f"no such bundle: {path}")
    except ValueError as e:
        _die(f"{path} is not a bundle: {e}")


def _changes(arg: str):
    try:
        text = sys.stdin.read() if arg == "-" else Path(arg).read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        _die(f"cannot read {arg}: {e}")
    return W.parse_changes(text)


def _emit(a, result, *, text: Optional[str] = None) -> None:
    out = text if text is not None else json.dumps(result, indent=1, sort_keys=False)
    if not out.endswith("\n"):
        out += "\n"
    if a.output:
        Path(a.output).parent.mkdir(parents=True, exist_ok=True)
        Path(a.output).write_text(out, encoding="utf-8", newline="\n")
    else:
        sys.stdout.write(out)


def cmd_review(a) -> int:
    r = W.build_change_review(_load(a.bundle), _changes(a.diff), depth=a.depth, max_rows=a.max_rows)
    _emit(a, r, text=W.render_markdown(r) if a.format == "md" else None)
    return 0


def cmd_tests(a) -> int:
    r = W.build_test_selection(_load(a.bundle), _changes(a.diff), mode=a.mode, runner=a.runner, depth=a.depth)
    if a.format == "json":
        _emit(a, r)
    elif a.format == "md":
        _emit(a, r, text=W.render_markdown(r))
    elif a.format == "command":
        _emit(a, r, text="ALL" if r["run_all"] else " ".join(r["command"] or []))
    else:
        _emit(a, r, text="ALL" if r["run_all"] else "\n".join(r["runner_files"]))
    return 0


def cmd_check(a) -> int:
    fail_on = [x.strip() for x in a.fail_on.split(",") if x.strip()]
    try:
        r = W.build_revision_check(_load(a.base), _load(a.head), fail_on=fail_on, max_rows=a.max_rows)
    except ValueError as e:
        _die(f"{e}")
    _emit(a, r, text=W.render_markdown(r) if a.format == "md" else None)
    return 1 if r["status"] == "fail" else 0


def cmd_map(a) -> int:
    r = W.build_agent_map(_load(a.bundle), budget_tokens=a.budget)
    _emit(a, r, text=r["markdown"] if a.format == "md" else None)
    return 0


def cmd_find(a) -> int:
    _emit(a, W.find_symbols(_load(a.bundle), a.name, limit=a.limit))
    return 0


def cmd_neighbors(a) -> int:
    _emit(a, W.symbol_neighbors(_load(a.bundle), a.symbol, direction=a.cmd, depth=a.depth, limit=a.limit))
    return 0


def cmd_file(a) -> int:
    _emit(a, W.file_card(_load(a.bundle), a.path, limit=a.limit))
    return 0


def cmd_routes(a) -> int:
    _emit(a, W.find_routes(_load(a.bundle), a.text, limit=a.limit))
    return 0


def cmd_path(a) -> int:
    _emit(a, W.dependency_path(_load(a.bundle), a.source, a.target))
    return 0


def cmd_cycle(a) -> int:
    _emit(a, W.cycle_card(_load(a.bundle), a.path, limit=a.limit))
    return 0


def cmd_unused(a) -> int:
    _emit(a, W.unused_code(_load(a.bundle), a.prefix, limit=a.limit))
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pviz_flow", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, *, bundle: bool = True) -> None:
        if bundle:
            sp.add_argument("bundle")
        sp.add_argument("-o", "--output", default=None)

    rv = sub.add_parser("review", help="what a change touches")
    common(rv)
    rv.add_argument("--diff", required=True)
    rv.add_argument("--format", choices=["md", "json"], default="md")
    rv.add_argument("--depth", type=int, default=8)
    rv.add_argument("--max-rows", type=int, default=25)
    rv.set_defaults(fn=cmd_review)

    ts = sub.add_parser("tests", help="tests to run for a change")
    common(ts)
    ts.add_argument("--diff", required=True)
    ts.add_argument("--mode", choices=["safe", "precise"], default="safe")
    ts.add_argument("--runner", choices=sorted(W._RUNNERS), default="paths")
    ts.add_argument("--format", choices=["paths", "command", "json", "md"], default="paths")
    ts.add_argument("--depth", type=int, default=8)
    ts.set_defaults(fn=cmd_tests)

    ck = sub.add_parser("check", help="did the revision make the structure worse")
    ck.add_argument("base")
    ck.add_argument("head")
    common(ck, bundle=False)
    ck.add_argument("--fail-on", default=",".join(W.DEFAULT_FAIL_ON),
                    help=f"comma-separated checks that fail the revision (of {', '.join(W.CHECK_KINDS)})")
    ck.add_argument("--format", choices=["md", "json"], default="md")
    ck.add_argument("--max-rows", type=int, default=50)
    ck.set_defaults(fn=cmd_check)

    mp = sub.add_parser("map", help="a repository map for an agent")
    common(mp)
    mp.add_argument("--budget", type=int, default=3000, help="size of the map in tokens (about 4 characters each)")
    mp.add_argument("--format", choices=["md", "json"], default="md")
    mp.set_defaults(fn=cmd_map)

    fd = sub.add_parser("find", help="symbols by name")
    common(fd)
    fd.add_argument("name")
    fd.add_argument("--limit", type=int, default=30)
    fd.set_defaults(fn=cmd_find)

    for name in ("callers", "callees"):
        nb = sub.add_parser(name, help=f"{name} of a symbol through resolved calls")
        common(nb)
        nb.add_argument("symbol")
        nb.add_argument("--depth", type=int, default=1)
        nb.add_argument("--limit", type=int, default=50)
        nb.set_defaults(fn=cmd_neighbors)

    fl = sub.add_parser("file", help="one file in brief")
    common(fl)
    fl.add_argument("path")
    fl.add_argument("--limit", type=int, default=40)
    fl.set_defaults(fn=cmd_file)

    rt = sub.add_parser("routes", help="framework registrations: routes, commands, jobs, hooks")
    common(rt)
    rt.add_argument("text", nargs="?", default="")
    rt.add_argument("--limit", type=int, default=40)
    rt.set_defaults(fn=cmd_routes)
    ph = sub.add_parser("path", help="why one file depends on another")
    common(ph)
    ph.add_argument("source")
    ph.add_argument("target")
    ph.set_defaults(fn=cmd_path)
    cy = sub.add_parser("cycle", help="the dependency cycle a file is in")
    common(cy)
    cy.add_argument("path")
    cy.add_argument("--limit", type=int, default=60)
    cy.set_defaults(fn=cmd_cycle)
    un = sub.add_parser("unused", help="unused-code candidates under a path prefix")
    common(un)
    un.add_argument("prefix", nargs="?", default="")
    un.add_argument("--limit", type=int, default=40)
    un.set_defaults(fn=cmd_unused)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    sys.exit(main())
