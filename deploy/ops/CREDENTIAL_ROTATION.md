# Remaining credential rotations (S1) - Phase 6C B3

PostgreSQL is **done**: rotated, and all five database consumers pass SQLAlchemy `SELECT 1`.
Do not rotate it again.

Every step below is a **production change**: separately approved, operator-executed, in a
low-traffic window, one credential at a time. No value is ever typed into chat, a ticket or
a command line; values go from the provider console into `env/prod.env` with an editor
(or `--password-stdin` style input).

## Why

`backend/.env.prod` was tracked in three revisions on `main` (2025-12-22 … 2026-05-23).
The repository is private, but every collaborator, clone, fork and CI cache holds those
values. The release branch stops tracking the file (`b1d9992`); the history is unchanged
(AD-1). Values may differ between revisions: rotate each category regardless.

## How a new value reaches the containers

Containers read `env/prod.env` only at creation. After editing it, re-run the **current**
manifest:

```bash
PVIZ_BACKUP_CONFIRMED=<current id> ./deploy.sh releases/current.env
```

Compose recreates every service whose environment changed (api, the 4 workers, frontend;
MCP and Caddy have no `prod.env`). deploy.sh drains running jobs first and runs every
gate (readiness, database/Valkey, internal key, image IDs, smoke).

If this happens **before** the first manifest-driven release, recreate with the live
tooling instead. The live tooling pulls `:main`, so only after the images are preserved
(`IMAGE_PRESERVATION.md`) and with `--pull never`:
`docker compose up -d --no-deps --pull never <services>`.

**Recommended:** rotate after the initial release, with deploy.sh.

## Order, consumers and effects

| # | Credential (`prod.env` name) | Consumers to recreate | Provider action (overlap?) | Verify (prints ok / fail only) | User-visible effect |
|---|---|---|---|---|---|
| 1 | Stripe webhook secret `PVIZ_STRIPE_WEBHOOK_SECRET` | api | Dashboard → Developers → Webhooks → endpoint → **Roll secret** (old stays valid up to 24 h: overlap) | Next real webhook delivery succeeds (Dashboard → endpoint → recent deliveries: 2xx). `/billing/stripe-webhook/health` is internal; inside api: `curl -s -o /dev/null -w '%{http_code}' localhost:8000/billing/stripe-webhook/health` → 200 | none if done within the overlap |
| 2 | Stripe secret key `STRIPE_API_KEY` | api, workers | Dashboard → API keys → **Roll key** with an expiry (e.g. 12 h: overlap) | inside api: `python -c "import stripe,os; stripe.api_key=os.environ['STRIPE_API_KEY']; stripe.Account.retrieve(); print('ok')"` (read-only) | none within the overlap |
| 3 | Gemini `GEMINI_API_KEY` | worker_llm | Google AI Studio / Cloud console: create a new key, restricted to the Generative Language API | inside worker_llm, a model-list call printing ok (read-only); then one LLM question by a test account | LLM questions in flight retry |
| 4 | SendGrid → `PVIZ_SMTP_PASSWORD` | api, workers | SendGrid → API keys: create (Mail Send only), then revoke the old one after the switch | inside api: an `smtplib` login only (no message) printing ok; then one verification email to a test account | none |
| 5 | Spaces/S3 `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | api, workers | DigitalOcean → Spaces keys: create a key scoped to the bucket. Keep the old key for **24 h** before deleting it: email links presigned with it stop working when it is deleted | inside api: `head_bucket` printing ok; then one small analysis (upload) and its download link | emailed links older than the switch die when the old key is deleted (24 h wait avoids it) |
| 6 | Valkey password (in `REDIS_URL`) | api, workers | Managed Valkey: if the provider supports a second user, create it, switch, then remove the old one (overlap). Otherwise **reset** the password in a **drained** window: the old password stops at once | deploy.sh gates (Valkey PING), RQ queues drain | without overlap: a minute of failed enqueues until the recreation completes. Jobs already queued in Valkey survive |
| 7 | **JWT signing** `JWT_SECRET_KEY` (old name in the file: `PVIZ_JWT_SECRET`) | api, **frontend**, workers | generate locally on the droplet: `openssl rand -hex 32` straight into the file | login with a test account; an old token → 401 | **Everyone is logged out; every MCP token stops working.** Announce it. Do it last, as its own approved operation. Ideally in the MCP release window, since MCP users need new per-user tokens then anyway |

After each step: revoke the old value at the provider. Then write one line in a rotation
log (name, time, operator), never the value.

## Also required

- **Old PostgreSQL password revoked (operator confirmation, open).** Confirm in the
  provider console that the old credential no longer authenticates; a managed reset
  invalidates it at once. Optional proof from the droplet that never shows the value:
  1. put the OLD connection URL (scheme `postgresql://`) in a 0600 file `old.url`;
  2. run
     `docker run --rm -v "$PWD/old.url:/u:ro" postgres:16 sh -c 'psql "$(cat /u)" -c "select 1" >/dev/null 2>&1 && echo STILL-VALID || echo rejected'`;
  3. expect `rejected`;
  4. `shred -u old.url`.
- **Cloudflare token in `/etc/environment`** (mode 644, readable by every local user):
  1. create a token restricted to *Zone → Cache Purge* for the zone;
  2. write it to `env/deploy-cloudflare.env` as `CF_TOKEN=` / `CF_ZONE_ID=`
     (0600 pviz:pviz; deploy.sh reads only that file);
  3. verify with `curl -s -H "Authorization: Bearer $CF_TOKEN" https://api.cloudflare.com/client/v4/user/tokens/verify | grep -o '"status":"active"'`
     run from a subshell that sources the file;
  4. remove `CF_TOKEN` from `/etc/environment` (check E-S2 for other readers first);
  5. revoke the old token.
- **Unused MCP token file** `deploy/secrets/mcp_jwt_token.txt` (0600): no service reads it.
  E-MCP-2 found `PVIZ_JWT_TOKEN` and `PVIZ_JWT_TOKEN_FILE` unset, and the Phase 6B compose
  drops the mount. It is a JWT for one account. It dies with the JWT rotation (step 7);
  delete it then with `shred -u`.
- **Credential-bearing logs.**
  - Before SEC-12, `/health` responses carried database connection errors. The old
    database password is rotated, and recreating `api` in the release discards that
    container's json-file log.
  - E-MCP-3 counted zero bearer lines in the MCP log. Recreating MCP in its window
    discards that log as well.
  - Archive nothing from these logs unless it is sanitized.
- **Historical exposure audit.** After the rotations, review the providers' access logs
  for use of the old values since 2025-12-22: Stripe → Developers → Logs; DigitalOcean
  Spaces access logs, if enabled; database connection logs. Record the result.
- **OAuth client secrets** (GitHub, Google) are not in the tracked file. Rotate them
  optionally, with the same procedure (consumer: api).

## After S2 (PVIZ-RELAUNCH-007): retired credentials

The S0/S2 backend reads none of the following settings. After the S2 cutover, and in a window
approved for credential changes, remove them from `env/prod.env` (deploy.sh warns, by name
only, while any is present) and revoke them at their provider:

| Setting | Revoke at | Note |
|---|---|---|
| `STRIPE_API_KEY`, `PVIZ_STRIPE_WEBHOOK_SECRET` | Stripe dashboard (API key; webhook endpoint) | only after in-flight checkout sessions and refunds are settled (decision D1) |
| `GEMINI_API_KEY` | Google AI Studio / Cloud console | |
| `PVIZ_INTERNAL_API_KEY` | (local secret) | no consumer after S2 |
| `PVIZ_MCP_*` | (local settings) | coordinate with the MCP retirement decision |

The PVIZ-RELAUNCH-007 phase rotated and revoked nothing (outside its authorization).

## Private-repository token key (`PVIZ_GITHUB_TOKEN_KEY`)

Consumers: api (encrypts), workers (decrypt). It protects only short-lived job tokens in Valkey
(at most a few hours), so a rotation needs no outage: set `PVIZ_GITHUB_TOKEN_KEY=NEW,OLD` in
`env/prod.env` (a Fernet key each; generate with `Fernet.generate_key()` on the droplet, never print
it), recreate api and the workers, and after the token lifetime (default 4 h) drop `OLD`. Dropping a
key that still has tokens in flight fails those jobs with `PRIVATE_ACCESS_UNAVAILABLE` (released, not
counted), and users resubmit. A leaked key alone exposes nothing: it only decrypts values that are
already deleted or expire within hours, and Valkey access is needed as well.
