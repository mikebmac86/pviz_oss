# SPDX-License-Identifier: AGPL-3.0-only
# s0/normalization.py
"""
Identity normalization shared by every account path (password signup, login, OAuth,
password reset, account lookup): users.email_normalized is always `normalize_email(...)`.

  * surrounding whitespace removed, Unicode NFKC, lower case;
  * the domain in its IDNA (ASCII) form;
  * Gmail (gmail.com, googlemail.com -> gmail.com): dots and a +tag in the local part are
    ignored, because Gmail delivers all of them to one mailbox (AP-A02-09). Other domains
    keep their local part as is (lower-cased): elsewhere '.' and '+' can name distinct
    mailboxes.

Signup IP data: only the network prefix is kept (`signup_ip_prefix`): /24 for IPv4, /64 for
IPv6. The address itself is never stored.
"""
from __future__ import annotations

import ipaddress
import unicodedata

GMAIL_DOMAINS = {"gmail.com": "gmail.com", "googlemail.com": "gmail.com"}
MAX_EMAIL_LENGTH = 320


class InvalidEmail(ValueError):
    pass


def normalize_email(email: str) -> str:
    if not isinstance(email, str):
        raise InvalidEmail("email must be a string")
    value = unicodedata.normalize("NFKC", email).strip().lower()
    local, sep, domain = value.rpartition("@")
    if not sep or not local or not domain or any(c.isspace() for c in value):
        raise InvalidEmail("not an email address")
    try:
        domain = domain.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as e:
        raise InvalidEmail("invalid email domain") from e
    if not domain or "." not in domain:
        raise InvalidEmail("invalid email domain")
    if domain in GMAIL_DOMAINS:
        domain = GMAIL_DOMAINS[domain]
        local = local.split("+", 1)[0].replace(".", "")
        if not local:
            raise InvalidEmail("not an email address")
    out = f"{local}@{domain}"
    if len(out) > MAX_EMAIL_LENGTH:
        raise InvalidEmail("email too long")
    return out


def signup_ip_prefix(address: str | None) -> str | None:
    """The /24 (IPv4) or /64 (IPv6) network of a client address, as CIDR text; None if the
    address is missing or not an IP. An IPv4-mapped IPv6 address counts as IPv4."""
    if not address:
        return None
    try:
        ip = ipaddress.ip_address(address.strip())
    except ValueError:
        return None
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    bits = 24 if ip.version == 4 else 64
    return str(ipaddress.ip_network(f"{ip}/{bits}", strict=False))
