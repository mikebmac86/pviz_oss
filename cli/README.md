# pviz on your machine

`cli/pviz.py` runs the PViz engine locally and puts the result to work while you develop. It needs Python 3.9+
and, for the analysis itself, Docker with the backend image:

    docker build -t pviz-backend:local -f backend/Dockerfile backend

The CLI uses whatever image that tag points at and does not check it against your checkout. After pulling changes under
`backend/`, run the same command again so the analysis runs the code you have.

Everything runs offline (`--network none`): no account, no upload.

## Analyze

    python cli/pviz.py analyze PATH [--out DIR] [--cache DIR]

writes `bundle.json` to `PATH/pviz-out` by default. Add `pviz-out/` to the
repository's `.gitignore`. The analysis never reads a directory of that name.

## Check a revision while you work

    python cli/pviz.py revision . --base main

analyzes the base commit (once per commit, from a clean worktree) and the working tree, and writes
`pviz-out/revision.md`:

- **Revision check**: what the change made worse. It fails (exit code 1) on a new dependency cycle or one that
  grew, a new violation of an architecture rule (`.pviz/rules.yml`), or a call between services that lost its
  server. New unused-code candidates and languages analysed with lower fidelity are warnings. Choose what fails
  with `--fail-on cycles,rules,cross_runtime,dead_code,fidelity`.
- **Change review**: per changed file, who calls it from outside the change, who imports it, the framework
  routes and handlers it registers, and the tests that reach it.
- **Tests to run**: `pviz-out/tests.txt`, one test file per line, or the single line `ALL`.

The same pieces on their own, from bundles you already have:

    python cli/pviz.py check BASE_BUNDLE HEAD_BUNDLE          # exit 1 when the revision fails
    python cli/pviz.py review BUNDLE --git origin/main...HEAD # Markdown, e.g. for a pull-request comment
    python cli/pviz.py tests BUNDLE --staged --runner pytest --format command

`review` and `tests` read the bundle of the tree **after** the change. The change comes from `--git RANGE`,
`--staged`, `--diff FILE` (a diff, `git diff --name-status` output or a list of paths; `-` reads stdin) or, with
none of them, the working tree against `HEAD` including files git does not track yet.

### What the test selection promises

Selection is by file: every function of a changed file counts as changed, so the list over-approximates.

| How a test is reached | In `--mode safe` (default) | In `--mode precise` |
|---|---|---|
| A chain of resolved calls or framework hops | yes | yes |
| It imports a changed file, directly or through other files | yes | no |
| A call whose receiver type is unknown (a candidate) | yes | no |
| The test file itself changed | yes | yes |
| It starts a process or loads a module by name at run time, or calls code that does | yes | no |

Safe mode prints `ALL` when the bundle cannot bound the change: a build, dependency or test-configuration file
changed, a source file was deleted, a changed file is not one the analysis reads, or the bundle holds no tests of
a changed language. Precise mode never says `ALL`; it is a ranking for a quick local run, not a guarantee.

A test that runs the code in a child process (`subprocess`, `child_process`, `os/exec`) or through a loader that
finds a module by name (`importlib`) reaches it by no call and no import. The analysis cannot see what such a
launch runs, so safe mode selects every test file that holds one or reaches one, for any changed code file;
precise mode says how many it left out. Recognised launchers are listed in the module docstring of
`pviz_slicer/tools/workflow.py`; a launcher imported under another name, JavaScript `import(..)` and
`new Worker(..)`, and Ruby backticks are not.

A call the analysis could not resolve names no target. A test that reaches the change only through such a call
is not selected in either mode; the JSON output (`--format json`) lists the test files that hold unresolved
calls.

### In CI

A sketch for a pull-request job (not a workflow of this repository; copy and adapt):

    python cli/pviz.py revision . --base "origin/$BASE_BRANCH" --runner pytest || failed=1
    cat pviz-out/revision.md >> "$GITHUB_STEP_SUMMARY"
    if [ "$(cat pviz-out/tests.txt)" = ALL ]; then pytest; else pytest $(cat pviz-out/tests.txt); fi
    exit ${failed:-0}

Keep `pviz-out/base/` in a cache keyed by the base commit and the base is analyzed once.

## For a coding agent

    python cli/pviz.py map BUNDLE --budget 3000 --out AGENTS-map.md

writes a repository map sized to a token budget: where the code is, which files many others import, the
dependency cycles, the most-called functions, the framework wiring, the tests, and what the analysis could not
see. Point the agent's instruction file at it.

Compact JSON answers for an agent that can run commands:

    python cli/pviz.py query BUNDLE find NAME
    python cli/pviz.py query BUNDLE callers SYMBOL [--depth 2]
    python cli/pviz.py query BUNDLE callees SYMBOL
    python cli/pviz.py query BUNDLE file PATH
    python cli/pviz.py query BUNDLE routes [TEXT]         # routes, commands, jobs and hooks the frameworks register
    python cli/pviz.py query BUNDLE path FROM_FILE TO_FILE   # why one file depends on another
    python cli/pviz.py query BUNDLE cycle PATH            # the dependency cycle a file is in, and what makes it
    python cli/pviz.py query BUNDLE unused [PATH_PREFIX]  # unused-code candidates

These read the bundle with the standard library only and need no Docker when run from this checkout. The MCP
server in the `pviz-mcp-server` repository offers the same answers as tools.

Limits to keep in mind when reading an answer: callers and callees are resolved calls only, so a missing caller
is not proof that there is none; a call on an interface is bound to the interface's method, not to the
implementations that may run; changed symbols in a review are leads (a bundle records where functions start for
Python and where calls are for every language).

## Everything else

    python cli/pviz.py slice BUNDLE COMMAND [ARGS..]      # any slicer command (blast-radius, dead-code, ..)
    python cli/pviz.py diff OLD_BUNDLE NEW_BUNDLE         # the full symbol-level diff as JSON
    python cli/pviz.py export BUNDLE --format dot|graphml|mermaid|sarif --to FILE
