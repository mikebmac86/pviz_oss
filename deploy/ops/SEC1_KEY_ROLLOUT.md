# PVIZ_INTERNAL_API_KEY (SEC-1) - install before the first Phase 6B release

> **Historical (pre-S2).** Since PVIZ-RELAUNCH-007 the API has no `/internal/*` routes and the
> LLM export worker is retired: the key has no consumer and S0 releases do not require it.
> After the S2 cutover, remove it from `env/prod.env` (CREDENTIAL_ROTATION.md, "After S2").

## Who uses it

| Service | Role | Without the key |
|---|---|---|
| `api` | **verifies** `POST /internal/llm-report` (X-API-Key or `Authorization: Bearer`, constant-time compare) | **503** for every report: LLM answers are never stored and the report email is never sent (fail-closed) |
| `worker_llm_export` | **sends** the key with every report (`--exporter http`) | logs `WARNING: PVIZ_INTERNAL_API_KEY is not set`; each report is refused (503) and retried |
| `worker_llm` | sends it only when run with `--exporter http` (production runs the default `null` exporter) | — |
| api, every worker, frontend | receive it through `env/prod.env` (the frontend does not use it; AD-11 narrows the frontend's env) | — |

The images running today (built from `main`) **ignore** the variable: `settings.py` at
`ae96c66` has no such field and the old handler only checks a key when one is configured
through that missing field. Adding the key before the release changes nothing at runtime.
The rehearsal ran the old images with the key present.
Containers read `env/prod.env` only when they are (re)created, so the key takes effect
with the release's recreation.

## Install (operator, approved; on the droplet, as the deploy user)

The value is generated on the droplet and never typed, pasted or printed.

```bash
cd /home/pviz/pviz/env
umask 077
cp -p prod.env "prod.env.bak-$(date -u +%Y%m%dT%H%M%SZ)"         # rollback copy, 0600
grep -c '^PVIZ_INTERNAL_API_KEY=' prod.env                          # expect 0
printf 'PVIZ_INTERNAL_API_KEY=%s\n' "$(openssl rand -hex 32)" >> prod.env
grep -c '^PVIZ_INTERNAL_API_KEY=' prod.env                          # expect 1
awk -F= '/^PVIZ_INTERNAL_API_KEY=/ {print "length", length($2)}' prod.env   # expect: length 64
stat -c '%a %U:%G' prod.env                                          # see S2: 600 pviz:pviz recommended
```

The shell history records the command text, not the generated value.
Delete the `.bak-*` copy (`shred -u`) after the release is accepted.

## How a missing or wrong key is caught

`deploy.sh` (Phase 6C) checks the key at three points:

| When | Check | On failure |
|---|---|---|
| **Pre-flight**, before any pull or change, also in `--check` | `env/prod.env` defines `PVIZ_INTERNAL_API_KEY` with at least 32 characters (value not printed) | exit 1, nothing changed |
| **After `api` is recreated** | inside api, `POST /internal/llm-report` with body `{}` and **no** key must answer **401** (503 means the api has no key) | exit 1 → `--rollback` |
| **After the workers are recreated** | inside `worker_llm_export`, the same request **with its own key** (sent on stdin, never on a command line) must answer **400** "Missing job_id/request_id": authenticated, nothing read or written. 401 means the keys differ | exit 1 → `--rollback` |

Rollback manifests for older images set `PVIZ_REQUIRE_INTERNAL_API_KEY=0`.

Evidence:
- the rehearsal steps `check_refuses_missing_internal_key` and
  `deploy_refuses_missing_internal_key` (exit 1, no container changed) and
  `r2_internal_key_gate_logged` (`validation/phase6c/rehearsal/results.txt`);
- the request semantics are covered by `dev/phase6b/internal_api_auth.py` (12/12).

## Rotating it later

Generate a new value the same way, replacing the line. Then re-run the current manifest:
`PVIZ_BACKUP_CONFIRMED=<id> ./deploy.sh releases/current.env`. Compose recreates every
service whose environment changed, and the gates above verify the new key.
Reports queued during the switch are retried by the export worker.
