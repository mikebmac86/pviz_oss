# SPDX-License-Identifier: AGPL-3.0-only
# services/admission.py
"""
Atomic admission of analysis jobs and slice jobs (PVIZ-RELAUNCH-003 §2), on S0.

`admit` runs ONE transaction, in this order (fixed lock order: idempotency key -> user row
-> admission slot -> daily counter, so concurrent admissions cannot deadlock):

  1. Idempotency (optional Idempotency-Key). INSERT … ON CONFLICT DO NOTHING on
     idempotency_records (user, scope, key). A concurrent duplicate blocks on the unique
     index until the first transaction ends: if it committed, the request is a replay (the
     same body returns the existing job; a different body is refused,
     idempotency_key_reused); if it rolled back, this request proceeds as the first.
  2. Kill switch: system_flags submissions_enabled / slicing_enabled.
  3. SELECT the user row FOR UPDATE: one user's admissions serialize; suspended or
     unverified users are refused.
  4. Per-user policy (services.usage_policy): concurrency, rolling 24 h / 30 d windows,
     repeated rejected submissions.
  5. Create the job / slice job row (status queued).
  6. Claim a free global slot of the pool:
         UPDATE admission_slots SET job_id=…, generation=generation+1, leased_until=now()+lease
         WHERE (pool, slot_no) = (SELECT … WHERE free ORDER BY slot_no LIMIT 1
                                  FOR UPDATE SKIP LOCKED) RETURNING slot_no, generation
     No row: every slot is taken -> 503 capacity_exhausted. Concurrent admissions take
     different slots without waiting; the total never exceeds the number of rows.
  7. Count the admission in admission_daily (INSERT … ON CONFLICT DO UPDATE +1); above
     the pool's ceiling -> 503 daily_capacity_exhausted.
  8. usage_events(state=reserved) for the target, linked to the idempotency record.
  9. Mark the idempotency record completed (201, target id). COMMIT.

Any refusal raises ApiError after a ROLLBACK: nothing of the request remains (no job, no
slot, no count, no reservation, no idempotency record), so the same key may be retried.
The caller enqueues only after the commit (api/jobs.py, api/slices.py).

`release_slot` and `settle_usage` are the only ways a slot is freed and a reservation is
closed; both are guarded (generation / state) and therefore idempotent.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional, Union

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from s0.models import IdempotencyRecord, Job, SliceJob, SystemFlag, UsageEvent, User
from services.api_errors import ApiError
from services.security_events import security_event
from services.usage_policy import effective_policy, global_daily_limit, resets_at, usage_counts

POOL = {"analysis": "analysis", "slice": "slices"}
SCOPE = {"analysis": "jobs.create", "slice": "slices.create"}
FLAG = {"analysis": "submissions_enabled", "slice": "slicing_enabled"}

IDEMPOTENCY_TTL = timedelta(hours=int(os.getenv("PVIZ_IDEMPOTENCY_TTL_HOURS", "24")))
# How long a slot may stay held by a QUEUED job before the reconciler gives up on it.
QUEUE_LEASE = timedelta(seconds=int(os.getenv("PVIZ_QUEUE_LEASE_SECONDS", "3600")))

Target = Union[Job, SliceJob]


@dataclass
class Admission:
    target: Target
    replayed: bool


def request_fingerprint(body: Any) -> bytes:
    """SHA-256 of the canonical JSON of a request body (idempotency comparison)."""
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
                          .encode("utf-8")).digest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _retry_after(at: Optional[datetime], now: datetime) -> Optional[int]:
    return max(int((at - now).total_seconds()) + 1, 1) if at is not None else None


def _check_flag(db: Session, kind: str) -> None:
    value = db.execute(select(SystemFlag.value).where(SystemFlag.key == FLAG[kind])).scalar_one_or_none()
    if value is False:
        security_event("submissions_paused", level=logging.INFO, kind=kind)
        what = "Analysis submissions" if kind == "analysis" else "Slice requests"
        raise ApiError(503, "submissions_paused" if kind == "analysis" else "slicing_paused",
                       f"{what} are paused by the operators. Try again later.", retry_after=300)


def _check_quotas(db: Session, user: User, kind: str, now: datetime) -> None:
    policy = effective_policy(db, user, now=now)
    c = usage_counts(db, user.id, kind, now=now)
    if kind == "analysis":
        concurrent, per_day, per_30d = policy.concurrent_analyses, policy.analyses_per_day, policy.analyses_per_30d
    else:
        concurrent, per_day, per_30d = policy.concurrent_slices, policy.slices_per_day, None
    noun = "analysis" if kind == "analysis" else "slice request"

    def refused(reason: str, limit: int, used: int) -> None:
        security_event("quota_refused", level=logging.INFO, kind=kind, reason=reason, user=str(user.id), limit=limit, used=used)

    if c.active >= concurrent:
        refused("concurrency_limit", concurrent, c.active)
        raise ApiError(409, "concurrency_limit",
                       f"You already have {c.active} active {noun}(s); the limit is {concurrent}. "
                       "Wait for one to finish or cancel it.", extra={"limit": concurrent, "active": c.active})
    if c.last_24h >= per_day:
        refused("quota_24h", per_day, c.last_24h)
        at = resets_at(c.oldest_24h, timedelta(hours=24))
        raise ApiError(429, "quota_exhausted", f"Daily {noun} quota reached ({per_day} per 24 hours).",
                       retry_after=_retry_after(at, now),
                       extra={"window": "24h", "limit": per_day, "resets_at": at.isoformat() if at else None})
    if per_30d is not None and c.last_30d >= per_30d:
        refused("quota_30d", per_30d, c.last_30d)
        at = resets_at(c.oldest_30d, timedelta(days=30))
        raise ApiError(429, "quota_exhausted", f"30-day {noun} quota reached ({per_30d} per 30 days).",
                       retry_after=_retry_after(at, now),
                       extra={"window": "30d", "limit": per_30d, "resets_at": at.isoformat() if at else None})
    if kind == "analysis" and c.rejected_24h >= policy.rejected_per_day:
        refused("too_many_rejected_submissions", policy.rejected_per_day, c.rejected_24h)
        raise ApiError(429, "too_many_rejected_submissions",
                       f"{c.rejected_24h} submissions were refused for exceeding repository limits in the "
                       "last 24 hours. Try again later with a smaller repository.", retry_after=3600)


def _claim_slot(db: Session, pool: str, target: Target, kind: str) -> tuple[int, int]:
    column = "job_id" if kind == "analysis" else "slice_job_id"
    row = db.execute(text(
        f"UPDATE admission_slots SET {column} = :target, generation = generation + 1, "
        "leased_until = now() + make_interval(secs => :lease) "
        "WHERE (pool, slot_no) = (SELECT pool, slot_no FROM admission_slots WHERE pool = :pool "
        "AND job_id IS NULL AND slice_job_id IS NULL ORDER BY slot_no LIMIT 1 FOR UPDATE SKIP LOCKED) "
        "RETURNING slot_no, generation"),
        {"target": target.id, "pool": pool, "lease": QUEUE_LEASE.total_seconds()}).one_or_none()
    if row is None:
        security_event("capacity_refused", pool=pool, reason="slots_full")
        raise ApiError(503, "capacity_exhausted",
                       "The service is at capacity. Try again in a few minutes.", retry_after=60)
    return int(row[0]), int(row[1])


def _count_daily(db: Session, pool: str, now: datetime) -> None:
    admitted = db.execute(text(
        "INSERT INTO admission_daily (pool, day, admitted) VALUES (:pool, :day, 1) "
        "ON CONFLICT (pool, day) DO UPDATE SET admitted = admission_daily.admitted + 1 RETURNING admitted"),
        {"pool": pool, "day": now.date()}).scalar_one()
    if admitted > global_daily_limit(pool):
        security_event("capacity_refused", pool=pool, reason="daily_limit", limit=global_daily_limit(pool))
        tomorrow = datetime.combine(now.date() + timedelta(days=1), datetime.min.time(), tzinfo=timezone.utc)
        raise ApiError(503, "daily_capacity_exhausted",
                       "The service has reached today's capacity. Try again tomorrow (UTC).",
                       retry_after=_retry_after(tomorrow, now))


def admit(db: Session, *, user_id: uuid.UUID, kind: str, create_target: Callable[[], Target],
          idempotency_key: Optional[str] = None, fingerprint: Optional[bytes] = None,
          now: Optional[datetime] = None) -> Admission:
    """Admit one job ("analysis") or slice job ("slice") — see the module docstring."""
    now = now or _now()
    scope, pool = SCOPE[kind], POOL[kind]
    target_cls = Job if kind == "analysis" else SliceJob
    try:
        record_id: Optional[uuid.UUID] = None
        if idempotency_key is not None:
            record_id = db.execute(
                insert(IdempotencyRecord)
                .values(id=uuid.uuid4(), user_id=user_id, scope=scope, key=idempotency_key,
                        request_sha256=fingerprint, state="in_progress", expires_at=now + IDEMPOTENCY_TTL)
                .on_conflict_do_nothing(index_elements=["user_id", "scope", "key"])
                .returning(IdempotencyRecord.id)).scalar_one_or_none()
            if record_id is None:
                return _replay(db, user_id=user_id, scope=scope, key=idempotency_key, fingerprint=fingerprint,
                               target_cls=target_cls)

        _check_flag(db, kind)
        user = db.execute(select(User).where(User.id == user_id).with_for_update()).scalar_one_or_none()
        if user is None:
            raise ApiError(401, "authentication_required", "Could not validate credentials.")
        if user.suspended_at is not None:
            security_event("suspended_account_refused", kind=kind, user=str(user.id))
            raise ApiError(403, "account_suspended", "This account is suspended.")
        if not user.is_verified:
            raise ApiError(403, "email_unverified", "Email address not verified.")
        _check_quotas(db, user, kind, now)

        target = create_target()
        db.add(target)
        db.flush()
        slot_no, generation = _claim_slot(db, pool, target, kind)
        _count_daily(db, pool, now)
        target.admission_slot_no, target.admission_generation = slot_no, generation
        db.add(UsageEvent(user_id=user_id, kind=kind, state="reserved", idempotency_record_id=record_id,
                          **({"job_id": target.id} if kind == "analysis" else {"slice_job_id": target.id})))
        if record_id is not None:
            db.execute(update(IdempotencyRecord).where(IdempotencyRecord.id == record_id).values(
                state="completed", completed_at=now, response_status=201,
                **({"job_id": target.id} if kind == "analysis" else {"slice_job_id": target.id})))
        db.commit()
        return Admission(target, replayed=False)
    except BaseException:
        db.rollback()
        raise


def _replay(db: Session, *, user_id, scope, key, fingerprint, target_cls) -> Admission:
    rec = db.execute(select(IdempotencyRecord).where(
        IdempotencyRecord.user_id == user_id, IdempotencyRecord.scope == scope,
        IdempotencyRecord.key == key)).scalar_one_or_none()
    if rec is None:                                      # purged between the two statements
        raise ApiError(409, "idempotency_conflict", "Retry the request.", retry_after=1)
    if bytes(rec.request_sha256) != fingerprint:
        raise ApiError(422, "idempotency_key_reused",
                       "This Idempotency-Key was already used with a different request.")
    target_id = rec.job_id if target_cls is Job else rec.slice_job_id
    target = db.get(target_cls, target_id) if target_id is not None else None
    if rec.state != "completed" or target is None:
        raise ApiError(409, "idempotency_conflict",
                       "The original request with this Idempotency-Key did not produce a result.")
    db.commit()
    return Admission(target, replayed=True)


# ------------------------------------------------------------------------------ release / settle

def release_slot(db: Session, *, pool: str, slot_no: Optional[int], generation: Optional[int],
                 target_id: uuid.UUID) -> bool:
    """Free the slot if (and only if) it is still held by target_id at `generation`. The
    generation is bumped, so a worker still holding the old generation is fenced off."""
    if slot_no is None or generation is None:
        return False
    column = "job_id" if pool == "analysis" else "slice_job_id"
    return db.execute(text(
        f"UPDATE admission_slots SET {column} = NULL, leased_until = NULL, generation = generation + 1 "
        f"WHERE pool = :pool AND slot_no = :slot AND generation = :gen AND {column} = :target"),
        {"pool": pool, "slot": slot_no, "gen": generation, "target": target_id}).rowcount == 1


def settle_usage(db: Session, *, kind: str, target_id: uuid.UUID, state: str, reason: Optional[str] = None,
                 **measured: Optional[int]) -> bool:
    """Close the target's reservation: reserved -> consumed | released | rejected. Only a
    reserved event changes, so settling twice is a no-op (no double counting)."""
    column = UsageEvent.job_id if kind == "analysis" else UsageEvent.slice_job_id
    values: dict[str, Any] = {"state": state, "updated_at": _now()}
    if reason is not None:
        values["reason"] = reason[:200]
    values.update({k: v for k, v in measured.items() if v is not None})
    return db.execute(update(UsageEvent).where(column == target_id, UsageEvent.state == "reserved")
                      .values(**values)).rowcount == 1


def record_measurements(db: Session, *, kind: str, target_id: uuid.UUID, **measured: Optional[int]) -> None:
    column = UsageEvent.job_id if kind == "analysis" else UsageEvent.slice_job_id
    values = {k: v for k, v in measured.items() if v is not None}
    if values:
        db.execute(update(UsageEvent).where(column == target_id).values(**values, updated_at=_now()))
