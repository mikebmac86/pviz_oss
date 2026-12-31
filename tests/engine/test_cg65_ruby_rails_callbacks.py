# SPDX-License-Identifier: AGPL-3.0-only
"""Rails callbacks mapped to the methods they run (analyzer/ruby/ruby_ancestry.py `ruby_rails_hook_metadata`
with `RubyAncestry.lookup` / `subclasses_of`; records built by analyzer/framework/rails_adapter.py).

One inline Rails application, analyzed once. Each registration under test has a `# MARKER` comment on its
line; the tests read the LIFECYCLE_HOOK registrations whose site is that line.

Covered: a callback registered in a base class runs on every subclass, and a subclass that overrides the
method runs its own; `if:` / `unless:` conditions (one symbol, a list) are registered as conditions; a
Concern's `included do ... end` block registers its callbacks on every class that includes the Concern (and
on their subclasses); `skip_before_action` removes the callback from the skipping class and its subclasses,
but not when it is restricted by `only:` / `if:`; the callback method may come from an included module;
`prepend_before_action`, `around_action`, model callbacks and `validate`.

Not callbacks: a method named by no registration, a symbol that names no repository method (a gem's
`authenticate_user!`), same-named methods of an unrelated class, and the block of a Concern nobody includes.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

C = "app/controllers/"
M = "app/models/"

FILES = {
    "Gemfile": 'source "https://rubygems.org"\n\ngem "rails", "~> 7.1"\ngem "devise"\n',
    "config/application.rb": """\
require "rails/all"

module Depot
  class Application < Rails::Application
  end
end
""",
    C + "concerns/localized.rb": """\
module Localized
  extend ActiveSupport::Concern

  included do
    before_action :set_locale # CONCERN_BEFORE
    after_action :store_locale, if: :locale_changed? # CONCERN_AFTER_IF
  end

  private

  def set_locale
  end

  def store_locale
  end

  def locale_changed?
  end
end
""",
    C + "application_controller.rb": """\
class ApplicationController < ActionController::Base
  include Localized

  before_action :authenticate_user! # GEM_METHOD
  before_action :require_login # BASE_BEFORE
  before_action :track_visit, unless: :bot_request? # BASE_UNLESS
  around_action :with_time_zone # BASE_AROUND

  private

  def require_login
  end

  def track_visit
  end

  def bot_request?
  end

  def with_time_zone
    yield
  end

  def current_account
  end
end
""",
    C + "sessions_controller.rb": """\
class SessionsController < ApplicationController
  skip_before_action :require_login # SKIP

  def new
  end
end
""",
    C + "pages_controller.rb": """\
class PagesController < ApplicationController
  skip_before_action :require_login, only: [:home] # SKIP_ONLY
  skip_before_action :track_visit, if: :preview? # SKIP_IF

  def home
  end

  private

  def preview?
  end
end
""",
    C + "admin/base_controller.rb": """\
module Admin
  class BaseController < ApplicationController
    prepend_before_action :require_admin # PREPEND_BEFORE

    private

    def require_admin
    end

    # overrides ApplicationController#require_login for every Admin controller
    def require_login
    end
  end
end
""",
    C + "admin/users_controller.rb": """\
module Admin
  class UsersController < BaseController
    before_action :load_user, only: [:show] # SUBCLASS_BEFORE

    def show
    end

    private

    def load_user
    end
  end
end
""",
    C + "api/base_controller.rb": """\
module Api
  class BaseController < ApplicationController
    skip_before_action :set_locale # SKIP_CONCERN_CALLBACK
    skip_before_action :track_visit # SKIP_INHERITED_BY_SUBCLASSES
  end
end
""",
    C + "api/orders_controller.rb": """\
module Api
  class OrdersController < BaseController
    def index
    end
  end
end
""",
    M + "application_record.rb": """\
class ApplicationRecord < ActiveRecord::Base
  self.abstract_class = true

  before_validation :strip_blank_strings # MODEL_BASE

  private

  def strip_blank_strings
  end
end
""",
    M + "concerns/auditable.rb": """\
module Auditable
  extend ActiveSupport::Concern

  included do
    after_commit :write_audit_entry # MODEL_CONCERN
  end

  def write_audit_entry
  end
end
""",
    M + "concerns/archivable.rb": """\
# Included by no model.
module Archivable
  extend ActiveSupport::Concern

  included do
    before_destroy :archive_copy # CONCERN_NOT_INCLUDED
  end

  def archive_copy
  end
end
""",
    M + "concerns/stock_keeping.rb": """\
module StockKeeping
  def release_stock
  end

  def reserve_stock
  end
end
""",
    M + "order.rb": """\
class Order < ApplicationRecord
  include Auditable
  include StockKeeping

  before_save :compute_total, if: :items_changed? # MODEL_IF
  after_create_commit :notify_warehouse # MODEL_COMMIT
  after_destroy :release_stock # MODEL_MIXIN_METHOD
  validate :must_have_items, unless: [:draft?, :imported?] # MODEL_VALIDATE

  def draft?
  end

  def imported?
  end

  def recalculate!
  end

  private

  def compute_total
  end

  def items_changed?
  end

  def notify_warehouse
  end

  def must_have_items
  end
end
""",
    M + "subscription_order.rb": """\
class SubscriptionOrder < Order
  private

  # overrides Order#compute_total
  def compute_total
  end
end
""",
    M + "invoice.rb": """\
class Invoice < ApplicationRecord
  def write_audit_entry
  end

  def compute_total
  end
end
""",
    "app/services/gatekeeper.rb": """\
# Unrelated to every controller and model: same method names, never a callback.
class Gatekeeper
  def require_login
  end

  def set_locale
  end

  def authenticate_user!
  end

  def release_stock
  end
end
""",
}


def _marker(marker):
    hits = [(path, i) for path, text in FILES.items() for i, line in enumerate(text.split("\n"), 1)
            if line.endswith("# " + marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.fixture(scope="module")
def hooks(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "depot"
    for rel, text in FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg65-ruby-rails-callbacks")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    population = bundle["framework"]["population"]
    assert [d for d in population["diagnostics"] if d["framework"] == "rails"] == []
    regs = [r for r in population["registrations"] if r["kind"] == "LIFECYCLE_HOOK"]
    for r in regs:
        assert (r["framework"], r["status"], r["target"]["status"]) == ("rails", "EXACT", "EXACT"), r
    return regs


def _at(hooks, marker, role="callback"):
    """{target symbol: receiving classes} of the `role` records registered on the marker's line."""
    path, line = _marker(marker)
    out = {}
    for r in hooks:
        cb = r["attributes"]["callback"]
        if (r["site"]["file"], r["site"]["line"]) == (path, line) and cb["role"] == role:
            assert r["target"]["symbol"] not in out, r
            out[r["target"]["symbol"]] = cb["receiver_classes"]
    return out


def _verbs(hooks, marker):
    path, line = _marker(marker)
    return {(r["attributes"]["callback"]["verb"], r["attributes"]["callback"]["registrar_class"])
            for r in hooks if (r["site"]["file"], r["site"]["line"]) == (path, line)}


APP = C + "application_controller.rb#ApplicationController#"
LOCALIZED = C + "concerns/localized.rb#Localized#"
ORDER = M + "order.rb#Order#"
ALL_CONTROLLERS = ["Admin::BaseController", "Admin::UsersController", "Api::BaseController", "Api::OrdersController",
                   "ApplicationController", "PagesController", "SessionsController"]


def test_a_base_class_callback_runs_on_subclasses_and_an_override_wins(hooks):
    assert _at(hooks, "BASE_BEFORE") == {
        # SessionsController skips it; PagesController skips it for one action only
        APP + "require_login": ["Api::BaseController", "Api::OrdersController", "ApplicationController", "PagesController"],
        # Admin::BaseController overrides the method: Admin controllers run the override
        C + "admin/base_controller.rb#Admin::BaseController#require_login": ["Admin::BaseController", "Admin::UsersController"],
    }
    assert _verbs(hooks, "BASE_BEFORE") == {("before_action", "ApplicationController")}


def test_around_and_prepended_callbacks(hooks):
    assert _at(hooks, "BASE_AROUND") == {APP + "with_time_zone": ALL_CONTROLLERS}
    assert _verbs(hooks, "BASE_AROUND") == {("around_action", "ApplicationController")}
    assert _at(hooks, "PREPEND_BEFORE") == {
        C + "admin/base_controller.rb#Admin::BaseController#require_admin": ["Admin::BaseController", "Admin::UsersController"]}
    assert _verbs(hooks, "PREPEND_BEFORE") == {("prepend_before_action", "Admin::BaseController")}
    # registered in a leaf class: runs there only
    assert _at(hooks, "SUBCLASS_BEFORE") == {
        C + "admin/users_controller.rb#Admin::UsersController#load_user": ["Admin::UsersController"]}


def test_an_unconditional_skip_removes_the_callback_from_the_class_and_its_subclasses(hooks):
    # Api::BaseController skips `track_visit`: neither it nor Api::OrdersController runs the callback
    assert _at(hooks, "BASE_UNLESS") == {
        APP + "track_visit": ["Admin::BaseController", "Admin::UsersController", "ApplicationController", "PagesController",
                              "SessionsController"]}
    # the skip statements themselves register no method
    for marker in ("SKIP", "SKIP_ONLY", "SKIP_CONCERN_CALLBACK", "SKIP_INHERITED_BY_SUBCLASSES"):
        assert _at(hooks, marker) == {} and _at(hooks, marker, "condition") == {}


def test_a_restricted_skip_keeps_the_callback(hooks):
    # `skip_before_action :require_login, only: [:home]` and `skip_before_action :track_visit, if: :preview?`
    assert "PagesController" in _at(hooks, "BASE_BEFORE")[APP + "require_login"]
    assert "PagesController" in _at(hooks, "BASE_UNLESS")[APP + "track_visit"]
    # the `if:` of a skip is a condition method like any other
    assert _at(hooks, "SKIP_IF") == {}
    assert _at(hooks, "SKIP_IF", "condition") == {C + "pages_controller.rb#PagesController#preview?": ["PagesController"]}


def test_condition_symbols_are_registered_as_conditions(hooks):
    # the condition of a callback that Api::BaseController skips is not credited to the Api controllers
    assert _at(hooks, "BASE_UNLESS", "condition") == {APP + "bot_request?": [
        "Admin::BaseController", "Admin::UsersController", "ApplicationController", "PagesController",
        "SessionsController"]}
    assert _at(hooks, "CONCERN_AFTER_IF", "condition") == {LOCALIZED + "locale_changed?": ALL_CONTROLLERS}
    assert _at(hooks, "MODEL_IF", "condition") == {ORDER + "items_changed?": ["Order", "SubscriptionOrder"]}
    # `unless: [:draft?, :imported?]`
    assert _at(hooks, "MODEL_VALIDATE", "condition") == {
        ORDER + "draft?": ["Order", "SubscriptionOrder"], ORDER + "imported?": ["Order", "SubscriptionOrder"]}


def test_a_concern_s_included_block_registers_on_the_including_class(hooks):
    # ApplicationController includes Localized; Api::BaseController skips `set_locale`
    assert _at(hooks, "CONCERN_BEFORE") == {
        LOCALIZED + "set_locale": ["Admin::BaseController", "Admin::UsersController", "ApplicationController",
                                   "PagesController", "SessionsController"]}
    assert _verbs(hooks, "CONCERN_BEFORE") == {("before_action", "ApplicationController")}
    assert _at(hooks, "CONCERN_AFTER_IF") == {LOCALIZED + "store_locale": ALL_CONTROLLERS}
    # Order includes Auditable, Invoice does not
    assert _at(hooks, "MODEL_CONCERN") == {
        M + "concerns/auditable.rb#Auditable#write_audit_entry": ["Order", "SubscriptionOrder"]}
    assert _verbs(hooks, "MODEL_CONCERN") == {("after_commit", "Order")}


def test_model_callbacks_and_validations(hooks):
    assert _at(hooks, "MODEL_BASE") == {
        M + "application_record.rb#ApplicationRecord#strip_blank_strings":
            ["ApplicationRecord", "Invoice", "Order", "SubscriptionOrder"]}
    # SubscriptionOrder overrides `compute_total`
    assert _at(hooks, "MODEL_IF") == {
        ORDER + "compute_total": ["Order"],
        M + "subscription_order.rb#SubscriptionOrder#compute_total": ["SubscriptionOrder"]}
    assert _at(hooks, "MODEL_COMMIT") == {ORDER + "notify_warehouse": ["Order", "SubscriptionOrder"]}
    assert _verbs(hooks, "MODEL_COMMIT") == {("after_create_commit", "Order")}
    # the method is defined by a module the model includes
    assert _at(hooks, "MODEL_MIXIN_METHOD") == {
        M + "concerns/stock_keeping.rb#StockKeeping#release_stock": ["Order", "SubscriptionOrder"]}
    assert _at(hooks, "MODEL_VALIDATE") == {ORDER + "must_have_items": ["Order", "SubscriptionOrder"]}
    phases = {r["attributes"]["callback"]["verb"]: r["attributes"]["callback"]["phase"] for r in hooks
              if r["attributes"]["callback"]["role"] == "callback"}
    assert (phases["before_save"], phases["after_create_commit"], phases["after_destroy"], phases["validate"],
            phases["around_action"]) == ("before", "after", "after", "validation", "around")


def test_callback_sites(hooks):
    path, line = _marker("CONCERN_BEFORE")
    site = next(r["site"] for r in hooks if (r["site"]["file"], r["site"]["line"]) == (path, line))
    # the site is the statement in the Concern, the registering class is the includer
    assert (site["file"], site["registrar"], site["registrar_class"]) == \
        (C + "concerns/localized.rb", "rails:before_action", "ApplicationController")
    rules = {r["provenance"]["rule"] for r in hooks}
    assert rules >= {"rails.callbacks.before_action", "rails.callbacks.callback_condition", "rails.callbacks.validate"}


def test_what_no_registration_names_is_no_callback(hooks):
    targets = {r["target"]["symbol"] for r in hooks}
    # `authenticate_user!` is Devise's: no controller defines it, Gatekeeper is no controller
    assert _at(hooks, "GEM_METHOD") == {}
    # Archivable's block runs for no class
    assert _at(hooks, "CONCERN_NOT_INCLUDED") == {}
    assert M + "concerns/archivable.rb#Archivable#archive_copy" not in targets
    assert [t for t in targets if t.startswith("app/services/gatekeeper.rb#")] == []
    for symbol in (APP + "current_account", ORDER + "recalculate!", M + "invoice.rb#Invoice#write_audit_entry",
                   M + "invoice.rb#Invoice#compute_total", M + "concerns/stock_keeping.rb#StockKeeping#reserve_stock",
                   C + "pages_controller.rb#PagesController#home"):
        assert symbol not in targets
    # every registration has an expected site
    expected = {_marker(m) for m in (
        "BASE_BEFORE", "BASE_UNLESS", "BASE_AROUND", "PREPEND_BEFORE", "SUBCLASS_BEFORE", "SKIP_IF", "CONCERN_BEFORE",
        "CONCERN_AFTER_IF", "MODEL_BASE", "MODEL_CONCERN", "MODEL_IF", "MODEL_COMMIT", "MODEL_MIXIN_METHOD",
        "MODEL_VALIDATE")}
    assert sorted({(r["site"]["file"], r["site"]["line"]) for r in hooks} - expected) == []


def test_the_condition_of_a_callback_is_received_only_where_the_callback_runs(hooks):
    """`before_action :track_visit, unless: :bot_request?` with `skip_before_action :track_visit` in
    Api::BaseController: the Api controllers do not run the callback, so they do not evaluate its condition
    either (they stayed listed as receivers of `bot_request?`)."""
    assert _at(hooks, "BASE_UNLESS", "condition") == {
        APP + "bot_request?": _at(hooks, "BASE_UNLESS")[APP + "track_visit"]}
