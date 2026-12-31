# SPDX-License-Identifier: AGPL-3.0-only
# api/admin.py
"""
Operational controls for administrators (verified accounts with users.is_admin). Every
change writes an admin_audit row in the same transaction.

  GET    /admin/users?email=…                    find accounts (normalized e-mail match)
  GET    /admin/users/{id}                       account, effective policy, usage, override
  POST   /admin/users/{id}/suspend {reason}      suspend (revokes sessions)
  POST   /admin/users/{id}/unsuspend
  PUT    /admin/users/{id}/usage-override {...}  set per-user limits (null = default)
  DELETE /admin/users/{id}/usage-override
  GET    /admin/flags                            operational switches
  PUT    /admin/flags/{key} {value}              e.g. submissions_enabled=false (pause)
  GET    /admin/usage                            admission slots, today's admissions, active jobs
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Optional
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from deps import get_db
from s0 import audit, identity
from s0.models import AdmissionDaily, AdmissionSlot, Job, SliceJob, SystemFlag, UsagePolicyOverride, User
from s0.normalization import InvalidEmail, normalize_email
from security import require_admin
from services.api_errors import ApiError, not_found
from services.security_events import security_event
from services.usage_policy import OVERRIDABLE, effective_policy, usage_counts

router = APIRouter(prefix="/admin", tags=["admin"])


class AdminUser(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    email: str
    is_verified: bool
    is_admin: bool
    is_active: bool
    suspended_at: Optional[datetime] = None
    suspended_reason: Optional[str] = None
    created_at: datetime


class SuspendRequest(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class OverrideRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    analyses_per_day: Optional[int] = Field(None, ge=0, le=1000)
    analyses_per_30d: Optional[int] = Field(None, ge=0, le=30000)
    concurrent_analyses: Optional[int] = Field(None, ge=0, le=20)
    slices_per_day: Optional[int] = Field(None, ge=0, le=100000)
    concurrent_slices: Optional[int] = Field(None, ge=0, le=20)
    max_sloc: Optional[int] = Field(None, ge=0, le=100_000_000)
    max_files: Optional[int] = Field(None, ge=0, le=10_000_000)
    max_repo_bytes: Optional[int] = Field(None, ge=0, le=107_374_182_400)
    note: Optional[str] = Field(None, max_length=1000)


class FlagRequest(BaseModel):
    value: Any
    description: Optional[str] = Field(None, max_length=500)


def _user(db: Session, user_id: UUID, *, lock: bool = False) -> User:
    q = select(User).where(User.id == user_id)
    user = db.execute(q.with_for_update() if lock else q).scalar_one_or_none()
    if user is None:
        raise not_found("User")
    return user


def _detail(db: Session, user: User) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    override = db.get(UsagePolicyOverride, user.id)
    a, s = usage_counts(db, user.id, "analysis", now=now), usage_counts(db, user.id, "slice", now=now)
    return {
        "user": AdminUser.model_validate(user).model_dump(mode="json"),
        "effective_policy": effective_policy(db, user, now=now).as_dict(),
        "override": {k: getattr(override, k) for k in (*OVERRIDABLE, "note")} if override else None,
        "usage": {"analyses": a.__dict__, "slices": s.__dict__},
    }


@router.get("/users")
def find_users(email: Optional[str] = None, limit: int = 50, db: Session = Depends(get_db),
               admin: User = Depends(require_admin)) -> list[AdminUser]:
    q = select(User).order_by(User.created_at.desc()).limit(min(max(limit, 1), 200))
    if email:
        try:
            q = q.where(User.email_normalized == normalize_email(email))
        except InvalidEmail:
            return []
    return [AdminUser.model_validate(u) for u in db.execute(q).scalars()]


@router.get("/users/{user_id}")
def get_user(user_id: UUID, db: Session = Depends(get_db), admin: User = Depends(require_admin)) -> dict[str, Any]:
    return _detail(db, _user(db, user_id))


@router.post("/users/{user_id}/suspend")
def suspend_user(user_id: UUID, payload: SuspendRequest, db: Session = Depends(get_db),
                 admin: User = Depends(require_admin)) -> dict[str, Any]:
    user = _user(db, user_id, lock=True)
    if user.id == admin.id:
        raise ApiError(409, "cannot_suspend_self", "Administrators cannot suspend their own account.")
    identity.suspend_user(db, user, actor_user_id=admin.id, reason=payload.reason)
    db.commit()
    security_event("account_suspended", user=str(user.id), actor=str(admin.id))
    return _detail(db, user)


@router.post("/users/{user_id}/unsuspend")
def unsuspend_user(user_id: UUID, db: Session = Depends(get_db), admin: User = Depends(require_admin)) -> dict[str, Any]:
    user = _user(db, user_id, lock=True)
    identity.unsuspend_user(db, user, actor_user_id=admin.id)
    db.commit()
    security_event("account_unsuspended", level=logging.INFO, user=str(user.id), actor=str(admin.id))
    return _detail(db, user)


@router.put("/users/{user_id}/usage-override")
def set_usage_override(user_id: UUID, payload: OverrideRequest, db: Session = Depends(get_db),
                       admin: User = Depends(require_admin)) -> dict[str, Any]:
    user = _user(db, user_id, lock=True)
    values = payload.model_dump()
    if all(values[k] is None for k in OVERRIDABLE):
        raise ApiError(422, "invalid_parameter", "Set at least one limit, or DELETE the override.")
    row = db.get(UsagePolicyOverride, user.id) or UsagePolicyOverride(user_id=user.id)
    before = {k: getattr(row, k) for k in OVERRIDABLE}
    for k, v in values.items():
        setattr(row, k, v)
    row.updated_by = admin.id
    db.add(row)
    audit.record(db, "usage.override_set", actor_kind="admin", actor_user_id=admin.id, target_user_id=user.id,
                 details={"before": before, "after": {k: values[k] for k in OVERRIDABLE}})
    db.commit()
    return _detail(db, user)


@router.delete("/users/{user_id}/usage-override")
def delete_usage_override(user_id: UUID, db: Session = Depends(get_db), admin: User = Depends(require_admin)) -> dict:
    user = _user(db, user_id, lock=True)
    row = db.get(UsagePolicyOverride, user.id)
    if row is None:
        raise not_found("Usage override")
    before = {k: getattr(row, k) for k in OVERRIDABLE}
    db.delete(row)
    audit.record(db, "usage.override_deleted", actor_kind="admin", actor_user_id=admin.id, target_user_id=user.id,
                 details={"before": before})
    db.commit()
    return _detail(db, user)


@router.get("/flags")
def list_flags(db: Session = Depends(get_db), admin: User = Depends(require_admin)) -> list[dict[str, Any]]:
    return [{"key": f.key, "value": f.value, "description": f.description, "updated_at": f.updated_at}
            for f in db.execute(select(SystemFlag).order_by(SystemFlag.key)).scalars()]


@router.put("/flags/{key}")
def set_flag(key: str, payload: FlagRequest, db: Session = Depends(get_db),
             admin: User = Depends(require_admin)) -> dict[str, Any]:
    row = db.get(SystemFlag, key, with_for_update=True)
    before = row.value if row is not None else None
    row = row or SystemFlag(key=key)
    row.value, row.updated_by = payload.value, admin.id
    if payload.description is not None:
        row.description = payload.description
    db.add(row)
    audit.record(db, "flag.set", actor_kind="admin", actor_user_id=admin.id, details={"key": key, "before": before,
                                                                                    "after": payload.value})
    try:
        db.commit()
    except Exception:
        db.rollback()
        raise ApiError(422, "invalid_parameter", "Invalid flag key or value (submissions_enabled and "
                                                 "slicing_enabled take true or false).") from None
    return {"key": row.key, "value": row.value, "description": row.description}


@router.get("/usage")
def service_usage(db: Session = Depends(get_db), admin: User = Depends(require_admin)) -> dict[str, Any]:
    today = datetime.now(timezone.utc).date()
    slots = db.execute(select(AdmissionSlot).order_by(AdmissionSlot.pool, AdmissionSlot.slot_no)).scalars().all()
    daily = dict(db.execute(select(AdmissionDaily.pool, AdmissionDaily.admitted).where(AdmissionDaily.day == today)).all())
    jobs = dict(db.execute(select(Job.status, func.count()).where(Job.status.in_(("queued", "running", "cancel_requested")))
                           .group_by(Job.status)).all())
    slices = dict(db.execute(select(SliceJob.status, func.count()).where(SliceJob.status.in_(("queued", "running")))
                             .group_by(SliceJob.status)).all())
    return {
        "slots": [{"pool": s.pool, "slot_no": s.slot_no, "held_by": str(s.job_id or s.slice_job_id or "") or None,
                   "generation": s.generation, "leased_until": s.leased_until} for s in slots],
        "admitted_today": daily, "active_jobs": jobs, "active_slice_jobs": slices,
    }
