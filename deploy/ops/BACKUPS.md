# Backups, retention and recovery readiness (E4 / gate G6)

Backups are **unverified, not presumed absent**. Postgres, Valkey and object storage are
external to the droplet; the droplet itself holds only the compose file, environment,
Caddy state (certificates) and logs. Nothing below changes data; the restore test writes
only to a scratch database you create for it. Each step is operator-run, with approval.

## Before every release (deploy.sh asks for `PVIZ_BACKUP_CONFIRMED=<release id>`)

| # | Item | How to verify | Pass |
|---|---|---|---|
| 1 | **Postgres backup from the last hour** | Managed (e.g. DigitalOcean Managed PostgreSQL): console → Backups shows a backup < 24 h old and point-in-time recovery enabled; take an on-demand backup / note the PITR timestamp before the deploy. Self-managed: `pg_backup_check.sh` (below) writes a custom-format dump and verifies it. | backup time recorded in the release log |
| 2 | **A restore has been tested** (once, then after any provider change) | Managed: restore/fork to a NEW cluster from a point in time, run the row-count query below, destroy the fork. Self-managed: `pg_backup_check.sh --restore-into <scratch database URL file>`. | row counts match within the dump time |
| 3 | **Droplet snapshot** | Console → Droplet → Snapshots (or `doctl compute snapshot list --resource droplet`): a snapshot from today. It captures compose, env, Caddy certificates. | snapshot name/date recorded |
| 4 | **Valkey**: persistence on, `maxmemory-policy` = `noeviction` (RQ must never lose keys to eviction) | `backup_checks.sh valkey` prints the two settings only (managed services may hide CONFIG; then read them in the console). | `noeviction`; AOF or RDB on |
| 5 | **Object storage**: versioning decision | `backup_checks.sh storage` prints the bucket's versioning status and lifecycle rule ids only. Enable versioning, or record an explicit acceptance that an overwrite is unrecoverable. | decision recorded |

Row counts for a restore comparison (no personal data):

```sql
select 'users', count(*) from users union all
select 'jobs', count(*) from jobs union all
select 'token_transactions', count(*) from token_transactions union all
select 'orders', count(*) from orders union all
select 'slice_jobs', count(*) from slice_jobs;
```

## Retention and lifecycle (decision AD-12, not activated)

Artifacts (bundles, side files, START_HERE, LLM reports, slice outputs) are never deleted
today (A6). **Do not enable destructive lifecycle rules before approval.** Proposed once
approved: slices 30 days, LLM outputs 180 days, bundles and side files per plan (365 days
proposed); noncurrent versions (if versioning is on) 30 days. Apply first to a test
prefix; confirm with `backup_checks.sh storage`.

## Rollback with data

This release adds **no schema change**. Rows and objects it writes remain readable by the
previous image, so an image rollback (`deploy.sh --rollback`) needs no data rollback.
Restoring the database is reserved for corruption; its RPO is the backup age.

## Phase 6C B2: evidence required before the first release (pass / fail)

Actual recovery evidence beats the mere presence of a backup setting. Each check is
operator-run and read-only toward production data. The restore test writes only to a
**new** cluster or scratch database, which you destroy afterwards.

| # | Check | Command / where | PASS when |
|---|---|---|---|
| B2.1 | Where Postgres and Valkey run (E-C4) | `grep -E '^(DATABASE_URL\|REDIS_URL)=' env/prod.env \| sed -E 's#(://)[^@/]*@#\1<redacted>@#'` | provider and host known (managed vs self-hosted decides B2.2/B2.3) |
| B2.2 | Recent Postgres backup | Managed: `doctl databases list --format ID,Name,Engine,Version`, then `doctl databases backups list <db-id>` (or console → Backups). Self-managed: `pg_backup_check.sh` | newest backup < 24 h old; point-in-time recovery window noted |
| B2.3 | **Restore actually works** | Managed: console → the cluster → *Fork* / *Restore from backup* into a **new** cluster. Put its connection URL in a 0600 file, then run the row-count query above through `docker run --rm postgres:16 psql "$(cat file)"`. Destroy the fork afterwards. Self-managed: `pg_backup_check.sh --restore-into <file>` | restored row counts match production's within the backup age; restore duration recorded |
| B2.4 | Valkey persistence and eviction | `preflight_collect.sh` → `b-valkey.txt` (through the api container, no image pull; `backup_checks.sh valkey` pulls `valkey/valkey`); managed services may hide CONFIG, so read them in the console (eviction policy; persistence) | `maxmemory-policy=noeviction`; persistence (AOF/RDB or provider-managed) on |
| B2.5 | Object storage recovery | `preflight_collect.sh` → `b-storage.txt` (api container's boto3, read-only; `backup_checks.sh storage` pulls `amazon/aws-cli`) | versioning `Enabled`, **or** a written acceptance that overwritten or deleted objects are unrecoverable; no lifecycle rule deletes current objects (AD-12 pending) |
| B2.6 | Droplet snapshot | `doctl compute snapshot list --resource droplet --format Name,CreatedAt,Size` (take one with `doctl compute droplet-action snapshot <droplet-id> --snapshot-name pviz-pre-release-<date> --wait`, an approved action) | a snapshot from the release day, *after* `preserve_running_images.sh` (so it contains the image archives) |
| B2.7 | Capacity | `df -h /; free -m; docker system df` | ≥ 15 GB free on `/`. The release pulls about 2.6 GB of new images; archives take about 1.3 GB; `deploy.sh` requires 8 GB. Free memory at idle is consistent with Phase 6 (about 2.7 GiB available); swap remains a separate decision (`HOST_MEMORY.md`) |

Record per check: the time, PASS/FAIL, and identifiers (backup id, snapshot name, fork
name). Never record connection strings.
