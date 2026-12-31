# SPDX-License-Identifier: AGPL-3.0-only
"""S0: the clean relaunch database foundation (PVIZ-RELAUNCH-006, Phase P4a).

Everything for the new schema lives in this package:

  models.py          SQLAlchemy metadata of the S0 schema (its own DeclarativeBase)
  db.py              engines, sessions, and the schema-currency check for startup
  normalization.py   email normalization, signup IP prefixes
  passwords.py       password hashing (the scheme of security.py, so hashes carry over)
  identity.py        accounts: password users, OAuth identities, suspension, sessions
  account_tokens.py  hashed e-mail verification and password-reset tokens
  audit.py           admin_audit records
  admission.py       configuration-driven admission slot rows (seeding only)

The migration history for it is backend/migrations (0001_relaunch_baseline, 0002_..., 0003_...).

Integration boundary: since P4b/S2 (PVIZ-RELAUNCH-007) the application (main.py, api/,
workers/, services/) runs on this schema only; the legacy models.py and its Alembic tree are
gone. This package still imports nothing of the application (tests/s0/test_boundary.py).
"""
