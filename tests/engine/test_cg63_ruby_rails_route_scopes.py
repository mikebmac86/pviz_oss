# SPDX-License-Identifier: AGPL-3.0-only
"""Rails routes mapped to controller actions (analyzer/ruby/ruby_ancestry.py `ruby_rails_hook_metadata`,
`_route_targets`, `_expand_app_routes`, `_in_ctx`, `_mounted_engines`, `_merged_inflection`; records built by
analyzer/framework/rails_adapter.py).

One inline Rails application with a mounted engine, analyzed once. Each route under test has a `# MARKER`
comment on its line in a routes file; the tests read the ROUTE_HANDLER registrations whose site is that line.

Covered: `namespace` and `scope module:` prefixes, `controller :name do` blocks (symbol and string paths),
`resources` with `member` / `collection` routes, several names, `controller:`, `module:`, `except:`; a
singular `resource`; the `get "photos/search"` shorthand; `get "/path" => "c#a"`; `controller:` + `action:`
options; `match .. via:`; route `concern`s used by `concerns:` and by `concerns` inside a block; `draw(:name)`
files, also inside a namespace; an action inherited from a base controller or defined in an included module;
the routes of mounted engines, with `isolate_namespace` (controllers in the engine's module) and without.

Not routes: a private controller method, an action removed by `only:` / `except:`, a controller that does
not exist, a `match` without `via:`, a concern or a drawn file nobody uses, the routes of an engine that is
never mounted, and a same-named action of the controller outside the namespace.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

C = "app/controllers/"
BLOG = "engines/blog/"
DOCS = "engines/docs/"
FORUM = "engines/forum/"


def _controller(name, actions, parent="ApplicationController", private=()):
    """Source of a controller class (inside its modules) with empty public `actions` and `private` methods."""
    *modules, cls = name.split("::")
    pad = "  " * len(modules)
    body = [f"{pad}  def {a}\n{pad}  end\n" for a in actions]
    if private:
        body.append(f"{pad}  private\n")
        body.extend(f"{pad}  def {a}\n{pad}  end\n" for a in private)
    text = "".join(f"{'  ' * i}module {m}\n" for i, m in enumerate(modules))
    text += f"{pad}class {cls} < {parent}\n" + "\n".join(body) + f"{pad}end\n"
    return text + "".join(f"{'  ' * i}end\n" for i in reversed(range(len(modules))))


FILES = {
    "Gemfile": 'source "https://rubygems.org"\n\ngem "rails", "~> 7.1"\ngem "blog", path: "engines/blog"\n',
    "config/application.rb": """\
require "rails/all"

module Storefront
  class Application < Rails::Application
  end
end
""",
    "config/routes.rb": """\
Rails.application.routes.draw do
  root "dashboard#show" # ROOT

  namespace :admin do
    resources :users, only: [:index, :show, :destroy] do # ADMIN_USERS
      member do
        post :suspend # ADMIN_MEMBER
      end
      collection do
        get :export # ADMIN_COLLECTION
      end
    end
    get "reports/daily" # ADMIN_SHORTHAND
    get "/audit", to: "audits#index" # ADMIN_TO
  end

  scope module: "billing" do
    resources :invoices, only: [:show] # SCOPE_MODULE
  end

  controller :pages do
    get :about # CONTROLLER_SYMBOL
    get "contact" # CONTROLLER_STRING
    get "/imprint", action: :imprint # CONTROLLER_ACTION_OPTION
    get "/secret", action: :render_page # CONTROLLER_PRIVATE
  end

  resource :session, only: [:new, :create, :destroy] # SINGULAR
  resources :articles, :comments, only: :index # TWO_NAMES
  resources :photos, controller: "images", except: [:new, :edit, :destroy] # CONTROLLER_OPTION
  resources :refunds, module: "billing", only: [:create] # MODULE_OPTION

  get "photos/search" # SHORTHAND
  post "/webhooks/stripe" => "webhooks#stripe" # HASH_ROCKET
  get "/status", controller: "health", action: "show" # CONTROLLER_ACTION
  match "/search", to: "search#run", via: [:get, :post] # MATCH_VIA
  match "/search/advanced", to: "search#advanced" # MATCH_WITHOUT_VIA
  get "/legacy", to: "legacy#index" # NO_SUCH_CONTROLLER

  concern :reviewable do
    resources :reviews, only: [:create] # CONCERN_RESOURCES
  end
  concern :archivable do
    member do
      post :archive # CONCERN_MEMBER
    end
  end
  concern :exportable do
    collection do
      get :spreadsheet # CONCERN_UNUSED
    end
  end
  resources :products, only: [:show], concerns: [:reviewable, :archivable] # CONCERNS_OPTION
  resources :bundles, only: [:index] do # CONCERNS_BLOCK_OWNER
    concerns :archivable
  end

  draw(:partners)
  namespace :api do
    draw(:v1)
  end

  mount Blog::Engine, at: "/blog" # MOUNT
  mount Docs::Engine => "/docs" # MOUNT_HASH
end
""",
    "config/routes/partners.rb": """\
get "/partners", to: "partners#index" # DRAWN
resources :partners, only: [:show] # DRAWN_RESOURCES
""",
    "config/routes/v1.rb": """\
resources :widgets, only: [:index] # DRAWN_IN_NAMESPACE
""",
    "config/routes/retired.rb": """\
get "/retired", to: "partners#retired" # NEVER_DRAWN
""",
    C + "application_controller.rb": "class ApplicationController < ActionController::Base\nend\n",
    C + "dashboard_controller.rb": _controller("DashboardController", ["show"]),
    C + "concerns/csv_export.rb": """\
module CsvExport
  def export
    send_data(rows.to_csv)
  end
end
""",
    C + "admin/base_controller.rb": _controller("Admin::BaseController", ["show", "destroy"]),
    C + "admin/users_controller.rb": """\
module Admin
  # `show` and `destroy` are inherited from Admin::BaseController, `export` comes from CsvExport.
  class UsersController < BaseController
    include CsvExport

    def index
    end

    def suspend
    end
  end
end
""",
    C + "admin/reports_controller.rb": _controller("Admin::ReportsController", ["daily"], "BaseController"),
    C + "admin/audits_controller.rb": _controller("Admin::AuditsController", ["index"], "BaseController"),
    # outside the namespace: never the target of an `admin` route, and it has no route of its own
    C + "users_controller.rb": _controller("UsersController", ["index", "show", "destroy", "suspend", "export"]),
    C + "reports_controller.rb": _controller("ReportsController", ["daily"]),
    C + "billing/invoices_controller.rb": _controller("Billing::InvoicesController", ["show", "index"]),
    C + "billing/refunds_controller.rb": _controller("Billing::RefundsController", ["create"]),
    C + "pages_controller.rb": _controller("PagesController", ["about", "contact", "imprint"], private=["render_page"]),
    C + "sessions_controller.rb": _controller("SessionsController", ["new", "create", "destroy", "show"]),
    C + "articles_controller.rb": _controller("ArticlesController", ["index", "show"]),
    C + "comments_controller.rb": _controller("CommentsController", ["index"]),
    C + "images_controller.rb": _controller("ImagesController", ["index", "show", "create", "update", "destroy"]),
    C + "photos_controller.rb": _controller("PhotosController", ["search", "index"]),
    C + "webhooks_controller.rb": _controller("WebhooksController", ["stripe"]),
    C + "health_controller.rb": _controller("HealthController", ["show"]),
    C + "search_controller.rb": _controller("SearchController", ["run", "advanced"]),
    C + "reviews_controller.rb": _controller("ReviewsController", ["create"]),
    C + "products_controller.rb": _controller("ProductsController", ["show", "archive", "spreadsheet"]),
    C + "bundles_controller.rb": _controller("BundlesController", ["index", "archive", "spreadsheet"]),
    C + "partners_controller.rb": _controller("PartnersController", ["index", "show", "retired"]),
    C + "api/widgets_controller.rb": _controller("Api::WidgetsController", ["index"]),
    C + "widgets_controller.rb": _controller("WidgetsController", ["index"]),
    # the host application's own posts controller: no route names it
    C + "posts_controller.rb": _controller("PostsController", ["index", "show"]),
    # --- a mounted engine with an isolated namespace
    BLOG + "lib/blog/engine.rb": """\
module Blog
  class Engine < ::Rails::Engine
    isolate_namespace Blog
  end
end
""",
    BLOG + "config/routes.rb": """\
Blog::Engine.routes.draw do
  root "posts#index" # ENGINE_ROOT
  resources :posts, only: [:index, :show] # ENGINE_RESOURCES
  namespace :admin do
    resources :posts, only: [:destroy] # ENGINE_NAMESPACE
  end
end
""",
    BLOG + "app/controllers/blog/application_controller.rb":
        "module Blog\n  class ApplicationController < ActionController::Base\n  end\nend\n",
    BLOG + "app/controllers/blog/posts_controller.rb": _controller("Blog::PostsController", ["index", "show"]),
    BLOG + "app/controllers/blog/admin/posts_controller.rb":
        _controller("Blog::Admin::PostsController", ["destroy"], "Blog::ApplicationController"),
    # --- a mounted engine without `isolate_namespace`: its controllers are top-level
    DOCS + "lib/docs/engine.rb": """\
module Docs
  class Engine < ::Rails::Engine
  end
end
""",
    DOCS + "config/routes.rb": """\
Docs::Engine.routes.draw do
  get "/guide", to: "guides#show" # ENGINE_NOT_ISOLATED
end
""",
    DOCS + "app/controllers/guides_controller.rb": _controller("GuidesController", ["show"], "ActionController::Base"),
    # --- an engine the application never mounts
    FORUM + "lib/forum/engine.rb": """\
module Forum
  class Engine < ::Rails::Engine
    isolate_namespace Forum
  end
end
""",
    FORUM + "config/routes.rb": """\
Forum::Engine.routes.draw do
  resources :topics, only: [:index] # ENGINE_NOT_MOUNTED
end
""",
    FORUM + "app/controllers/forum/topics_controller.rb":
        _controller("Forum::TopicsController", ["index"], "ActionController::Base"),
}


def _marker(marker):
    hits = [(path, i) for path, text in FILES.items() for i, line in enumerate(text.split("\n"), 1)
            if line.endswith("# " + marker)]
    assert len(hits) == 1, (marker, hits)
    return hits[0]


@pytest.fixture(scope="module")
def routes(tmp_path_factory):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "storefront"
    for rel, text in FILES.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id="cg63-ruby-rails-route-scopes")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    population = bundle["framework"]["population"]
    assert [d for d in population["diagnostics"] if d["framework"] == "rails"] == []
    regs = [r for r in population["registrations"] if r["kind"] == "ROUTE_HANDLER"]
    for r in regs:
        assert (r["framework"], r["status"], r["target"]["status"]) == ("rails", "EXACT", "EXACT"), r
    return regs


def _at(routes, marker):
    """(HTTP method, controller#action, target symbol) of every route registered on the marker's line."""
    path, line = _marker(marker)
    return sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["controller_action"],
                   r["target"]["symbol"]) for r in routes if (r["site"]["file"], r["site"]["line"]) == (path, line))


ADMIN = C + "admin/"
IMAGES = C + "images_controller.rb#ImagesController#"
SESSIONS = C + "sessions_controller.rb#SessionsController#"
BLOG_POSTS = BLOG + "app/controllers/blog/posts_controller.rb#Blog::PostsController#"

EXPECTED = {
    "ROOT": [("GET", "dashboard#show", C + "dashboard_controller.rb#DashboardController#show")],
    # `namespace :admin`: Admin::UsersController, never the top-level UsersController. `show` and `destroy`
    # are inherited from Admin::BaseController
    "ADMIN_USERS": [
        ("DELETE", "admin/users#destroy", ADMIN + "base_controller.rb#Admin::BaseController#destroy"),
        ("GET", "admin/users#index", ADMIN + "users_controller.rb#Admin::UsersController#index"),
        ("GET", "admin/users#show", ADMIN + "base_controller.rb#Admin::BaseController#show"),
    ],
    "ADMIN_MEMBER": [("POST", "admin/users#suspend", ADMIN + "users_controller.rb#Admin::UsersController#suspend")],
    # the action is a method of a module the controller includes
    "ADMIN_COLLECTION": [("GET", "admin/users#export", C + "concerns/csv_export.rb#CsvExport#export")],
    "ADMIN_SHORTHAND": [("GET", "admin/reports#daily", ADMIN + "reports_controller.rb#Admin::ReportsController#daily")],
    "ADMIN_TO": [("GET", "admin/audits#index", ADMIN + "audits_controller.rb#Admin::AuditsController#index")],
    "SCOPE_MODULE": [("GET", "billing/invoices#show",
                      C + "billing/invoices_controller.rb#Billing::InvoicesController#show")],
    "MODULE_OPTION": [("POST", "billing/refunds#create",
                       C + "billing/refunds_controller.rb#Billing::RefundsController#create")],
    "CONTROLLER_SYMBOL": [("GET", "pages#about", C + "pages_controller.rb#PagesController#about")],
    "CONTROLLER_STRING": [("GET", "pages#contact", C + "pages_controller.rb#PagesController#contact")],
    "CONTROLLER_ACTION_OPTION": [("GET", "pages#imprint", C + "pages_controller.rb#PagesController#imprint")],
    # singular resource: plural controller, no `show` (`only:`)
    "SINGULAR": [("DELETE", "sessions#destroy", SESSIONS + "destroy"), ("GET", "sessions#new", SESSIONS + "new"),
                 ("POST", "sessions#create", SESSIONS + "create")],
    "TWO_NAMES": [("GET", "articles#index", C + "articles_controller.rb#ArticlesController#index"),
                  ("GET", "comments#index", C + "comments_controller.rb#CommentsController#index")],
    # `controller: "images"`, `except: [:new, :edit, :destroy]`
    "CONTROLLER_OPTION": [("GET", "images#index", IMAGES + "index"), ("GET", "images#show", IMAGES + "show"),
                          ("PATCH", "images#update", IMAGES + "update"), ("POST", "images#create", IMAGES + "create"),
                          ("PUT", "images#update", IMAGES + "update")],
    "SHORTHAND": [("GET", "photos#search", C + "photos_controller.rb#PhotosController#search")],
    "HASH_ROCKET": [("POST", "webhooks#stripe", C + "webhooks_controller.rb#WebhooksController#stripe")],
    "CONTROLLER_ACTION": [("GET", "health#show", C + "health_controller.rb#HealthController#show")],
    "MATCH_VIA": [("GET", "search#run", C + "search_controller.rb#SearchController#run"),
                  ("POST", "search#run", C + "search_controller.rb#SearchController#run")],
    # a concern's routes belong to the resources that use it
    "CONCERN_RESOURCES": [("POST", "reviews#create", C + "reviews_controller.rb#ReviewsController#create")],
    "CONCERN_MEMBER": [("POST", "bundles#archive", C + "bundles_controller.rb#BundlesController#archive"),
                       ("POST", "products#archive", C + "products_controller.rb#ProductsController#archive")],
    "CONCERNS_OPTION": [("GET", "products#show", C + "products_controller.rb#ProductsController#show")],
    "CONCERNS_BLOCK_OWNER": [("GET", "bundles#index", C + "bundles_controller.rb#BundlesController#index")],
    # `draw(:partners)` at the top level, `draw(:v1)` inside `namespace :api`
    "DRAWN": [("GET", "partners#index", C + "partners_controller.rb#PartnersController#index")],
    "DRAWN_RESOURCES": [("GET", "partners#show", C + "partners_controller.rb#PartnersController#show")],
    "DRAWN_IN_NAMESPACE": [("GET", "api/widgets#index", C + "api/widgets_controller.rb#Api::WidgetsController#index")],
    # Blog::Engine isolates the namespace Blog: Blog::PostsController, never the application's PostsController
    "ENGINE_ROOT": [("GET", "blog/posts#index", BLOG_POSTS + "index")],
    "ENGINE_RESOURCES": [("GET", "blog/posts#index", BLOG_POSTS + "index"), ("GET", "blog/posts#show", BLOG_POSTS + "show")],
    "ENGINE_NAMESPACE": [("DELETE", "blog/admin/posts#destroy",
                          BLOG + "app/controllers/blog/admin/posts_controller.rb#Blog::Admin::PostsController#destroy")],
    # Docs::Engine does not isolate a namespace
    "ENGINE_NOT_ISOLATED": [("GET", "guides#show", DOCS + "app/controllers/guides_controller.rb#GuidesController#show")],
    # --- no route
    "CONTROLLER_PRIVATE": [],       # a private method is no action
    "MATCH_WITHOUT_VIA": [],        # Rails rejects `match` without `via:`
    "NO_SUCH_CONTROLLER": [],       # LegacyController is not repository code
    "CONCERN_UNUSED": [],           # no resource uses `concern :exportable`
    "MOUNT": [],                    # the mount itself is no controller action
    "MOUNT_HASH": [],
    "ENGINE_NOT_MOUNTED": [],       # Forum::Engine is never mounted
}


@pytest.mark.parametrize("marker", sorted(EXPECTED))
def test_route_reaches_the_controller_action(routes, marker):
    assert _at(routes, marker) == EXPECTED[marker]


def test_every_registered_route_is_expected(routes):
    sites = {_marker(m) for m in EXPECTED}
    assert sorted({(r["site"]["file"], r["site"]["line"]) for r in routes} - sites) == []
    # config/routes/retired.rb is drawn by nobody
    assert [r for r in routes if r["site"]["file"] == "config/routes/retired.rb"] == []


def test_unscoped_literal_routes_have_their_exact_path(routes):
    def paths(marker):
        path, line = _marker(marker)
        return sorted((a["method"], a["path"], a["path_status"], a["join"]) for a in (
            r["attributes"]["route"] for r in routes if (r["site"]["file"], r["site"]["line"]) == (path, line)))

    assert paths("ROOT") == [("GET", "/", "EXACT", "http:GET:/")]
    assert paths("SHORTHAND") == [("GET", "/photos/search", "EXACT", "http:GET:/photos/search")]
    assert paths("CONTROLLER_ACTION") == [("GET", "/status", "EXACT", "http:GET:/status")]
    assert paths("MATCH_VIA") == [("GET", "/search", "EXACT", "http:GET:/search"),
                                  ("POST", "/search", "EXACT", "http:POST:/search")]
    assert paths("SINGULAR") == [("DELETE", "/session", "EXACT", "http:DELETE:/session"),
                                 ("GET", "/session/new", "EXACT", "http:GET:/session/new"),
                                 ("POST", "/session", "EXACT", "http:POST:/session")]
    # the path keeps the resource name, the controller is the `controller:` option
    assert paths("CONTROLLER_OPTION") == [
        ("GET", "/photos", "EXACT", "http:GET:/photos"), ("GET", "/photos/:id", "EXACT", "http:GET:/photos/:id"),
        ("PATCH", "/photos/:id", "EXACT", "http:PATCH:/photos/:id"), ("POST", "/photos", "EXACT", "http:POST:/photos"),
        ("PUT", "/photos/:id", "EXACT", "http:PUT:/photos/:id")]
    # a file drawn at the top level of the routes (`draw(:partners)` outside every scope) keeps its own paths:
    # they were PARTIAL `{?}/partners`, as if every drawn file sat below a prefix
    assert paths("DRAWN") == [("GET", "/partners", "EXACT", "http:GET:/partners")]
    assert paths("DRAWN_RESOURCES") == [("GET", "/partners/:id", "EXACT", "http:GET:/partners/:id")]


def test_a_route_below_a_prefix_never_claims_an_exact_path(routes):
    # the URL prefix of a namespace, a nested resource or an engine mount is not part of the recorded path
    for marker in ("ADMIN_USERS", "ADMIN_MEMBER", "ADMIN_TO", "CONCERN_MEMBER", "DRAWN_IN_NAMESPACE", "ENGINE_ROOT",
                   "ENGINE_RESOURCES", "ENGINE_NOT_ISOLATED"):
        path, line = _marker(marker)
        attrs = [r["attributes"]["route"] for r in routes if (r["site"]["file"], r["site"]["line"]) == (path, line)]
        assert attrs and all(a["path_status"] == "PARTIAL" and a["join"].split(":")[2].startswith("~") for a in attrs), attrs


def test_engine_routes_name_their_engine(routes):
    engines = {r["site"]["file"]: r["attributes"]["route"].get("engine") for r in routes}
    assert engines[BLOG + "config/routes.rb"] == "Blog::Engine"
    assert engines[DOCS + "config/routes.rb"] == "Docs::Engine"
    assert engines["config/routes.rb"] is None and FORUM + "config/routes.rb" not in engines


@pytest.mark.parametrize("symbol", [
    # same-named actions of the controllers outside the namespace / engine
    C + "users_controller.rb#UsersController#index",
    C + "users_controller.rb#UsersController#suspend",
    C + "users_controller.rb#UsersController#export",
    C + "reports_controller.rb#ReportsController#daily",
    C + "widgets_controller.rb#WidgetsController#index",
    C + "posts_controller.rb#PostsController#index",
    # actions removed by `only:` / `except:`
    C + "billing/invoices_controller.rb#Billing::InvoicesController#index",
    SESSIONS + "show",
    C + "articles_controller.rb#ArticlesController#show",
    IMAGES + "destroy",
    # the resource is named `photos`, its controller is `images`
    C + "photos_controller.rb#PhotosController#index",
    C + "pages_controller.rb#PagesController#render_page",
    C + "search_controller.rb#SearchController#advanced",
    C + "products_controller.rb#ProductsController#spreadsheet",
    C + "bundles_controller.rb#BundlesController#spreadsheet",
    C + "partners_controller.rb#PartnersController#retired",
    FORUM + "app/controllers/forum/topics_controller.rb#Forum::TopicsController#index",
])
def test_lookalike_actions_have_no_route(routes, symbol):
    assert any(text.count("def " + symbol.rsplit("#", 1)[1] + "\n") for text in FILES.values())
    assert [r["site"] for r in routes if r["target"]["symbol"] == symbol] == []


def test_a_hash_rocket_route_has_its_own_path(routes):
    """`post "/webhooks/stripe" => "webhooks#stripe"`: the path is the hash's key. The extractor read the path
    from a first STRING argument only, so this route was recorded at "/" (exact), joining a POST of the root."""
    path, line = _marker("HASH_ROCKET")
    route = [r["attributes"]["route"] for r in routes if (r["site"]["file"], r["site"]["line"]) == (path, line)]
    assert [(r["method"], r["path"], r["path_status"], r["join"]) for r in route] == [
        ("POST", "/webhooks/stripe", "EXACT", "http:POST:/webhooks/stripe")]
