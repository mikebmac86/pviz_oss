# SPDX-License-Identifier: AGPL-3.0-only
"""retire the compressed bundle: one artifact format (2026-12-12)

The schema-encoded "compressed" bundle is no longer produced, offered or read.
  * jobs: drop artifact_compressed_path / artifact_compressed_size_bytes / compression_ratio, and the two checks on them
  * slice_jobs.output_format: only 'standard' (rows holding 'compressed' or 'both' become 'standard'; the default follows)
  * slice_jobs.manifest: artifacts of format 'compressed' are removed from stored manifests

Revision ID: 0004_retire_compressed_bundle
Revises: 0003_slice_modes_phase5
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004_retire_compressed_bundle"
down_revision: Union[str, Sequence[str], None] = "0003_slice_modes_phase5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # stored slice manifests: keep the standard files only
    op.execute("""
        UPDATE slice_jobs
           SET manifest = jsonb_set(manifest, '{artifacts}',
                 COALESCE((SELECT jsonb_agg(a) FROM jsonb_array_elements(manifest->'artifacts') AS a
                            WHERE a->>'format' IS DISTINCT FROM 'compressed'), '[]'::jsonb))
         WHERE manifest IS NOT NULL AND jsonb_typeof(manifest->'artifacts') = 'array'
    """)
    op.execute("UPDATE slice_jobs SET output_format = 'standard' WHERE output_format <> 'standard'")
    op.drop_constraint(op.f("ck_slice_jobs_output_format_known"), "slice_jobs", type_="check")
    op.create_check_constraint(op.f("ck_slice_jobs_output_format_known"), "slice_jobs", "output_format IN ('standard')")
    op.alter_column("slice_jobs", "output_format", server_default=sa.text("'standard'"))

    op.drop_constraint(op.f("ck_jobs_compression_ratio_range"), "jobs", type_="check")
    op.drop_constraint(op.f("ck_jobs_artifact_sizes_nonnegative"), "jobs", type_="check")
    op.drop_column("jobs", "compression_ratio")
    op.drop_column("jobs", "artifact_compressed_size_bytes")
    op.drop_column("jobs", "artifact_compressed_path")
    op.create_check_constraint(op.f("ck_jobs_artifact_sizes_nonnegative"), "jobs",
                               "artifact_size_bytes IS NULL OR artifact_size_bytes >= 0")


def downgrade() -> None:
    """The columns come back empty and the allowed formats widen again; compressed files and manifest entries
    that were removed are not restored."""
    op.drop_constraint(op.f("ck_jobs_artifact_sizes_nonnegative"), "jobs", type_="check")
    op.add_column("jobs", sa.Column("artifact_compressed_path", sa.Text(), nullable=True))
    op.add_column("jobs", sa.Column("artifact_compressed_size_bytes", sa.BigInteger(), nullable=True))
    op.add_column("jobs", sa.Column("compression_ratio", sa.Double(), nullable=True))
    op.create_check_constraint(op.f("ck_jobs_artifact_sizes_nonnegative"), "jobs",
                               "(artifact_size_bytes IS NULL OR artifact_size_bytes >= 0) AND "
                               "(artifact_compressed_size_bytes IS NULL OR artifact_compressed_size_bytes >= 0)")
    op.create_check_constraint(op.f("ck_jobs_compression_ratio_range"), "jobs",
                               "compression_ratio IS NULL OR (compression_ratio > -1 AND compression_ratio < 1)")
    op.drop_constraint(op.f("ck_slice_jobs_output_format_known"), "slice_jobs", type_="check")
    op.create_check_constraint(op.f("ck_slice_jobs_output_format_known"), "slice_jobs",
                               "output_format IN ('standard', 'compressed', 'both')")
    op.alter_column("slice_jobs", "output_format", server_default=sa.text("'compressed'"))
