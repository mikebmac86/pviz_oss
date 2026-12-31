# Carrying legacy accounts into S0 (`import_legacy_users.py`)

Optional, one-off, part of the S2 cutover. Without it the free service starts with no accounts
and everyone signs up again. The pre-S2 database is only READ (read-only session) and stays
as it is for rollback and record retention.

## What it does

Copies verified accounts: `id`, `email`, `password_hash`, `created_at`. Passwords keep working
(both systems use `pbkdf2_sha256`). Accounts are created verified, with `token_version` raised
by one, so every old session token stops working and people sign in again. Never carried:
verification/reset tokens, plan, token balances, trials, orders, jobs, Stripe data, signup IPs.
Admin rights are not carried unless `--keep-admins`.

| Case | Default | Option |
|---|---|---|
| e-mail never verified | skipped | `--include-unverified` (they must verify before using jobs) |
| `is_active = false` in the legacy database | skipped (data minimization) | `--inactive suspend` carries them suspended, which keeps the block |
| two legacy accounts, same identity key (Gmail dots / `+tag`) | the verified, then oldest one | none |
| hash not `pbkdf2_sha256` | account carried without a password (they reset it) | none |
| already in S0 (re-run, or they signed up again first) | left alone | none |

OAuth-only legacy users have a random password hash. They sign in with GitHub/Google again;
S0 links the provider on first sign-in (`resolve_oauth_login`).

## Before running

1. The cutover is approved, and a backup of **both** databases exists.
2. The S0 database is migrated (`deploy.sh` runs `migrate`, or run it yourself:
   `docker compose --env-file ../releases/<id>.env run --rm --no-deps migrate`).
3. Decide: do legacy users need a notice that their account moved to a free service with new
   terms? S0 has no terms-acceptance field; the notice (e-mail or first-sign-in banner) is
   outside this script.

## Run (on the droplet, from `/home/pviz/pviz/deploy`)

```bash
umask 077
# the legacy URL goes in a 0600 file, never on a command line
printf 'LEGACY_DATABASE_URL=%s\n' '<legacy postgres URL, read-only role preferred>' > ../env/legacy-import.env
set -a; . ../releases/<id>.env; set +a        # PVIZ_BACKEND_IMAGE
run() { docker run --rm --user "$(id -u):$(id -g)" --env-file ../env/prod.env --env-file ../env/legacy-import.env \
          -v "$PWD/ops:/ops:ro" -v "$PWD/../releases:/out" "$PVIZ_BACKEND_IMAGE" \
          python /ops/import_legacy_users.py --report /out/legacy-import-report.json "$@"; }
run --keep-admins           # dry run: counts only; read it (admin_rights_withheld must be 0)
run --keep-admins --apply   # writes to the S0 database in one transaction
# --keep-admins: the legacy admin (the owner) keeps admin rights. An admin account that is
# unverified or inactive in the legacy database is still skipped; check the dry-run counts.
shred -u ../env/legacy-import.env
```

`prod.env`'s `DATABASE_URL` must already point at the **S0** database. The script refuses when
both URLs name the same database, when the "legacy" side already has `email_normalized`, or when
the S0 side is not at the migration head. It prints counts only (no addresses, hashes or URLs);
the report file holds legacy ids and decisions. Re-running is safe.

## Verify

Sign in on the live site with a real legacy account (yours); `SELECT count(*) FROM users` on the
S0 database equals `inserted` plus the accounts created since the cutover.
