# Schema suite (S0)

Tests for the database schema (`backend/s0`, `backend/migrations`) against a real
PostgreSQL 16, never SQLite. They are separate from `tests/backend`, which tests
the application on a freshly migrated S0 database of its own; the two suites share no database.

```bash
tests/run_s0_tests.sh <backend image> <absolute out dir> [pytest args]
```

The runner starts `tests/compose.s0.yml` (Postgres 16 on an internal network, plus the test
runner image) and removes it on exit. It writes `s0-junit.xml`, `s0-pytest.log` and
`s0_schema.sql` (a `pg_dump --schema-only` of the migrated evidence database).

| File | Covers |
|---|---|
| `test_migrations.py` | upgrade from empty, exact table set, no commercial/LLM/MCP/plaintext-token structures, `alembic check`, autogenerate diff, migrated schema == `create_all` (constraints, partial indexes, triggers), downgrade/re-apply, repeatability, failure rollback, legacy-schema refusal, startup schema check, `python -m s0.migrate` |
| `test_identity.py` | e-mail normalization, signup IP prefix, registration race, sign-in, OAuth identities (returning, changed e-mail, unverified e-mail, duplicates, reassignment, conflicts, concurrent first sign-in), safe takeover, suspension, session revocation, IP retention |
| `test_tokens.py` | hashed verification and reset tokens: storage, expiry, replay, resend, reset, password-change revocation, concurrent redemption |
| `test_usage_admission.py` | usage_events and overrides constraints and indexes; admission slots and daily counters, including concurrent transactions; configuration-driven slot rows |
| `test_records.py` | jobs, slice jobs, admin audit, idempotency records, system flags |
| `test_boundary.py` | the S0 package imports nothing of the application; the application uses S0 only (no legacy models, no Alembic tree, no `create_all`) |
