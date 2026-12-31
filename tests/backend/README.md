# Backend suite

Tests of the FastAPI application and the workers. They run inside the backend image (cwd `/app`) against isolated
Postgres 16, Valkey 8.1 and S3 (silo) on an internal Docker network. Nothing can reach the internet or production.

## How to run

```bash
cd tests
./run_backend_tests.sh BACKEND_IMAGE /path/to/out                                  # whole suite
./run_backend_tests.sh BACKEND_IMAGE /path/to/out -q /tests/backend/test_auth.py   # one file
```

- The script builds the test image (the backend image plus the test tools), starts `pg`, `valkey` and `s3`, and
  runs pytest in the `runner` service. It always tears the compose project down (`down -v`) on exit.
- The junit XML and the log are written to `<out>/backend-junit.xml` and `<out>/backend-pytest.log`.
- File paths given to pytest are container paths: `/tests/backend/...`.
- The environment comes from `tests/backend-test.envfile`. It holds placeholders only.
- The database is migrated once (`python -m s0.migrate`), then truncated and reseeded between tests. E-mail runs in
  file mode.

A green run contains only passed results and one skip (`test_p4a_large_repo_worker_path.py`, opt-in through
`PVIZ_LARGE_REPO_SRC`).

## Markers (`pytest.ini`, `--strict-markers`)

`current`, `known_defect` and `future` date from the start of the relaunch, when the suite pinned the behaviour of
the old application and recorded its known defects as strict expected failures. Every recorded defect has been
fixed since: no test is an expected failure, and `test_known_defects.py` now holds the tests that prove each fix
(AP-A02-xx are the ids of the 2026 security assessment). `xfail_strict = true` stays set.

## Files

| File | Covers |
|---|---|
| `conftest.py` | Fixtures: `app`, `client`, `raw_client` (unhandled errors become 500), `redis_conn`, `db`, `openapi`, `verified_user` / `unverified_user` (API signup, e-mailed verify link, login), `other_user` and `admin_user` (created in the database), `with_test_peer` (sets the TCP peer the app sees), `replayed_engine`. Autouse: fresh limiter counters, queues and database per test; no external calls |
| `helpers.py` | E-mail link and token extraction, user and job factories, RQ inspection, OpenAPI / jsonschema validation |
| `test_smoke.py` | The app starts against the isolated Postgres, Valkey and S3 |
| `test_routes_contract.py` | The OpenAPI operations are exactly those of `data/route_inventory_s2.csv`; every operation the free-service rewrite removed is gone |
| `test_schemas_errors.py` | Request and response schemas, the 401 / 404 / 422 / 429 envelopes |
| `test_auth.py` | Signup, verification, resend, login, `/auth/token`, `/auth/me`, logout, password reset and change, session expiry and revocation, suspension, OAuth identities |
| `test_p2a_verified.py` | Resource routes refuse an unverified account; the database row is the authority |
| `test_p2a_oauth_session.py` | OAuth account linking, session cookie attributes, the Origin / Referer check |
| `test_p2a_api_surface.py` | Cross-user authorization on every job and slice route; API documentation exposure |
| `test_p6b_anti_abuse.py` | Turnstile, the sign-in challenge, signup velocity, IPv6 /64 limiter keys, no account enumeration, e-mail cooldowns, the feedback endpoint |
| `test_rate_limits.py` | Rate limits, the client identity behind a trusted proxy, limiter keys |
| `test_known_defects.py` | The fixes of the assessment's attack points |
| `test_p2a_repo_security.py` | Repository URL / ref / subpath validation, hardened git against local fixture repositories |
| `test_private_repos.py` | The GitHub access token of one job: encrypted and short-lived in Valkey, never stored, logged or echoed |
| `test_s2_usage_admission.py` | Per-user quotas and overrides, global slots and daily ceilings, kill switches, idempotency, concurrent submissions |
| `test_p9_language_limits.py` | The language-dependent repository size limit |
| `test_queue_contract.py` | Queues, RQ ids, idempotency, timeouts; RQ arguments carry ids only |
| `test_s2_lifecycle.py`, `test_p2_lifecycle.py` | Cancellation, lease expiry and the reconciler, zombie workers, duplicate deliveries, retries, settlement; slice outputs expire with their job |
| `test_p3_worker_paths.py` | The analysis and slice workers end to end, in-process, on the real engine |
| `test_p7o_analyzer_process.py`, `test_p7o_worker_lifecycle.py` | The supervised analyzer child process: results, crashes, OOM, cancellation at every stage |
| `test_p8_analyzer_jvm.py`, `test_p8_clone_cancel.py` | The analyzer child's JVM options; cancellation of an active clone |
| `test_p2_sandbox.py` | The analyzer sandbox: what a sandbox may be and how the worker reads its exit |
| `test_p2_process_health.py` | Health checks of the processes that serve no HTTP |
| `test_p4a_validation_scope.py`, `test_p9_completeness.py`, `test_el02_completeness.py`, `test_psq01_worker_disclosure.py` | Artifact validation against the analysis scope; when an analysis is complete, complete with a warning, or failed |
| `test_p4a_large_repo_worker_path.py` | Opt-in: one large pre-cloned repository through the real worker |
| `test_slices.py`, `test_slice_params_contract.py` | Slice requests, capabilities, cache reuse by engine version; the parameter contract shared with the frontend |
| `test_artifacts.py`, `test_download_budget.py` | Artifact links (ownership, state, presigned URLs, a real download); the per-user budget on download links |
| `test_s2_admin.py` | Administrative controls and their audit record |
| `test_s2_architecture.py`, `test_p2_dependencies.py` | Removed features, modules and dependencies must not come back; password hashing and session signing |
| `test_le01_language_registration.py` | A language registered in the engine is known to every application-level consumer |

## Rules for new tests

- Never edit application code to make a test pass.
- Stay offline. The autouse fixture `_no_external_calls` refuses outside calls; replace an external effect by
  monkeypatching the attribute the module under test actually uses (for example `clone_repo_to_temp` on the
  analysis task, `api.auth.httpx` for OAuth providers).
- The suite's signup limit is 3 per hour per client identity (`backend-test.envfile`), and counters are reset per
  test. Use at most 3 API signups per test, or create extra users with `helpers.make_db_user`.
- Test e-mail addresses use `@example.com` (`helpers.unique_email`).
- A parametrized test's ids must not be random (see [`../README.md`](../README.md), parallel runs).
