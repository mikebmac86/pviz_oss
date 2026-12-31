# SPDX-License-Identifier: AGPL-3.0-only
# api/auth.py
"""
Accounts and sessions on the S0 identity services (s0.identity, s0.account_tokens).

  GET  /auth/challenge         Turnstile configuration for the browser (public site key only)
  POST /auth/signup            Turnstile; create an unverified account and e-mail a verification
                               link; the same 202 answer when the address is already registered
  POST /auth/verify            redeem the link token (hashed, single use, 24 h)
  POST /auth/verify/resend     replace the link (the earlier one stops working)
  POST /auth/login             e-mail + password -> session JWT + pviz_auth cookie
  POST /auth/token             the same for OAuth2 password-flow clients (no cookie)
  GET  /auth/me                the signed-in account
  POST /auth/logout            revoke every session of the account (token_version + 1)
  POST /auth/forgot-password   Turnstile; e-mail a reset link (hashed, single use, 1 h); same answer either way
  POST /auth/reset-password    set a new password with the reset token; revokes every session
  POST /auth/change-password   signed-in password change; revokes the other sessions
  GET  /auth/{github,google}            OAuth authorization URL + state cookie
  GET  /auth/{github,google}/callback   sign in by provider identity (provider, subject)

No signup bonus, trial, plan or MCP token: the service is free and verified-account only.

Anti-abuse (PVIZ-RELAUNCH-009): server-verified Turnstile on signup, password reset and, after
repeated failures, sign-in (services/challenge.py, services/auth_guard.py); per-client route
limits (signup: PVIZ_SIGNUP_RATE_LIMIT); signup velocity per network; no answer reveals whether
an address is registered (signup, forgot-password and login answer the same either way).
"""
from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import logging
import secrets
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, BackgroundTasks, Depends, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.orm import Session

from deps import get_db
from s0 import identity
from s0.account_tokens import (
    AlreadyVerified,
    TokenError,
    issue_reset_token,
    issue_verification_token,
    redeem_reset_token,
    redeem_verification_token,
    set_password,
)
from s0.account_tokens import RESET_TTL, VERIFICATION_TTL
from s0.models import User
from schemas.auth import (
    ChallengeConfigResponse,
    ChangePasswordRequest,
    CurrentUserResponse,
    ForgotPasswordRequest,
    LoginRequest,
    ResetPasswordRequest,
    SignupRequest,
    StatusMessage,
    TokenResponse,
    VerifyEmailRequest,
)
from security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    get_current_user,
    session_token_for,
    verify_password,
)
from services import auth_guard, challenge
from services.api_errors import ApiError
from services.emailer import send_account_exists_email, send_password_reset_email, send_verification_email
from services.rate_limit import RouteRateLimiter as RateLimiter, client_ip, route_limits
from services.security_events import net, security_event
from settings import settings

router = APIRouter(prefix="/auth", tags=["auth"])
log = logging.getLogger(__name__)

FRONTEND_BASE_URL: str = settings.pviz_app_front_url

# Cookie Domain attribute (PVIZ_COOKIE_DOMAIN; empty = host-only for local development).
COOKIE_DOMAIN: str | None = (settings.pviz_cookie_domain or "").strip() or None

# The session cookie lives exactly as long as the JWT inside it (AP-A02-10).
AUTH_COOKIE_MAX_AGE_SECONDS = ACCESS_TOKEN_EXPIRE_MINUTES * 60

# s0.identity.AccountError code -> HTTP status
_ACCOUNT_ERROR_STATUS = {
    "invalid_email": 422,
    "email_taken": 409,
    "suspended": 403,
    "inactive": 403,
    "provider_email_unverified": 400,
    "identity_conflict": 409,
    "missing_subject": 400,
    "unknown_provider": 400,
}
_ACCOUNT_ERROR_MESSAGE = {
    "invalid_email": "Not a valid e-mail address.",
    "email_taken": "An account with this e-mail address already exists.",
    "suspended": "This account is suspended.",
    "inactive": "This account is disabled.",
    "provider_email_unverified": "The provider did not confirm a verified e-mail address for this account.",
    "identity_conflict": "This account is already linked to a different identity of that provider.",
    "missing_subject": "The provider returned no account identifier.",
    "unknown_provider": "Unknown sign-in provider.",
}


def _account_error(e: identity.AccountError) -> ApiError:
    code = "account_suspended" if e.code == "suspended" else e.code
    return ApiError(_ACCOUNT_ERROR_STATUS.get(e.code, 400), code, _ACCOUNT_ERROR_MESSAGE.get(e.code, e.code))


def _verification_url(token: str) -> str:
    return f"{FRONTEND_BASE_URL}/verify?token={token}"


def _reset_url(token: str) -> str:
    return f"{FRONTEND_BASE_URL}/reset-password?token={token}"


SIGNUP_ACCEPTED = "Check your email to finish creating your account."
SIGNUP_NOTICE_INTERVAL_SECONDS = 3600


def _send_mail(send, *args) -> None:
    """Runs after the response (BackgroundTasks). The mails that answer an address-taking request (signup, forgot
    password) are sent here, not inside the request: an address with an account would otherwise pay for an SMTP round
    trip (up to 15 s) that an unknown address does not, and the response time would say which addresses have accounts.
    A failed send is logged (the mailer already logs it without the recipient) and never reaches the caller."""
    try:
        send(*args)
    except Exception as _exc:  # noqa: BLE001
        swallowed("api/auth:_send_mail", _exc)


def _notify_existing_account(db: Session, email: str, ip: str, background: BackgroundTasks) -> None:
    """Signup for an address that already has an account: tell the address's owner instead of telling the caller.
    An account that was never verified has no way to sign in (its password is chosen at verification), so signing up
    again is how its owner asks for a new link: that one gets a fresh verification e-mail (not more than one a minute,
    which also bounds how often anyone can replace a pending link). Any other account gets the "you already have an
    account" notice, at most once an hour."""
    user = identity.find_user_by_email(db, email)
    security_event("signup_duplicate", level=logging.INFO, net=net(ip))
    if user is None:
        return
    if not user.is_verified:
        if not user.is_active or user.suspended_at is not None:
            return
        if auth_guard.email_recently_sent(user.verification_expires_at, VERIFICATION_TTL):
            return
        try:
            token = issue_verification_token(db, user)
            db.commit()
        except AlreadyVerified as _exc:   # verified between the lookup and now: the notice below is the right mail
            swallowed("api/auth:_notify_existing_account", _exc)
            db.rollback()
        else:
            background.add_task(_send_mail, send_verification_email, user.email, _verification_url(token))
            return
    try:
        first = challenge._replay_store().set(f"pviz:signup-notice:{user.id}", b"1", nx=True,
                                              ex=SIGNUP_NOTICE_INTERVAL_SECONDS)
    except Exception:  # noqa: BLE001 (store unavailable: skip the courtesy e-mail)
        first = False
    if first:
        background.add_task(_send_mail, send_account_exists_email, user.email,
                            f"{FRONTEND_BASE_URL}/login", f"{FRONTEND_BASE_URL}/forgot-password")


def _set_auth_cookie(response: Response, access_token: str) -> None:
    """Set the pviz_auth httponly cookie — shared by all sign-in methods."""
    response.set_cookie(
        key="pviz_auth",
        value=access_token,
        httponly=True,
        samesite="lax",
        secure=True,
        max_age=AUTH_COOKIE_MAX_AGE_SECONDS,
        path="/",
        domain=COOKIE_DOMAIN,
    )


def _set_oauth_state_cookie(response: Response, state: str) -> None:
    response.set_cookie(key="oauth_state", value=state, httponly=True, secure=True, samesite="lax",
                        max_age=600, path="/", domain=COOKIE_DOMAIN)


def _token_error(e: TokenError, kind: str) -> ApiError:
    if e.code == "expired":
        return ApiError(400, f"{kind}_token_expired", "This link has expired. Request a new one.")
    return ApiError(400, f"{kind}_token_invalid", "This link is invalid or has already been used.")


def _sign_in(response: Response, user: User) -> TokenResponse:
    token = session_token_for(user)
    _set_auth_cookie(response, token)
    return TokenResponse(access_token=token)


# ------------------------------------------------------------------------------ signup / verify

@router.get("/challenge", response_model=ChallengeConfigResponse,
            dependencies=[Depends(RateLimiter(times=120, seconds=60))])
def challenge_config() -> ChallengeConfigResponse:
    """Whether the Turnstile challenge is enforced, and the public site key for the widget."""
    return ChallengeConfigResponse(**challenge.public_config())


@router.post(
    "/signup",
    response_model=StatusMessage,
    status_code=status.HTTP_202_ACCEPTED,
    # Per client address (IPv6: per /64). Turnstile and the per-network velocity limit sit
    # behind it, so the per-address limit can stay loose enough for shared NAT addresses.
    dependencies=route_limits("PVIZ_SIGNUP_RATE_LIMIT", "10/3600,30/86400"),
)
def signup(payload: SignupRequest, request: Request, background: BackgroundTasks,
           db: Session = Depends(get_db)) -> StatusMessage:
    """202 with the same message whether or not the address was already registered (no
    account enumeration); the address's owner is told by e-mail in that case."""
    ip = client_ip(request)
    challenge.verify(payload.turnstile_token, action="signup", client_ip=ip)
    auth_guard.check_signup_velocity(db, ip)
    try:
        user = identity.register_user(db, payload.email, client_ip=ip)
        token = issue_verification_token(db, user)
        db.commit()
    except identity.AccountError as e:
        db.rollback()
        if e.code != "email_taken":
            raise _account_error(e) from None
        _notify_existing_account(db, payload.email, ip, background)
        return StatusMessage(message=SIGNUP_ACCEPTED)
    background.add_task(_send_mail, send_verification_email, user.email, _verification_url(token))
    return StatusMessage(message=SIGNUP_ACCEPTED)


@router.post(
    "/verify",
    response_model=StatusMessage,
    dependencies=[Depends(RateLimiter(times=10, seconds=300)), Depends(RateLimiter(times=30, seconds=86400))],
)
def verify_email(payload: VerifyEmailRequest, request: Request, response: Response,
                 db: Session = Depends(get_db)) -> StatusMessage:
    try:
        user = redeem_verification_token(db, payload.token, payload.password)
        db.commit()
    except TokenError as e:
        db.rollback()
        raise _token_error(e, "verification") from None
    # The link proves the mailbox and the request carries the password its owner just chose, which is the same proof a
    # password reset takes: sign this browser in (a suspended or inactive account is verified but not signed in).
    if user.is_active and user.suspended_at is None:
        _set_auth_cookie(response, session_token_for(user))
    return StatusMessage(message="Your email has been verified and your password is set.")


@router.post(
    "/verify/resend",
    response_model=StatusMessage,
    dependencies=[Depends(RateLimiter(times=3, seconds=300)), Depends(RateLimiter(times=10, seconds=86400))],
)
def resend_verification_email(db: Session = Depends(get_db),
                              current_user: User = Depends(get_current_user)) -> StatusMessage:
    if current_user.is_verified:
        return StatusMessage(message="Email is already verified.")
    # Per-account cooldown: a second request within a minute does not send another e-mail.
    if auth_guard.email_recently_sent(current_user.verification_expires_at, VERIFICATION_TTL):
        return StatusMessage(message="Verification email resent successfully.")
    try:
        token = issue_verification_token(db, current_user)
        db.commit()
    except AlreadyVerified as _exc:
        swallowed("api/auth:resend_verification_email", _exc)
        return StatusMessage(message="Email is already verified.")
    send_verification_email(current_user.email, _verification_url(token))
    return StatusMessage(message="Verification email resent successfully.")


# ------------------------------------------------------------------------------ sessions

def _authenticate(db: Session, request: Request, email: str, password: str, challenge_token: str | None) -> User:
    """Password sign-in. After repeated failures from this client or for this account, a
    Turnstile token is required first (services/auth_guard.py)."""
    ip = client_ip(request)
    auth_guard.check_login(challenge_token, client_ip=ip, email=email)
    try:
        user = identity.authenticate_password(db, email, password)
    except identity.AccountError as e:
        raise _account_error(e) from None
    if user is None:
        auth_guard.record_login_failure(client_ip=ip, email=email)
        raise ApiError(401, "invalid_credentials", "Incorrect email or password.")
    auth_guard.clear_account_failures(email)
    return user


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(RateLimiter(times=10, seconds=300)), Depends(RateLimiter(times=50, seconds=86400))],
)
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)) -> TokenResponse:
    return _sign_in(response, _authenticate(db, request, payload.email, payload.password, payload.turnstile_token))


@router.post(
    "/token",
    response_model=TokenResponse,
    dependencies=[Depends(RateLimiter(times=10, seconds=300)), Depends(RateLimiter(times=50, seconds=86400))],
)
def login_for_access_token(request: Request, form_data: OAuth2PasswordRequestForm = Depends(),
                           db: Session = Depends(get_db)) -> TokenResponse:
    """OAuth2 password-flow token endpoint for programmatic clients (no cookie). A required
    challenge token is sent in the X-Turnstile-Token header."""
    user = _authenticate(db, request, form_data.username, form_data.password,
                         request.headers.get("X-Turnstile-Token"))
    return TokenResponse(access_token=session_token_for(user))


@router.get("/me", response_model=CurrentUserResponse, dependencies=[Depends(RateLimiter(times=300, seconds=60))])
def get_me(request: Request, response: Response, current_user: User = Depends(get_current_user)) -> CurrentUserResponse:
    """The signed-in account. is_verified comes from the database; a session cookie whose
    is_verified claim is stale (verified in another browser) is re-issued here."""
    payload = getattr(request.state, "jwt_payload", None) or {}
    if (getattr(request.state, "auth_via_cookie", False)
            and payload.get("is_verified") != bool(current_user.is_verified)):
        _set_auth_cookie(response, session_token_for(current_user))
    return CurrentUserResponse.model_validate(current_user)


@router.post("/logout", response_model=StatusMessage, dependencies=[Depends(RateLimiter(times=20, seconds=60))])
def logout(response: Response, current_user: User = Depends(get_current_user),
           db: Session = Depends(get_db)) -> StatusMessage:
    """Sign out everywhere: every session token of the account stops working."""
    identity.revoke_sessions(db, current_user)
    db.commit()
    response.delete_cookie(key="pviz_auth", path="/", domain=COOKIE_DOMAIN)
    return StatusMessage(message="Signed out.")


# ------------------------------------------------------------------------------ passwords

@router.post(
    "/forgot-password",
    response_model=StatusMessage,
    dependencies=[Depends(RateLimiter(times=5, seconds=3600)), Depends(RateLimiter(times=15, seconds=86400))],
)
def forgot_password(payload: ForgotPasswordRequest, request: Request, background: BackgroundTasks,
                    db: Session = Depends(get_db)) -> StatusMessage:
    challenge.verify(payload.turnstile_token, action="password_reset", client_ip=client_ip(request))
    user = identity.find_user_by_email(db, payload.email)
    # Per-account cooldown: no second e-mail within a minute (same answer either way).
    if user is not None and auth_guard.email_recently_sent(user.reset_expires_at, RESET_TTL):
        user = None
    token = issue_reset_token(db, user) if user is not None else None
    if token is not None:
        db.commit()
        background.add_task(_send_mail, send_password_reset_email, user.email, _reset_url(token))
    return StatusMessage(message="If an account exists for that email, a reset link has been sent.")


@router.post(
    "/reset-password",
    response_model=StatusMessage,
    dependencies=[Depends(RateLimiter(times=10, seconds=300)), Depends(RateLimiter(times=30, seconds=86400))],
)
def reset_password(payload: ResetPasswordRequest, response: Response, db: Session = Depends(get_db)) -> StatusMessage:
    try:
        redeem_reset_token(db, payload.token, payload.new_password)
        db.commit()
    except TokenError as e:
        db.rollback()
        raise _token_error(e, "reset") from None
    response.delete_cookie(key="pviz_auth", path="/", domain=COOKIE_DOMAIN)
    return StatusMessage(message="Your password has been reset. Sign in with the new password.")


@router.post(
    "/change-password",
    response_model=TokenResponse,
    dependencies=[Depends(RateLimiter(times=5, seconds=300))],
)
def change_password(payload: ChangePasswordRequest, response: Response, db: Session = Depends(get_db),
                    current_user: User = Depends(get_current_user)) -> TokenResponse:
    """Every other session is revoked; this one continues with a new session token."""
    if not verify_password(payload.current_password, current_user.password_hash):
        raise ApiError(403, "invalid_credentials", "The current password is incorrect.")
    set_password(db, current_user, payload.new_password)
    db.commit()
    return _sign_in(response, current_user)


# ------------------------------------------------------------------------------ OAuth

GITHUB_REDIRECT_URI = f"{FRONTEND_BASE_URL}/auth/github/callback"
GOOGLE_REDIRECT_URI = f"{FRONTEND_BASE_URL}/auth/google/callback"


def _require_oauth(client_id: str, client_secret: str, provider: str) -> None:
    if not client_id or not client_secret:
        raise ApiError(503, "oauth_not_configured", f"{provider} sign-in is not configured.")


def _check_state(request: Request, response: Response, state: str) -> None:
    stored_state = request.cookies.get("oauth_state")
    if not stored_state or not secrets.compare_digest(stored_state, state):
        raise ApiError(400, "oauth_state_invalid", "Invalid OAuth state.")
    response.delete_cookie("oauth_state", path="/", domain=COOKIE_DOMAIN)


# Bound at import: tests replace the module's httpx with a fake provider.
_PROVIDER_ERRORS = (httpx.HTTPError, ValueError)


@contextmanager
def _provider_errors(provider: str):
    """A provider that is unreachable, slow, or answers with something other than JSON: 502
    oauth_provider_unavailable (never an unhandled 500). Logs the error class only."""
    try:
        yield
    except _PROVIDER_ERRORS as e:
        log.warning("oauth_provider_unavailable provider=%s error=%s", provider, type(e).__name__)
        raise ApiError(502, "oauth_provider_unavailable", f"{provider} sign-in is temporarily unavailable.") from None


def _oauth_sign_in(db: Session, request: Request, response: Response, *, provider: str, subject: Any,
                   email: str | None, email_verified: bool) -> TokenResponse:
    try:
        result = identity.resolve_oauth_login(db, provider=provider, subject=str(subject or ""), email=email,
                                              email_verified=email_verified, client_ip=client_ip(request))
        db.commit()
    except identity.AccountError as e:
        db.rollback()
        raise _account_error(e) from None
    if result.outcome == "takeover_unverified":
        log.warning("oauth_takeover_of_unverified_account user_id=%s provider=%s", result.user.id, provider)
    return _sign_in(response, result.user)


# The sign-in start and callback routes cost a worker thread and up to three outbound provider calls each, and count
# against the application's provider quota; an unthrottled client could use that to slow the API for everyone or get the
# provider to throttle sign-in (2026-12 security review). Per client address, loose enough for shared NAT addresses; it
# fails open (a limiter store outage must not stop sign-in; this is an abuse brake, not an access control).
OAUTH_LIMITS = route_limits("PVIZ_OAUTH_RATE_LIMIT", "30/60,120/3600", fail_open=True)


@router.get("/github", dependencies=OAUTH_LIMITS)
def github_login(response: Response) -> dict:
    """The GitHub authorization URL; sets the state cookie."""
    _require_oauth(settings.github_client_id, settings.github_client_secret, "GitHub")
    state = secrets.token_urlsafe(16)
    _set_oauth_state_cookie(response, state)
    params = {"client_id": settings.github_client_id, "redirect_uri": GITHUB_REDIRECT_URI,
              "scope": "read:user user:email", "state": state}
    return {"url": f"https://github.com/login/oauth/authorize?{urlencode(params)}"}


@router.get("/github/callback", response_model=TokenResponse, dependencies=OAUTH_LIMITS)
def github_callback(code: str, state: str, request: Request, response: Response,
                    db: Session = Depends(get_db)) -> TokenResponse:
    """Exchange the code, then sign in by GitHub user id (the stable subject)."""
    _require_oauth(settings.github_client_id, settings.github_client_secret, "GitHub")
    _check_state(request, response, state)
    with _provider_errors("GitHub"):
        token_resp = httpx.post(
            "https://github.com/login/oauth/access_token",
            json={"client_id": settings.github_client_id, "client_secret": settings.github_client_secret,
                  "code": code, "redirect_uri": GITHUB_REDIRECT_URI},
            headers={"Accept": "application/json"}, timeout=10,
        )
        github_token = token_resp.json().get("access_token")
        if not github_token:
            raise ApiError(400, "oauth_failed", "GitHub OAuth failed.")
        headers = {"Authorization": f"Bearer {github_token}", "Accept": "application/json"}
        profile = httpx.get("https://api.github.com/user", headers=headers, timeout=10).json()
        emails = httpx.get("https://api.github.com/user/emails", headers=headers, timeout=10).json()
    primary = next((e.get("email") for e in emails if isinstance(e, dict) and e.get("primary") is True
                    and e.get("verified") is True and e.get("email")), None) if isinstance(emails, list) else None
    subject = profile.get("id") if isinstance(profile, dict) else None
    return _oauth_sign_in(db, request, response, provider="github", subject=subject, email=primary,
                          email_verified=primary is not None)


@router.get("/google", dependencies=OAUTH_LIMITS)
def google_login(response: Response) -> dict:
    """The Google authorization URL; sets the state cookie."""
    _require_oauth(settings.google_client_id, settings.google_client_secret, "Google")
    state = secrets.token_urlsafe(16)
    _set_oauth_state_cookie(response, state)
    params = {"client_id": settings.google_client_id, "redirect_uri": GOOGLE_REDIRECT_URI, "response_type": "code",
              "scope": "openid email profile", "state": state, "access_type": "online"}
    return {"url": f"https://accounts.google.com/o/oauth2/v2/auth?{urlencode(params)}"}


@router.get("/google/callback", response_model=TokenResponse, dependencies=OAUTH_LIMITS)
def google_callback(code: str, state: str, request: Request, response: Response,
                    db: Session = Depends(get_db)) -> TokenResponse:
    """Exchange the code, then sign in by Google account id (the stable subject)."""
    _require_oauth(settings.google_client_id, settings.google_client_secret, "Google")
    _check_state(request, response, state)
    with _provider_errors("Google"):
        token_resp = httpx.post(
            "https://oauth2.googleapis.com/token",
            data={"client_id": settings.google_client_id, "client_secret": settings.google_client_secret, "code": code,
                  "grant_type": "authorization_code", "redirect_uri": GOOGLE_REDIRECT_URI},
            timeout=10,
        )
        google_token = token_resp.json().get("access_token")
        if not google_token:
            raise ApiError(400, "oauth_failed", "Google OAuth failed.")
        info = httpx.get("https://www.googleapis.com/oauth2/v2/userinfo",
                         headers={"Authorization": f"Bearer {google_token}"}, timeout=10).json()
    info = info if isinstance(info, dict) else {}
    # Only an explicit boolean true from Google counts as verified (AP-A02-05).
    return _oauth_sign_in(db, request, response, provider="google", subject=info.get("id") or info.get("sub"),
                          email=info.get("email"), email_verified=info.get("verified_email") is True)
