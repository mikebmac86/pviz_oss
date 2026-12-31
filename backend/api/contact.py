# SPDX-License-Identifier: AGPL-3.0-only
# api/contact.py
"""
POST /api/contact: the public feedback / contact form (bug reports, suggestions, questions).

It is a public endpoint that sends e-mail, so it is restricted (PVIZ-RELAUNCH-009, WP D/E):
  * Turnstile, verified server side (action "feedback", services/challenge.py);
  * per client: 3 per hour and 10 per day (PVIZ_FEEDBACK_RATE_LIMIT);
  * service-wide: PVIZ_FEEDBACK_DAILY_LIMIT messages per UTC day (default 100), counted in
    Valkey; above it, or with the store unavailable -> 503 feedback_unavailable (the page
    then offers the e-mail address instead);
  * input: name <= 100, subject <= 200, message 10..5,000 characters, at most 10 links, no
    control characters in the name or subject (they end up in a mail header), a valid
    e-mail address; a filled-in hidden `website` field (a form-filling bot) is accepted
    with the normal answer and dropped.
The message goes to PVIZ_FEEDBACK_EMAIL (default: the configured contact address) and is
not stored or logged; the sender's address is included so a reply is possible.
"""
from __future__ import annotations

import html
import logging
import os
import re
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Request
from pydantic import BaseModel, EmailStr, Field, field_validator

from services import challenge
from services.api_errors import ApiError
from services.emailer import _dispatch_email
from services.rate_limit import client_ip, route_limits
from services.security_events import net, security_event

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["contact"])

SUPPORT_EMAIL = (os.getenv("PVIZ_FEEDBACK_EMAIL") or "mikemc@pvizgenerator.com").strip()

_NAME_MAX = 100
_SUBJECT_MAX = 200
_MESSAGE_MIN = 10
_MESSAGE_MAX = 5_000
_MAX_LINKS = 10
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_LINK = re.compile(r"https?://|www\.", re.IGNORECASE)


def _daily_limit() -> int:
    raw = (os.getenv("PVIZ_FEEDBACK_DAILY_LIMIT") or "").strip()
    return int(raw) if raw else 100


class ContactRequest(BaseModel):
    name: str = Field(max_length=1000)
    email: EmailStr
    subject: str = Field("", max_length=1000)
    message: str = Field(max_length=20_000)
    website: str = Field("", max_length=1000)         # honeypot: hidden from people
    turnstile_token: Optional[str] = Field(None, max_length=4096)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name is required.")
        if len(v) > _NAME_MAX:
            raise ValueError(f"Name must be {_NAME_MAX} characters or fewer.")
        if _CONTROL.search(v):
            raise ValueError("Name contains characters that are not allowed.")
        return v

    @field_validator("subject")
    @classmethod
    def validate_subject(cls, v: str) -> str:
        v = v.strip()
        if len(v) > _SUBJECT_MAX:
            raise ValueError(f"Subject must be {_SUBJECT_MAX} characters or fewer.")
        if _CONTROL.search(v):
            raise ValueError("Subject contains characters that are not allowed.")
        return v

    @field_validator("message")
    @classmethod
    def validate_message(cls, v: str) -> str:
        v = v.strip()
        if len(v) < _MESSAGE_MIN:
            raise ValueError(f"Message must be at least {_MESSAGE_MIN} characters.")
        if len(v) > _MESSAGE_MAX:
            raise ValueError(f"Message must be {_MESSAGE_MAX:,} characters or fewer.")
        if len(_LINK.findall(v)) > _MAX_LINKS:
            raise ValueError(f"Message may contain at most {_MAX_LINKS} links.")
        return v


class ContactResponse(BaseModel):
    success: bool = True
    message: str = "Thanks, your message was sent."


def _unavailable(reason: str, ip: str) -> ApiError:
    security_event("feedback_rejected", reason=reason, net=net(ip))
    return ApiError(503, "feedback_unavailable",
                    f"The feedback form is not available right now. Email {SUPPORT_EMAIL} instead.",
                    retry_after=3600)


def _count_today(ip: str) -> None:
    """Service-wide daily cap on outgoing feedback e-mail."""
    key = f"pviz:feedback:day:{datetime.now(timezone.utc).date().isoformat()}"
    try:
        store = challenge._replay_store()
        n = store.incr(key)
        store.expire(key, 2 * 86400, nx=True)
    except Exception:  # noqa: BLE001
        raise _unavailable("store_unavailable", ip) from None
    if n > _daily_limit():
        raise _unavailable("daily_limit", ip)


@router.post("/contact", response_model=ContactResponse,
             dependencies=route_limits("PVIZ_FEEDBACK_RATE_LIMIT", "3/3600,10/86400"))
def contact(body: ContactRequest, request: Request) -> ContactResponse:
    ip = client_ip(request)
    challenge.verify(body.turnstile_token, action="feedback", client_ip=ip)
    if body.website.strip():
        security_event("feedback_rejected", reason="honeypot", net=net(ip))
        return ContactResponse()
    _count_today(ip)

    e = html.escape
    subject_line = f"PViz feedback: {body.subject}" if body.subject else "PViz feedback form"
    body_text = (
        f"Name: {body.name}\n"
        f"Email: {body.email}\n"
        f"Subject: {body.subject or '(none)'}\n\n"
        f"{body.message}"
    )
    body_html = f"""
        <h2 style="color: #111827; font-size: 20px; margin: 0 0 20px;">Feedback form message</h2>
        <table style="width: 100%; border-collapse: collapse; margin-bottom: 20px;">
            <tr><td style="padding: 8px; font-weight: bold; color: #4b5563; width: 80px; vertical-align: top;">Name</td>
                <td style="padding: 8px;">{e(body.name)}</td></tr>
            <tr><td style="padding: 8px; font-weight: bold; color: #4b5563; vertical-align: top;">Email</td>
                <td style="padding: 8px;"><a href="mailto:{e(body.email)}" style="color: #047857;">{e(body.email)}</a></td></tr>
            <tr><td style="padding: 8px; font-weight: bold; color: #4b5563; vertical-align: top;">Subject</td>
                <td style="padding: 8px;">{e(body.subject) or "(none)"}</td></tr>
        </table>
        <hr style="border: 1px solid #e5e7eb; margin: 0 0 20px;" />
        <div style="white-space: pre-wrap; color: #374151; font-size: 15px; line-height: 1.6;">{e(body.message)}</div>
    """
    try:
        _dispatch_email(to_email=SUPPORT_EMAIL, subject=subject_line, body_text=body_text, body_html=body_html)
    except Exception:  # noqa: BLE001 (logged by the emailer without content)
        raise _unavailable("dispatch_failed", ip) from None
    security_event("feedback_sent", level=logging.INFO, net=net(ip))
    return ContactResponse()
