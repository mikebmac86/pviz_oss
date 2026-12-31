# SPDX-License-Identifier: AGPL-3.0-only
# api/usage.py
"""
GET /usage: the signed-in user's effective usage policy, current usage and the service's
admission switches — what the frontend needs to explain quotas before a refusal.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from deps import get_db
from s0.models import SystemFlag, User
from security import require_verified_user
from services.usage_policy import effective_policy, language_caps, resets_at, usage_counts

router = APIRouter(prefix="/usage", tags=["usage"])


class UsageWindow(BaseModel):
    used: int
    limit: Optional[int]
    resets_at: Optional[datetime]


class KindUsage(BaseModel):
    active: int
    concurrent_limit: int
    last_24h: UsageWindow
    last_30d: Optional[UsageWindow] = None


class LanguageLimits(BaseModel):
    """Language-dependent repository size (PVIZ-RELAUNCH-013). When enabled, the SLOC limit of a
    repository follows its measured language composition; `by_language` are the caps for a
    repository predominantly in that language, `fallback_max_sloc` the cap for other mixes. When
    disabled, limits.max_sloc applies to every language. None of these is a promise that a
    repository below the limit completes: the analysis still runs within fixed memory and time."""
    enabled: bool
    by_language: dict[str, int]
    fallback_max_sloc: int
    predominant_share_pct: int
    material_share_pct: int


class UsageResponse(BaseModel):
    analyses: KindUsage
    slices: KindUsage
    rejected_analyses_24h: int
    rejected_analyses_limit: int
    limits: dict[str, int]
    language_limits: LanguageLimits
    overridden: list[str]
    service: dict[str, bool]


@router.get("", response_model=UsageResponse)
def get_usage(db: Session = Depends(get_db), current_user: User = Depends(require_verified_user)) -> UsageResponse:
    now = datetime.now(timezone.utc)
    policy = effective_policy(db, current_user, now=now)
    a = usage_counts(db, current_user.id, "analysis", now=now)
    s = usage_counts(db, current_user.id, "slice", now=now)
    flags = dict(db.execute(select(SystemFlag.key, SystemFlag.value)).all())
    day, month = timedelta(hours=24), timedelta(days=30)
    return UsageResponse(
        analyses=KindUsage(
            active=a.active, concurrent_limit=policy.concurrent_analyses,
            last_24h=UsageWindow(used=a.last_24h, limit=policy.analyses_per_day, resets_at=resets_at(a.oldest_24h, day)),
            last_30d=UsageWindow(used=a.last_30d, limit=policy.analyses_per_30d,
                                 resets_at=resets_at(a.oldest_30d, month))),
        slices=KindUsage(
            active=s.active, concurrent_limit=policy.concurrent_slices,
            last_24h=UsageWindow(used=s.last_24h, limit=policy.slices_per_day, resets_at=resets_at(s.oldest_24h, day))),
        rejected_analyses_24h=a.rejected_24h, rejected_analyses_limit=policy.rejected_per_day,
        limits={"max_sloc": policy.max_sloc, "max_files": policy.max_files, "max_repo_bytes": policy.max_repo_bytes},
        language_limits=_language_limits(policy),
        overridden=list(policy.overridden),
        service={"submissions_enabled": flags.get("submissions_enabled") is not False,
                 "slicing_enabled": flags.get("slicing_enabled") is not False},
    )


def _language_limits(policy) -> LanguageLimits:
    caps = language_caps(fallback_max_sloc=policy.max_sloc)
    # an account-specific max_sloc (admin override) replaces the language caps for that account
    enabled = caps.enabled and "max_sloc" not in policy.overridden
    return LanguageLimits(enabled=enabled, by_language=caps.by_language if enabled else {},
                          fallback_max_sloc=policy.max_sloc, predominant_share_pct=caps.predominant_share_pct,
                          material_share_pct=caps.material_share_pct)
