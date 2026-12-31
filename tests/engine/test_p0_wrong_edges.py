# SPDX-License-Identifier: AGPL-3.0-only
"""REMEDIATION Phase 0 (wrong edges): engine patch 0116.

0116: the Ruby extractor recorded EVERY call named require / require_relative / load as a file load, whatever
its receiver, and accepted a symbol argument. `params.require(:user)` therefore became a require of "user" and,
with an app/models/user.rb in the repository, an import edge at confidence 1.0; `YAML.load("config")` likewise.
Only Kernel's own (no receiver, or Kernel as the receiver) with a non-symbol argument is a file load.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

RUBY_TREE = {
    "app/controllers/users_controller.rb":
        'require_relative "../../lib/greeter"\n'
        "class UsersController\n"
        "  def create\n"
        "    attrs = params.require(:user)\n"
        '    cfg = YAML.load("config")\n'
        '    data = Marshal.load("user")\n'
        "    Greeter.new.hello(attrs)\n"
        "  end\n"
        "end\n",
    "app/models/user.rb": "class User\n  def name\n    'u'\n  end\nend\n",
    "lib/config.rb": "module Config\n  def self.get\n    1\n  end\nend\n",
    "lib/greeter.rb": 'require "json"\nclass Greeter\n  def hello(x)\n    x\n  end\nend\n',
    "lib/kernel_style.rb": 'Kernel.require "config"\nrequire "greeter"\n',
}


@pytest.fixture(scope="module")
def ruby_bundle(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "ruby-require"
    for rel, text in RUBY_TREE.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="p0-ruby-require")
    return json.loads(Path(result.standard_json).read_text(encoding="utf-8"))


def _imports(bundle):
    return sorted((e["src"], e["dst"], e.get("spec")) for e in bundle["edges"] if e.get("kind") == "import")


def test_method_calls_named_require_or_load_are_not_imports(ruby_bundle):
    imports = _imports(ruby_bundle)
    controller = [i for i in imports if i[0] == "app/controllers/users_controller.rb"]
    # params.require(:user), YAML.load("config") and Marshal.load("user") load no file
    assert controller == [("app/controllers/users_controller.rb", "lib/greeter.rb", "../../lib/greeter")]
    assert not [i for i in imports if i[1] == "app/models/user.rb"]


def test_kernel_require_forms_are_still_imports(ruby_bundle):
    assert [i for i in _imports(ruby_bundle) if i[0] == "lib/kernel_style.rb"] == [
        ("lib/kernel_style.rb", "lib/config.rb", "config"),      # Kernel.require "config"
        ("lib/kernel_style.rb", "lib/greeter.rb", "greeter"),    # require "greeter"
    ]


def test_ruby_analysis_stays_complete(ruby_bundle):
    ruby = [la for la in ruby_bundle["meta"]["language_analysis"] if la["language"] == "ruby"]
    assert ruby and ruby[0]["fidelity"] == "full" and not ruby[0]["degraded"]
