# Running the suites from Git Bash on Windows

The runner scripts (`tests/run_*_tests.sh`, `tests/edge/run_edge_tests.sh`, `dev/phase*/…_startup_faults.sh`)
pass host paths such as `/c/Users/...` to `docker`. Git Bash either rewrites container paths too (`/app`
becomes `C:/Program Files/Git/app`) or, with `MSYS_NO_PATHCONV=1`, rewrites nothing and `docker.exe` rejects
the host paths. `dev/windows/docker` is a shim that converts only host paths (`/c/...`, `/tmp/...`):

```bash
export PATH="$PWD/dev/windows:$PATH" MSYS_NO_PATHCONV=1
bash tests/run_s0_tests.sh pviz-local/backend:dev "$PWD/out/s0" -q
```

Two more things on a clone with `core.autocrlf=true`:

- Build and test from an LF export, not the working tree (fixtures and shell scripts must be LF):
  `git -c core.autocrlf=false archive <tree-ish> | tar -x -C <dir>`. To include uncommitted changes, add them
  to a temporary index (`GIT_INDEX_FILE=<tmp> git read-tree HEAD && git add -A && git write-tree`).
- Run Python against `backend/pviz_engine` with `PYTHONDONTWRITEBYTECODE=1`, so no `__pycache__` is left there.

## Running the engine natively: rebuild the helpers after a pull

The compiled helpers (`goextract`, `rustparser_cli`, `kotlinparser_cli`, `javaparser_cli`) are not in Git. Each build is
recorded in `backend/pviz_engine/tools/HELPER_BUILD_IDENTITY.json` together with a digest of the sources it came from,
and the engine refuses a binary whose recorded sources differ from the ones on disk (it reports it as stale).

So after any pull or checkout that changes files under `backend/pviz_engine/tools/goextract`, `rustparser_cli`,
`kotlinparser_cli` or `javaparser_cli`, rebuild them on Windows from `backend/pviz_engine/saas_analyzer`:

    python -m analyzer.helper_build_identity build
    python -m analyzer.helper_build_identity check

`build` needs Go, Rust and a JDK on the machine. It rewrites the manifest in your working tree, so a change to that file
shows up in `git status`; do not commit it unless you mean to update the Windows records. Runs through the Docker image
(`cli/pviz.py`, `dev/local-stack.sh`) are not affected: the image build does this itself.
