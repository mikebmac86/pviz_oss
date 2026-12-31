# SPDX-License-Identifier: AGPL-3.0-only
"""Ruby background jobs: a job class is found the way Ruby finds the constant (review of 2026-12-03).

- `HardWorker.perform_async` inside `module Admin` is `Admin::HardWorker` when that class exists, not the top-level
  `HardWorker` (the producer's receiver was matched by name alone).
- `Services::Importer < Base` is a subclass of `Services::Base`, not of the job `Jobs::Base` (a superclass was matched
  by its last name segment), so its `perform` is no job entry.
- two applications in one repository that each define `MailWorker` are two workers; a producer reaches the one in its
  own application (the first definition used to take both).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    "Gemfile": 'source "https://rubygems.org"\ngem "rails"\ngem "sidekiq"\n',
    "app/workers/hard_worker.rb": "class HardWorker\n  include Sidekiq::Worker\n\n  def perform(id)\n    id\n  end\nend\n",
    "app/workers/admin/hard_worker.rb": """\
module Admin
  class HardWorker
    include Sidekiq::Worker

    def perform(id)
      id
    end
  end
end
""",
    "app/controllers/admin/c.rb": """\
module Admin
  class C
    def create
      HardWorker.perform_async(1) # NESTED
      ::HardWorker.perform_async(2) # ABSOLUTE
    end
  end
end
""",
    "app/controllers/top.rb": """\
class Top
  def create
    HardWorker.perform_async(3) # TOP-LEVEL
  end
end
""",
    "app/jobs/application_job.rb": "class ApplicationJob < ActiveJob::Base\nend\n",
    "app/jobs/base.rb": "module Jobs\n  class Base < ApplicationJob\n    def perform\n    end\n  end\nend\n",
    "app/services/base.rb": "module Services\n  class Base\n  end\nend\n",
    "app/services/importer.rb": """\
module Services
  class Importer < Base
    def perform
      1
    end
  end
end
""",
    "svc_a/app/workers/mail_worker.rb": "class MailWorker\n  include Sidekiq::Worker\n\n  def perform\n  end\nend\n",
    "svc_b/app/workers/mail_worker.rb": "class MailWorker\n  include Sidekiq::Worker\n\n  def perform\n  end\nend\n",
    "svc_b/app/controllers/mails.rb": """\
class Mails
  def create
    MailWorker.perform_async # TWO-APPS
  end
end
""",
}


@pytest.fixture(scope="module")
def population(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr38")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr38-ruby-job-scope")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["framework"]["population"]


def _row(population, file, marker):
    line = next(i for i, ln in enumerate(FILES[file].splitlines(), 1) if ln.rstrip().endswith("# " + marker))
    rows = [c for c in population["cross_runtime"]["calls"] if c["client"]["file"] == file and c["client"]["line"] == line]
    assert len(rows) == 1, rows
    return rows[0]


@pytest.mark.parametrize("file, marker, handler", [
    ("app/controllers/admin/c.rb", "NESTED", "app/workers/admin/hard_worker.rb#Admin::HardWorker#perform"),
    ("app/controllers/admin/c.rb", "ABSOLUTE", "app/workers/hard_worker.rb#HardWorker#perform"),
    ("app/controllers/top.rb", "TOP-LEVEL", "app/workers/hard_worker.rb#HardWorker#perform"),
    ("svc_b/app/controllers/mails.rb", "TWO-APPS", "svc_b/app/workers/mail_worker.rb#MailWorker#perform"),
])
def test_a_producer_reaches_the_class_ruby_would_find(population, file, marker, handler):
    row = _row(population, file, marker)
    assert (row["status"], row["server"]["handler"]) == ("EXACT", handler), row


def test_a_class_under_a_same_named_non_job_parent_is_no_job(population):
    regs = [r for r in population["registrations"] if r.get("framework") in ("sidekiq", "activejob")]
    symbols = {(r.get("target") or {}).get("symbol") for r in regs}
    assert "app/services/importer.rb#Services::Importer#perform" not in symbols, symbols
    assert "app/jobs/base.rb#Jobs::Base#perform" in symbols, symbols
    assert {"svc_a/app/workers/mail_worker.rb#MailWorker#perform",
            "svc_b/app/workers/mail_worker.rb#MailWorker#perform"} <= symbols, symbols
