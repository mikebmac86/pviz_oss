# SPDX-License-Identifier: AGPL-3.0-only
# services/usage_policy.py
"""
The free service's usage policy: per-user quotas and repository limits.

Values come from three places, in increasing precedence:
  1. the code defaults below (conservative development values, see DEFAULTS);
  2. the environment, PVIZ_QUOTA_<FIELD> (for example PVIZ_QUOTA_ANALYSES_PER_DAY=5);
  3. a per-user row in usage_policy_overrides (admin), where a non-NULL column replaces the
     value for that user and NULL keeps the default.
None of these values is approved product policy (PVIZ-RELAUNCH-002 §11, decision D2): they
are provisional and adjustable without code changes.

Counting (services.usage_policy.usage_counts, against usage_events):
  * concurrency     = the user's events of that kind in state `reserved`;
  * rolling windows = events in state `reserved` or `consumed` created in the last 24 h /
    30 days. `released` (system failure, cancellation) and `rejected` (the repository
    exceeded a limit) do not count against them;
  * rejected_per_day bounds repeated oversized submissions: `rejected` analyses in 24 h.
  * new accounts: for new_account_hours after verification, analyses_per_day is at most
    new_account_analyses_per_day (unless an override sets analyses_per_day).
"""
from __future__ import annotations

import os
from dataclasses import asdict, dataclass, fields, replace
from datetime import datetime, timedelta, timezone
from typing import Mapping, Optional
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from s0.models import UsageEvent, UsagePolicyOverride, User

MIB = 1024 * 1024

# Development defaults. Repository limits follow the P3 capacity evidence for the current
# 2 vCPU / 3.8 GiB droplet with a 1,792 MiB worker (REPORT P3 §11.5): about 150k SLOC,
# 7,000 files, 250 MB clone. Several 400-550k SLOC repositories exceeded 1,792 MiB there.
DEFAULTS = {
    "concurrent_analyses": 1,
    "analyses_per_day": 3,
    "analyses_per_30d": 30,
    "new_account_analyses_per_day": 1,
    "new_account_hours": 24,
    "rejected_per_day": 5,
    "concurrent_slices": 2,
    "slices_per_day": 200,
    "max_sloc": 150_000,
    "max_files": 7_000,
    "max_repo_bytes": 250 * MIB,
}

# Language-dependent repository size (PVIZ-RELAUNCH-013, Policy E of validation/P8-capacity
# RESOURCE_POLICY_RECOMMENDATION.md; a staging candidate, PENDING OWNER REVIEW). Off unless
# PVIZ_QUOTA_LANGUAGE_CAPS=1: then the SLOC limit of a repository follows its measured language
# composition (services.analysis_scope, the analyzer's own extensions and exclusions) instead of
# the single max_sloc, which remains the cap for an unknown or unsupported mix. Each value is
# overridable with PVIZ_QUOTA_MAX_SLOC_<KEY> (keys below). JavaScript and TypeScript share one
# analyzer bucket and one cap. Hard runtime limits (worker memory, deadline, bundle size) are
# unchanged by any of this.
LANGUAGE_CAP_DEFAULTS = {
    "python": 250_000,
    "typescript/javascript": 500_000,
    "java": 150_000,
    "kotlin": 250_000,
    "go": 500_000,
    "rust": 500_000,
    "ruby": 150_000,
    # LANGUAGE-EXPANSION-01: new languages start at the conservative universal fallback (150k) until
    # their capacity is validated; overridable (PVIZ_QUOTA_MAX_SLOC_CSHARP / _PHP) without a rebuild.
    "csharp": 150_000,
    "php": 150_000,
    "cpp": 150_000,     # 2026-12-02: same conservative start for the tree-sitter structural languages
    "swift": 150_000,
    "scala": 150_000,
}
LANGUAGE_CAP_ENV_KEY = {"typescript/javascript": "JS_TS"}       # PVIZ_QUOTA_MAX_SLOC_JS_TS
PREDOMINANT_SHARE_PCT = 70      # PVIZ_QUOTA_PREDOMINANT_SHARE_PCT
MATERIAL_SHARE_PCT = 10         # PVIZ_QUOTA_MATERIAL_SHARE_PCT


@dataclass(frozen=True)
class LanguageCaps:
    enabled: bool
    fallback_max_sloc: int
    by_language: dict
    predominant_share_pct: int
    material_share_pct: int


def language_caps(env: Mapping[str, str] = os.environ, *, fallback_max_sloc: int) -> LanguageCaps:
    enabled = (env.get("PVIZ_QUOTA_LANGUAGE_CAPS") or "").strip().lower() in ("1", "true", "yes", "on")
    by_language = {lang: _env_int(env, f"PVIZ_QUOTA_MAX_SLOC_{LANGUAGE_CAP_ENV_KEY.get(lang, lang).upper()}", cap)
                   for lang, cap in LANGUAGE_CAP_DEFAULTS.items()}
    return LanguageCaps(enabled=enabled, fallback_max_sloc=fallback_max_sloc, by_language=by_language,
                        predominant_share_pct=min(100, _env_int(env, "PVIZ_QUOTA_PREDOMINANT_SHARE_PCT",
                                                                PREDOMINANT_SHARE_PCT)),
                        material_share_pct=min(100, _env_int(env, "PVIZ_QUOTA_MATERIAL_SHARE_PCT",
                                                             MATERIAL_SHARE_PCT)))


@dataclass(frozen=True)
class SlocLimit:
    limit: int
    rule: str                    # universal | override | predominant | mixed | fallback
    composition: dict            # language -> percent of the in-scope SLOC (rounded)
    detail: str


def sloc_limit_for(sloc_by_language: Mapping[str, int], policy: "UsagePolicy",
                   caps: Optional[LanguageCaps] = None) -> SlocLimit:
    """The SLOC limit of one repository from its measured composition (never from anything the
    client sent). With language caps off, or with an admin override of max_sloc for this user,
    it is policy.max_sloc. Otherwise (Policy E, with one safeguard):
      * a language with >= predominant_share_pct of the SLOC gives its cap;
      * otherwise the smallest cap among languages with >= material_share_pct;
      * and never more than the mix allows when each language uses its share of its own cap
        (sum of sloc_l / cap_l <= 1): a 70 % Go / 30 % Ruby repository does not get the Go cap
        for its Ruby part. This can only lower the Policy E value, never raise it.
    A language without a configured cap, or a scope without supported code, uses the fallback."""
    caps = caps or language_caps(fallback_max_sloc=policy.max_sloc)
    total = sum(int(v or 0) for v in sloc_by_language.values())
    composition = {k: round(100.0 * v / total, 1) for k, v in sorted(sloc_by_language.items()) if total and v}
    if not caps.enabled:
        return SlocLimit(policy.max_sloc, "universal", composition, "one limit for every language")
    if "max_sloc" in policy.overridden:
        return SlocLimit(policy.max_sloc, "override", composition, "a limit set for this account")
    if total <= 0:
        return SlocLimit(caps.fallback_max_sloc, "fallback", composition, "no supported code was measured")
    cap = {lang: caps.by_language.get(lang, caps.fallback_max_sloc) for lang in sloc_by_language}
    lead = max(sloc_by_language, key=lambda k: (sloc_by_language[k], k))
    if 100.0 * sloc_by_language[lead] / total >= caps.predominant_share_pct:
        rule, base = "predominant", cap[lead]
        detail = f"{lead} is {composition[lead]:g} % of the code"
    else:
        material = [l for l, v in sloc_by_language.items() if v and 100.0 * v / total >= caps.material_share_pct]
        material = material or [lead]
        low = min(material, key=lambda l: (cap[l], l))
        rule, base = "mixed", cap[low]
        detail = f"no language is {caps.predominant_share_pct} % of the code; the lowest limit among " \
                 + ", ".join(f"{l} {composition[l]:g} %" for l in sorted(material)) + f" is {low}'s"
    weighted = sum(v / float(cap[l]) for l, v in sloc_by_language.items() if v and cap[l] > 0)
    budget = int(total / weighted) if weighted > 0 else base
    if budget < base:
        detail += f"; reduced to {budget:,} for this language mix"
    return SlocLimit(min(base, budget), rule, composition, detail)


# Global daily admission ceilings (admission_daily), per pool.
GLOBAL_DAILY_DEFAULTS = {"analysis": 200, "slices": 5_000}

OVERRIDABLE = ("analyses_per_day", "analyses_per_30d", "concurrent_analyses", "slices_per_day",
               "concurrent_slices", "max_sloc", "max_files", "max_repo_bytes")


@dataclass(frozen=True)
class UsagePolicy:
    concurrent_analyses: int
    analyses_per_day: int
    analyses_per_30d: int
    new_account_analyses_per_day: int
    new_account_hours: int
    rejected_per_day: int
    concurrent_slices: int
    slices_per_day: int
    max_sloc: int
    max_files: int
    max_repo_bytes: int
    overridden: tuple[str, ...] = ()

    def as_dict(self) -> dict:
        return asdict(self)


def _env_int(env: Mapping[str, str], name: str, default: int) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    value = int(raw)
    if value < 0:
        raise ValueError(f"{name} must be >= 0")
    return value


def default_policy(env: Mapping[str, str] = os.environ) -> UsagePolicy:
    return UsagePolicy(**{k: _env_int(env, f"PVIZ_QUOTA_{k.upper()}", v) for k, v in DEFAULTS.items()})


def global_daily_limit(pool: str, env: Mapping[str, str] = os.environ) -> int:
    return _env_int(env, f"PVIZ_GLOBAL_DAILY_{pool.upper()}", GLOBAL_DAILY_DEFAULTS[pool])


def effective_policy(db: Session, user: User, *, now: Optional[datetime] = None,
                     base: Optional[UsagePolicy] = None) -> UsagePolicy:
    """The policy for this user: defaults/environment, the new-account restriction, then
    the user's override row."""
    policy = base or default_policy()
    now = now or datetime.now(timezone.utc)
    row = db.get(UsagePolicyOverride, user.id)
    changes = {k: getattr(row, k) for k in OVERRIDABLE if row is not None and getattr(row, k) is not None}
    if ("analyses_per_day" not in changes and user.verified_at is not None
            and now - user.verified_at < timedelta(hours=policy.new_account_hours)):
        changes["analyses_per_day"] = min(policy.analyses_per_day, policy.new_account_analyses_per_day)
    return replace(policy, **changes, overridden=tuple(sorted(k for k in changes if row is not None
                                                                 and getattr(row, k, None) is not None)))


@dataclass(frozen=True)
class UsageCounts:
    active: int
    last_24h: int
    last_30d: int
    rejected_24h: int
    oldest_24h: Optional[datetime]
    oldest_30d: Optional[datetime]


def usage_counts(db: Session, user_id: UUID, kind: str, *, now: Optional[datetime] = None) -> UsageCounts:
    now = now or datetime.now(timezone.utc)
    d1, d30 = now - timedelta(hours=24), now - timedelta(days=30)
    counted = UsageEvent.state.in_(("reserved", "consumed"))
    base = (UsageEvent.user_id == user_id, UsageEvent.kind == kind)
    row = db.execute(select(
        func.count().filter(UsageEvent.state == "reserved"),
        func.count().filter(counted, UsageEvent.created_at >= d1),
        func.count().filter(counted, UsageEvent.created_at >= d30),
        func.count().filter(UsageEvent.state == "rejected", UsageEvent.created_at >= d1),
        func.min(UsageEvent.created_at).filter(counted, UsageEvent.created_at >= d1),
        func.min(UsageEvent.created_at).filter(counted, UsageEvent.created_at >= d30),
    ).where(*base)).one()
    return UsageCounts(*row)


def resets_at(oldest: Optional[datetime], window: timedelta) -> Optional[datetime]:
    """When the oldest counted event leaves the rolling window (a slot frees up)."""
    return oldest + window if oldest is not None else None


def policy_fields() -> tuple[str, ...]:
    return tuple(f.name for f in fields(UsagePolicy) if f.name != "overridden")


def log_effective_config(process: str, **extra) -> dict:
    """One security_event "config_effective" line with the environment-level policy this
    process enforces (API and workers read PVIZ_QUOTA_* / PVIZ_GLOBAL_DAILY_* / slot counts
    from their own environment, so a change takes effect at their restart). Together with
    admin_audit (overrides, flags) this makes every limit change traceable. No secrets."""
    from s0.admission import configured_slot_counts
    from services.security_events import security_event
    import logging as _logging
    lc = language_caps(fallback_max_sloc=default_policy().max_sloc)
    config = {"usage_policy": default_policy().as_dict(),
              "language_caps": {"enabled": lc.enabled, "by_language": lc.by_language,
                                "predominant_share_pct": lc.predominant_share_pct,
                                "material_share_pct": lc.material_share_pct},
              "global_daily": {pool: global_daily_limit(pool) for pool in GLOBAL_DAILY_DEFAULTS},
              "admission_slots_configured": configured_slot_counts(), **extra}
    config["usage_policy"].pop("overridden", None)
    security_event("config_effective", level=_logging.INFO, process=process, **config)
    return config
