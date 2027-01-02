# deploy/ - production deployment, version-controlled (S2 topology, PVIZ-RELAUNCH-007)

> **Not deployed.** This directory describes the free-service (S0/S2) backend's deployment.
> Running it in production is a separately authorized change. The frontend image is still
> the commercial one and is incompatible with the S2 API (`validation/P4b/FRONTEND_HANDOFF.md`),
> so an S2 release also needs the converted frontend.

The free service runs these services with Docker Compose on one droplet
(`/home/pviz/pviz/deploy`):

| Service | Role |
|---|---|
| `caddy` | edge (TLS, routing, body limits); changes only in an edge window (`--with-edge`, OPS-EDGE-1) |
| `api` | FastAPI: auth, jobs, slices, usage, admin |
| `worker` | RQ `analysis` queue (backend/pviz_engine) |
| `worker_slice` | RQ `slices` queue |
| `reconciler` | lease recovery, deferred dispatch, consistency, retention (one instance) |
| `frontend` | Next.js |
| `migrate` | one-off (`profiles: [migrate]`): `python -m s0.migrate`, run by deploy.sh before any service starts |

PostgreSQL 16, Valkey and the S3-compatible object store are external. Secrets live only in
`/home/pviz/pviz/env/prod.env` (0600), never here. Retired with S2: `worker_llm`,
`worker_llm_export` and `pviz-mcp-server` (and every Stripe, token, LLM and MCP-token setting).

| Path | Purpose |
|---|---|
| `docker-compose.yml` | the services above; images and policy settings from a release manifest |
| `releases/release.env.example`, `releases/s2-cutover-release.env.template` | one immutable manifest per release (`PVIZ_SCHEMA=s0`) |
| `deploy.sh` | `--check`, deploy, `--rollback` (schema check only, no migration), `--with-edge`, `--retire-mcp` (see its header) |
| `warm-cache.sh` | runs at the end of a deploy, after the Cloudflare purge: warms the sitemap's pages, and the demos, viewer samples, showcase downloads and JavaScript chunks that the running frontend image serves (read from the container, so the list follows the release). Copy it to `/home/pviz/pviz/deploy/` next to `deploy.sh` (it is not run from a checkout); `--list` prints what it would warm. Tested in `dev/ci/warm_cache_test.sh` |
| `caddy/Caddyfile.model`, `caddy/api_edge.caddy`, `caddy/cloudflare-trusted.sh` | model of the live edge with the proposed edge changes (OPS-EDGE-1) |
| `monitoring/` | read-only watchdog + systemd timer |
| `ops/preserve_running_images.sh`, `ops/IMAGE_PRESERVATION.md` | exact copies of the running (pre-S2) images |
| `ops/live_inventory.sh`, `ops/compare_live.py` | sanitized live inventory; live vs proposed reconciliation (S2 service changes are classified DELIBERATE) |
| `ops/backlog_review.py` | pre-S2 backlog counts, read-only, runs in the RUNNING (pre-S2) api image: the drain check before the cutover |
| `ops/legacy_compat_probe.sh`, `ops/caddy_config_check.sh`, `ops/public_edge_check.sh`, `ops/release_identity.sh`, `ops/preflight_collect.sh` | read-only checks of the running deployment |
| `ops/verify_ci_release.sh` | CI-published images vs the accepted candidate |
| `ops/import_legacy_users.py`, `ops/IMPORT_LEGACY_USERS.md` | optional S2 cutover step: carry verified legacy accounts (and their passwords) into the S0 database; dry run by default, read-only on the legacy database, tested in `tests/s0` |
| `ops/CREDENTIAL_ROTATION.md` | rotations; after S2: revocation of the retired Stripe / Gemini / internal-key / MCP credentials |
| `ops/SEC1_KEY_ROLLOUT.md` | historical (pre-S2): the internal API key has no consumer after S2 |
| `ops/GHCR_ACCESS.md`, `ops/ghcr_access_check.sh` | registry read access for the droplet |
| `ops/BACKUPS.md`, `ops/backup_checks.sh`, `ops/pg_backup_check.sh` | recovery readiness |
| `ops/HOST_MEMORY.md` | container limits, swap file |

## Schema

The API and the workers never create tables. They check at startup that the database is at
the migration head and refuse to start otherwise ("Database schema not ready"). The schema
is created and upgraded only by `docker compose run --rm migrate` (`python -m s0.migrate`:
`alembic upgrade head` on `backend/migrations`, then the admission slot rows are synced to
`PVIZ_ADMISSION_SLOTS_*`). deploy.sh runs it after the drain and before recreating `api`.

## Container hardening (REMEDIATION Phase 2, item 2)

Always on, in `docker-compose.yml`, for every service:

- `cap_drop: [ALL]` (Caddy gets `NET_BIND_SERVICE` back, nothing else) and `no-new-privileges`;
- a pid limit (processes and threads): api 512, worker 1024, worker_slice 512, reconciler 256,
  migrate 256, frontend 256, caddy 256; the manifest can raise them (`PVIZ_*_PIDS_LIMIT`);
- health checks for `worker`, `worker_slice` (an RQ worker of that container is registered on its
  queue) and `reconciler` (a pass finished within three intervals): `services/process_health.py`.
  `docker ps` now shows `(healthy)` / `(unhealthy)` for them. Docker does not restart an
  unhealthy container by itself; the status is for monitoring and for a human.

Off until the release manifest turns them on:

- **Read-only root filesystems**: `PVIZ_COMPOSE_FILES=docker-compose.yml:docker-compose.readonly.yml:docker-compose.sandbox.yml`
  (a list replaces the default, so keep the sandbox overlay in it).
  The overlay gives api / reconciler / migrate / frontend a small memory-backed `/tmp` and the two
  workers a disk-backed scratch volume at `/tmp` (a clone in a tmpfs would count against the
  worker's memory limit). Read the three "before the first use" steps at the top of the overlay:
  every path a backend process writes (`PVIZ_WORK_DIR`, ..) must be under `/tmp`.
  Roll back by deploying a manifest without the overlay.
- **A separate frontend env file**: create `env/frontend.env` on the host (mode 600, same owner as
  `prod.env`) with exactly `JWT_SECRET_KEY`, `PVIZ_API_INTERNAL_URL`, `PVIZ_AUTH_MW_FALLBACK_ME`,
  `PVIZ_AUTH_MW_ENFORCE_VERIFIED`, `NEXT_PUBLIC_SITE_URL` (the values `prod.env` has for them), then
  set `PVIZ_FRONTEND_ENV_FILE=../env/frontend.env` in the manifest. The frontend container then no
  longer holds the database, storage and OAuth secrets.

Checks: `dev/ci/compose_hardening_check.sh` (the resolved configuration, both shapes; also a CI
gate) and `dev/phase2/hardening_probe.sh BACKEND_IMAGE [--readonly]`, which boots this compose file
with throwaway PostgreSQL / Valkey / S3 and reports every backend service's health. Not covered by
either: Caddy against the live `/var/log/caddy` (it must be writable by the container's user
without `CAP_DAC_OVERRIDE`: owned by root for the stock image) and the frontend image under a
read-only root. Check both in the first deploy window.

## Passwords and dependency gates (REMEDIATION Phase 2, item 5)

- Password hashes are PBKDF2-SHA256 with 600,000 rounds. Existing hashes (29,000 rounds) keep working and are
  replaced the next time their owner logs in; nothing to migrate. A login costs the API about a quarter of a
  second of CPU; the login rate limits bound it. `PVIZ_PASSWORD_PBKDF2_ROUNDS` can only RAISE the count in
  production (the API refuses to start with a lower value).
- Sessions are signed with PyJWT (HS256, `JWT_SECRET_KEY`), as before with python-jose: existing sessions stay
  valid across the upgrade.
- CI refuses a release whose image has a Python package with a known advisory, a NEW fixable HIGH / CRITICAL
  finding in its OS packages or helper binaries (`dev/ci/image_scan_accepted.json` lists the accepted ones with
  reasons), credential-shaped content in any commit, or a high / critical advisory in the frontend's production
  packages. When a gate fails because an advisory was published for something already deployed, fix or accept it
  in a reviewed commit; do not delete the gate.
## Analyzer sandbox: one container per analysis (REMEDIATION Phase 2, item 1)

On by default (live since 2026-12-09): `deploy.sh` and `ops/release_identity.sh` use

    PVIZ_COMPOSE_FILES=docker-compose.yml:docker-compose.sandbox.yml
    # with read-only roots as well:
    # PVIZ_COMPOSE_FILES=docker-compose.yml:docker-compose.readonly.yml:docker-compose.sandbox.yml
    # turning it off (back to the in-worker child process below) takes an explicit:
    # PVIZ_COMPOSE_FILES=docker-compose.yml

Without it the analyzer runs as a child process of the analysis worker (same container, same user,
same network): its environment is scrubbed, but it can read the worker's environment through
`/proc` and open connections to the database, the queue, storage and the internet. With it:

- `worker` takes the job, clones, validates and uploads as before, and asks the launcher for the
  analysis;
- `analyzer_launcher` is the only container with the Docker socket. It has no network, no
  credentials and a read-only root, and builds every sandbox itself: a request names a job and its
  scratch directories and cannot choose an image, a command, a mount or a privilege;
- each analysis runs in its own container `pviz-sandbox-<job>-<attempt>`: no network, read-only
  root, no capability, its own pid namespace, its own memory and pid limits, only that job's two
  scratch directories. The launcher kills it at the job's deadline and removes it, also when the
  worker is gone.

The worker refuses to start (exit 78, so `deploy.sh` fails the release) unless the launcher answers
and the in-sandbox self-test passes: a probe that looks for credentials in every process
environment it can read and tries to reach the worker's database, queue and storage, and must fail
at all of it. There is no fallback to the in-process child.

Settings (manifest; all optional): `PVIZ_SANDBOX_MEM_LIMIT` (1792m), `PVIZ_SANDBOX_PIDS_LIMIT`
(1024), `PVIZ_SANDBOX_CPUS` (0 = unlimited), `PVIZ_SANDBOX_SCRATCH_VOLUME` (pviz_worker_scratch).

Before the first use, read the four steps at the top of `docker-compose.sandbox.yml`. In short:
`PVIZ_WORK_DIR` must be under `/tmp`; the host needs memory for the worker PLUS one sandbox per
analysis slot (the worker itself no longer runs the engine, so `PVIZ_WORKER_MEM_LIMIT` can come down
to about 512m); Docker Engine 26+ gives per-job mounts.

Operating it:

- `docker ps --filter label=pviz.sandbox=1` lists the running analyses; `docker logs <name>` is the
  engine's output of that job while it runs.
- A sandbox that outlives its deadline is killed by the launcher within about 40 seconds; an exited
  one nobody collected is removed after 15 minutes. Nothing needs cleaning by hand.
- An out-of-memory kill is now the sandbox's own (`ANALYSIS_MEMORY_LIMIT`), decided by Docker's
  `OOMKilled` flag for that container.
- The Docker socket is root on the host. It is mounted in `analyzer_launcher` only; do not mount it
  anywhere else, and do not give the launcher a network or an env file.
- Roll back by deploying a manifest without the overlay: `deploy.sh` stops and removes the launcher
  and the worker runs the analyzer in-process again.

Checks: `dev/ci/compose_hardening_check.sh` (the resolved configuration of all four shapes; CI) and
`dev/phase2/sandbox_probe.sh BACKEND_IMAGE [--readonly]`, which boots this compose file with
throwaway dependencies and real sandboxes: the self-test and its negative control, a real analysis
compared with the in-process result, cancel, deadline, memory limit, and everything the launcher
refuses.

## Rate-limit identity (REMEDIATION Phase 2, item 3)

The API counts signups, logins, jobs and downloads per client address. Today's production settings
(`PVIZ_RATE_LIMIT_CLIENT_IP=xff-first`, `PVIZ_RATE_LIMIT_ROUTE_KEYS=0`) take the FIRST
`X-Forwarded-For` entry, which the client writes itself, and let stacked limits on parameterized
routes share one counter. The fix is two changes whose ORDER matters:

1. **Edge first** (an edge window, `deploy.sh --with-edge`): adopt `caddy/Caddyfile.model` and
   `caddy/api_edge.caddy` as the live Caddyfile, with `cloudflare-trusted.caddy` generated by
   `caddy/cloudflare-trusted.sh`. Caddy then trusts Cloudflare's ranges, takes the visitor from
   `CF-Connecting-IP` and REPLACES `X-Forwarded-For` with that one address. The API settings can
   stay as they are in this release: with one entry in the header, first and last are the same.
   If the Caddyfile is mounted as a single file, the imported `api_edge.caddy` and
   `cloudflare-trusted.caddy` are not visible in the container: mount the directory (see the
   `VERIFY AGAINST LIVE` note on the caddy service) or inline the two files.
2. **API second** (the same release or any later one), in the manifest:

       PVIZ_RATE_LIMIT_CLIENT_IP=xff-last
       PVIZ_RATE_LIMIT_ROUTE_KEYS=1
       PVIZ_TRUSTED_PROXY_CIDRS=<Caddy's Docker network, e.g. 172.20.0.0/16>

   `docker network inspect <project>_default -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}'` prints
   that network.

`deploy.sh` checks the pair in its pre-flight (`ops/rate_limit_edge_guard.sh`, also in `--check`)
and refuses `xff-last` while the Caddyfile in the deploy directory does not replace
`X-Forwarded-For`: a stock Caddy appends its peer, so the last entry would be a Cloudflare edge
address shared by thousands of visitors and one abusive client would exhaust everybody's limits.
A rollback is never refused. After step 2, counters start from zero under new keys (the old keys
expire on their own); the per-day caps on parameterized routes begin to apply for the first time.

Evidence: `tests/edge/run_edge_tests.sh` (Cloudflare simulated -> Caddy with `api_edge.caddy` ->
the API with the step-2 settings; 34 checks, run 2026-11-12 on the current image) and
`dev/ci/rate_limit_edge_guard_test.sh` (every combination the guard decides).

## Private repositories (`PVIZ_GITHUB_TOKEN_KEY`)

A private repository is analyzed with a GitHub access token the user supplies for that one
analysis (`backend/services/job_secrets.py`). The token is never written to PostgreSQL, the RQ
payload, a URL, a command line or a log: Valkey holds it **encrypted** (Fernet) with a short expiry
(`PVIZ_GITHUB_TOKEN_TTL_SECONDS`, default 4 h), the worker hands it to `git` only as a host-scoped
`Authorization` header in git's environment, and it is deleted when the job ends or is canceled.

The deployment needs one secret in `env/prod.env` (never in a release manifest):

    PVIZ_GITHUB_TOKEN_KEY=<a Fernet key>
    # generate on the droplet, straight into the file, without printing it:
    #   python3 -c "from cryptography.fernet import Fernet; print('PVIZ_GITHUB_TOKEN_KEY=' + Fernet.generate_key().decode())" >> env/prod.env

Without the key the feature fails closed: a submission that carries a token gets
`503 private_repositories_unavailable` and creates nothing; public analyses are unaffected.
Rotation: put the new key first, the old one after it, comma separated (`NEW,OLD`); the first
encrypts, all decrypt. Remove `OLD` once a few hours have passed (every stored token has expired).
Replacing the key outright fails the jobs that were waiting with a stored token
(`PRIVATE_ACCESS_UNAVAILABLE`, not counted against the user).

## The frontend's environment file (`env/frontend.env`)

The Next.js server needs one secret, the key it verifies session cookies with (`JWT_SECRET_KEY`), and a few URLs. It
used to read all of `env/prod.env`, so its process held the database URL, the storage keys and the OAuth, SMTP and
token-key secrets too. Compose now reads `${PVIZ_FRONTEND_ENV_FILE:-../env/frontend.env}`.

- **Create it once per host:** `deploy/ops/make_frontend_env.sh` copies the allowed variables that `prod.env` defines
  into `env/frontend.env` (mode 0600; it prints names, never values, and refuses to overwrite without `--force`).
  The allowed list is in `deploy/ops/frontend_env_check.sh`: `JWT_SECRET_KEY` (required), `PVIZ_API_INTERNAL_URL`,
  `PVIZ_API_URL_INTERNAL`, `PVIZ_AUTH_MW_FALLBACK_ME`, `PVIZ_AUTH_MW_ENFORCE_VERIFIED`, `NEXT_PUBLIC_SITE_URL`,
  `NODE_ENV`, `PORT`, `HOSTNAME`, and `NEXT_PUBLIC_*` (public by definition).
- **`deploy.sh` checks it first,** also under `--check` and before anything changes: a missing file, one that names
  any other variable, or a manifest that points the frontend at `prod.env` stops the run with the reason.
- **The running frontend keeps its old environment until a deploy recreates it,** so create the file, run
  `deploy.sh --check`, then deploy.
- When `JWT_SECRET_KEY` is rotated, rotate it in both files.

## S2 cutover (the first S0 release)

1. Approvals: production deployment of S2, the converted frontend, the MCP decision,
   OPS-EDGE-1 (may follow later), the paid-user and record-retention decisions (D1, D7).
2. A new, empty PostgreSQL 16 database for S0. The pre-S2 database is not migrated
   (validation/P4a); it stays untouched for rollback and record retention.
3. Drain legacy work under the running release: pause submissions, let queued and running
   jobs finish (`ops/backlog_review.py`). deploy.sh refuses the cutover while legacy RQ
   jobs are queued or running.
4. Point `DATABASE_URL` in `env/prod.env` at the new database. The containers that are
   running keep their old environment until they are recreated.
5. `./deploy.sh --check releases/<id>.env`, then `PVIZ_BACKUP_CONFIRMED=<id> ./deploy.sh releases/<id>.env`.
   This runs: migrate → api → stop the retired LLM workers → worker_slice, worker,
   reconciler → frontend. The MCP container, if it is still running, is left untouched and
   reported, unless the approved MCP retirement is included with `--retire-mcp` (stops and
   removes the container, keeps its image, and requires `mcp.pvizgenerator.com` to stop
   answering 200).
6. Remove the retired secrets from `env/prod.env` and revoke them (`ops/CREDENTIAL_ROTATION.md`).

## S2 cutover rollback

This deploy.sh deploys only S0 manifests. To go back to the pre-S2 release:
- restore the pre-S2 `DATABASE_URL` in `env/prod.env`;
- check out the pre-S2 `deploy/` directory (its compose file defines the retired services);
- run its `./deploy.sh --rollback`.

Work admitted on S0 in the meantime stays in the S0 database.

Run deploy.sh from this directory, so the compose project name (and with it the existing
Caddy certificate volumes) stays the same. deploy.sh refuses a different project, and it
refuses running services it does not know (the retired services listed above are known).
