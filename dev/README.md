# dev/ - development tooling

Nothing in this directory is part of an application image. It holds the isolated local stack, the scripts
`release-gates` runs, start-up fault suites and probes, the builders of the website's demo pages, and tools left
from the 2026 relaunch.

The folders `phase2` .. `phase6c` are named after the phases of that relaunch, not after what they contain. The
tables below say what each script is for and whether anything still runs it.

## The local stack

`dev/local-stack.sh` runs the application with Docker Compose (`dev/docker-compose.local.yml`). It cannot reach
production Valkey, Postgres, S3, SMTP or Cloudflare, and it inherits no environment values from the shell or from
`.env` files.

| Service | Purpose |
|---|---|
| `db` | PostgreSQL 16 (local credentials) |
| `valkey` | Valkey 8.1: RQ queues, rate limiter |
| `minio` | S3-compatible artifact storage (runs `pgsty/silo`, see below) |
| `backend-migrate` | one-off `python -m s0.migrate`; the API starts after it succeeds |
| `backend-api` | FastAPI (`uvicorn main:app`) |
| `backend-worker` | RQ worker, queue `analysis` |
| `backend-slice-worker` | RQ worker, queue `slices` |
| `backend-reconciler` | `python -m services.reconciler --loop` (lease recovery, dispatch, retention) |
| `frontend` | Next.js, built with `NEXT_PUBLIC_API_BASE_URL=http://localhost:8000` |
| `edge-proxy` | nginx (`dev/edge-proxy/nginx.conf`); the only container with a non-internal network |

Host access is through `edge-proxy`, on loopback only: API http://127.0.0.1:8000, frontend http://127.0.0.1:3000,
S3 http://127.0.0.1:9000 (presigned download URLs), S3 console http://127.0.0.1:9001.

```bash
dev/local-stack.sh verify            # resolve + safety-check the configuration (no daemon needed)
dev/local-stack.sh build             # verify, then build images
dev/local-stack.sh up --wait         # verify, then start
dev/local-stack.sh init-volumes      # once after up: hand job/email volumes to appuser
dev/local-stack.sh ps | logs <svc> | exec <svc> <cmd...> | stop
```

There is deliberately **no `down`**: the volumes (`pviz-local_*`) hold the development database. Use `stop`.

### Isolation

- Application containers sit only on `pviz-internal` (`internal: true`), so they have no route out.
- All values are literal and local. There is no `${}` interpolation and no `env_file`.
- External endpoints use `.invalid` names, and email is file mode.
- `dev/local-stack.sh` runs Compose under `env -i` with an empty `--env-file` (`dev/compose-empty.envfile`).
- `build` and `up` refuse to run unless `dev/verify_local_config.py` passes on the **resolved** model (checks
  C01-C12). C08 allows only the approved third-party image for each service; every other service must use a
  locally built `pviz-local/` image. C10 refuses any retired Stripe / LLM / MCP setting.
- `dev/selftest_verify.py` proves the gate fails closed: it applies each unsafe mutation in `MUTATIONS` plus an
  inheritance test.

### Object storage: `pgsty/silo` instead of `minio/minio`

Upstream `minio/minio` release tags are no longer pullable from Docker Hub. The `minio` service runs
`docker.io/pgsty/silo`, a MinIO-derived, AGPL-licensed S3 server; the command, the `MINIO_ROOT_*` variables, the
healthcheck, the `/data` volume and console port 9001 work unchanged. Production does not use this image, so
storage behaviour in the local stack is Silo's, not production S3's.

## What `release-gates` runs from here

| Script | Checks |
|---|---|
| `ci/python_quality.sh` (`ruff.toml`, `ci/new_code.txt`) | The lint baseline for all Python; ruff E + F and mypy for the files listed in `new_code.txt` |
| `ci/secrets_guard.sh`, `ci/supply_chain.sh` (`.gitleaks.toml`) | No credential-shaped content in the pushed commits; dependency and workflow checks |
| `ci/compose_hardening_check.sh` / `.py` | The resolved production Compose configuration, every overlay shape |
| `ci/rate_limit_edge_guard_test.sh` | `deploy/ops/rate_limit_edge_guard.sh` refuses the unsafe order of the rate-limit change |
| `ci/redirects_selfcheck.py` | The frontend's redirect table |
| `ci/slice_params_contract.py` | Generates `tests/contract/slice_params.schema.json` from the API's models |
| `ci/image_scan.py` (`ci/image_scan_accepted.json`) | No new fixable HIGH / CRITICAL finding in the image; the accepted ones are listed with reasons |
| `ci/coverage_summary.py` | The coverage summary of the two suites (on `main`; not a gate) |
| `ci/backend-offline.envfile` | Placeholder environment for the offline checks in the image |
| `phase2/grammar_startup_faults.sh` | The analysis worker exits 78 for missing, tampered, extra or relocated grammars |
| `phase3/engine_startup_faults.sh` | The analysis worker exits 78 for a removed engine setting, an old prism, missing Go stdlib source, a missing / tampered / stale helper, a shadowed module |
| `phase4/slicer_startup_faults.sh` | The slice worker exits 78 for a removed engine setting, a missing command or a missing slicer |
| `phase2/sandbox_probe.sh` (`phase2/sandbox_driver.py`) | The production Compose file with the sandbox overlay: an analysis runs in its own container, and an out-of-memory analysis does not take the worker down |
| `phase2/queue_isolation.py` | The API process imports no analyzer or worker module |
| `phase4/exclusion_probe.py` (`exclusion_probe.expected.json`) | Which files the pre-scan and the analyzer count in dependency / build / cache / generated directories |
| `phase5/backend_fixes.py`, `phase6b/redaction_unit.py`, `phase6b/ruby_extract_check.py` | Offline checks in the image: catalog seeding and imports, credential masking, the Ruby extractor |

`trace/trace_matrix.py` (with `trace/go_helper_coverage.sh`) generates `docs/TRACE_MATRIX.md`; the `trace-matrix`
workflow that runs it is disabled.

## Run by hand

| Script | Use |
|---|---|
| `phase2/hardening_probe.sh BACKEND_IMAGE [--readonly]` | Boots the production Compose file with its hardening and waits for every backend service to become healthy |
| `phase6b/rehearsal/` (`prepare.sh`, `run.sh`, `teardown.sh`), `phase6c/rehearsal/` | Local rehearsal of `deploy/deploy.sh`: first deployment, upgrade, rollback, roll forward. `deploy/README.md` refers to them |
| `phase6c/classic_store_check.sh`, `phase6c/backlog_fixture.py`, `phase6c/col1/` | Checks for the cutover runbooks in `deploy/ops/`: image preservation on the classic image store, the backlog review, evidence sanitization |
| `phase3/make_large_fixture.py`, `phase4/source_inventory.py` | A large polyglot fixture for `tests/capacity/`; SLOC of a tree by directory and language with the pre-scan's own counter |
| `phase5/run_in_image.sh`, `phase6b/run_in_image.sh` | Run a dev script inside the backend image with the local stack's (dummy) environment |
| `phase5/signup_limiter.py status\|reset`, `phase5/rate_limit_check.py` | Show or delete the **local** signup limiter counters; check that rate limiting is enforced |
| `baseline/make_fixtures.py` | Builds the fixture repositories; `tests/engine/fixtures/polyglot-mini` is generated from it |
| `baseline/egress_probe.py`, `egress_probe.js` | Prove a container cannot reach external hosts |
| `windows/docker` | Path shim for running the suites from Git Bash ([`windows/README.md`](windows/README.md)) |

## The website's demo pages and showcase addenda

`le01/website/` builds the demo pages (`frontend/lib/demoData.generated.ts`, `frontend/public/demos/`) and the
showcase addenda from analyzer output. They are generated, never edited by hand.

- `analyze.sh`, `run_analysis.py`: analyze a pinned source tree with the backend image, offline, with the worker's limits.
- `slice_plans.py`, `slices.sh`, `make_slices.py`: the focused slices of each demo.
- `facts.py`, `extras.py`, `narratives.py`, `build_demos.py`: every number on a page is a placeholder resolved against
  computed facts; the build refuses a template with a literal number or an unresolved placeholder.
- `verify_newlangs.py`, `verify_syntaxlangs.py`, `call_sample.py`: source checks that use no analyzer code, and the
  call samples of the syntax-mode pages.
- `inputs/` ([`README`](le01/website/inputs/README.md)): the pinned commits and recovered inputs.
- `addenda/` ([`README`](le01/website/addenda/README.md), [`CLAIMS_TO_REVIEW.md`](le01/website/addenda/CLAIMS_TO_REVIEW.md)):
  the addenda builder and how data-dependent statements are guarded.

The repository's `.gitignore` excludes `*.zip`; the download zips under `frontend/public/demos/` and
`frontend/public/showcases/` are tracked with `git add -f`. Re-add them the same way after regenerating.

## Written for the application before the free-service rewrite

These exercise tokens, Stripe, LLM reports or MCP tokens, all of which were removed. Nothing runs them, and they
have not been checked against the current application. They are kept because `phase6b/release_candidate.sh`
(named in a comment of `release-gates.yml`) still lists them; removing them means reworking that script.

`baseline/e2e_flow.py`, `phase2/enqueue_failure.py`, `phase2b/financial_integrity.py`,
`phase6b/internal_api_auth.py`, `phase6b/mcp_fixture_tokens.py`, `phase6b/mcp_token_scope.py`,
`phase6b/run_mcp_acceptance.sh`, `phase6b/release_candidate.sh`.

## Not run by anything, and not re-verified since the relaunch

`phase4/api_slice_roundtrip.py`, `phase5/api_handlers.py`, `phase5/slice_params.py`, `phase6b/health_checks.py`,
`phase6b/job_idempotency.py`, `phase6b/rate_limit_identity.py`, `phase6b/rel_recovery.py`, `phase6b/rel_worker.py`,
`phase6b/size_cap.py`. Each states what it checks in its first lines. The behaviour they were written for is
covered by `tests/backend`.
