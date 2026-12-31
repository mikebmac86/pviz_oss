# SPDX-License-Identifier: AGPL-3.0-only
"""Background jobs as cross-runtime calls: Ruby (2026-12-02, analyzer/framework/ruby_queues.py).

    HardWorker.perform_async(id)   ->  class HardWorker; include Sidekiq::Job; def perform(id)
    ReportJob.perform_later(day)   ->  class ReportJob < ApplicationJob; def perform(day)
    WeeklyReportJob.perform_later  ->  class WeeklyReportJob < ReportJob (a job class too)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

PUB = "app/controllers/orders_controller.rb"
FILES = {
    "Gemfile": 'source "https://rubygems.org"\ngem "rails"\ngem "sidekiq"\n',
    "app/jobs/application_job.rb": "class ApplicationJob < ActiveJob::Base\nend\n",
    "app/jobs/report_job.rb": """\
class ReportJob < ApplicationJob
  def perform(day)
    day
  end
end
""",
    "app/jobs/weekly_report_job.rb": """\
class WeeklyReportJob < ReportJob
  def perform(week)
    week
  end
end
""",
    "app/workers/hard_worker.rb": """\
module Workers
  class HardWorker
    include Sidekiq::Job

    def perform(id)
      id
    end
  end
end
""",
    PUB: """\
class OrdersController
  def create
    Workers::HardWorker.perform_async(1) # SIDEKIQ
    ReportJob.perform_later("mon") # ACTIVEJOB
    WeeklyReportJob.perform_later(3) # SUBCLASS-JOB
    UnknownJob.perform_later # NO-SUCH-JOB
  end
end
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr37")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr37-ruby-jobs")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _rows(calls, marker):
    line = next(i for i, ln in enumerate(FILES[PUB].splitlines(), 1) if ln.rstrip().endswith("# " + marker))
    return [c for c in calls if c["client"]["file"] == PUB and c["client"]["line"] == line]


@pytest.mark.parametrize("marker, key, handler", [
    ("SIDEKIQ", "job:sidekiq:Workers::HardWorker", "app/workers/hard_worker.rb#Workers::HardWorker#perform"),
    ("ACTIVEJOB", "job:activejob:ReportJob", "app/jobs/report_job.rb#ReportJob#perform"),
    ("SUBCLASS-JOB", "job:activejob:WeeklyReportJob", "app/jobs/weekly_report_job.rb#WeeklyReportJob#perform"),
])
def test_a_job_producer_joins_the_worker(calls, marker, key, handler):
    rows = _rows(calls, marker)
    assert len(rows) == 1, rows
    assert (rows[0]["key"], rows[0]["status"], rows[0]["server"]["handler"]) == (key, "EXACT", handler), rows[0]
    assert rows[0]["client"]["caller_symbol"] == PUB + "#OrdersController#create"


def test_an_unknown_job_class_does_not_join(calls):
    rows = _rows(calls, "NO-SUCH-JOB")
    assert len(rows) == 1 and (rows[0]["status"], rows[0]["reason"]) == ("UNRESOLVED", "no_server_registration"), rows
