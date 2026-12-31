# SPDX-License-Identifier: AGPL-3.0-only
# security.py
"""
Session tokens and the request dependencies that authenticate and authorize users.

A session is a JWT (HS256, JWT_SECRET_KEY) with claims sub (user id), ver (the user's
token_version), is_verified and is_admin, carried in the Authorization header or the
pviz_auth cookie. It is current only while the database row says so
(s0.identity.session_is_current): same token_version, active, not suspended. Logout, a
password change, a reset, a suspension and an OAuth takeover all bump token_version.

Verification and admin rights are read from the database row, never from the claims.
Tokens of the retired MCP integration (typ="mcp") are refused (AP-A07-01).
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from uuid import UUID

from fastapi import Depends, Request
from fastapi.security import OAuth2PasswordBearer
import jwt
from jwt import InvalidTokenError as JWTError     # PyJWT (REMEDIATION Phase 2 item 5; was python-jose)
from sqlalchemy.orm import Session

from deps import get_db
from s0.identity import session_is_current
from s0.models import User
from s0.passwords import hash_password, verify_password  # noqa: F401 (re-exported for callers)
from services.api_errors import ApiError

MIN_JWT_SECRET_BYTES = 32
# Sample values that appear in this repository (the example env file, the local stack, the end-to-end stack). Anyone can
# read them, so a production service that signs tokens with one of them lets anyone forge a session.
_SAMPLE_SECRET_MARKERS = ("change_me", "changeme", "not-for-production", "dev-only", "example", "placeholder")


def jwt_secret_problem(secret: str, environ=os.environ) -> Optional[str]:
    """Why `secret` may not sign production sessions, or None. Only production is checked (the same rule as
    PVIZ_PASSWORD_PBKDF2_ROUNDS in s0/passwords.py): the development, test and CI environments set
    PVIZ_DEPLOYMENT_ENV to something else and keep their sample secrets. Unset means production."""
    if (environ.get("PVIZ_DEPLOYMENT_ENV") or "production").strip().lower() != "production":
        return None
    if len(secret.encode("utf-8")) < MIN_JWT_SECRET_BYTES:
        return f"JWT_SECRET_KEY is shorter than {MIN_JWT_SECRET_BYTES} bytes; use a random value (for example `openssl rand -hex 32`)"
    lowered = secret.lower()
    if any(marker in lowered for marker in _SAMPLE_SECRET_MARKERS):
        return "JWT_SECRET_KEY looks like a sample value from the repository; use a random value"
    return None


SECRET_KEY = os.getenv("JWT_SECRET_KEY")
if not SECRET_KEY:
    raise RuntimeError("JWT_SECRET_KEY environment variable is required")
_secret_problem = jwt_secret_problem(SECRET_KEY)
if _secret_problem:
    raise RuntimeError(_secret_problem)

ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = int(os.getenv("PVIZ_ACCESS_TOKEN_EXPIRE_MINUTES", "60"))

# Still useful for /auth/token (OAuth2 password flow for programmatic clients)
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/token")

EMAIL_UNVERIFIED_DETAIL = "Email address not verified. Verify your email to use this feature."

# PyJWT refuses a token whose `iat` is later than the verifier's clock, with no tolerance. A clock that steps back
# (a VM resynchronising its time; another API replica whose clock is behind) then rejected a session minted a
# moment earlier: random 401s for valid sessions. `iat` is not a security boundary here (the signature proves the
# server minted the token, `exp` bounds its life and stays exact, token_version revokes it), so it is not checked.
# python-jose, used before PyJWT, did not check it either.
_DECODE_OPTIONS = {"verify_iat": False}


def create_access_token(data: Dict[str, Any], expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    now = datetime.now(timezone.utc)
    expire = now + (expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "iat": now})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def session_token_for(user: User) -> str:
    return create_access_token({
        "sub": str(user.id),
        "ver": user.token_version,
        "is_verified": bool(user.is_verified),
        "is_admin": bool(user.is_admin),
    })


def _credentials_error() -> ApiError:
    return ApiError(401, "authentication_required", "Could not validate credentials.",
                    headers={"WWW-Authenticate": "Bearer"})


def _extract_token_from_request(request: Request) -> str:
    """The JWT from `Authorization: Bearer <token>`, else the pviz_auth cookie."""
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        return auth_header.split(" ", 1)[1]
    cookie_token = request.cookies.get("pviz_auth")
    if cookie_token:
        return cookie_token
    raise _credentials_error()


def decode_session_token(token: str) -> Dict[str, Any]:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options=_DECODE_OPTIONS)
    except JWTError:
        raise _credentials_error() from None
    if payload.get("typ") == "mcp":            # retired MCP token (AP-A07-01)
        raise _credentials_error()
    if payload.get("sub") is None or not isinstance(payload.get("ver"), int):
        raise _credentials_error()
    return payload


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    # A plain `def`: FastAPI runs it in the threadpool, so the JWT check and the user
    # lookup never block the event loop (PERF-1).
    token = _extract_token_from_request(request)
    payload = decode_session_token(token)
    try:
        user = db.get(User, UUID(str(payload["sub"])))
    except ValueError:
        raise _credentials_error() from None
    if user is not None and user.suspended_at is not None:
        raise ApiError(403, "account_suspended", "This account is suspended.")
    if not session_is_current(user, payload):
        raise _credentials_error()
    # Kept for GET /auth/me, which refreshes a session cookie whose is_verified claim is stale.
    request.state.jwt_payload = payload
    request.state.auth_via_cookie = token == request.cookies.get("pviz_auth")
    return user


def require_verified_user(current_user: User = Depends(get_current_user)) -> User:
    """403 email_unverified unless users.is_verified (read from the row, not the claim): a
    verification takes effect immediately and a stale token cannot carry an old value."""
    if not current_user.is_verified:
        raise ApiError(403, "email_unverified", EMAIL_UNVERIFIED_DETAIL)
    return current_user


def session_cookie_identity(request: Request) -> tuple[str, int] | None:
    """(user id, token version) of a valid pviz_auth cookie on the request, else None. Never raises."""
    token = request.cookies.get("pviz_auth")
    if not token:
        return None
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM], options=_DECODE_OPTIONS)
    except JWTError:
        return None
    sub, ver = payload.get("sub"), payload.get("ver")
    if sub is None or not isinstance(ver, int) or payload.get("typ") == "mcp":
        return None
    return str(sub), ver


def require_admin(current_user: User = Depends(require_verified_user)) -> User:
    if not current_user.is_admin:
        raise ApiError(403, "admin_required", "Admin privileges required.")
    return current_user
