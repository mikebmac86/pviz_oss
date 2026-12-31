# SPDX-License-Identifier: AGPL-3.0-only
"""Rails inflections deciding which controller a route names (analyzer/ruby/ruby_ancestry.py `_app_inflectors`,
`_Inflector.apply_rule`, `_ruby_regex`, `_ruby_replacement`, `_merged_inflection`, `_rails_plural`, reached from
`ruby_rails_hook_metadata`; records built by analyzer/framework/rails_adapter.py).

One inline repository with two Rails applications and an engine, analyzed once. Each route under test has a
`# MARKER` comment on its line; the tests read the ROUTE_HANDLER registrations whose site is that line.

The main application declares rules in `config/initializers/inflections.rb`:
`inflect.acronym` (a namespace and a word inside a resource name), `inflect.irregular`, `inflect.plural` with
a regex (with and without an escape, `\\1` in the replacement), `inflect.plural` with a string, and
`inflect.uncountable` (word list and single word); `singular` / `human` rules do not change the plural. A
singular `resource :name` names the controller of the PLURAL, so each rule changes the controller class.
ActiveSupport's default irregulars, uncountables and plural rules still apply beside the custom ones.

The engine mounted by the main application runs with the application's rules and its own acronym. The second
application (its own Gemfile, no acronym) is not affected by the main application's rules.

Look-alikes that must not be chosen: the controller the default rules would name (`InventoriesController`,
`SchemasController`), and the same controller path spelled with / without the acronym in the other application.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

C = "app/controllers/"
SUPPORT = "engines/support/"
REPORTS = "services/reports/"


def _controller(name, actions, parent="ApplicationController"):
    """Source of a controller class (inside its modules) with empty public `actions`."""
    *modules, cls = name.split("::")
    pad = "  " * len(modules)
    text = "".join(f"{'  ' * i}module {m}\n" for i, m in enumerate(modules))
    text += f"{pad}class {cls} < {parent}\n"
    text += "\n".join(f"{pad}  def {a}\n{pad}  end\n" for a in actions) + f"{pad}end\n"
    return text + "".join(f"{'  ' * i}end\n" for i in reversed(range(len(modules))))


FILES = {
    "Gemfile": 'source "https://rubygems.org"\n\ngem "rails", "~> 7.1"\ngem "support", path: "engines/support"\n',
    "config/application.rb": """\
require "rails/all"

module Garden
  class Application < Rails::Application
  end
end
""",
    "config/initializers/inflections.rb": """\
ActiveSupport::Inflector.inflections(:en) do |inflect|
  inflect.acronym "API"
  inflect.acronym "OAuth"
  inflect.irregular "cactus", "cacti"
  inflect.irregular "cow", "kine"
  inflect.plural /^(criteri)on$/i, '\\1a'
  inflect.plural /(\\w)craft$/i, '\\1craft'
  inflect.plural "schema", "schemata"
  inflect.uncountable %w[inventory]
  inflect.uncountable "feedback"
  inflect.singular /^(criteri)a$/i, '\\1on'
  inflect.human "oauth", "OAuth"
end
""",
    "config/routes.rb": """\
Rails.application.routes.draw do
  namespace :api do
    resources :keys, only: [:index] # ACRONYM_NAMESPACE
  end
  resources :oauth_tokens, only: [:create] # ACRONYM_WORD

  resource :cactus, only: [:show] # IRREGULAR
  resource :cow, only: [:show] # IRREGULAR_OTHER_INITIAL
  resource :criterion, only: [:show] # PLURAL_REGEX
  resource :aircraft, only: [:show] # PLURAL_REGEX_ESCAPE
  resource :schema, only: [:show] # PLURAL_STRING
  resource :inventory, only: [:show] # UNCOUNTABLE_LIST
  resource :feedback, only: [:create] # UNCOUNTABLE_WORD

  resource :person, only: [:show] # DEFAULT_IRREGULAR
  resource :address, only: [:show] # DEFAULT_ES
  resource :company, only: [:show] # DEFAULT_IES
  resource :equipment, only: [:show] # DEFAULT_UNCOUNTABLE
  resource :greenhouse, only: [:show] # DEFAULT_S

  mount Support::Engine, at: "/support"
end
""",
    C + "application_controller.rb": "class ApplicationController < ActionController::Base\nend\n",
    C + "api/keys_controller.rb": _controller("API::KeysController", ["index"]),
    C + "oauth_tokens_controller.rb": _controller("OAuthTokensController", ["create"]),
    C + "cacti_controller.rb": _controller("CactiController", ["show"]),
    C + "kine_controller.rb": _controller("KineController", ["show"]),
    C + "criteria_controller.rb": _controller("CriteriaController", ["show"]),
    C + "aircraft_controller.rb": _controller("AircraftController", ["show"]),
    C + "schemata_controller.rb": _controller("SchemataController", ["show"]),
    C + "inventory_controller.rb": _controller("InventoryController", ["show"]),
    C + "feedback_controller.rb": _controller("FeedbackController", ["create"]),
    C + "people_controller.rb": _controller("PeopleController", ["show"]),
    C + "addresses_controller.rb": _controller("AddressesController", ["show"]),
    C + "companies_controller.rb": _controller("CompaniesController", ["show"]),
    C + "equipment_controller.rb": _controller("EquipmentController", ["show"]),
    C + "greenhouses_controller.rb": _controller("GreenhousesController", ["show"]),
    # what the default rules would name: routed by nothing in this application
    C + "inventories_controller.rb": _controller("InventoriesController", ["show"]),
    C + "schemas_controller.rb": _controller("SchemasController", ["show"]),
    # --- the engine: the host's rules plus its own acronym
    SUPPORT + "lib/support/engine.rb": """\
module Support
  class Engine < ::Rails::Engine
    isolate_namespace Support
  end
end
""",
    SUPPORT + "config/initializers/inflections.rb": """\
ActiveSupport::Inflector.inflections(:en) do |inflect|
  inflect.acronym "FAQ"
end
""",
    SUPPORT + "config/routes.rb": """\
Support::Engine.routes.draw do
  resources :faq_entries, only: [:index] # ENGINE_ACRONYM
  resource :inventory, only: [:show] # ENGINE_HOST_UNCOUNTABLE
  namespace :api do
    resources :tickets, only: [:create] # ENGINE_HOST_ACRONYM
  end
end
""",
    SUPPORT + "app/controllers/support/faq_entries_controller.rb":
        _controller("Support::FAQEntriesController", ["index"], "ActionController::Base"),
    SUPPORT + "app/controllers/support/inventory_controller.rb":
        _controller("Support::InventoryController", ["show"], "ActionController::Base"),
    SUPPORT + "app/controllers/support/api/tickets_controller.rb":
        _controller("Support::API::TicketsController", ["create"], "ActionController::Base"),
    # --- a second application: no acronym, its own plural rule
    REPORTS + "Gemfile": 'source "https://rubygems.org"\n\ngem "rails", "~> 7.1"\n',
    REPORTS + "config/application.rb": """\
require "rails/all"

module Reports
  class Application < Rails::Application
  end
end
""",
    REPORTS + "config/initializers/inflections.rb": """\
ActiveSupport::Inflector.inflections(:en) do |inflect|
  inflect.plural /\\A(medi)um\\z/i, '\\1a'
end
""",
    REPORTS + "config/routes.rb": """\
Rails.application.routes.draw do
  namespace :api do
    resources :keys, only: [:index] # OTHER_APP_NO_ACRONYM
  end
  resources :oauth_tokens, only: [:create] # OTHER_APP_NO_ACRONYM_WORD
  resource :medium, only: [:show] # OTHER_APP_PLURAL
end
""",
    REPORTS + C + "api/keys_controller.rb": _controller("Api::KeysController", ["index"], "ActionController::Base"),
    REPORTS + C + "oauth_tokens_controller.rb":
        _controller("OauthTokensController", ["create"], "ActionController::Base"),
    REPORTS + C + "media_controller.rb": _controller("MediaController", ["show"], "ActionController::Base"),
}


def _marker(marker):
    hits = [(path, i) for path, text in FILES.items() for i, line in enumerate(text.split("\n"), 1)
            if line.endswith("# " + marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.fixture(scope="module")
def routes(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "garden"
    for rel, text in FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg64-ruby-rails-inflections")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    regs = [r for r in bundle["framework"]["population"]["registrations"] if r["kind"] == "ROUTE_HANDLER"]
    for r in regs:
        assert (r["framework"], r["status"], r["target"]["status"]) == ("rails", "EXACT", "EXACT"), r
    return regs


def _at(routes, marker):
    """(HTTP method, controller#action, target symbol) of every route registered on the marker's line."""
    path, line = _marker(marker)
    return sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["controller_action"],
                   r["target"]["symbol"]) for r in routes if (r["site"]["file"], r["site"]["line"]) == (path, line))


@pytest.mark.parametrize("marker, method, controller_action, target", [
    # inflect.acronym "API": `namespace :api` is the module API
    ("ACRONYM_NAMESPACE", "GET", "api/keys#index", C + "api/keys_controller.rb#API::KeysController#index"),
    # inflect.acronym "OAuth": one word of the resource name
    ("ACRONYM_WORD", "POST", "oauth_tokens#create", C + "oauth_tokens_controller.rb#OAuthTokensController#create"),
    # inflect.irregular "cactus", "cacti"
    ("IRREGULAR", "GET", "cacti#show", C + "cacti_controller.rb#CactiController#show"),
    # inflect.irregular "cow", "kine": singular and plural start with different letters
    ("IRREGULAR_OTHER_INITIAL", "GET", "kine#show", C + "kine_controller.rb#KineController#show"),
    # inflect.plural /^(criteri)on$/i with a group reference in the replacement
    ("PLURAL_REGEX", "GET", "criteria#show", C + "criteria_controller.rb#CriteriaController#show"),
    # inflect.plural /(.w)craft$/i with `.w` an escaped word class
    ("PLURAL_REGEX_ESCAPE", "GET", "aircraft#show", C + "aircraft_controller.rb#AircraftController#show"),
    # inflect.plural "schema", "schemata" (the default rule gives `schemas`)
    ("PLURAL_STRING", "GET", "schemata#show", C + "schemata_controller.rb#SchemataController#show"),
    # inflect.uncountable %w[inventory] (the default rule gives `inventories`)
    ("UNCOUNTABLE_LIST", "GET", "inventory#show", C + "inventory_controller.rb#InventoryController#show"),
    # inflect.uncountable "feedback"
    ("UNCOUNTABLE_WORD", "POST", "feedback#create", C + "feedback_controller.rb#FeedbackController#create"),
])
def test_a_custom_inflection_names_the_controller(routes, marker, method, controller_action, target):
    assert _at(routes, marker) == [(method, controller_action, target)]


@pytest.mark.parametrize("marker, controller_action, target", [
    ("DEFAULT_IRREGULAR", "people#show", C + "people_controller.rb#PeopleController#show"),
    ("DEFAULT_ES", "addresses#show", C + "addresses_controller.rb#AddressesController#show"),
    ("DEFAULT_IES", "companies#show", C + "companies_controller.rb#CompaniesController#show"),
    ("DEFAULT_UNCOUNTABLE", "equipment#show", C + "equipment_controller.rb#EquipmentController#show"),
    ("DEFAULT_S", "greenhouses#show", C + "greenhouses_controller.rb#GreenhousesController#show"),
])
def test_the_default_inflections_still_apply_beside_custom_rules(routes, marker, controller_action, target):
    assert _at(routes, marker) == [("GET", controller_action, target)]


def test_a_singular_resource_keeps_its_singular_path(routes):
    # the plural names the controller only: `resource :cactus` is GET /cactus
    path, line = _marker("IRREGULAR")
    attrs = [r["attributes"]["route"] for r in routes if (r["site"]["file"], r["site"]["line"]) == (path, line)]
    assert [(a["path"], a["path_status"], a["join"]) for a in attrs] == [("/cactus", "EXACT", "http:GET:/cactus")]


@pytest.mark.parametrize("marker, method, controller_action, target", [
    # the engine's own initializer: inflect.acronym "FAQ"
    ("ENGINE_ACRONYM", "GET", "support/faq_entries#index",
     SUPPORT + "app/controllers/support/faq_entries_controller.rb#Support::FAQEntriesController#index"),
    # an engine runs inside its host: the host's `uncountable` and `acronym` rules apply to its routes
    ("ENGINE_HOST_UNCOUNTABLE", "GET", "support/inventory#show",
     SUPPORT + "app/controllers/support/inventory_controller.rb#Support::InventoryController#show"),
    ("ENGINE_HOST_ACRONYM", "POST", "support/api/tickets#create",
     SUPPORT + "app/controllers/support/api/tickets_controller.rb#Support::API::TicketsController#create"),
])
def test_a_mounted_engine_uses_the_host_s_inflections_and_its_own(routes, marker, method, controller_action, target):
    assert _at(routes, marker) == [(method, controller_action, target)]


@pytest.mark.parametrize("marker, method, controller_action, target", [
    ("OTHER_APP_NO_ACRONYM", "GET", "api/keys#index", REPORTS + C + "api/keys_controller.rb#Api::KeysController#index"),
    ("OTHER_APP_NO_ACRONYM_WORD", "POST", "oauth_tokens#create",
     REPORTS + C + "oauth_tokens_controller.rb#OauthTokensController#create"),
])
def test_inflections_belong_to_their_own_application(routes, marker, method, controller_action, target):
    # services/reports declares no acronym: the same route text names Api:: / Oauth.. there
    assert _at(routes, marker) == [(method, controller_action, target)]


def test_lookalike_controllers_have_no_route(routes):
    targets = {r["target"]["symbol"] for r in routes}
    # what the default plural rules would have named
    assert C + "inventories_controller.rb#InventoriesController#show" not in targets
    assert C + "schemas_controller.rb#SchemasController#show" not in targets
    # every controller action is the target of the routes of its own application only
    by_target = {}
    for r in routes:
        by_target.setdefault(r["target"]["symbol"], set()).add(r["site"]["file"])
    assert by_target[C + "api/keys_controller.rb#API::KeysController#index"] == {"config/routes.rb"}
    assert by_target[REPORTS + C + "api/keys_controller.rb#Api::KeysController#index"] == {REPORTS + "config/routes.rb"}
    assert by_target[C + "inventory_controller.rb#InventoryController#show"] == {"config/routes.rb"}
    assert by_target[SUPPORT + "app/controllers/support/inventory_controller.rb#Support::InventoryController#show"] == \
        {SUPPORT + "config/routes.rb"}


def test_an_inflection_rule_anchored_with_string_anchors_is_applied(routes):
    r"""`inflect.plural /\A(medi)um\z/i, '\1a'` and `resource :medium`: the rule was refused (the anchors were
    outside the translated subset), which switched pluralisation off for the application, and the singular
    resource registered nothing at all."""
    assert _at(routes, "OTHER_APP_PLURAL") == [
        ("GET", "media#show", REPORTS + C + "media_controller.rb#MediaController#show")]
