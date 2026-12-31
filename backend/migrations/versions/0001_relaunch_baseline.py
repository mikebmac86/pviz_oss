# SPDX-License-Identifier: AGPL-3.0-only
"""relaunch baseline: the S0 schema (PVIZ-RELAUNCH-006, AP-A10-01)

Creates the clean relaunch schema in an empty PostgreSQL 16 database: users,
user_identities, jobs, slice_jobs, idempotency_records, usage_events,
usage_policy_overrides, system_flags, admission_slots, admission_daily, admin_audit; the
two integrity triggers; and the system_flags seed rows. Nothing of the legacy commercial
schema (backend/alembic) is part of this history. Specification:
validation/P4a/SCHEMA_SPECIFICATION.md.

This file is a fixed snapshot: it does not import s0.models. The S0 test suite checks that
the database it produces equals s0.models.S0Base.metadata (alembic check and a schema dump
compared with create_all).

Revision ID: 0001_relaunch_baseline
Revises:
Create Date: 2026-10-28

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = '0001_relaunch_baseline'
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table('admin_audit',
    sa.Column('id', sa.BigInteger(), sa.Identity(always=True), nullable=False),
    sa.Column('occurred_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('actor_kind', sa.Text(), nullable=False),
    sa.Column('actor_user_id', sa.UUID(), nullable=True),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('target_user_id', sa.UUID(), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.CheckConstraint("actor_kind <> 'admin' OR actor_user_id IS NOT NULL", name=op.f('ck_admin_audit_admin_actor_named')),
    sa.CheckConstraint("actor_kind IN ('admin', 'system')", name=op.f('ck_admin_audit_actor_kind_known')),
    sa.CheckConstraint("char_length(action) <= 64 AND action ~ '^[a-z][a-z0-9_]*([.][a-z][a-z0-9_]*)+$'", name=op.f('ck_admin_audit_action_form')),
    sa.CheckConstraint("jsonb_typeof(details) = 'object'", name=op.f('ck_admin_audit_details_object')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_admin_audit'))
    )
    op.create_index('ix_admin_audit_occurred_at', 'admin_audit', ['occurred_at'], unique=False)
    op.create_index('ix_admin_audit_target_user_id_occurred_at', 'admin_audit', ['target_user_id', 'occurred_at'], unique=False)
    op.create_table('admission_daily',
    sa.Column('pool', sa.Text(), nullable=False),
    sa.Column('day', sa.Date(), nullable=False),
    sa.Column('admitted', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.CheckConstraint("pool IN ('analysis', 'slices')", name=op.f('ck_admission_daily_pool_known')),
    sa.CheckConstraint('admitted >= 0', name=op.f('ck_admission_daily_admitted_nonnegative')),
    sa.PrimaryKeyConstraint('pool', 'day', name=op.f('pk_admission_daily'))
    )
    op.create_table('users',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('email', sa.Text(), nullable=False),
    sa.Column('email_normalized', sa.Text(), nullable=False),
    sa.Column('password_hash', sa.Text(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('is_admin', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('is_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('verified_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('token_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('suspended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('suspended_reason', sa.Text(), nullable=True),
    sa.Column('verification_token_hash', sa.LargeBinary(), nullable=True),
    sa.Column('verification_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('reset_token_hash', sa.LargeBinary(), nullable=True),
    sa.Column('reset_expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('signup_ip_prefix', postgresql.CIDR(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("char_length(email_normalized) BETWEEN 3 AND 320 AND email_normalized = lower(email_normalized) AND position('@' IN email_normalized) > 1 AND email_normalized !~ '\\s'", name=op.f('ck_users_email_normalized_form')),
    sa.CheckConstraint('(reset_token_hash IS NULL) = (reset_expires_at IS NULL)', name=op.f('ck_users_reset_token_pair')),
    sa.CheckConstraint('(verification_token_hash IS NULL) = (verification_expires_at IS NULL)', name=op.f('ck_users_verification_token_pair')),
    sa.CheckConstraint('char_length(email) BETWEEN 3 AND 320', name=op.f('ck_users_email_length')),
    sa.CheckConstraint('is_verified = (verified_at IS NOT NULL)', name=op.f('ck_users_verified_consistent')),
    sa.CheckConstraint('reset_token_hash IS NULL OR octet_length(reset_token_hash) = 32', name=op.f('ck_users_reset_token_digest')),
    sa.CheckConstraint('signup_ip_prefix IS NULL OR (family(signup_ip_prefix) = 4 AND masklen(signup_ip_prefix) = 24) OR (family(signup_ip_prefix) = 6 AND masklen(signup_ip_prefix) = 64)', name=op.f('ck_users_signup_ip_prefix_only')),
    sa.CheckConstraint('suspended_reason IS NULL OR (suspended_at IS NOT NULL AND char_length(suspended_reason) <= 500)', name=op.f('ck_users_suspension_reason')),
    sa.CheckConstraint('token_version >= 1', name=op.f('ck_users_token_version_positive')),
    sa.CheckConstraint('verification_token_hash IS NULL OR octet_length(verification_token_hash) = 32', name=op.f('ck_users_verification_token_digest')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email_normalized', name=op.f('uq_users_email_normalized'))
    )
    op.create_index('ix_users_signup_ip_prefix_created_at', 'users', ['signup_ip_prefix', 'created_at'], unique=False, postgresql_where=sa.text('signup_ip_prefix IS NOT NULL'))
    op.create_index('uq_users_reset_token_hash', 'users', ['reset_token_hash'], unique=True, postgresql_where=sa.text('reset_token_hash IS NOT NULL'))
    op.create_index('uq_users_verification_token_hash', 'users', ['verification_token_hash'], unique=True, postgresql_where=sa.text('verification_token_hash IS NOT NULL'))
    op.create_table('jobs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('repo_url', sa.Text(), nullable=False),
    sa.Column('branch', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), server_default=sa.text("'queued'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancel_requested_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('canceled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('error_code', sa.Text(), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('file_count', sa.BigInteger(), nullable=True),
    sa.Column('sloc', sa.BigInteger(), nullable=True),
    sa.Column('retry_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('max_retries', sa.Integer(), server_default=sa.text('2'), nullable=False),
    sa.Column('artifact_path', sa.Text(), nullable=True),
    sa.Column('artifact_size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('artifact_compressed_path', sa.Text(), nullable=True),
    sa.Column('artifact_compressed_size_bytes', sa.BigInteger(), nullable=True),
    sa.Column('compression_ratio', sa.Double(), nullable=True),
    sa.Column('artifact_created_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('artifacts_expire_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('admission_slot_no', sa.Integer(), nullable=True),
    sa.Column('admission_generation', sa.BigInteger(), nullable=True),
    sa.CheckConstraint("repo_url LIKE 'https://github.com/%' AND char_length(repo_url) <= 300", name=op.f('ck_jobs_repo_url_canonical')),
    sa.CheckConstraint("status <> 'cancel_requested' OR cancel_requested_at IS NOT NULL", name=op.f('ck_jobs_cancel_requested_at_set')),
    sa.CheckConstraint("status <> 'canceled' OR canceled_at IS NOT NULL", name=op.f('ck_jobs_canceled_at_set')),
    sa.CheckConstraint("status <> 'completed' OR completed_at IS NOT NULL", name=op.f('ck_jobs_completed_at_set')),
    sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed', 'cancel_requested', 'canceled')", name=op.f('ck_jobs_status_known')),
    sa.CheckConstraint('(admission_slot_no IS NULL) = (admission_generation IS NULL)', name=op.f('ck_jobs_admission_pair')),
    sa.CheckConstraint('(artifact_size_bytes IS NULL OR artifact_size_bytes >= 0) AND (artifact_compressed_size_bytes IS NULL OR artifact_compressed_size_bytes >= 0)', name=op.f('ck_jobs_artifact_sizes_nonnegative')),
    sa.CheckConstraint('(file_count IS NULL OR file_count >= 0) AND (sloc IS NULL OR sloc >= 0)', name=op.f('ck_jobs_metrics_nonnegative')),
    sa.CheckConstraint('branch IS NULL OR char_length(branch) BETWEEN 1 AND 255', name=op.f('ck_jobs_branch_length')),
    sa.CheckConstraint('compression_ratio IS NULL OR (compression_ratio > -1 AND compression_ratio < 1)', name=op.f('ck_jobs_compression_ratio_range')),
    sa.CheckConstraint('error_code IS NULL OR char_length(error_code) <= 64', name=op.f('ck_jobs_error_code_length')),
    sa.CheckConstraint('error_message IS NULL OR char_length(error_message) <= 4000', name=op.f('ck_jobs_error_message_length')),
    sa.CheckConstraint('retry_count >= 0 AND max_retries BETWEEN 0 AND 10', name=op.f('ck_jobs_retries_bounded')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_jobs_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_jobs'))
    )
    op.create_index('ix_jobs_active_status', 'jobs', ['status'], unique=False, postgresql_where=sa.text("status IN ('queued', 'running', 'cancel_requested')"))
    op.create_index('ix_jobs_user_id_created_at', 'jobs', ['user_id', 'created_at'], unique=False)
    op.create_table('system_flags',
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('value', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.CheckConstraint("NOT (key IN ('submissions_enabled', 'slicing_enabled')) OR jsonb_typeof(value) = 'boolean'", name=op.f('ck_system_flags_boolean_flags')),
    sa.CheckConstraint("key ~ '^[a-z][a-z0-9_]{1,62}$'", name=op.f('ck_system_flags_key_form')),
    sa.CheckConstraint('description IS NULL OR char_length(description) <= 500', name=op.f('ck_system_flags_description_length')),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_system_flags_updated_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('key', name=op.f('pk_system_flags'))
    )
    op.create_table('usage_policy_overrides',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('analyses_per_day', sa.Integer(), nullable=True),
    sa.Column('analyses_per_30d', sa.Integer(), nullable=True),
    sa.Column('concurrent_analyses', sa.Integer(), nullable=True),
    sa.Column('slices_per_day', sa.Integer(), nullable=True),
    sa.Column('concurrent_slices', sa.Integer(), nullable=True),
    sa.Column('max_sloc', sa.BigInteger(), nullable=True),
    sa.Column('max_files', sa.Integer(), nullable=True),
    sa.Column('max_repo_bytes', sa.BigInteger(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('updated_by', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('analyses_per_30d IS NULL OR analyses_per_30d BETWEEN 0 AND 30000', name=op.f('ck_usage_policy_overrides_analyses_per_30d')),
    sa.CheckConstraint('analyses_per_day IS NULL OR analyses_per_day BETWEEN 0 AND 1000', name=op.f('ck_usage_policy_overrides_analyses_per_day')),
    sa.CheckConstraint('concurrent_analyses IS NULL OR concurrent_analyses BETWEEN 0 AND 20', name=op.f('ck_usage_policy_overrides_concurrent_analyses')),
    sa.CheckConstraint('concurrent_slices IS NULL OR concurrent_slices BETWEEN 0 AND 20', name=op.f('ck_usage_policy_overrides_concurrent_slices')),
    sa.CheckConstraint('max_files IS NULL OR max_files BETWEEN 0 AND 10000000', name=op.f('ck_usage_policy_overrides_max_files')),
    sa.CheckConstraint('max_repo_bytes IS NULL OR max_repo_bytes BETWEEN 0 AND 107374182400', name=op.f('ck_usage_policy_overrides_max_repo_bytes')),
    sa.CheckConstraint('max_sloc IS NULL OR max_sloc BETWEEN 0 AND 100000000', name=op.f('ck_usage_policy_overrides_max_sloc')),
    sa.CheckConstraint('note IS NULL OR char_length(note) <= 1000', name=op.f('ck_usage_policy_overrides_note_length')),
    sa.CheckConstraint('num_nonnulls(analyses_per_day, analyses_per_30d, concurrent_analyses, slices_per_day, concurrent_slices, max_sloc, max_files, max_repo_bytes) >= 1', name=op.f('ck_usage_policy_overrides_overrides_something')),
    sa.CheckConstraint('slices_per_day IS NULL OR slices_per_day BETWEEN 0 AND 100000', name=op.f('ck_usage_policy_overrides_slices_per_day')),
    sa.ForeignKeyConstraint(['updated_by'], ['users.id'], name=op.f('fk_usage_policy_overrides_updated_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_usage_policy_overrides_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('user_id', name=op.f('pk_usage_policy_overrides'))
    )
    op.create_table('user_identities',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('subject', sa.Text(), nullable=False),
    sa.Column('email', sa.Text(), nullable=True),
    sa.Column('email_verified', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('last_used_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("provider IN ('github', 'google')", name=op.f('ck_user_identities_provider_known')),
    sa.CheckConstraint('char_length(subject) BETWEEN 1 AND 255', name=op.f('ck_user_identities_subject_length')),
    sa.CheckConstraint('email IS NULL OR char_length(email) <= 320', name=op.f('ck_user_identities_email_length')),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_user_identities_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_user_identities')),
    sa.UniqueConstraint('provider', 'subject', name=op.f('uq_user_identities_provider_subject')),
    sa.UniqueConstraint('user_id', 'provider', name=op.f('uq_user_identities_user_id_provider'))
    )
    op.create_table('slice_jobs',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('source_job_id', sa.UUID(), nullable=False),
    sa.Column('mode', sa.Text(), nullable=False),
    sa.Column('output_format', sa.Text(), server_default=sa.text("'compressed'"), nullable=False),
    sa.Column('slices', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('params', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'queued'"), nullable=False),
    sa.Column('manifest', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('error_code', sa.Text(), nullable=True),
    sa.Column('error_message', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('admission_slot_no', sa.Integer(), nullable=True),
    sa.Column('admission_generation', sa.BigInteger(), nullable=True),
    sa.CheckConstraint("jsonb_typeof(params) = 'object'", name=op.f('ck_slice_jobs_params_object')),
    sa.CheckConstraint("jsonb_typeof(slices) = 'array'", name=op.f('ck_slice_jobs_slices_array')),
    sa.CheckConstraint("manifest IS NULL OR jsonb_typeof(manifest) = 'object'", name=op.f('ck_slice_jobs_manifest_object')),
    sa.CheckConstraint("mode IN ('nodes', 'edges', 'cycles', 'directories', 'tests', 'blast-radius', 'hubs', 'entrypoints', 'semantics', 'full', 'frameworks', 'framework-target', 'call-diagnostics', 'affected-tests')", name=op.f('ck_slice_jobs_mode_known')),
    sa.CheckConstraint("output_format IN ('standard', 'compressed')", name=op.f('ck_slice_jobs_output_format_known')),
    sa.CheckConstraint("status <> 'completed' OR completed_at IS NOT NULL", name=op.f('ck_slice_jobs_completed_at_set')),
    sa.CheckConstraint("status IN ('queued', 'running', 'completed', 'failed')", name=op.f('ck_slice_jobs_status_known')),
    sa.CheckConstraint('(admission_slot_no IS NULL) = (admission_generation IS NULL)', name=op.f('ck_slice_jobs_admission_pair')),
    sa.CheckConstraint('error_code IS NULL OR char_length(error_code) <= 64', name=op.f('ck_slice_jobs_error_code_length')),
    sa.CheckConstraint('error_message IS NULL OR char_length(error_message) <= 4000', name=op.f('ck_slice_jobs_error_message_length')),
    sa.ForeignKeyConstraint(['source_job_id'], ['jobs.id'], name=op.f('fk_slice_jobs_source_job_id_jobs'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_slice_jobs_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_slice_jobs'))
    )
    op.create_index('ix_slice_jobs_active_status', 'slice_jobs', ['status'], unique=False, postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.create_index('ix_slice_jobs_source_job_id', 'slice_jobs', ['source_job_id'], unique=False)
    op.create_index('ix_slice_jobs_user_id_created_at', 'slice_jobs', ['user_id', 'created_at'], unique=False)
    op.create_table('admission_slots',
    sa.Column('pool', sa.Text(), nullable=False),
    sa.Column('slot_no', sa.Integer(), nullable=False),
    sa.Column('job_id', sa.UUID(), nullable=True),
    sa.Column('slice_job_id', sa.UUID(), nullable=True),
    sa.Column('generation', sa.BigInteger(), server_default=sa.text('0'), nullable=False),
    sa.Column('leased_until', sa.DateTime(timezone=True), nullable=True),
    sa.CheckConstraint("pool = 'analysis' OR job_id IS NULL", name=op.f('ck_admission_slots_job_only_in_analysis_pool')),
    sa.CheckConstraint("pool = 'slices' OR slice_job_id IS NULL", name=op.f('ck_admission_slots_slice_job_only_in_slices_pool')),
    sa.CheckConstraint("pool IN ('analysis', 'slices')", name=op.f('ck_admission_slots_pool_known')),
    sa.CheckConstraint('(job_id IS NULL AND slice_job_id IS NULL) = (leased_until IS NULL)', name=op.f('ck_admission_slots_lease_iff_held')),
    sa.CheckConstraint('generation >= 0', name=op.f('ck_admission_slots_generation_nonnegative')),
    sa.CheckConstraint('slot_no >= 1', name=op.f('ck_admission_slots_slot_no_positive')),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name=op.f('fk_admission_slots_job_id_jobs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['slice_job_id'], ['slice_jobs.id'], name=op.f('fk_admission_slots_slice_job_id_slice_jobs'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('pool', 'slot_no', name=op.f('pk_admission_slots'))
    )
    op.create_index('uq_admission_slots_job_id', 'admission_slots', ['job_id'], unique=True, postgresql_where=sa.text('job_id IS NOT NULL'))
    op.create_index('uq_admission_slots_slice_job_id', 'admission_slots', ['slice_job_id'], unique=True, postgresql_where=sa.text('slice_job_id IS NOT NULL'))
    op.create_table('idempotency_records',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('scope', sa.Text(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('request_sha256', sa.LargeBinary(), nullable=False),
    sa.Column('state', sa.Text(), server_default=sa.text("'in_progress'"), nullable=False),
    sa.Column('response_status', sa.Integer(), nullable=True),
    sa.Column('job_id', sa.UUID(), nullable=True),
    sa.Column('slice_job_id', sa.UUID(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
    sa.CheckConstraint("(state = 'completed') = (completed_at IS NOT NULL)", name=op.f('ck_idempotency_records_completed_consistent')),
    sa.CheckConstraint("scope IN ('jobs.create', 'slices.create')", name=op.f('ck_idempotency_records_scope_known')),
    sa.CheckConstraint("state <> 'completed' OR response_status IS NOT NULL", name=op.f('ck_idempotency_records_completed_has_status')),
    sa.CheckConstraint("state IN ('in_progress', 'completed')", name=op.f('ck_idempotency_records_state_known')),
    sa.CheckConstraint('char_length(key) BETWEEN 1 AND 200', name=op.f('ck_idempotency_records_key_length')),
    sa.CheckConstraint('expires_at > created_at', name=op.f('ck_idempotency_records_expires_after_created')),
    sa.CheckConstraint('job_id IS NULL OR slice_job_id IS NULL', name=op.f('ck_idempotency_records_single_target')),
    sa.CheckConstraint('octet_length(request_sha256) = 32', name=op.f('ck_idempotency_records_request_digest')),
    sa.CheckConstraint('response_status IS NULL OR response_status BETWEEN 100 AND 599', name=op.f('ck_idempotency_records_response_status_range')),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name=op.f('fk_idempotency_records_job_id_jobs'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['slice_job_id'], ['slice_jobs.id'], name=op.f('fk_idempotency_records_slice_job_id_slice_jobs'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_idempotency_records_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_idempotency_records')),
    sa.UniqueConstraint('user_id', 'scope', 'key', name=op.f('uq_idempotency_records_user_id_scope_key'))
    )
    op.create_index('ix_idempotency_records_expires_at', 'idempotency_records', ['expires_at'], unique=False)
    op.create_table('usage_events',
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('job_id', sa.UUID(), nullable=True),
    sa.Column('slice_job_id', sa.UUID(), nullable=True),
    sa.Column('idempotency_record_id', sa.UUID(), nullable=True),
    sa.Column('state', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('measured_files', sa.BigInteger(), nullable=True),
    sa.Column('measured_sloc', sa.BigInteger(), nullable=True),
    sa.Column('measured_bytes', sa.BigInteger(), nullable=True),
    sa.Column('runtime_ms', sa.BigInteger(), nullable=True),
    sa.CheckConstraint("kind = 'analysis' OR job_id IS NULL", name=op.f('ck_usage_events_job_only_for_analysis')),
    sa.CheckConstraint("kind = 'slice' OR slice_job_id IS NULL", name=op.f('ck_usage_events_slice_job_only_for_slice')),
    sa.CheckConstraint("kind IN ('analysis', 'slice')", name=op.f('ck_usage_events_kind_known')),
    sa.CheckConstraint("state IN ('reserved', 'consumed', 'released', 'rejected')", name=op.f('ck_usage_events_state_known')),
    sa.CheckConstraint("state NOT IN ('released', 'rejected') OR reason IS NOT NULL", name=op.f('ck_usage_events_reason_when_closed')),
    sa.CheckConstraint('(measured_files IS NULL OR measured_files >= 0) AND (measured_sloc IS NULL OR measured_sloc >= 0) AND (measured_bytes IS NULL OR measured_bytes >= 0) AND (runtime_ms IS NULL OR runtime_ms >= 0)', name=op.f('ck_usage_events_measurements_nonnegative')),
    sa.CheckConstraint('reason IS NULL OR char_length(reason) BETWEEN 1 AND 200', name=op.f('ck_usage_events_reason_length')),
    sa.CheckConstraint('updated_at >= created_at', name=op.f('ck_usage_events_updated_after_created')),
    sa.ForeignKeyConstraint(['idempotency_record_id'], ['idempotency_records.id'], name=op.f('fk_usage_events_idempotency_record_id_idempotency_records'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['job_id'], ['jobs.id'], name=op.f('fk_usage_events_job_id_jobs'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['slice_job_id'], ['slice_jobs.id'], name=op.f('fk_usage_events_slice_job_id_slice_jobs'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_usage_events_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_usage_events'))
    )
    op.create_index('ix_usage_events_reserved', 'usage_events', ['user_id', 'kind'], unique=False, postgresql_where=sa.text("state = 'reserved'"))
    op.create_index('ix_usage_events_user_id_kind_created_at', 'usage_events', ['user_id', 'kind', 'created_at'], unique=False)
    op.create_index('uq_usage_events_idempotency_record_id', 'usage_events', ['idempotency_record_id'], unique=True, postgresql_where=sa.text('idempotency_record_id IS NOT NULL'))
    op.create_index('uq_usage_events_job_id', 'usage_events', ['job_id'], unique=True, postgresql_where=sa.text('job_id IS NOT NULL'))
    op.create_index('uq_usage_events_slice_job_id', 'usage_events', ['slice_job_id'], unique=True, postgresql_where=sa.text('slice_job_id IS NOT NULL'))

    # Integrity triggers (s0.models.TRIGGER_DDL).
    op.execute("""CREATE FUNCTION s0_user_identities_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.user_id IS DISTINCT FROM OLD.user_id
       OR NEW.provider IS DISTINCT FROM OLD.provider
       OR NEW.subject IS DISTINCT FROM OLD.subject THEN
        RAISE EXCEPTION 'user_identities: a provider identity cannot be reassigned'
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$""")
    op.execute("CREATE TRIGGER trg_user_identities_immutable BEFORE UPDATE ON user_identities "
               "FOR EACH ROW EXECUTE FUNCTION s0_user_identities_immutable()")
    op.execute("""CREATE FUNCTION s0_admin_audit_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'admin_audit is append-only' USING ERRCODE = 'check_violation';
END
$$""")
    op.execute("CREATE TRIGGER trg_admin_audit_append_only BEFORE UPDATE ON admin_audit "
               "FOR EACH ROW EXECUTE FUNCTION s0_admin_audit_append_only()")

    # Operational switches, both on. Admission slot rows come from configuration
    # (python -m s0.migrate -> s0.admission.sync_admission_slots), not from this migration.
    op.execute("INSERT INTO system_flags (key, value, description) VALUES "
               "('submissions_enabled', 'true'::jsonb, 'New analysis submissions are accepted'), "
               "('slicing_enabled', 'true'::jsonb, 'New slice requests are accepted') "
               "ON CONFLICT (key) DO NOTHING")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index('uq_usage_events_slice_job_id', table_name='usage_events', postgresql_where=sa.text('slice_job_id IS NOT NULL'))
    op.drop_index('uq_usage_events_job_id', table_name='usage_events', postgresql_where=sa.text('job_id IS NOT NULL'))
    op.drop_index('uq_usage_events_idempotency_record_id', table_name='usage_events', postgresql_where=sa.text('idempotency_record_id IS NOT NULL'))
    op.drop_index('ix_usage_events_user_id_kind_created_at', table_name='usage_events')
    op.drop_index('ix_usage_events_reserved', table_name='usage_events', postgresql_where=sa.text("state = 'reserved'"))
    op.drop_table('usage_events')
    op.drop_index('ix_idempotency_records_expires_at', table_name='idempotency_records')
    op.drop_table('idempotency_records')
    op.drop_index('uq_admission_slots_slice_job_id', table_name='admission_slots', postgresql_where=sa.text('slice_job_id IS NOT NULL'))
    op.drop_index('uq_admission_slots_job_id', table_name='admission_slots', postgresql_where=sa.text('job_id IS NOT NULL'))
    op.drop_table('admission_slots')
    op.drop_index('ix_slice_jobs_user_id_created_at', table_name='slice_jobs')
    op.drop_index('ix_slice_jobs_source_job_id', table_name='slice_jobs')
    op.drop_index('ix_slice_jobs_active_status', table_name='slice_jobs', postgresql_where=sa.text("status IN ('queued', 'running')"))
    op.drop_table('slice_jobs')
    op.drop_table('user_identities')
    op.drop_table('usage_policy_overrides')
    op.drop_table('system_flags')
    op.drop_index('ix_jobs_user_id_created_at', table_name='jobs')
    op.drop_index('ix_jobs_active_status', table_name='jobs', postgresql_where=sa.text("status IN ('queued', 'running', 'cancel_requested')"))
    op.drop_table('jobs')
    op.drop_index('uq_users_verification_token_hash', table_name='users', postgresql_where=sa.text('verification_token_hash IS NOT NULL'))
    op.drop_index('uq_users_reset_token_hash', table_name='users', postgresql_where=sa.text('reset_token_hash IS NOT NULL'))
    op.drop_index('ix_users_signup_ip_prefix_created_at', table_name='users', postgresql_where=sa.text('signup_ip_prefix IS NOT NULL'))
    op.drop_table('users')
    op.drop_table('admission_daily')
    op.drop_index('ix_admin_audit_target_user_id_occurred_at', table_name='admin_audit')
    op.drop_index('ix_admin_audit_occurred_at', table_name='admin_audit')
    op.drop_table('admin_audit')
    op.execute("DROP FUNCTION IF EXISTS s0_admin_audit_append_only()")
    op.execute("DROP FUNCTION IF EXISTS s0_user_identities_immutable()")
