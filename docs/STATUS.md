# Status

As of 2026-12-29 PViz is in production at <https://pvizgenerator.com> as a free service with fair-use limits, and has
been since 2026-11-02. The state-of-the-code sections below were written at a pause on 2026-12-05 and are dated;
where production has moved on, a line says so. The full record of how the repository got here is
[`history/REMEDIATION_PLAN.md`](history/REMEDIATION_PLAN.md).

## State of the code

- `main` passes `release-gates` (build, offline suites, dependency audit, image scan, start-up fault suites, engine
  and backend suites, sandbox, edge suite, schema suite, frontend, Kotlin and C# helper tests).
- Local runs on 2026-12-05: engine suite 2,216 passed; backend suite 860 passed, 1 skipped.
- The accuracy corpus digests (`tests/accuracy/baseline_digests.json`) match the engine for the two repositories that
  contain Python (click, the polyglot one). The other nine hold no Python and were not re-run after the
  Python changes of 2026-12-04 / 05.
- The demo pages and showcase addenda were not regenerated with the engine of 2026-12-05.
- The two scheduled workflows, `accuracy-corpus` (daily) and `trace-matrix` (weekly), are disabled in GitHub.
  A disabled workflow cannot be started by hand either: enable it first.
- Production: the free service has run from this code since 2026-11-02 and has been released regularly since (the
  release manifests are kept on the host, not in this repository). Repository sources: GitHub, GitLab.com and
  Bitbucket Cloud, public or private. See `deploy/README.md` for how a release is deployed and rolled back.

## What the agent trial found (2026-12-04 / 05)

24 agent runs on two repositories and two model sizes, and a second test with small local models, compared work
done with PViz against work done with plain search. Correctness did not differ measurably; runs with PViz used 7%
to 16% more tokens. A 7B local model was level with PViz alone on finding the call sites of one method. The numbers
and the defects the trial found (all fixed) are in the history file under "Agent trial and state at the pause".

What the trial did not test: repositories too large for a model to search, and uses where no model decides whether
PViz runs (a structure gate in CI, test selection, an independent check of a finished change).

## Open

Maintainer's decisions and deploys (as of 2026-12-05 unless a line says otherwise):

- The rate-limit identity change in production: the edge first, then the API setting (`deploy/README.md`,
  "Rate-limit identity"). The deploy script refuses the wrong order.
- (Done since 2026-12-05) The container hardening is on in production, and the per-analysis sandbox has been on by
  default since 2026-12-09.
- The schedule of the two disabled workflows; whether every gate re-runs on the push to `main`; end-to-end flows as
  a CI job.
- A human audit of the call samples on the four syntax-mode demo pages (they say an AI reviewer judged them).

Not done:

- Accepted image advisories (Go standard library in a helper, Debian packages, Guava), listed with reasons in
  `dev/ci/image_scan_accepted.json`; 8 moderate advisories in frontend development tooling; no image scan of the
  frontend image.
- The timing-dependent backend tests and the unrestored `PVIZ_WORK_DIR` assignments in engine tests. One edge-suite
  check (`webhook_100KB`) failed once in CI and passed on the re-run and three times locally; cause not found.
- Python call resolver: receivers read from a container by key (`env["manager"].journal.get`) and a field typed
  `Optional[..]` stay unresolved. The function-scope `sys.path` rule and the mixin rule were measured on two
  repositories only.
- Precise-mode test selection selects nothing for this repository's own engine files, because every engine test
  enters through one function. It says so (`import_reach`); safe mode selects them.
- `dev/` is still organised by the phases of the 2026 relaunch (`phase2` .. `phase6c`), and some of its scripts
  exercise the application as it was before the free-service rewrite. `dev/README.md` says which are live.
  Renaming the folders means changing `release-gates` and the deploy runbooks with them.
- The evidence upload in `release-gates` continues on error since 2026-12-05, when the account's artifact storage
  was full. Artifacts are kept 90 days; the store fills again unless old ones are deleted or the retention is cut.

## Ideas that were considered and not built

Under "Future buildouts (unscheduled)" in the history file.
