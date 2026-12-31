# SPDX-License-Identifier: AGPL-3.0-only
# services/security_events.py
"""
Structured operational security log (PVIZ-RELAUNCH-009, WP F).

One line per event on the "pviz.security" logger:

    security_event {"event": "signup_throttled", "route": "/auth/signup", "net": "203.0.113.0/24", ...}

Events: rate_limited, challenge_failed, challenge_unavailable, login_challenge_required,
signup_velocity_limited, signup_duplicate, feedback_rejected, quota_refused, capacity_refused,
submissions_paused, account_suspended, worker_resource_failure, config_effective.

Never logged: passwords, session / verification / reset tokens, Turnstile responses, secret
keys, e-mail addresses, message bodies. Client addresses appear only as their network prefix
(/24 for IPv4, /64 for IPv6, the same granularity users.signup_ip_prefix keeps for 30 days);
how long these lines are kept is the log store's retention (an operations setting).
"""
from __future__ import annotations

import json
import logging
from typing import Any, Optional

from s0.normalization import signup_ip_prefix

log = logging.getLogger("pviz.security")


def net(address: Optional[str]) -> Optional[str]:
    """The client's network prefix for a log line; never the address itself."""
    return signup_ip_prefix(address)


def configure_process_logging() -> None:
    """Worker and reconciler processes (the API configures the root logger in main.py): make
    the "pviz" loggers, security events included, reach stderr at INFO."""
    pviz = logging.getLogger("pviz")
    if not pviz.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
        pviz.addHandler(handler)
        pviz.setLevel(logging.INFO)
        pviz.propagate = False


def security_event(name: str, *, level: int = logging.WARNING, **fields: Any) -> None:
    fields = {k: v for k, v in fields.items() if v is not None}
    log.log(level, "security_event %s", json.dumps({"event": name, **fields}, sort_keys=True, default=str))
