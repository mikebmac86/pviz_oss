# SPDX-License-Identifier: AGPL-3.0-only
# s0/audit.py
"""admin_audit rows. Callers add the row to their own transaction, so the audit record
commits (or rolls back) together with the change it describes."""
from __future__ import annotations

import uuid
from typing import Any, Mapping, Optional

from sqlalchemy.orm import Session

from s0.models import AdminAudit

# Actions written by the S0 services.
IDENTITY_LINKED = "identity.linked"
ACCOUNT_CREATED_OAUTH = "account.created_oauth"
ACCOUNT_TAKEOVER_UNVERIFIED = "account.takeover_unverified"
ACCOUNT_SUSPENDED = "account.suspended"
ACCOUNT_UNSUSPENDED = "account.unsuspended"


def record(
    session: Session,
    action: str,
    *,
    actor_kind: str = "system",
    actor_user_id: Optional[uuid.UUID] = None,
    target_user_id: Optional[uuid.UUID] = None,
    details: Optional[Mapping[str, Any]] = None,
) -> AdminAudit:
    row = AdminAudit(actor_kind=actor_kind, actor_user_id=actor_user_id, action=action,
                     target_user_id=target_user_id, details=dict(details or {}))
    session.add(row)
    return row
