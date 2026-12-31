# SPDX-License-Identifier: AGPL-3.0-only
"""Environment for the service's child processes (the analyzer child, the slicer, START_HERE rendering).

A leaf module (standard library only), so every caller can import it without loading the analyzer.
"""
from __future__ import annotations

from typing import Dict, Mapping

# Never passed to a child process: none of them needs the service's credentials.
_SECRET_EXACT = frozenset({"DATABASE_URL", "REDIS_URL", "VALKEY_URL", "SENTRY_DSN"})
_SECRET_PREFIXES = ("AWS_", "S3_", "SPACES_", "SMTP_", "JWT_", "STRIPE_", "TURNSTILE_", "GITHUB_",
                    "GOOGLE_", "OAUTH_", "POSTGRES", "PG", "MAIL_", "RESEND_", "SENDGRID_", "GEMINI_",
                    "OPENAI_", "ANTHROPIC_")
_SECRET_MARKERS = ("SECRET", "PASSWORD", "PASSWD", "TOKEN", "CREDENTIAL", "PRIVATE_KEY", "API_KEY",
                   "ACCESS_KEY", "DSN", "COOKIE", "SESSION_KEY")


def child_env(environ: Mapping[str, str]) -> Dict[str, str]:
    """environ without anything that looks like a credential or a service address."""
    out = {}
    for k, v in environ.items():
        u = k.upper()
        if u in _SECRET_EXACT or u.startswith(_SECRET_PREFIXES) or any(m in u for m in _SECRET_MARKERS):
            continue
        out[k] = v
    return out
