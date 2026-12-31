# SPDX-License-Identifier: AGPL-3.0-only
"""slice_jobs.mode: symbol, code-quality, dependency-path, external-deps (REMEDIATION Phase 5)

The slice form offers a "Symbol Detail" mode (mode "symbol") that 0001 did not allow, so that
request was refused, and three modes for the Phase 5 slices: code-quality (dead-code, duplicates),
dependency-path (shortest-path) and external-deps.

Revision ID: 0003_slice_modes_phase5
Revises: 0002_slice_output_format_both
Create Date: 2026-11-12

"""
from typing import Sequence, Union

from alembic import op

revision: str = '0003_slice_modes_phase5'
down_revision: Union[str, Sequence[str], None] = '0002_slice_output_format_both'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_OLD = ("'nodes', 'edges', 'cycles', 'directories', 'tests', 'blast-radius', 'hubs', 'entrypoints', "
        "'semantics', 'full', 'frameworks', 'framework-target', 'call-diagnostics', 'affected-tests'")
_ADDED = "'symbol', 'code-quality', 'dependency-path', 'external-deps'"


def upgrade() -> None:
    op.drop_constraint(op.f('ck_slice_jobs_mode_known'), 'slice_jobs', type_='check')
    op.create_check_constraint(op.f('ck_slice_jobs_mode_known'), 'slice_jobs', f"mode IN ({_OLD}, {_ADDED})")


def downgrade() -> None:
    # The mode is a label of the request (the slices and params say what ran); rows of the added
    # modes keep their content under the general label.
    op.execute(f"UPDATE slice_jobs SET mode = 'full' WHERE mode IN ({_ADDED})")
    op.drop_constraint(op.f('ck_slice_jobs_mode_known'), 'slice_jobs', type_='check')
    op.create_check_constraint(op.f('ck_slice_jobs_mode_known'), 'slice_jobs', f"mode IN ({_OLD})")
