# SPDX-License-Identifier: AGPL-3.0-only
# backend/services/job_secrets.py
"""
Short-lived storage of a user-supplied GitHub access token for ONE analysis job.

A private repository needs a token to clone. The token is a credential, so it is handled
under these rules (validation/P4b, AP-A02-07):

  * It is never written to PostgreSQL, never put in an RQ payload (queued jobs stay
    (job_id, attempt) only), never placed in a URL or a command line, and never logged
    (services.redaction masks GitHub token shapes and PVIZ_GITHUB_TOKEN_KEY).
  * It is held in Valkey ENCRYPTED (Fernet) under a deployment key, with an expiry
    (PVIZ_GITHUB_TOKEN_TTL_SECONDS, default 4 h; clamped to 10 min .. 24 h), and deleted
    when the job reaches a terminal state or is canceled.
  * Only the worker's git process receives it, as a host-scoped Authorization header in its
    environment (services.git_safe).
  * No key configured, or a key that cannot decrypt: private-repository jobs are refused or
    fail cleanly. Public analyses never touch this module's key.

PVIZ_GITHUB_TOKEN_KEY is a Fernet key (32 url-safe base64 bytes). Several keys, comma
separated, are accepted: the first encrypts, all decrypt (rotation).
"""
from __future__ import annotations

import os
import uuid
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from redis.exceptions import RedisError

KEY_ENV = "PVIZ_GITHUB_TOKEN_KEY"
TTL_ENV = "PVIZ_GITHUB_TOKEN_TTL_SECONDS"
DEFAULT_TTL_SECONDS = 4 * 3600
MIN_TTL_SECONDS, MAX_TTL_SECONDS = 600, 24 * 3600
# Remembers that a job HAD a token, longer than the token lives: an expired token is then a clear
# "submit again", not a confusing "repository not found".
MARKER_TTL_SECONDS = 24 * 3600


class JobTokenUnavailable(RuntimeError):
    """Private-repository access is not configured, or the token store cannot be used."""


def _ttl() -> int:
    try:
        v = int(os.getenv(TTL_ENV, "") or DEFAULT_TTL_SECONDS)
    except ValueError:
        v = DEFAULT_TTL_SECONDS
    return max(MIN_TTL_SECONDS, min(v, MAX_TTL_SECONDS))


def _cipher() -> MultiFernet:
    keys = [k.strip() for k in (os.getenv(KEY_ENV) or "").split(",") if k.strip()]
    if not keys:
        raise JobTokenUnavailable(f"{KEY_ENV} is not set")
    try:
        return MultiFernet([Fernet(k) for k in keys])
    except (ValueError, TypeError):
        raise JobTokenUnavailable(f"{KEY_ENV} is not a valid Fernet key") from None


def private_repositories_configured() -> bool:
    try:
        _cipher()
        return True
    except JobTokenUnavailable:
        return False


def _key(job_id) -> str:
    return f"pviz:jobtoken:{uuid.UUID(str(job_id))}"


def _marker(job_id) -> str:
    return f"pviz:jobtoken-used:{uuid.UUID(str(job_id))}"


def store_job_token(job_id, token: str) -> None:
    """Encrypt and keep `token` for `job_id` until it expires or is discarded.
    Raises JobTokenUnavailable (no key, bad key, or Valkey unavailable)."""
    from jobs_queue import redis_conn
    ciphertext = _cipher().encrypt(token.encode("ascii"))
    try:
        pipe = redis_conn.pipeline()
        pipe.set(_key(job_id), ciphertext, ex=_ttl())
        pipe.set(_marker(job_id), b"1", ex=MARKER_TTL_SECONDS)
        pipe.execute()
    except (RedisError, OSError):
        raise JobTokenUnavailable("the token store is unavailable") from None


def load_job_token(job_id) -> tuple[Optional[str], bool]:
    """(token or None, whether this job ever had one). A job that had a token whose entry has
    expired returns (None, True). Raises JobTokenUnavailable if the store cannot be read or the
    stored value cannot be decrypted (key removed or changed)."""
    from jobs_queue import redis_conn
    try:
        pipe = redis_conn.pipeline()
        pipe.get(_key(job_id))
        pipe.exists(_marker(job_id))
        ciphertext, had = pipe.execute()
    except (RedisError, OSError):
        raise JobTokenUnavailable("the token store is unavailable") from None
    if ciphertext is None:
        return None, bool(had)
    try:
        return _cipher().decrypt(ciphertext).decode("ascii"), True
    except InvalidToken:
        raise JobTokenUnavailable("the stored token cannot be decrypted") from None


def discard_job_token(job_id) -> None:
    """Delete the token now (job finished or canceled). Best effort: the expiry is the backstop."""
    from jobs_queue import redis_conn
    try:
        redis_conn.delete(_key(job_id))
    except (RedisError, OSError):
        pass
