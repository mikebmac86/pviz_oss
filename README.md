# PViz Generator

PViz is a static-analysis and repository-exploration tool for understanding an unfamiliar codebase: what is in
it, how the pieces depend on each other, who calls what, and where the structure looks wrong. It analyzes a
repository without running its code and writes a **bundle**: one JSON file with the repository's files, the
dependencies between them, a function-level call graph, framework routes and handlers, calls between services,
dependency cycles and unused-code candidates. The same engine runs in two ways:

- **On your machine**, offline, through `cli/pviz.py` (Docker with the backend image). See [`cli/README.md`](cli/README.md).
- **As a hosted service**: a FastAPI backend with queue workers and a Next.js frontend. See [`deploy/README.md`](deploy/README.md).

PViz runs in production as a free hosted service at <https://pvizgenerator.com>: it analyzes GitHub, GitLab.com
and Bitbucket Cloud repositories, public or private, within fair-use limits. This repository is what runs there.
[`docs/STATUS.md`](docs/STATUS.md) says what state it is in and what is open. The site has interactive demos
and written showcase reports of real open-source projects analyzed with PViz, the quickest way to see what a
bundle looks like.

## What it looks like

These are screenshots of the public demos and the [Explorer](https://pvizgenerator.com/explorer); every number
comes from a real analysis of an open-source project (credits in [`NOTICE`](NOTICE)).

| | |
|---|---|
| ![Twenty files of pallets/flask in one import cycle](docs/images/import-cycle.png) | ![Explorer: one file, what it depends on and what depends on it](docs/images/explorer-file.png) |
| *Import cycle in pallets/flask: which files tie each other together.* | *Explorer: a file in pallets/click, its dependencies, dependents and import cycle.* |

![At a glance: call resolution and where the lines of code are](docs/images/at-a-glance.png)

![Call resolution for production code and test code](docs/images/call-resolution.png)

## What it does

| Capability | Use |
|---|---|
| Repository map and file dependencies | See the shape of an unfamiliar codebase and which parts are coupled |
| Function-level call graph | Follow an execution path; see callers and callees |
| Framework routes and handlers | Find the endpoints of a service and the code behind each |
| Calls between services | See how the services of a system reach each other |
| Dependency cycles | Locate circular dependencies |
| Unused-code *candidates* | Start a cleanup. These are candidates, not verdicts: reflection and framework entry points can hide callers |
| Revision check, change review, test selection (`cli/pviz.py`) | See what a change touches and which tests are worth running |
| Structured JSON output | Feed the analysis to your own tools |

Call edges are measured, and the numbers are public: per language precision, estimated recall and how weak
the evidence is are in [`docs/LANGUAGE_SUPPORT.md`](docs/LANGUAGE_SUPPORT.md). In short: when PViz asserts an edge it is
almost always right, but it deliberately leaves calls open rather than guess, so it misses some edges (a lot of them in
a few languages). Calls whose target is chosen at run time are reported as `DYNAMIC`, never as edges.

## What people use it for

- **Getting oriented in code you did not write.** Open the repository map and the Explorer to see the folders, the
  files that many others depend on, and the entry points before reading any source.
- **Checking what a change touches.** Revision check and change review list the files and functions a change reaches
  and the tests worth running (`cli/pviz.py`).
- **Finding structural problems.** Import cycles, files that everything depends on, and unused-code candidates.
- **Giving an assistant a map of a repository.** The bundle is structured JSON that a tool, or a model through the
  [MCP server](#related-repository), can query instead of reading the whole tree.

## Example output

A bundle is one `bundle.json`. These are the top-level sections of a real one, from the `jq` demo in
`frontend/public/demos/2026-12-12/jq/jq-full.zip` (an analysis of [jqlang/jq](https://github.com/jqlang/jq)):

| Section | Holds |
|---|---|
| `meta`, `summary` | When and how it was made, the languages found, counts, lines of code, hotspots |
| `nodes` | One entry per file: language, size, how many files import it and how many it imports |
| `edges` | Dependencies between files, with their kind and a confidence |
| `architecture` | Hubs, entry points, cycles, clusters, isolated files, test association, coupling |
| `code_quality` | Dead-code and duplicate-code candidates |
| `call_graph` | Function-level call edges, the calls left open, and the resolution diagnostics |
| `framework` | Framework detections, routes and handlers |
| `guide` | Instructions for whoever reads the bundle: what each section means and how far to trust it |

One dependency edge from that file, as written:

```json
{"src": "src/builtin.c", "dst": "src/builtin.h", "kind": "cpp:import:internal",
 "reason": "cpp_import_internal", "confidence": 0.8, "weight": 0.8}
```

## Limits to know about

- The analysis is static. It reads files and never runs the repository's code, so anything decided at run time
  (reflection, dynamic dispatch, calls through a variable) is reported as `DYNAMIC` or left open, not guessed.
- C and C++ macro invocations are reported separately and are not counted as resolved calls.
- Accuracy differs by language. [`docs/LANGUAGE_SUPPORT.md`](docs/LANGUAGE_SUPPORT.md) gives the measured precision and
  estimated recall for each, and some languages miss a large share of edges.
- Unused-code results are candidates, and framework entry points can hide callers. Treat any finding as a place to
  look, not a verdict.
- The hosted service has fair-use limits on repository size and number of analyses.

## Layout

| Path | Contents |
|---|---|
| `backend/` | The application: API (`api/`, `main.py`), workers, schema and migrations (`s0/`, `migrations/`), services. It is the Docker build context of the backend image |
| `backend/pviz_engine/` | The analyzer, the slicer and the sources of the parser helpers. The only engine. See its [`README.md`](backend/pviz_engine/README.md) for the rules on changing it |
| `frontend/` | The website and application UI (Next.js), including the generated demo pages |
| `cli/` | `pviz.py`: analyze, revision check, change review, test selection, lookups, on a local checkout |
| `tests/` | Every test suite and its runner. Start at [`tests/README.md`](tests/README.md) |
| `e2e/` | Browser tests: end-to-end flows and the visual harness (run by hand) |
| `deploy/` | Production Compose files, the deploy script, the edge configuration and the operations runbooks (`deploy/ops/`) |
| `dev/` | Development tooling: the isolated local stack, the CI check scripts, start-up fault suites, probes, the demo and addenda builders. See [`dev/README.md`](dev/README.md) |
| `docs/` | Project status, the generated test trace matrix, and the historical record (`docs/history/`) |
| `.github/workflows/` | CI. `release-gates` runs on every pull request and push to `main`; see [`docs/STATUS.md`](docs/STATUS.md) for the rest |

## Running things

- **Requirements:** Docker, a POSIX shell (Git Bash on Windows) and Python 3 for the CLI wrapper. Building the image
  downloads packages and toolchains, so the first build needs network access; analysis itself then runs offline.
- **Analyze a repository locally:** build the image once (`docker build -t pviz-backend:local -f backend/Dockerfile backend`),
  then `python cli/pviz.py analyze PATH`.
- **Run the suites:** `tests/run_engine_tests.sh` and `tests/run_backend_tests.sh`, inside the backend test image
  ([`tests/README.md`](tests/README.md)). On Windows with Git Bash, read [`dev/windows/README.md`](dev/windows/README.md) first.
- **Run the application locally:** `dev/local-stack.sh` ([`dev/README.md`](dev/README.md)).

## Changing the engine

One change per commit, with the reason in the commit message and a test in `tests/engine/`. An engine change that
is meant to change results also updates the accuracy-corpus baselines ([`tests/accuracy/README.md`](tests/accuracy/README.md)).

## Related repository

`pviz-mcp-server` is a local MCP server over a bundle (it runs on your machine; there is no hosted MCP service). It carries a copy of the slicer from this repository
(`backend/pviz_engine/slicer/pviz_slicer`), synced with its `scripts/sync_slicer.py`; the slicer is changed here,
never in the copy.

## License, contributing, security

- **License.** PViz is free software under the GNU Affero General Public License, version 3 only ([`LICENSE`](LICENSE)).
  If you run a modified version so that others use it over a network, section 13 requires you to offer them
  your source. Written content (blog posts, showcase reports) is CC-BY-4.0, third-party material keeps its own
  license, and the PViz name and logo are not covered: see [`NOTICE`](NOTICE) and [`TRADEMARK.md`](TRADEMARK.md).
  This repository does not publish prebuilt images for you to pull; build them from source with the Dockerfiles
  in `backend/` and `frontend/`. Hosted analysis of private repositories uses access tokens you supply; how they
  are handled is described in [`SECURITY.md`](SECURITY.md).
- **Contributing.** Read [`CONTRIBUTING.md`](CONTRIBUTING.md). Contributions need the
  [Contributor License Agreement](CLA.md), signed with a comment on your first pull request. Everyone taking part
  follows the [Code of Conduct](CODE_OF_CONDUCT.md).
- **Security.** Report vulnerabilities privately, as described in [`SECURITY.md`](SECURITY.md), never in a public issue.
