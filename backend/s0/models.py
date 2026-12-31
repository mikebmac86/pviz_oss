# SPDX-License-Identifier: AGPL-3.0-only
# s0/models.py
"""
The S0 relaunch schema (validation/P4a/SCHEMA_SPECIFICATION.md).

Conventions:
  * timestamps are timestamptz, written in UTC (server default now());
  * enumerated and bounded values are text/integers with CHECK constraints, not native
    enums, so a value can be retired without a type rewrite;
  * constraint and index names come from NAMING_CONVENTION, so the migration and this
    metadata name every object identically;
  * deletion: a user's rows go with the user (CASCADE), except admin_audit, which keeps no
    foreign keys so the record outlives the account; usage_events keep their quota history
    when a job is deleted (SET NULL); an admission slot holding a job blocks the job's
    deletion (RESTRICT), so a slot is always freed through its fenced release.

Two rules live in triggers (DDL below, created by the migration and by create_all alike):
user_identities rows cannot be moved to another user, provider or subject, and admin_audit
rows cannot be updated.

Deliberately absent: token banks and transactions, products, orders, trial tables, payment
and pricing columns, LLM columns and statuses, MCP token state, analyzer selection.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import (
    DDL,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    PrimaryKeyConstraint,
    Text,
    UniqueConstraint,
    event,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import CIDR, JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

# Enumerated values (CHECK constraints below).
OAUTH_PROVIDERS = ("github", "google")
# Where a job's repository is hosted (jobs.provider; services/repo_providers.py has the rules for each).
JOB_PROVIDERS = ("github", "gitlab", "bitbucket")
_REPO_HOSTS = (("github", "github.com"), ("gitlab", "gitlab.com"), ("bitbucket", "bitbucket.org"))
REPO_URL_CANONICAL_SQL = ("(" + " OR ".join(f"(provider = '{k}' AND repo_url LIKE 'https://{h}/%')" for k, h in _REPO_HOSTS)
                          + ") AND char_length(repo_url) <= 300")
JOB_STATUSES = ("queued", "running", "completed", "failed", "cancel_requested", "canceled")
JOB_ACTIVE_STATUSES = ("queued", "running", "cancel_requested")
SLICE_JOB_STATUSES = ("queued", "running", "completed", "failed")
SLICE_MODES = ("nodes", "edges", "cycles", "directories", "tests", "blast-radius", "hubs", "entrypoints",
               "semantics", "full", "frameworks", "framework-target", "call-diagnostics", "affected-tests",
               # 0003
               "symbol", "code-quality", "dependency-path", "external-deps")
ARTIFACT_FORMATS = ("standard",)
# One format since 0004 (the compressed and "both" values were retired on 2026-12-12).
SLICE_OUTPUT_FORMATS = ("standard",)
USAGE_KINDS = ("analysis", "slice")
USAGE_STATES = ("reserved", "consumed", "released", "rejected")
ADMISSION_POOLS = ("analysis", "slices")
IDEMPOTENCY_SCOPES = ("jobs.create", "slices.create")
IDEMPOTENCY_STATES = ("in_progress", "completed")
AUDIT_ACTOR_KINDS = ("admin", "system")
# system_flags rows the migration seeds; each holds a JSON boolean.
BOOLEAN_FLAGS = ("submissions_enabled", "slicing_enabled")

TOKEN_DIGEST_BYTES = 32  # SHA-256


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class S0Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4,
                         server_default=text("gen_random_uuid()"))


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now())


def _updated_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), nullable=False, server_default=func.now(), onupdate=func.now())


# ---------------------------------------------------------------------------------------- users

class User(S0Base):
    """A verified-account holder. email_normalized (s0.normalization) is the identity key;
    email is the address as entered, used for mail. password_hash NULL means the account has
    no password sign-in (OAuth-only, or neutralized by a safe takeover). Verification and
    reset tokens are stored only as SHA-256 digests (s0.account_tokens). signup_ip_prefix
    holds the network prefix only (/24 or /64), never an address, and is purged after the
    retention period (s0.identity.purge_signup_ip_prefixes)."""
    __tablename__ = "users"
    __table_args__ = (
        UniqueConstraint("email_normalized"),
        CheckConstraint("char_length(email) BETWEEN 3 AND 320", name="email_length"),
        CheckConstraint("char_length(email_normalized) BETWEEN 3 AND 320 "
                        "AND email_normalized = lower(email_normalized) "
                        "AND position('@' IN email_normalized) > 1 "
                        "AND email_normalized !~ '\\s'", name="email_normalized_form"),
        CheckConstraint("token_version >= 1", name="token_version_positive"),
        CheckConstraint("is_verified = (verified_at IS NOT NULL)", name="verified_consistent"),
        CheckConstraint("suspended_reason IS NULL OR (suspended_at IS NOT NULL "
                        "AND char_length(suspended_reason) <= 500)", name="suspension_reason"),
        CheckConstraint("(verification_token_hash IS NULL) = (verification_expires_at IS NULL)",
                        name="verification_token_pair"),
        CheckConstraint(f"verification_token_hash IS NULL OR octet_length(verification_token_hash) = "
                        f"{TOKEN_DIGEST_BYTES}", name="verification_token_digest"),
        CheckConstraint("(reset_token_hash IS NULL) = (reset_expires_at IS NULL)", name="reset_token_pair"),
        CheckConstraint(f"reset_token_hash IS NULL OR octet_length(reset_token_hash) = {TOKEN_DIGEST_BYTES}",
                        name="reset_token_digest"),
        CheckConstraint("signup_ip_prefix IS NULL "
                        "OR (family(signup_ip_prefix) = 4 AND masklen(signup_ip_prefix) = 24) "
                        "OR (family(signup_ip_prefix) = 6 AND masklen(signup_ip_prefix) = 64)",
                        name="signup_ip_prefix_only"),
        Index("uq_users_verification_token_hash", "verification_token_hash", unique=True,
              postgresql_where=text("verification_token_hash IS NOT NULL")),
        Index("uq_users_reset_token_hash", "reset_token_hash", unique=True,
              postgresql_where=text("reset_token_hash IS NOT NULL")),
        Index("ix_users_signup_ip_prefix_created_at", "signup_ip_prefix", "created_at",
              postgresql_where=text("signup_ip_prefix IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    email: Mapped[str] = mapped_column(Text, nullable=False)
    email_normalized: Mapped[str] = mapped_column(Text, nullable=False)
    password_hash: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("true"))
    is_admin: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    is_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("false"))
    verified_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    token_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default=text("1"))
    suspended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    suspended_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    verification_token_hash: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    verification_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    reset_token_hash: Mapped[Optional[bytes]] = mapped_column(LargeBinary, nullable=True)
    reset_expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    signup_ip_prefix: Mapped[Optional[Any]] = mapped_column(CIDR, nullable=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()

    identities: Mapped[list["UserIdentity"]] = relationship(back_populates="user", cascade="all, delete-orphan",
                                                           passive_deletes=True)


class UserIdentity(S0Base):
    """An OAuth provider identity (provider, subject) linked to one user, permanently.
    email / email_verified are what the provider last reported (informational; never used to
    match a returning sign-in)."""
    __tablename__ = "user_identities"
    __table_args__ = (
        UniqueConstraint("provider", "subject"),
        UniqueConstraint("user_id", "provider"),
        CheckConstraint(_in("provider", OAUTH_PROVIDERS), name="provider_known"),
        CheckConstraint("char_length(subject) BETWEEN 1 AND 255", name="subject_length"),
        CheckConstraint("email IS NULL OR char_length(email) <= 320", name="email_length"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    email_verified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False,
                                                 server_default=text("false"))
    created_at: Mapped[datetime] = _created_at()
    last_used_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False,
                                                   server_default=func.now())

    user: Mapped[User] = relationship(back_populates="identities")


# ---------------------------------------------------------------------------------------- jobs

class Job(S0Base):
    """An analysis job. No pricing, payment, trial or LLM fields. file_count / sloc are the
    repository measurements shown to the user; usage accounting keeps its own copy in
    usage_events. admission_slot_no / admission_generation are the job's fencing token for
    the slot it holds (admission_slots, 003 §2)."""
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(_in("status", JOB_STATUSES), name="status_known"),
        CheckConstraint(REPO_URL_CANONICAL_SQL, name="repo_url_canonical"),
        CheckConstraint(_in("provider", JOB_PROVIDERS), name="provider_known"),
        CheckConstraint("branch IS NULL OR char_length(branch) BETWEEN 1 AND 255", name="branch_length"),
        CheckConstraint("error_code IS NULL OR char_length(error_code) <= 64", name="error_code_length"),
        CheckConstraint("error_message IS NULL OR char_length(error_message) <= 4000",
                        name="error_message_length"),
        CheckConstraint("(file_count IS NULL OR file_count >= 0) AND (sloc IS NULL OR sloc >= 0)",
                        name="metrics_nonnegative"),
        CheckConstraint("retry_count >= 0 AND max_retries BETWEEN 0 AND 10", name="retries_bounded"),
        CheckConstraint("artifact_size_bytes IS NULL OR artifact_size_bytes >= 0", name="artifact_sizes_nonnegative"),
        CheckConstraint("(admission_slot_no IS NULL) = (admission_generation IS NULL)", name="admission_pair"),
        CheckConstraint("status <> 'completed' OR completed_at IS NOT NULL", name="completed_at_set"),
        CheckConstraint("status <> 'canceled' OR canceled_at IS NOT NULL", name="canceled_at_set"),
        CheckConstraint("status <> 'cancel_requested' OR cancel_requested_at IS NOT NULL",
                        name="cancel_requested_at_set"),
        Index("ix_jobs_user_id_created_at", "user_id", "created_at"),
        Index("ix_jobs_active_status", "status", postgresql_where=text(_in("status", JOB_ACTIVE_STATUSES))),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               nullable=False)
    repo_url: Mapped[str] = mapped_column(Text, nullable=False)
    branch: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued", server_default=text("'queued'"))
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_requested_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    canceled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    file_count: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    sloc: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=2, server_default=text("2"))
    artifact_path: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    artifact_size_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    artifact_created_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    artifacts_expire_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    admission_slot_no: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    admission_generation: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    # The numbers behind a size failure ({"measured": {kind, value, limit, unit, ...}}), written by the worker (0005).
    # Last, like the column the migration appends: the schema test compares column order.
    error_detail: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # What the analysis found, in brief (services/result_summary.py), written by the worker on completion (0005).
    result_summary: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # Which hosting service the repository is on (0006); repo_url is its canonical URL there.
    provider: Mapped[str] = mapped_column(Text, nullable=False, default="github", server_default=text("'github'"))

    slice_jobs: Mapped[list["SliceJob"]] = relationship(back_populates="source_job", cascade="all, delete-orphan",
                                                       passive_deletes=True)


class SliceJob(S0Base):
    """A slicer run over a completed job's bundle. slices / params / manifest are JSON."""
    __tablename__ = "slice_jobs"
    __table_args__ = (
        CheckConstraint(_in("status", SLICE_JOB_STATUSES), name="status_known"),
        CheckConstraint(_in("mode", SLICE_MODES), name="mode_known"),
        CheckConstraint(_in("output_format", SLICE_OUTPUT_FORMATS), name="output_format_known"),
        CheckConstraint("jsonb_typeof(slices) = 'array'", name="slices_array"),
        CheckConstraint("jsonb_typeof(params) = 'object'", name="params_object"),
        CheckConstraint("manifest IS NULL OR jsonb_typeof(manifest) = 'object'", name="manifest_object"),
        CheckConstraint("error_code IS NULL OR char_length(error_code) <= 64", name="error_code_length"),
        CheckConstraint("error_message IS NULL OR char_length(error_message) <= 4000",
                        name="error_message_length"),
        CheckConstraint("(admission_slot_no IS NULL) = (admission_generation IS NULL)", name="admission_pair"),
        CheckConstraint("status <> 'completed' OR completed_at IS NOT NULL", name="completed_at_set"),
        Index("ix_slice_jobs_user_id_created_at", "user_id", "created_at"),
        Index("ix_slice_jobs_source_job_id", "source_job_id"),
        Index("ix_slice_jobs_active_status", "status", postgresql_where=text("status IN ('queued', 'running')")),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               nullable=False)
    source_job_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("jobs.id", ondelete="CASCADE"),
                                                     nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    output_format: Mapped[str] = mapped_column(Text, nullable=False, default="standard",
                                               server_default=text("'standard'"))
    slices: Mapped[list] = mapped_column(JSONB, nullable=False)
    params: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))
    status: Mapped[str] = mapped_column(Text, nullable=False, default="queued", server_default=text("'queued'"))
    manifest: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    error_code: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _created_at()
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    admission_slot_no: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    admission_generation: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)

    source_job: Mapped[Job] = relationship(back_populates="slice_jobs")


# ------------------------------------------------------------------------------- idempotency

class IdempotencyRecord(S0Base):
    """The single authority for request idempotency (Idempotency-Key). It lives in Postgres
    because a submission's admission, usage reservation and job row commit in one transaction
    (003 §2), and the idempotency record must commit with them; Valkey keeps only
    short-window throttles. request_sha256 is a digest of the canonical request body, so a
    reused key with a different body is refused. Rows expire (expires_at) and are purged."""
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("user_id", "scope", "key"),
        CheckConstraint(_in("scope", IDEMPOTENCY_SCOPES), name="scope_known"),
        CheckConstraint(_in("state", IDEMPOTENCY_STATES), name="state_known"),
        CheckConstraint("char_length(key) BETWEEN 1 AND 200", name="key_length"),
        CheckConstraint(f"octet_length(request_sha256) = {TOKEN_DIGEST_BYTES}", name="request_digest"),
        CheckConstraint("response_status IS NULL OR response_status BETWEEN 100 AND 599",
                        name="response_status_range"),
        CheckConstraint("(state = 'completed') = (completed_at IS NOT NULL)", name="completed_consistent"),
        CheckConstraint("state <> 'completed' OR response_status IS NOT NULL", name="completed_has_status"),
        CheckConstraint("job_id IS NULL OR slice_job_id IS NULL", name="single_target"),
        CheckConstraint("expires_at > created_at", name="expires_after_created"),
        Index("ix_idempotency_records_expires_at", "expires_at"),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               nullable=False)
    scope: Mapped[str] = mapped_column(Text, nullable=False)
    key: Mapped[str] = mapped_column(Text, nullable=False)
    request_sha256: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False, default="in_progress",
                                       server_default=text("'in_progress'"))
    response_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    slice_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                              ForeignKey("slice_jobs.id", ondelete="SET NULL"),
                                                              nullable=True)
    created_at: Mapped[datetime] = _created_at()
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


# ------------------------------------------------------------------------------------- usage

class UsageEvent(S0Base):
    """One unit of usage: an analysis (job) or a slice request (slice job). A reservation is
    made at admission and moves to consumed, released (system failure, cancel) or rejected
    (the request exceeded a limit); a rejected request may have no job. At most one event
    per job, per slice job and per idempotent request. Quota windows count created_at."""
    __tablename__ = "usage_events"
    __table_args__ = (
        CheckConstraint(_in("kind", USAGE_KINDS), name="kind_known"),
        CheckConstraint(_in("state", USAGE_STATES), name="state_known"),
        CheckConstraint("kind = 'analysis' OR job_id IS NULL", name="job_only_for_analysis"),
        CheckConstraint("kind = 'slice' OR slice_job_id IS NULL", name="slice_job_only_for_slice"),
        CheckConstraint("state NOT IN ('released', 'rejected') OR reason IS NOT NULL", name="reason_when_closed"),
        CheckConstraint("reason IS NULL OR char_length(reason) BETWEEN 1 AND 200", name="reason_length"),
        CheckConstraint("(measured_files IS NULL OR measured_files >= 0) AND "
                        "(measured_sloc IS NULL OR measured_sloc >= 0) AND "
                        "(measured_bytes IS NULL OR measured_bytes >= 0) AND "
                        "(runtime_ms IS NULL OR runtime_ms >= 0)", name="measurements_nonnegative"),
        CheckConstraint("updated_at >= created_at", name="updated_after_created"),
        Index("uq_usage_events_job_id", "job_id", unique=True, postgresql_where=text("job_id IS NOT NULL")),
        Index("uq_usage_events_slice_job_id", "slice_job_id", unique=True,
              postgresql_where=text("slice_job_id IS NOT NULL")),
        Index("uq_usage_events_idempotency_record_id", "idempotency_record_id", unique=True,
              postgresql_where=text("idempotency_record_id IS NOT NULL")),
        Index("ix_usage_events_user_id_kind_created_at", "user_id", "kind", "created_at"),
        Index("ix_usage_events_reserved", "user_id", "kind", postgresql_where=text("state = 'reserved'")),
    )

    id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                        ForeignKey("jobs.id", ondelete="SET NULL"), nullable=True)
    slice_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                              ForeignKey("slice_jobs.id", ondelete="SET NULL"),
                                                              nullable=True)
    idempotency_record_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID(as_uuid=True), ForeignKey("idempotency_records.id", ondelete="SET NULL"), nullable=True)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()
    measured_files: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    measured_sloc: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    measured_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    runtime_ms: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)


class UsagePolicyOverride(S0Base):
    """Per-user exceptions to the default usage policy (settings). Each limit column is NULL
    when not overridden (the default applies) and a bounded value when overridden; 0 is a
    real override (nothing allowed). A row must override at least one limit."""
    __tablename__ = "usage_policy_overrides"
    __table_args__ = (
        CheckConstraint("analyses_per_day IS NULL OR analyses_per_day BETWEEN 0 AND 1000", name="analyses_per_day"),
        CheckConstraint("analyses_per_30d IS NULL OR analyses_per_30d BETWEEN 0 AND 30000",
                        name="analyses_per_30d"),
        CheckConstraint("concurrent_analyses IS NULL OR concurrent_analyses BETWEEN 0 AND 20",
                        name="concurrent_analyses"),
        CheckConstraint("slices_per_day IS NULL OR slices_per_day BETWEEN 0 AND 100000", name="slices_per_day"),
        CheckConstraint("concurrent_slices IS NULL OR concurrent_slices BETWEEN 0 AND 20", name="concurrent_slices"),
        CheckConstraint("max_sloc IS NULL OR max_sloc BETWEEN 0 AND 100000000", name="max_sloc"),
        CheckConstraint("max_files IS NULL OR max_files BETWEEN 0 AND 10000000", name="max_files"),
        CheckConstraint("max_repo_bytes IS NULL OR max_repo_bytes BETWEEN 0 AND 107374182400",
                        name="max_repo_bytes"),
        CheckConstraint("num_nonnulls(analyses_per_day, analyses_per_30d, concurrent_analyses, slices_per_day, "
                        "concurrent_slices, max_sloc, max_files, max_repo_bytes) >= 1", name="overrides_something"),
        CheckConstraint("note IS NULL OR char_length(note) <= 1000", name="note_length"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"),
                                               primary_key=True)
    analyses_per_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    analyses_per_30d: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    concurrent_analyses: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    slices_per_day: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    concurrent_slices: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    max_sloc: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    max_files: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    max_repo_bytes: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                            ForeignKey("users.id", ondelete="SET NULL"),
                                                            nullable=True)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = _updated_at()


# ------------------------------------------------------------------------------ operations

class SystemFlag(S0Base):
    """Operational switches (submissions_enabled, slicing_enabled, ...) as JSON values."""
    __tablename__ = "system_flags"
    __table_args__ = (
        CheckConstraint("key ~ '^[a-z][a-z0-9_]{1,62}$'", name="key_form"),
        CheckConstraint(f"NOT ({_in('key', BOOLEAN_FLAGS)}) OR jsonb_typeof(value) = 'boolean'",
                        name="boolean_flags"),
        CheckConstraint("description IS NULL OR char_length(description) <= 500", name="description_length"),
    )

    key: Mapped[str] = mapped_column(Text, primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = _updated_at()
    updated_by: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                            ForeignKey("users.id", ondelete="SET NULL"),
                                                            nullable=True)


class AdmissionSlot(S0Base):
    """One row per concurrently admitted (queued + running) job in a pool; the pool's cap is
    its number of rows (s0.admission.sync_admission_slots). A slot is held by a job (pool
    analysis) or a slice job (pool slices) until leased_until; generation increases on every
    claim and reclaim and fences off a worker whose lease was taken over (003 §2)."""
    __tablename__ = "admission_slots"
    __table_args__ = (
        PrimaryKeyConstraint("pool", "slot_no"),
        CheckConstraint(_in("pool", ADMISSION_POOLS), name="pool_known"),
        CheckConstraint("slot_no >= 1", name="slot_no_positive"),
        CheckConstraint("generation >= 0", name="generation_nonnegative"),
        CheckConstraint("pool = 'analysis' OR job_id IS NULL", name="job_only_in_analysis_pool"),
        CheckConstraint("pool = 'slices' OR slice_job_id IS NULL", name="slice_job_only_in_slices_pool"),
        CheckConstraint("(job_id IS NULL AND slice_job_id IS NULL) = (leased_until IS NULL)",
                        name="lease_iff_held"),
        Index("uq_admission_slots_job_id", "job_id", unique=True, postgresql_where=text("job_id IS NOT NULL")),
        Index("uq_admission_slots_slice_job_id", "slice_job_id", unique=True,
              postgresql_where=text("slice_job_id IS NOT NULL")),
    )

    pool: Mapped[str] = mapped_column(Text, nullable=False)
    slot_no: Mapped[int] = mapped_column(Integer, nullable=False)
    job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                        ForeignKey("jobs.id", ondelete="RESTRICT"), nullable=True)
    slice_job_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True),
                                                              ForeignKey("slice_jobs.id", ondelete="RESTRICT"),
                                                              nullable=True)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0, server_default=text("0"))
    leased_until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class AdmissionDaily(S0Base):
    """Global admissions per pool and UTC day (the daily ceiling, 003 §2)."""
    __tablename__ = "admission_daily"
    __table_args__ = (
        PrimaryKeyConstraint("pool", "day"),
        CheckConstraint(_in("pool", ADMISSION_POOLS), name="pool_known"),
        CheckConstraint("admitted >= 0", name="admitted_nonnegative"),
    )

    pool: Mapped[str] = mapped_column(Text, nullable=False)
    day: Mapped[date] = mapped_column(Date, nullable=False)
    admitted: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default=text("0"))


class AdminAudit(S0Base):
    """Append-only record of administrative actions and security-relevant account events
    (identity linked, unverified-account takeover, suspension). actor_kind 'system' means
    the application itself acted (for example during an OAuth sign-in). No foreign keys: the
    record outlives the accounts it names."""
    __tablename__ = "admin_audit"
    __table_args__ = (
        CheckConstraint(_in("actor_kind", AUDIT_ACTOR_KINDS), name="actor_kind_known"),
        CheckConstraint("actor_kind <> 'admin' OR actor_user_id IS NOT NULL", name="admin_actor_named"),
        CheckConstraint("char_length(action) <= 64 AND action ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'",
                        name="action_form"),
        CheckConstraint("jsonb_typeof(details) = 'object'", name="details_object"),
        Index("ix_admin_audit_occurred_at", "occurred_at"),
        Index("ix_admin_audit_target_user_id_occurred_at", "target_user_id", "occurred_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = _created_at()
    actor_kind: Mapped[str] = mapped_column(Text, nullable=False)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    target_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb"))


# ---------------------------------------------------------------------------------- triggers

# (name, create statements, drop statements). The migration executes the same statements.
TRIGGER_DDL: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "user_identities",
        (
            """CREATE FUNCTION s0_user_identities_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.subject IS DISTINCT FROM OLD.subject THEN
        RAISE EXCEPTION 'user_identities: a provider identity cannot be reassigned'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$""",
            "CREATE TRIGGER trg_user_identities_immutable BEFORE UPDATE ON user_identities "
            "FOR EACH ROW EXECUTE FUNCTION s0_user_identities_immutable()",
        ),
        (
            "DROP TRIGGER IF EXISTS trg_user_identities_immutable ON user_identities",
            "DROP FUNCTION IF EXISTS s0_user_identities_immutable()",
        ),
    ),
    (
        "admin_audit",
        (
            """CREATE FUNCTION s0_admin_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'admin_audit is append-only' USING ERRCODE = 'check_violation';
END
$$""",
            "CREATE TRIGGER trg_admin_audit_append_only BEFORE UPDATE ON admin_audit "
            "FOR EACH ROW EXECUTE FUNCTION s0_admin_audit_append_only()",
        ),
        (
            "DROP TRIGGER IF EXISTS trg_admin_audit_append_only ON admin_audit",
            "DROP FUNCTION IF EXISTS s0_admin_audit_append_only()",
        ),
    ),
)

for _table, _create, _drop in TRIGGER_DDL:
    for _stmt in _create:
        event.listen(S0Base.metadata.tables[_table], "after_create", DDL(_stmt).execute_if(dialect="postgresql"))
    for _stmt in _drop:
        event.listen(S0Base.metadata.tables[_table], "before_drop", DDL(_stmt).execute_if(dialect="postgresql"))
