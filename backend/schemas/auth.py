# SPDX-License-Identifier: AGPL-3.0-only
# schemas/auth.py
from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, constr


# Cloudflare Turnstile response token (services/challenge.py). Optional in the schema: the
# server decides whether a challenge is required and answers 400 challenge_required.
ChallengeToken = Optional[constr(max_length=4096)]


class SignupRequest(BaseModel):
    """Signup asks for an address only. The password is chosen when the address is verified (VerifyEmailRequest), so
    nobody can set one for an address they do not own. A client that still sends `password` has it ignored."""
    email: EmailStr
    turnstile_token: ChallengeToken = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: constr(min_length=8, max_length=256)
    turnstile_token: ChallengeToken = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class CurrentUserResponse(BaseModel):
    id: UUID
    email: EmailStr
    is_verified: bool
    is_admin: bool = False
    created_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class VerifyEmailRequest(BaseModel):
    """The e-mailed token plus the password the owner of the address chooses now. Verifying always sets the password."""
    token: constr(min_length=1, max_length=256)
    password: constr(min_length=8, max_length=256)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr
    turnstile_token: ChallengeToken = None


class ResetPasswordRequest(BaseModel):
    token: constr(min_length=1, max_length=256)
    new_password: constr(min_length=8, max_length=256)


class ChangePasswordRequest(BaseModel):
    current_password: constr(min_length=1, max_length=256)
    new_password: constr(min_length=8, max_length=256)


class StatusMessage(BaseModel):
    status: str = "ok"
    message: str


class ChallengeConfigResponse(BaseModel):
    provider: str
    enforced: bool
    site_key: Optional[str] = None
    actions: dict[str, bool | str]
