#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""pviz: the PViz engine on your machine (2026-12-02). Standard library only; needs Docker.

Everything runs in the backend image (the hosted service's engine with every language helper), offline
(`--network none`): no account, no upload, no network.

    pviz analyze PATH [--out DIR] [--cache DIR]       bundle.json of a directory
    pviz slice [--out FILE] BUNDLE COMMAND [ARGS..]   any slicer command (blast-radius, scc-summary, dead-code, ..)
    pviz diff OLD_BUNDLE NEW_BUNDLE [--out FILE]      symbol-level diff (files, symbols, calls, cycles, joins, ..)
    pviz export BUNDLE --format dot|graphml|mermaid|sarif --to FILE

In the development loop (2026-12-03; these read a bundle and need no Docker when run from a checkout):
    pviz revision [PATH] --base REF                   analyze REF and the working tree, then one report: did the
                                                      structure get worse, what the change touches, tests to run
    pviz check BASE_BUNDLE HEAD_BUNDLE                new cycles, rule violations, broken service calls (exit 1)
    pviz review BUNDLE [--git RANGE | --staged | --diff FILE]     what a change touches, as Markdown for a PR
    pviz tests BUNDLE [--git RANGE | ..] [--runner pytest|jest|go|..]   test files to run, or ALL
    pviz map BUNDLE [--budget TOKENS]                 a repository map for a coding agent
    pviz query BUNDLE find NAME | callers SYMBOL | callees SYMBOL | file PATH       compact JSON answers
    pviz query BUNDLE routes [TEXT] | path FROM TO | cycle PATH | unused [PREFIX]
The bundle given to review / tests is of the tree AFTER the change (run `pviz analyze` first).

The image: --image, or the PVIZ_IMAGE variable, else `pviz-backend:local`, built from this repository with
    docker build -t pviz-backend:local -f backend/Dockerfile backend
`--cache DIR` keeps per-language results between analyses of the same directory: an analysis then recomputes
only the languages whose files changed (the result is the same as a full analysis).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import List, Optional

DEFAULT_IMAGE = "pviz-backend:local"
SLICER = "/app/pviz_engine/slicer/pviz_slice.py"


def _docker() -> str:
    d = shutil.which("docker")
    if not d:
        raise SystemExit("pviz: Docker is required (docker not found on PATH)")
    return d


def _mount(path: Path) -> str:
    """A host path as Docker wants it (forward slashes on Windows too). A `:` in the path (other than a Windows
    drive's) would be read by `docker run -v` as the end of the path, so it is refused."""
    text = str(path.resolve()).replace("\\", "/")
    if ":" in (text[2:] if len(text) > 1 and text[1] == ":" else text):
        raise SystemExit(f"pviz: a path with ':' cannot be mounted: {text}")
    return text


def _inside(child: Path, parent: Path) -> bool:
    try:
        child.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


OUT_DIR = "pviz-out"       # the analysis never reads a directory of this name (analyzer/ignore_policy.py)


def _user() -> List[str]:
    """Run as the caller on POSIX hosts, so the files written to the output directory are theirs."""
    if hasattr(os, "getuid"):
        return ["--user", f"{os.getuid()}:{os.getgid()}", "-e", "HOME=/tmp"]
    return []


def _run(image: str, mounts: List[str], args: List[str], env: Optional[List[str]] = None) -> int:
    cmd = [_docker(), "run", "--rm", "--network", "none", *_user(), "-e", "PYTHONDONTWRITEBYTECODE=1",
           "-e", "PYTHONPATH=/app", *(env or []), *mounts, "-w", "/app", "--entrypoint", "python", image, "-B", *args]
    envx = dict(os.environ, MSYS_NO_PATHCONV="1")   # Git Bash: never rewrite the container paths
    return subprocess.call(cmd, env=envx)


def cmd_analyze(a) -> int:
    src = Path(a.path)
    if not src.is_dir():
        raise SystemExit(f"pviz: {src} is not a directory")
    out = Path(a.out or OUT_DIR)
    # 2026-12-03 (review): output written inside the analysed directory was read by the next analysis (the previous
    # bundle as a source file, and with --cache a key that never repeats). Inside the source, the output directory
    # must be the one name the analysis skips, and the cache may not be there at all.
    if _inside(out, src) and out.resolve().name != OUT_DIR:
        raise SystemExit(f"pviz: --out is inside the analysed directory; use a directory named {OUT_DIR} or one "
                         f"outside {src}")
    if a.cache and _inside(Path(a.cache), src):
        raise SystemExit(f"pviz: --cache is inside the analysed directory; use a directory outside {src}")
    out.mkdir(parents=True, exist_ok=True)
    run = out / "run.json"
    run.unlink(missing_ok=True)       # an earlier run's record is not this run's result
    mounts = ["-v", f"{_mount(src)}:/src:ro", "-v", f"{_mount(out)}:/out"]
    env: List[str] = []
    if a.cache:
        cache = Path(a.cache)
        cache.mkdir(parents=True, exist_ok=True)
        mounts += ["-v", f"{_mount(cache)}:/cache"]
        env += ["-e", "PVIZ_INCREMENTAL_CACHE=/cache"]
    # `--name=<name>`: a directory named `-x` is a value, not an option
    rc = _run(a.image, mounts, ["-m", "services.local_analysis", "/src", "/out", f"--name={src.resolve().name}"], env)
    rec = json.loads(run.read_text(encoding="utf-8")) if run.is_file() else None
    if rec is not None and rec.get("status") == "ok" and rc == 0:
        print(f"pviz: {rec.get('files')} files, health {rec.get('health')}, {rec.get('seconds')} s -> "
              f"{out / 'bundle.json'}")
    elif rec is not None:
        print(f"pviz: analysis failed: {rec.get('error')}", file=sys.stderr)
    else:
        print(f"pviz: the analysis did not finish (exit code {rc}); no result was written", file=sys.stderr)
    return rc if rc else (0 if rec is not None and rec.get("status") == "ok" else 1)


def _bundle_mount(bundle: Path, slot: str) -> List[str]:
    if not bundle.is_file():
        raise SystemExit(f"pviz: {bundle} is not a file")
    return ["-v", f"{_mount(bundle.parent)}:/{slot}:ro"]


def _slice(image: str, bundle: Path, command: str, extra: List[str], out: Path,
           more_mounts: Optional[List[str]] = None) -> int:
    out.parent.mkdir(parents=True, exist_ok=True)
    mounts = _bundle_mount(bundle, "b") + ["-v", f"{_mount(out.parent)}:/o"] + list(more_mounts or ())
    return _run(image, mounts, [SLICER, f"/b/{bundle.name}", command, "-o", f"/o/{out.name}", "--quiet", *extra])


def cmd_slice(a) -> int:
    # 2026-12-03 (review): everything after the command is the slicer's, so an `--out` written there was handed to
    # the slicer with its host path and the result went to the current directory. It is this command's option
    # wherever it is written.
    args, out_arg = list(a.args), a.out
    for i, arg in enumerate(args):
        if arg == "--out" and i + 1 < len(args):
            out_arg = args[i + 1]
            del args[i:i + 2]
            break
        if arg.startswith("--out="):
            out_arg = arg.split("=", 1)[1]
            del args[i]
            break
    out = Path(out_arg or f"{a.command}.json")
    rc = _slice(a.image, Path(a.bundle), a.command, args, out)
    if rc == 0:
        print(f"pviz: {out}")
    return rc


def cmd_diff(a) -> int:
    old, new = Path(a.old), Path(a.new)
    out = Path(a.out or "diff.json")
    rc = _slice(a.image, new, "diff", ["--baseline", f"/base/{old.name}", "--max-rows", str(a.max_rows)], out,
                _bundle_mount(old, "base"))
    if rc == 0:
        s = json.loads(out.read_text(encoding="utf-8"))["result"]["summary"]
        print("pviz: " + json.dumps(s))
    return rc


def cmd_export(a) -> int:
    to = Path(a.to)
    to.parent.mkdir(parents=True, exist_ok=True)
    extra = ["--format", a.format, "--to", f"/x/{to.name}"]
    if a.path_prefix:
        extra += ["--path-prefix", a.path_prefix]
    if a.max_nodes:
        extra += ["--max-nodes", str(a.max_nodes)]
    env_out = to.with_name(to.name + ".export.json")
    rc = _slice(a.image, Path(a.bundle), "export", extra, env_out, ["-v", f"{_mount(to.parent)}:/x"])
    if rc == 0:
        env_out.unlink(missing_ok=True)
        print(f"pviz: {to}")
    return rc


# ------------------------------------------------------------------------------------------ development loop
FLOW_IN_IMAGE = "/app/pviz_engine/slicer/pviz_flow.py"


def _local_flow() -> Optional[Path]:
    """pviz_flow.py of this checkout (standard library only, so it runs on the host's Python), if this file is in
    one."""
    p = Path(__file__).resolve().parent.parent / "backend" / "pviz_engine" / "slicer" / "pviz_flow.py"
    return p if p.is_file() else None


def _flow(image: str, command: str, bundles: List[Path], args: List[str], *, out: Optional[Path] = None,
          diff: Optional[Path] = None, in_image: bool = False) -> int:
    """Runs one pviz_flow command: on the host from a checkout, else in the image with the files mounted."""
    for b in bundles:
        if not b.is_file():
            raise SystemExit(f"pviz: {b} is not a file")
    local = None if in_image else _local_flow()
    if local is not None:
        cmd = [sys.executable, "-I", "-B", str(local), command, *[str(b) for b in bundles], *args]
        if diff is not None:
            cmd += ["--diff", str(diff)]
        if out is not None:
            out.parent.mkdir(parents=True, exist_ok=True)
            cmd += ["-o", str(out)]
        return subprocess.call(cmd)
    mounts: List[str] = []
    inside: List[str] = []
    for i, b in enumerate(bundles):
        mounts += ["-v", f"{_mount(b.parent)}:/b{i}:ro"]
        inside.append(f"/b{i}/{b.name}")
    extra = list(args)
    if diff is not None:
        mounts += ["-v", f"{_mount(diff.parent)}:/d:ro"]
        extra += ["--diff", f"/d/{diff.name}"]
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        mounts += ["-v", f"{_mount(out.parent)}:/o"]
        extra += ["-o", f"/o/{out.name}"]
    return _run(image, mounts, [FLOW_IN_IMAGE, command, *inside, *extra])


def _git(repo: Path, *args: str) -> str:
    git = shutil.which("git")
    if not git:
        raise SystemExit("pviz: git is required for --git / --staged / --base (git not found on PATH)")
    r = subprocess.run([git, "-C", str(repo), *args], capture_output=True, text=True, encoding="utf-8",
                       errors="replace")
    if r.returncode != 0:
        raise SystemExit(f"pviz: git {' '.join(args[:2])} failed: {r.stderr.strip()[:300]}")
    return r.stdout


def _change_text(a, repo: Path) -> str:
    """The change as text pviz_flow reads: the given file, or `git diff` of the range / the index / the working
    tree against HEAD (with files git does not track yet, as added)."""
    if getattr(a, "diff", None):
        return sys.stdin.read() if a.diff == "-" else Path(a.diff).read_text(encoding="utf-8", errors="replace")
    base = ["diff", "--no-ext-diff", "--no-color", "-M"]
    if getattr(a, "staged", False):
        return _git(repo, *base, "--cached")
    if getattr(a, "git", None):
        return _git(repo, *base, a.git)
    return _working_tree_change(repo, "HEAD")


def _working_tree_change(repo: Path, ref: str) -> str:
    text = _git(repo, "diff", "--no-ext-diff", "--no-color", "-M", ref)
    for f in _git(repo, "ls-files", "--others", "--exclude-standard").splitlines():
        if f.strip():
            text += f"diff --git a/{f} b/{f}\n--- /dev/null\n+++ b/{f}\n"
    return text


def _with_change(a, run) -> int:
    """Writes the change to a temporary file and calls run(path)."""
    import tempfile

    repo = Path(getattr(a, "repo", None) or ".")
    with tempfile.TemporaryDirectory(prefix="pviz-change-") as tmp:
        p = Path(tmp) / "change.diff"
        p.write_text(_change_text(a, repo), encoding="utf-8", newline="\n")
        return run(p)


def cmd_review(a) -> int:
    args = ["--format", a.format]
    return _with_change(a, lambda d: _flow(a.image, "review", [Path(a.bundle)], args, diff=d,
                                           out=Path(a.out) if a.out else None, in_image=a.in_image))


def cmd_tests(a) -> int:
    args = ["--mode", a.mode, "--runner", a.runner, "--format", a.format]
    return _with_change(a, lambda d: _flow(a.image, "tests", [Path(a.bundle)], args, diff=d,
                                           out=Path(a.out) if a.out else None, in_image=a.in_image))


def cmd_check(a) -> int:
    return _flow(a.image, "check", [Path(a.base), Path(a.head)], ["--fail-on", a.fail_on, "--format", a.format],
                 out=Path(a.out) if a.out else None, in_image=a.in_image)


def cmd_map(a) -> int:
    return _flow(a.image, "map", [Path(a.bundle)], ["--budget", str(a.budget), "--format", a.format],
                 out=Path(a.out) if a.out else None, in_image=a.in_image)


def cmd_query(a) -> int:
    extra = ["--limit", str(a.limit)] if a.what != "path" else []
    if a.what in ("callers", "callees"):
        extra += ["--depth", str(a.depth)]
    if a.what == "path":
        if not a.target or not a.target2:
            raise SystemExit("pviz: query path needs two files: FROM TO")
        args = [a.target, a.target2]
    elif a.what in ("routes", "unused"):
        args = [a.target] if a.target else []
    else:
        if not a.target:
            raise SystemExit(f"pviz: query {a.what} needs a name or path")
        args = [a.target]
    return _flow(a.image, a.what, [Path(a.bundle)], [*args, *extra], out=Path(a.out) if a.out else None,
                 in_image=a.in_image)


def cmd_revision(a) -> int:
    """Analyzes the base revision (once per commit) and the working tree, then writes one report."""
    import tempfile

    repo = Path(a.path)
    if not repo.is_dir():
        raise SystemExit(f"pviz: {repo} is not a directory")
    out = Path(a.out) if a.out else repo / OUT_DIR
    sha = _git(repo, "rev-parse", "--verify", f"{a.base}^{{commit}}").strip()
    base_dir = out / "base" / sha
    base_bundle = base_dir / "bundle.json"
    name = repo.resolve().name
    if not base_bundle.is_file():
        tmp = Path(tempfile.mkdtemp(prefix="pviz-base-"))
        tree = tmp / name
        _git(repo, "worktree", "add", "--detach", str(tree), sha)
        try:
            rc = cmd_analyze(argparse.Namespace(path=str(tree), out=str(base_dir), cache=None, image=a.image))
        finally:
            _git(repo, "worktree", "remove", "--force", str(tree))
            shutil.rmtree(tmp, ignore_errors=True)
        if rc != 0:
            return rc
    rc = cmd_analyze(argparse.Namespace(path=str(repo), out=str(out), cache=a.cache, image=a.image))
    if rc != 0:
        return rc
    head_bundle = out / "bundle.json"
    change = out / "change.diff"
    change.write_text(_working_tree_change(repo, sha), encoding="utf-8", newline="\n")
    check_md, review_md, tests_txt = out / "check.md", out / "review.md", out / "tests.txt"
    rc_check = _flow(a.image, "check", [base_bundle, head_bundle], ["--fail-on", a.fail_on, "--format", "md"],
                     out=check_md, in_image=a.in_image)
    if rc_check not in (0, 1) or not check_md.is_file():
        return rc_check or 1
    for command, args, target in (("review", ["--format", "md"], review_md),
                                  ("tests", ["--mode", a.mode, "--runner", a.runner, "--format", "paths"], tests_txt)):
        rc = _flow(a.image, command, [head_bundle], args, diff=change, out=target, in_image=a.in_image)
        if rc != 0:
            return rc
    tests = tests_txt.read_text(encoding="utf-8").strip()
    lines = tests.splitlines()
    summary = ("run the whole suite" if tests == "ALL" else f"{len(lines)} test files to run" if lines
               else "no test reaches the change")
    report = out / "revision.md"
    report.write_text(
        f"# Revision report: {name}\n\nBase `{sha[:12]}` ({a.base}) against the working tree. Tests: {summary} "
        f"(`{tests_txt.name}`).\n\n" + check_md.read_text(encoding="utf-8") + "\n"
        + review_md.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
    print(f"pviz: revision check {'FAILED' if rc_check else 'passed'}; {summary} -> {report}")
    return rc_check


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="pviz", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--image", default=os.environ.get("PVIZ_IMAGE", DEFAULT_IMAGE), help="backend image")
    sub = p.add_subparsers(dest="cmd", required=True)
    an = sub.add_parser("analyze", help="analyze a directory")
    an.add_argument("path")
    an.add_argument("--out", default=None, help="output directory (default ./pviz-out)")
    an.add_argument("--cache", default=None, help="incremental cache directory")
    an.set_defaults(fn=cmd_analyze)
    sl = sub.add_parser("slice", help="run a slicer command on a bundle")
    sl.add_argument("bundle")
    sl.add_argument("command")
    sl.add_argument("args", nargs=argparse.REMAINDER)
    sl.add_argument("--out", default=None)
    sl.set_defaults(fn=cmd_slice)
    df = sub.add_parser("diff", help="symbol-level diff of two bundles")
    df.add_argument("old")
    df.add_argument("new")
    df.add_argument("--out", default=None)
    df.add_argument("--max-rows", type=int, default=200)
    df.set_defaults(fn=cmd_diff)
    ex = sub.add_parser("export", help="DOT / GraphML / Mermaid / SARIF")
    ex.add_argument("bundle")
    ex.add_argument("--format", required=True, choices=["dot", "graphml", "mermaid", "sarif"])
    ex.add_argument("--to", required=True)
    ex.add_argument("--path-prefix", default=None)
    ex.add_argument("--max-nodes", type=int, default=0)
    ex.set_defaults(fn=cmd_export)

    def flow_common(sp, change: bool = False) -> None:
        sp.add_argument("--out", default=None, help="write the output to this file instead of printing it")
        sp.add_argument("--in-image", action="store_true", help="run in the backend image even from a checkout")
        if change:
            sp.add_argument("--diff", default=None, help="a diff, `git diff --name-status` output or a list of "
                                                         "paths; - reads stdin")
            sp.add_argument("--git", default=None, metavar="RANGE", help="`git diff RANGE` (e.g. origin/main...HEAD)")
            sp.add_argument("--staged", action="store_true", help="the staged change")
            sp.add_argument("--repo", default=".", help="the repository for --git / --staged (default: here)")

    runners = ["paths", "pytest", "jest", "vitest", "go", "gradle", "maven", "rspec", "phpunit", "dotnet", "cargo"]
    rv = sub.add_parser("review", help="what a change touches (Markdown for a pull request)")
    rv.add_argument("bundle")
    rv.add_argument("--format", choices=["md", "json"], default="md")
    flow_common(rv, change=True)
    rv.set_defaults(fn=cmd_review)
    ts = sub.add_parser("tests", help="test files to run for a change, or ALL")
    ts.add_argument("bundle")
    ts.add_argument("--mode", choices=["safe", "precise"], default="safe")
    ts.add_argument("--runner", default="paths", choices=runners)
    ts.add_argument("--format", choices=["paths", "command", "json", "md"], default="paths")
    flow_common(ts, change=True)
    ts.set_defaults(fn=cmd_tests)
    ck = sub.add_parser("check", help="did the revision make the structure worse (exit 1 when it did)")
    ck.add_argument("base")
    ck.add_argument("head")
    ck.add_argument("--fail-on", default="cycles,rules,cross_runtime",
                    help="comma-separated: cycles, rules, cross_runtime, dead_code, fidelity")
    ck.add_argument("--format", choices=["md", "json"], default="md")
    flow_common(ck)
    ck.set_defaults(fn=cmd_check)
    mp = sub.add_parser("map", help="a repository map for a coding agent")
    mp.add_argument("bundle")
    mp.add_argument("--budget", type=int, default=3000, help="size in tokens")
    mp.add_argument("--format", choices=["md", "json"], default="md")
    flow_common(mp)
    mp.set_defaults(fn=cmd_map)
    qr = sub.add_parser("query", help="compact JSON answers: find / callers / callees / file / routes / path / "
                                      "cycle / unused")
    qr.add_argument("bundle")
    qr.add_argument("what", choices=["find", "callers", "callees", "file", "routes", "path", "cycle", "unused"])
    qr.add_argument("target", nargs="?", default="")
    qr.add_argument("target2", nargs="?", default="")
    qr.add_argument("--depth", type=int, default=1)
    qr.add_argument("--limit", type=int, default=40)
    flow_common(qr)
    qr.set_defaults(fn=cmd_query)
    rn = sub.add_parser("revision", help="analyze a base revision and the working tree; one report")
    rn.add_argument("path", nargs="?", default=".")
    rn.add_argument("--base", required=True, metavar="REF", help="the revision to compare with (commit, branch, tag)")
    rn.add_argument("--out", default=None, help="output directory (default PATH/pviz-out)")
    rn.add_argument("--cache", default=None, help="incremental cache directory for the working-tree analysis")
    rn.add_argument("--fail-on", default="cycles,rules,cross_runtime")
    rn.add_argument("--mode", choices=["safe", "precise"], default="safe")
    rn.add_argument("--runner", default="paths", choices=runners)
    rn.add_argument("--in-image", action="store_true")
    rn.set_defaults(fn=cmd_revision)
    return p


def main(argv: Optional[List[str]] = None) -> int:
    a = build_parser().parse_args(argv)
    return int(a.fn(a) or 0)


if __name__ == "__main__":
    sys.exit(main())
