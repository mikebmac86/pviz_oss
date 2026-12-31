# SPDX-License-Identifier: AGPL-3.0-only
"""slice_jobs.output_format may be "both" (PVIZ-RELAUNCH-007)

The slice API accepts outputFormat "standard", "compressed" or "both"
(schemas.slices.OutputFormat); 0001 allowed only the first two.

Revision ID: 0002_slice_output_format_both
Revises: 0001_relaunch_baseline
Create Date: 2026-10-28

"""
from typing import Sequence, Union

from alembic import op

revision: str = '0002_slice_output_format_both'
down_revision: Union[str, Sequence[str], None] = '0001_relaunch_baseline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint(op.f('ck_slice_jobs_output_format_known'), 'slice_jobs', type_='check')
    op.create_check_constraint(op.f('ck_slice_jobs_output_format_known'), 'slice_jobs',
                               "output_format IN ('standard', 'compressed', 'both')")


def downgrade() -> None:
    # Rows asking for both formats keep the compressed one, the 0001 default.
    op.execute("UPDATE slice_jobs SET output_format = 'compressed' WHERE output_format = 'both'")
    op.drop_constraint(op.f('ck_slice_jobs_output_format_known'), 'slice_jobs', type_='check')
    op.create_check_constraint(op.f('ck_slice_jobs_output_format_known'), 'slice_jobs',
                               "output_format IN ('standard', 'compressed')")
