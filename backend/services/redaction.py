# SPDX-License-Identifier: AGPL-3.0-only
"""Remove credentials from text before it reaches a log line or an HTTP response.

Driver, git and HTTP-client errors can embed the URL they were given, user
credentials included: psycopg2 echoes a DSN it cannot parse, and a failed
`git clone https://<token>@github.com/...` puts the token in the exception's
argv. Anything built from such an exception goes through `redact()` first.
"""
from __future__ import annotations

import os
import re
from functools import lru_cache
from urllib.parse import urlsplit

MASK = "***"

# scheme://user:password@host  and  scheme://token@host
_URL_USERINFO = re.compile(r"(?P<scheme>\b[a-zA-Z][a-zA-Z0-9+.\-]*://)[^/\s@'\"]+@")
# libpq / generic key=value secrets: password=..., api_key: ..., "token": "..."
_KV_SECRET = re.compile(
    r"(?i)(?P<key>\b(?:password|passwd|pwd|secret|token|api[_-]?key|access[_-]?key)\b[\"']?\s*[=:]\s*)"
    r"(?P<val>\"[^\"]*\"|'[^']*'|[^\s,;&)\]}]+)"
)
_BEARER = re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=\-]+")
# HTTP basic credentials (base64), e.g. the `AUTHORIZATION: basic ...` header git sends with an access token
_BASIC = re.compile(r"(?i)\b(basic)\s+[A-Za-z0-9+/=]{16,}")
# GitHub, GitLab and Atlassian (Bitbucket) tokens, JWTs, Stripe keys
_TOKEN_SHAPES = re.compile(
    r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|glpat-[A-Za-z0-9._-]{16,}|AT(?:ATT|CTT)[A-Za-z0-9_=.-]{20,}"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"
    r"|(?:sk|rk|pk|whsec)_(?:live|test)_[A-Za-z0-9]{8,})"
)

# Environment variables whose values must never appear verbatim.
_SECRET_ENV = (
    "DATABASE_URL", "REDIS_URL", "VALKEY_URL", "JWT_SECRET_KEY", "AWS_SECRET_ACCESS_KEY",
    "AWS_ACCESS_KEY_ID", "STRIPE_API_KEY", "PVIZ_STRIPE_WEBHOOK_SECRET", "PVIZ_SMTP_PASSWORD",
    "GITHUB_CLIENT_SECRET", "GOOGLE_CLIENT_SECRET", "GEMINI_API_KEY", "PVIZ_INTERNAL_API_KEY",
    "PVIZ_GITHUB_TOKEN_KEY",
)


@lru_cache(maxsize=1)
def _known_secrets() -> tuple[str, ...]:
    values: set[str] = set()
    for name in _SECRET_ENV:
        v = os.getenv(name) or ""
        if not v:
            continue
        if "://" in v:
            # Mask a connection URL's password, keep its host for diagnosis.
            try:
                password = urlsplit(v).password
            except ValueError:
                password = None
            if password:
                values.add(password)
            continue
        values.add(v)
    # Short values would mask ordinary words.
    return tuple(sorted((s for s in values if len(s) >= 6), key=len, reverse=True))


def redact(text: object) -> str:
    """Return `text` as a string with credentials masked."""
    s = str(text)
    for secret in _known_secrets():
        if secret in s:
            s = s.replace(secret, MASK)
    s = _URL_USERINFO.sub(lambda m: f"{m.group('scheme')}{MASK}@", s)
    s = _BEARER.sub(lambda m: f"{m.group(1)} {MASK}", s)
    s = _BASIC.sub(lambda m: f"{m.group(1)} {MASK}", s)
    s = _TOKEN_SHAPES.sub(MASK, s)
    s = _KV_SECRET.sub(lambda m: f"{m.group('key')}{MASK}", s)
    return s


def describe(exc: BaseException, limit: int = 300) -> str:
    """`ClassName: redacted message`, truncated, for log lines."""
    msg = redact(exc)
    if len(msg) > limit:
        msg = msg[:limit] + "..."
    return f"{type(exc).__name__}: {msg}" if msg else type(exc).__name__
