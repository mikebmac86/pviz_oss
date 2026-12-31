# SPDX-License-Identifier: AGPL-3.0-only
"""jobs.provider: repositories from GitLab.com and Bitbucket Cloud as well as GitHub (2026-12)

A job now records where its repository is hosted. `provider` is 'github', 'gitlab' or 'bitbucket' (existing rows are all
'github'), and the canonical-URL check that only allowed https://github.com/... now allows each provider its own host.
Additive for existing rows; the new check accepts every row the old one did.

The downgrade restores the GitHub-only check, so it REFUSES while any job from another provider exists (those rows could
not satisfy it): delete them first, or stay on this revision. Nothing is deleted for you.

Revision ID: 0006_job_provider
Revises: 0005_job_error_detail
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006_job_provider"
down_revision: Union[str, Sequence[str], None] = "0005_job_error_detail"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

OLD_CHECK = "repo_url LIKE 'https://github.com/%' AND char_length(repo_url) <= 300"
NEW_CHECK = (
    "((provider = 'github' AND repo_url LIKE 'https://github.com/%') OR "
    "(provider = 'gitlab' AND repo_url LIKE 'https://gitlab.com/%') OR "
    "(provider = 'bitbucket' AND repo_url LIKE 'https://bitbucket.org/%')) AND char_length(repo_url) <= 300"
)
PROVIDER_CHECK = "provider IN ('github', 'gitlab', 'bitbucket')"


def upgrade() -> None:
    op.add_column("jobs", sa.Column("provider", sa.Text(), server_default=sa.text("'github'"), nullable=False))
    op.drop_constraint(op.f("ck_jobs_repo_url_canonical"), "jobs", type_="check")
    op.create_check_constraint(op.f("ck_jobs_repo_url_canonical"), "jobs", NEW_CHECK)
    op.create_check_constraint(op.f("ck_jobs_provider_known"), "jobs", PROVIDER_CHECK)


def downgrade() -> None:
    others = op.get_bind().execute(sa.text("SELECT count(*) FROM jobs WHERE provider <> 'github'")).scalar()
    if others:
        raise RuntimeError(
            f"{others} job(s) are from GitLab or Bitbucket; the GitHub-only schema cannot hold them. "
            "Delete those jobs first (nothing was changed), or stay on revision 0006_job_provider."
        )
    op.drop_constraint(op.f("ck_jobs_provider_known"), "jobs", type_="check")
    op.drop_constraint(op.f("ck_jobs_repo_url_canonical"), "jobs", type_="check")
    op.create_check_constraint(op.f("ck_jobs_repo_url_canonical"), "jobs", OLD_CHECK)
    op.drop_column("jobs", "provider")
