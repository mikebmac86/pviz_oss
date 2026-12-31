# SPDX-License-Identifier: AGPL-3.0-only
"""dev/phase6c/backlog_fixture.py - seed a SCRATCH database (never the dev database) with
synthetic jobs in every open status x pricing choice x age band, and queued/running slices,
so deploy/ops/backlog_review.py can be compared with the release's --backlog-report.
Refuses unless DATABASE_URL names a database ending in _backlog_test."""
import os
import uuid
from datetime import datetime, timedelta, timezone

assert os.environ["DATABASE_URL"].rsplit("/", 1)[-1] .endswith("_backlog_test"), "scratch database only"
from db import SessionLocal, init_db  # noqa: E402
from models import Job, JobPricingChoiceEnum as P, JobStatusEnum as S, SliceJob, SliceJobStatusEnum as SS, User  # noqa: E402

init_db()
now = datetime.now(timezone.utc)
ages = [timedelta(minutes=10), timedelta(hours=3), timedelta(hours=12), timedelta(days=3), timedelta(days=10), timedelta(days=45)]
db = SessionLocal()
u = User(email=f"fixture-{uuid.uuid4().hex[:8]}@example.invalid", password_hash="x")
db.add(u)
db.commit()
n = 0
for st in (S.AWAITING_PAYMENT, S.QUEUED_PRECHECK, S.RUNNING, S.CANCEL_REQUESTED, S.COMPLETED, S.FAILED):
    for pc in (P.TOKENS, P.TRIAL_CREDIT, P.ONE_OFF_ANALYSIS):
        for i, age in enumerate(ages):
            created = now - age - timedelta(minutes=5)
            paid = (now - age) if (pc == P.ONE_OFF_ANALYSIS and i % 2 == 0) else None
            db.add(Job(user_id=u.id, repo_url="https://example.invalid/r.git", branch="main", status=st,
                       pricing_choice=pc, created_at=created, paid_at=paid,
                       tokens_charged=(100 * (i + 1) if pc == P.TOKENS else None)))
            n += 1
db.commit()
src = db.query(Job).first()
for st in (SS.QUEUED, SS.RUNNING, SS.COMPLETED):
    for age in ages:
        db.add(SliceJob(user_id=u.id, source_job_id=src.id, mode="m", slices_json="[]", params_json="{}", status=st,
                        created_at=now - age))
db.commit()
print(f"seeded {n} jobs and {3 * len(ages)} slice jobs")
