# SPDX-License-Identifier: AGPL-3.0-only
"""jobs.error_detail and jobs.result_summary (2026-12-15)

A job that fails because the repository is over a limit now keeps what was measured and the limit that applied when it
failed (lines of code and the language mix, files, checkout bytes), so the page can show them next to the limit.
jobs.result_summary keeps a few numbers of a finished analysis (cycle groups, call resolution) so its page can show them
without opening the bundle. Additive: two nullable JSONB columns. The downgrade drops them (the failure, its message and
the job's own fields stay).

Revision ID: 0005_job_error_detail
Revises: 0004_retire_compressed_bundle
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005_job_error_detail"
down_revision: Union[str, Sequence[str], None] = "0004_retire_compressed_bundle"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("jobs", sa.Column("error_detail", postgresql.JSONB(), nullable=True))
    op.add_column("jobs", sa.Column("result_summary", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("jobs", "result_summary")
    op.drop_column("jobs", "error_detail")
