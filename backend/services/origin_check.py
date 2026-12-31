# SPDX-License-Identifier: AGPL-3.0-only
# services/origin_check.py
"""
Cross-site request refusal for state-changing requests (P2a, AP-A02-10).

The session is a cookie (pviz_auth, SameSite=Lax). SameSite stops most cross-site sends,
but not same-site siblings or top-level navigations, and it does nothing for login CSRF
(a foreign page logging the victim into another account). So every unsafe-method request
that a browser labels with an Origin (or, failing that, a Referer) must come from an
allowed origin: the frontend and the local development origins - the same list CORS uses.

Requests with neither header are not from a browser page (curl, the MCP server, the
Stripe webhook) and cannot be cross-site forgeries; they pass. "Origin: null" (opaque
origins: sandboxed frames, privacy redirects) is refused.

PVIZ_ORIGIN_CHECK_ENABLED=0 turns the check off (rollback only).
"""

from __future__ import annotations

import os
from typing import Mapping
from urllib.parse import urlsplit

SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})

# The free relaunch has no server-to-server endpoint (the Stripe webhook and the internal LLM
# report endpoint were removed in S2): no path is exempt.

LOCAL_DEV_ORIGINS = (
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)
PUBLIC_ORIGINS = (
    "https://pvizgenerator.com",
    "https://api.pvizgenerator.com",
)
DEFAULT_ALLOWED_ORIGINS = LOCAL_DEV_ORIGINS + PUBLIC_ORIGINS

REFUSAL_DETAIL = "Cross-site request refused."

ENABLED = os.getenv("PVIZ_ORIGIN_CHECK_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def _origin_of(url: str) -> str | None:
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def _allowed_origins(environ: Mapping[str, str] = os.environ) -> tuple[str, ...]:
    """The public origins, plus the local development ones everywhere EXCEPT production (PVIZ_DEPLOYMENT_ENV unset or
    production, the same rule as the JWT secret and the password work factor): a production service has no use for
    http://localhost:3000 and should not trust a page served from a developer's machine (2026-12 security review)."""
    production = (environ.get("PVIZ_DEPLOYMENT_ENV") or "production").strip().lower() == "production"
    origins = list(PUBLIC_ORIGINS if production else DEFAULT_ALLOWED_ORIGINS)
    front = _origin_of(environ.get("PVIZ_APP_FRONT_URL", ""))
    if front and front not in origins:
        origins.append(front)
    return tuple(origins)


ALLOWED_ORIGINS = _allowed_origins()


def refusal(method: str, path: str, headers: Mapping[str, str]) -> str | None:
    """The refusal detail for a cross-site state-changing request, or None to let it through."""
    if not ENABLED or method.upper() in SAFE_METHODS:
        return None
    origin = headers.get("origin")
    if origin is not None:
        return None if _origin_of(origin) in ALLOWED_ORIGINS else REFUSAL_DETAIL
    referer = headers.get("referer")
    if referer is not None:
        return None if _origin_of(referer) in ALLOWED_ORIGINS else REFUSAL_DETAIL
    return None
