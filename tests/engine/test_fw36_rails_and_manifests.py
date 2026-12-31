# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: the Rails reference adapter (analyzer/framework/rails_adapter.py), the manifest readers
and framework detection (analyzer/framework/manifests.py, detection.py, catalog.py) and the support contract
check (analyzer/framework/support_contract.py).

Rails. One inline Rails application, analyzed once: `config/routes.rb` verbs, `root`, `match .. via:`,
`resources` / `resource` (member and collection paths, `only:`), a route inside `namespace` (prefix not
composed: PARTIAL), controller and model callbacks with their phase. A second directory with its own Gemfile
that does not declare Rails holds the same DSL: nothing is registered there, each site is a
`registrar_unproven` row.

Manifests. Every reader on an inline manifest: go.mod (block / single-line requires, comments), package.json
(dependency tables, workspaces, main / bin), Cargo.toml (renamed, target and workspace dependencies, targets),
pom.xml (dependencies, parent, plugins, property versions, modules), Gradle Groovy / Kotlin (coordinates,
plugin ids, settings includes, comments), Gemfile, requirements.txt, pyproject.toml; the index (pruned
directories, nearest scope, workspace-root visibility) and detection statuses (manifest + import EXACT, one of
the two AMBIGUOUS, a look-alike package name never).

Support contract. The shipped contract has no claim without evidence; a claim above its evidence, an unknown
level, a duplicate key and bad pointers are reported.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
C = "app/controllers/"

RAILS = {
    "Gemfile": "source \"https://rubygems.org\"\n\ngem \"rails\", \"~> 7.1\"\ngem \"pg\", \"1.5.4\"\n",
    "config/application.rb":
        "require \"rails/all\"\n\nmodule Blog\n  class Application < Rails::Application\n  end\nend\n",
    "config/routes.rb":
        "Rails.application.routes.draw do\n"
        "  root \"home#index\"\n"
        "  get \"/health\", to: \"health#show\"\n"
        "  post \"/sessions\", to: \"sessions#create\"\n"
        "  match \"/search\", to: \"search#run\", via: [:get, :post]\n"
        "  resources :posts, only: [:index, :show, :update]\n"
        "  resource :profile, only: [:show]\n"
        "  namespace :admin do\n"
        "    get \"/stats\", to: \"stats#index\"\n"
        "  end\n"
        "end\n",
    C + "application_controller.rb":
        "class ApplicationController < ActionController::Base\n"
        "  before_action :authenticate\n\n"
        "  private\n\n"
        "  def authenticate\n  end\nend\n",
    C + "home_controller.rb": "class HomeController < ApplicationController\n  def index\n  end\nend\n",
    C + "health_controller.rb": "class HealthController < ApplicationController\n  def show\n  end\nend\n",
    C + "sessions_controller.rb": "class SessionsController < ApplicationController\n  def create\n  end\nend\n",
    C + "search_controller.rb": "class SearchController < ApplicationController\n  def run\n  end\nend\n",
    C + "posts_controller.rb":
        "class PostsController < ApplicationController\n"
        "  before_action :load_post, only: [:show, :update]\n"
        "  after_action :track\n\n"
        "  def index\n  end\n\n"
        "  def show\n  end\n\n"
        "  def update\n  end\n\n"
        "  def destroy\n  end\n\n"
        "  private\n\n"
        "  def load_post\n  end\n\n"
        "  def track\n  end\n\n"
        "  def unused_helper\n  end\nend\n",
    C + "profiles_controller.rb": "class ProfilesController < ApplicationController\n  def show\n  end\nend\n",
    C + "admin/stats_controller.rb":
        "module Admin\n  class StatsController < ApplicationController\n    def index\n    end\n  end\nend\n",
    "app/models/application_record.rb":
        "class ApplicationRecord < ActiveRecord::Base\n  self.abstract_class = true\nend\n",
    "app/models/post.rb":
        "class Post < ApplicationRecord\n"
        "  before_save :normalize_title\n"
        "  validate :title_present\n\n"
        "  def normalize_title\n  end\n\n"
        "  def title_present\n  end\n\n"
        "  def plain\n  end\nend\n",
    # a directory with its own Gemfile that does not declare Rails
    "tools/Gemfile": "source \"https://rubygems.org\"\n\ngem \"rake\"\n",
    "tools/config/routes.rb":
        "Rails.application.routes.draw do\n  get \"/tool\", to: \"tool#run\"\nend\n",
    "tools/app/controllers/tool_controller.rb":
        "class ToolController\n  def run\n  end\nend\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw36")
    root = tmp / "repo"
    for rel, text in RAILS.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw36-rails")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    section = bundle["framework"]
    assert section["population"]["embedded"] is True and section["population"]["complete"] is True
    return section


def _regs(fw, kind):
    return [r for r in fw["population"]["registrations"] if r["kind"] == kind]


def test_rails_is_detected_only_where_the_gemfile_declares_it(fw):
    assert [(d["framework"], d["status"], d["scope"], d["language"]) for d in fw["population"]["detections"]] == \
        [("rails", "EXACT", ".", "ruby")]
    kinds = {e["kind"] for d in fw["population"]["detections"] for e in d["evidence"]}
    assert kinds == {"manifest", "import"}


def test_rails_routes(fw):
    routes = {}
    for r in _regs(fw, "ROUTE_HANDLER"):
        route = r["attributes"]["route"]
        assert (r["framework"], r["status"], r["mechanism"], r["language"]) == ("rails", "EXACT", "dsl_call", "ruby"), r
        assert r["site"]["file"] == "config/routes.rb" and r["site"]["caller_symbol"] == "config/routes.rb#<file>"
        key = (route["method"], route["path"])
        assert key not in routes, key
        routes[key] = (r["target"]["symbol"], route["path_status"], route["controller_action"])
    posts = C + "posts_controller.rb#PostsController#"
    assert routes == {
        ("GET", "/"): (C + "home_controller.rb#HomeController#index", "EXACT", "home#index"),
        ("GET", "/health"): (C + "health_controller.rb#HealthController#show", "EXACT", "health#show"),
        ("POST", "/sessions"): (C + "sessions_controller.rb#SessionsController#create", "EXACT", "sessions#create"),
        # `match .. via: [:get, :post]`: one route per verb
        ("GET", "/search"): (C + "search_controller.rb#SearchController#run", "EXACT", "search#run"),
        ("POST", "/search"): (C + "search_controller.rb#SearchController#run", "EXACT", "search#run"),
        # `resources :posts, only: [..]`: collection and member paths, PATCH and PUT for update
        ("GET", "/posts"): (posts + "index", "EXACT", "posts#index"),
        ("GET", "/posts/:id"): (posts + "show", "EXACT", "posts#show"),
        ("PATCH", "/posts/:id"): (posts + "update", "EXACT", "posts#update"),
        ("PUT", "/posts/:id"): (posts + "update", "EXACT", "posts#update"),
        # singular `resource :profile`: no id segment, plural controller
        ("GET", "/profile"): (C + "profiles_controller.rb#ProfilesController#show", "EXACT", "profiles#show"),
        # inside `namespace :admin`: the prefix is not composed, and the path says so
        ("GET", "{?}/stats"): (C + "admin/stats_controller.rb#Admin::StatsController#index", "PARTIAL",
                               "admin/stats#index"),
    }


def test_rails_route_details(fw):
    by = {(r["attributes"]["route"]["method"], r["attributes"]["route"]["path"]): r for r in _regs(fw, "ROUTE_HANDLER")}
    health = by[("GET", "/health")]
    assert health["site"]["registrar"] == "rails:routes.get" and health["provenance"]["rule"] == "rails.routes.route"
    assert health["attributes"]["route"]["join"] == "http:GET:/health"
    assert by[("GET", "/")]["site"]["registrar"] == "rails:routes.root"
    assert by[("GET", "/posts/:id")]["provenance"]["rule"] == "rails.routes.resource_route"
    # a partial path never joins as an exact key
    assert by[("GET", "{?}/stats")]["attributes"]["route"]["join"] == "http:GET:~/stats"
    # an action excluded by `only:` and a private helper are no routes
    targets = {r["target"]["symbol"] for r in _regs(fw, "ROUTE_HANDLER")}
    assert C + "posts_controller.rb#PostsController#destroy" not in targets
    assert C + "posts_controller.rb#PostsController#unused_helper" not in targets


def test_rails_callbacks(fw):
    hooks = {r["target"]["symbol"]: r for r in _regs(fw, "LIFECYCLE_HOOK")}
    posts = C + "posts_controller.rb#PostsController#"
    auth = C + "application_controller.rb#ApplicationController#authenticate"
    assert {k: (v["attributes"]["callback"]["verb"], v["attributes"]["callback"]["phase"]) for k, v in hooks.items()} == {
        auth: ("before_action", "before"),
        posts + "load_post": ("before_action", "before"),
        posts + "track": ("after_action", "after"),
        "app/models/post.rb#Post#normalize_title": ("before_save", "before"),
        "app/models/post.rb#Post#title_present": ("validate", "validation"),
    }
    for r in hooks.values():
        assert (r["framework"], r["status"], r["mechanism"]) == ("rails", "EXACT", "dsl_call"), r
        assert r["attributes"]["callback"]["role"] == "callback"
    # registered once on the base controller, received by every internal subclass
    inherited = hooks[auth]["attributes"]["callback"]
    assert inherited["registrar_class"] == "ApplicationController"
    assert inherited["receiver_classes"] == [
        "Admin::StatsController", "ApplicationController", "HealthController", "HomeController", "PostsController",
        "ProfilesController", "SearchController", "SessionsController"]
    assert hooks[auth]["site"]["file"] == C + "application_controller.rb"
    assert hooks[auth]["site"]["registrar"] == "rails:before_action"
    assert hooks[posts + "load_post"]["attributes"]["callback"]["receiver_classes"] == ["PostsController"]
    assert "app/models/post.rb#Post#plain" not in hooks


def test_rails_dsl_without_rails_is_unproven(fw):
    assert "tools/" not in json.dumps(fw["population"]["registrations"])
    rows = [d for d in fw["population"]["diagnostics"] if d["site"].get("file", "").startswith("tools/")]
    assert [(d["framework"], d["kind"], d["status"], d["reason"], d["raw"]) for d in rows] == \
        [("rails", "ROUTE_HANDLER", "UNRESOLVED", "registrar_unproven", "get -> tool#run")]
    assert rows[0]["site"]["file"] == "tools/config/routes.rb"
    assert fw["summary"]["registrar_unproven_total"] == 1


# ---------------------------------------------------------------------------------------------- manifest readers

@pytest.fixture(scope="module")
def manifests():
    from analyzer.framework import manifests as module
    return module


def _read(manifests, tmp_path, rel, text):
    path = tmp_path / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return manifests.read_manifest(path, rel)


def _deps(m):
    return {d.coordinate: (d.version, d.version_spec) for d in m.deps}


def test_go_mod(manifests, tmp_path):
    m = _read(manifests, tmp_path, "svc/go.mod",
              "module example.com/svc // the service\n\ngo 1.22\n\n"
              "require github.com/spf13/cobra v1.8.0\n\n"
              "require (\n"
              "\tgithub.com/gin-gonic/gin v1.9.1\n"
              "\tgorm.io/gorm v1.25.5 // indirect\n"
              "\t// github.com/commented/out v1.0.0\n"
              "\texample.com/pseudo v0.0.0-20240101000000-abcdef123456\n"
              ")\n\nreplace example.com/x => ../x\n")
    assert (m.ecosystem, m.file, m.scope, m.module) == ("go", "svc/go.mod", "svc", "example.com/svc")
    assert _deps(m) == {
        "github.com/spf13/cobra": ("1.8.0", "v1.8.0"), "github.com/gin-gonic/gin": ("1.9.1", "v1.9.1"),
        "gorm.io/gorm": ("1.25.5", "v1.25.5"),
        "example.com/pseudo": ("0.0.0-20240101000000-abcdef123456", "v0.0.0-20240101000000-abcdef123456")}


def test_vendor_modules(manifests, tmp_path):
    path = tmp_path / "modules.txt"
    path.write_text("# github.com/gin-gonic/gin v1.9.1\n## explicit; go 1.20\ngithub.com/gin-gonic/gin\n"
                    "# gorm.io/gorm v1.25.5\n## explicit\n# github.com/gin-gonic/gin v1.9.1\n# explicit\n")
    assert manifests.read_vendor_modules(path) == ["github.com/gin-gonic/gin", "gorm.io/gorm"]


def test_package_json(manifests, tmp_path):
    m = _read(manifests, tmp_path, "package.json", json.dumps({
        "name": "@acme/web", "main": "dist/index.js", "bin": "bin/cli.js",
        "dependencies": {"express": "4.18.2", "react": "^18.2.0"},
        "devDependencies": {"vite": "~5.0.0"}, "peerDependencies": {"react-dom": ">=18"},
        "optionalDependencies": {"fsevents": "*"}, "scripts": {"next": "not a dependency"},
        "workspaces": {"packages": ["packages/*", "apps/web"]}}))
    assert (m.ecosystem, m.scope) == ("npm", ".")
    assert _deps(m) == {"express": ("4.18.2", "4.18.2"), "react": (None, "^18.2.0"), "vite": (None, "~5.0.0"),
                        "react-dom": (None, ">=18"), "fsevents": (None, "*")}
    assert m.workspace_root is True and m.workspace_members == ["apps/web", "packages/*"]
    assert m.entries == {"main": "dist/index.js", "bin": {"web": "bin/cli.js"}}
    named = _read(manifests, tmp_path, "tool/package.json", json.dumps({"bin": {"b": "b.js", "a": "a.js"}}))
    assert named.entries == {"bin": {"a": "a.js", "b": "b.js"}} and named.workspace_root is False
    # not JSON / not an object: an empty manifest, never an error
    assert _read(manifests, tmp_path, "bad/package.json", "{ nope").deps == []
    assert _read(manifests, tmp_path, "list/package.json", "[1]").deps == []


def test_cargo_toml(manifests, tmp_path):
    m = _read(manifests, tmp_path, "crates/api/Cargo.toml",
              "[package]\nname = \"api\"\nautobins = false\n\n"
              "[lib]\npath = \"src/api.rs\"\n\n"
              "[[bin]]\nname = \"server\"\n\n[[bin]]\nname = \"tool\"\npath = \"tools/tool.rs\"\n\n"
              "[dependencies]\naxum = \"0.7\"\ntokio = { version = \"=1.35.1\", features = [\"full\"] }\n"
              "web = { package = \"actix-web\", version = \"4\" }\nlocal = { path = \"../local\" }\n\n"
              "[dev-dependencies]\nrstest = \"0.18\"\n\n"
              "[build-dependencies]\ntonic-build = \"0.10\"\n\n"
              "[target.'cfg(unix)'.dependencies]\nnix = \"0.27\"\n")
    assert _deps(m) == {"axum": (None, "0.7"), "tokio": ("1.35.1", "=1.35.1"), "actix-web": (None, "4"),
                        "local": (None, None), "rstest": (None, "0.18"), "tonic-build": (None, "0.10"),
                        "nix": (None, "0.27")}
    assert m.entries == {"package": "api", "bins": ["src/bin/server.rs", "tools/tool.rs"], "autobins": False,
                         "lib": "src/api.rs"}
    assert m.workspace_root is False
    ws = _read(manifests, tmp_path, "Cargo.toml",
               "[workspace]\nmembers = [\"crates/b\", \"crates/a\"]\n\n[workspace.dependencies]\nserde = \"1\"\n")
    assert ws.workspace_root is True and ws.workspace_members == ["crates/a", "crates/b"]
    assert _deps(ws) == {"serde": (None, "1")} and ws.entries == {}
    assert _read(manifests, tmp_path, "broken/Cargo.toml", "[package\nname=").deps == []


def test_pom_xml(manifests, tmp_path):
    m = _read(manifests, tmp_path, "pom.xml",
              "<?xml version=\"1.0\"?>\n<project xmlns=\"http://maven.apache.org/POM/4.0.0\">\n"
              "  <parent>\n    <groupId>org.springframework.boot</groupId>\n"
              "    <artifactId>spring-boot-starter-parent</artifactId>\n    <version>3.2.0</version>\n  </parent>\n"
              "  <modules>\n    <module>api</module>\n  </modules>\n"
              "  <dependencyManagement>\n    <dependencies>\n      <dependency>\n        <groupId>io.vertx</groupId>\n"
              "        <artifactId>vertx-stack-depchain</artifactId>\n        <version>${vertx.version}</version>\n"
              "      </dependency>\n    </dependencies>\n  </dependencyManagement>\n"
              "  <dependencies>\n    <dependency>\n      <groupId>org.springframework.boot</groupId>\n"
              "      <artifactId>spring-boot-starter-web</artifactId>\n    </dependency>\n"
              "    <dependency>\n      <artifactId>no-group</artifactId>\n    </dependency>\n  </dependencies>\n"
              "  <build>\n    <plugins>\n      <plugin>\n        <artifactId>maven-compiler-plugin</artifactId>\n"
              "        <version>3.11.0</version>\n      </plugin>\n    </plugins>\n  </build>\n</project>\n")
    assert (m.ecosystem, m.scope, m.workspace_root) == ("maven", ".", True)
    assert _deps(m) == {
        "org.springframework.boot:spring-boot-starter-parent": ("3.2.0", "3.2.0"),
        # a property placeholder is a spec, never a version
        "io.vertx:vertx-stack-depchain": (None, "${vertx.version}"),
        "org.springframework.boot:spring-boot-starter-web": (None, None),
        # a plugin without a group is a Maven core plugin; a dependency without one is not readable
        "org.apache.maven.plugins:maven-compiler-plugin": ("3.11.0", "3.11.0")}
    leaf = _read(manifests, tmp_path, "api/pom.xml", "<project><dependencies/></project>")
    assert leaf.workspace_root is False and leaf.deps == [] and leaf.scope == "api"
    assert _read(manifests, tmp_path, "bad/pom.xml", "<project>").deps == []


def test_gradle_build_files(manifests, tmp_path):
    groovy = _read(manifests, tmp_path, "app/build.gradle",
                   "plugins {\n    id 'java'\n    id 'org.springframework.boot' version '3.2.0'\n}\n"
                   "apply plugin: 'io.quarkus'\n\n"
                   "dependencies {\n"
                   "    implementation 'io.ktor:ktor-server-core:2.3.7'\n"
                   "    implementation \"org.hibernate.orm:hibernate-core:$hibernateVersion\"\n"
                   "    implementation platform('org.junit:junit-bom:5.10.0')\n"
                   "    testImplementation 'org.junit.jupiter:junit-jupiter'\n"
                   "    // implementation 'io.vertx:vertx-core:4.5.0'\n"
                   "    /* runtimeOnly 'io.micronaut:micronaut-http:4.0.0' */\n"
                   "    implementation project(':core')\n"
                   "}\n")
    assert (groovy.ecosystem, groovy.scope, groovy.workspace_root) == ("maven", "app", False)
    assert _deps(groovy) == {
        "io.ktor:ktor-server-core": ("2.3.7", "2.3.7"), "org.hibernate.orm:hibernate-core": (None, "$hibernateVersion"),
        "org.junit:junit-bom": ("5.10.0", "5.10.0"), "org.junit.jupiter:junit-jupiter": (None, None),
        "plugin:java": (None, None), "plugin:org.springframework.boot": (None, None), "plugin:io.quarkus": (None, None)}
    kts = _read(manifests, tmp_path, "lib/build.gradle.kts",
                "plugins {\n    kotlin(\"jvm\") version \"1.9.22\"\n    id(\"io.ktor.plugin\") version \"2.3.7\"\n}\n\n"
                "dependencies {\n    implementation(\"io.ktor:ktor-server-netty:2.3.7\")\n"
                "    kapt(\"com.google.dagger:hilt-compiler:2.50\")\n}\n")
    assert _deps(kts) == {"io.ktor:ktor-server-netty": ("2.3.7", "2.3.7"),
                          "com.google.dagger:hilt-compiler": ("2.50", "2.50"),
                          "plugin:io.ktor.plugin": (None, None), "plugin:org.jetbrains.kotlin.jvm": (None, None)}


def test_gradle_settings(manifests, tmp_path):
    m = _read(manifests, tmp_path, "settings.gradle",
              "rootProject.name = 'shop'\ninclude ':app', ':libs:core'\ninclude 'tools'\n// include ':ignored'\n")
    assert m.workspace_root is True and m.workspace_members == ["app", "libs/core", "tools"]
    kts = _read(manifests, tmp_path, "k/settings.gradle.kts", "include(\":web\")\n")
    assert kts.workspace_root is True and kts.workspace_members == ["web"]


def test_gemfile(manifests, tmp_path):
    m = _read(manifests, tmp_path, "Gemfile",
              "source \"https://rubygems.org\"\n\ngem \"rails\", \"~> 7.1\"\ngem 'pg', '1.5.4'\n"
              "# gem \"sinatra\"\ngem \"puma\" # server\ngroup :test do\n  gem \"rspec-rails\", \"6.1.0\", require: false\nend\n")
    assert (m.ecosystem, m.scope) == ("gem", ".")
    assert _deps(m) == {"rails": (None, "~> 7.1"), "pg": ("1.5.4", "1.5.4"), "puma": (None, None),
                        "rspec-rails": ("6.1.0", "6.1.0")}


def test_python_requirements_and_pyproject(manifests, tmp_path):
    req = _read(manifests, tmp_path, "requirements-dev.txt",
                "# tools\nFlask==3.0.3\nfastapi>=0.110 ; python_version > '3.8'\nuvicorn[standard]==0.29.0\n"
                "Typing_Extensions\n-r base.txt\n-e .\ngit+https://example.com/x.git\n\n")
    assert (req.ecosystem, req.scope) == ("pypi", ".")
    assert _deps(req) == {"flask": ("3.0.3", "==3.0.3"), "fastapi": (None, ">=0.110"),
                          "uvicorn": ("0.29.0", "==0.29.0"), "typing-extensions": (None, None)}
    assert manifests.read_manifest(tmp_path / "requirements-dev.txt", "notes.txt") is None
    py = _read(manifests, tmp_path, "svc/pyproject.toml",
               "[project]\nname = \"svc\"\ndependencies = [\"django>=5.0\", \"celery==5.3.6\"]\n\n"
               "[project.optional-dependencies]\ntest = [\"pytest\"]\n\n"
               "[tool.poetry.dependencies]\npython = \"^3.11\"\nStarlette = \"^0.37\"\n"
               "httpx = { version = \"0.27\" }\n")
    assert _deps(py) == {"django": (None, ">=5.0"), "celery": ("5.3.6", "==5.3.6"), "pytest": (None, None),
                         "starlette": (None, "^0.37"), "httpx": (None, None)}
    assert py.scope == "svc"


def test_path_helpers(manifests):
    assert manifests.scope_of_file("go.mod") == "." and manifests.scope_of_file("a/b/pom.xml") == "a/b"
    assert manifests.is_vendored("vendor/github.com/x/y.go") is True
    assert manifests.is_vendored("web/node_modules/react/index.js") is True
    assert manifests.is_vendored("src/vendor.go") is False and manifests.is_vendored("src/vendors/x.go") is False


@pytest.fixture(scope="module")
def tree(tmp_path_factory):
    root = tmp_path_factory.mktemp("manifest-tree")
    files = {
        "package.json": json.dumps({"workspaces": ["packages/*"], "devDependencies": {"vite": "5.0.0"}}),
        "packages/ui/package.json": json.dumps({"dependencies": {"react": "18.2.0", "@acme/not-express": "1.0.0"}}),
        "packages/ui/src/App.jsx": "import React from 'react'\nimport x from '@acme/not-express'\n",
        "packages/api/package.json": json.dumps({"dependencies": {"express": "4.18.2", "fastify": "4.0.0"}}),
        "packages/api/src/server.js": "const express = require('express')\nconst koa = require('koa')\n",
        "packages/api/node_modules/hono/package.json": json.dumps({"dependencies": {"hono": "4.0.0"}}),
        "packages/api/node_modules/hono/index.js": "import { Hono } from 'hono'\n",
        "standalone/package.json": json.dumps({"dependencies": {}}),
        "standalone/index.js": "console.log(1)\n",
        "build/package.json": json.dumps({"dependencies": {"next": "14.0.0"}}),
        ".cache/package.json": json.dumps({"dependencies": {"next": "14.0.0"}}),
        "svc/go.mod": "module example.com/svc\n\ngo 1.22\n",
        "svc/main.go": "package main\n\nimport (\n\t\"net/http\"\n\t\"github.com/gin-gonic/gin\"\n)\n",
        "scripts/tool.go": "package main\n\nimport \"net/http\"\n",
    }
    for rel, text in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    return root


def test_manifest_index_scopes_and_visibility(manifests, tree):
    idx = manifests.build_manifest_index(tree)
    # dependency, build and hidden directories hold no manifests
    assert [(m.ecosystem, m.file) for m in idx.manifests] == [
        ("go", "svc/go.mod"), ("npm", "package.json"), ("npm", "packages/api/package.json"),
        ("npm", "packages/ui/package.json"), ("npm", "standalone/package.json")]
    assert idx.scopes("npm") == [".", "packages/api", "packages/ui", "standalone"] and idx.scopes("cargo") == []
    assert idx.scope_for("npm", "packages/ui/src/App.jsx") == "packages/ui"
    assert idx.scope_for("npm", "docs/readme.js") == "." and idx.scope_for("go", "scripts/tool.go") is None
    # a workspace root's dependencies are visible to its members, not the reverse, not across members
    assert sorted(d.coordinate for d in idx.visible_deps("npm", "packages/ui")) == ["@acme/not-express", "react", "vite"]
    assert sorted(d.coordinate for d in idx.visible_deps("npm", ".")) == ["vite"]
    assert sorted(d.coordinate for d in idx.visible_deps("npm", "packages/api")) == ["express", "fastify", "vite"]


def test_detection_statuses(manifests, tree):
    from analyzer.framework.detection import detect_frameworks

    files = ["packages/ui/src/App.jsx", "packages/api/src/server.js", "packages/api/node_modules/hono/index.js",
             "standalone/index.js"]
    res = detect_frameworks(language="typescript_javascript", scan_root=tree, files=files)
    got = {(d["framework"], d["scope"]): d["status"] for d in res.detections}
    assert got == {
        ("react", "packages/ui"): "EXACT",          # declared and imported
        ("vite", "packages/ui"): "AMBIGUOUS",       # declared by the workspace root, never imported
        ("express", "packages/api"): "EXACT",
        ("fastify", "packages/api"): "AMBIGUOUS",   # declared only
        ("koa", "packages/api"): "AMBIGUOUS",       # imported only
        ("vite", "packages/api"): "AMBIGUOUS",
        # an ancestor workspace root is visible to every directory below it (Node resolves upwards)
        ("vite", "standalone"): "AMBIGUOUS",
    }
    # `@acme/not-express` is not Express; a vendored copy is a row, never evidence
    assert res.detected_for_file("express", "packages/ui/src/App.jsx", "npm") is None
    assert res.detected_for_file("express", "packages/api/src/server.js", "npm") == "EXACT"
    assert [(d["framework"], d["status"], d["reason"], d["site"]["file"]) for d in res.diagnostics] == \
        [("hono", "EXTERNAL", "vendored_copy", "packages/api/node_modules/hono/index.js")]
    react = next(d for d in res.detections if d["framework"] == "react")
    assert react["version"] == "18.2.0"
    assert sorted((e["kind"], e["file"]) for e in react["evidence"]) == \
        [("import", "packages/ui/src/App.jsx"), ("manifest", "packages/ui/package.json")]


def test_stdlib_framework_needs_a_module_scope(manifests, tree):
    from analyzer.framework.detection import detect_frameworks

    res = detect_frameworks(language="go", scan_root=tree, files=["svc/main.go", "scripts/tool.go"])
    got = {(d["framework"], d["scope"]): d["status"] for d in res.detections}
    assert got == {("net_http", "svc"): "EXACT",        # toolchain package inside a module
                   ("gin", "svc"): "AMBIGUOUS",         # imported, not required by go.mod
                   ("net_http", "."): "AMBIGUOUS"}      # no go.mod above the file
    assert detect_frameworks(language="cobol", scan_root=tree, files=[]).detections == []


def test_catalog_matching_is_exact_or_boundary_prefix():
    from analyzer.framework import catalog

    by = catalog.BY_KEY
    assert catalog.package_matches(by["spring_data"], "org.springframework.boot:spring-boot-starter-data-jpa")
    assert not catalog.package_matches(by["spring_data"], "org.springframework.boot:spring-boot-starter-web")
    assert catalog.package_matches(by["ktor"], "plugin:io.ktor.plugin")
    assert not catalog.package_matches(by["ktor"], "plugin:io.ktor.other")
    assert catalog.package_matches(by["gin"], "github.com/gin-gonic/gin/binding")
    assert not catalog.package_matches(by["gin"], "github.com/gin-gonic/ginx")
    assert catalog.package_matches(by["react_router"], "@remix-run/node")
    assert not catalog.package_matches(by["react"], "@acme/not-react")
    assert catalog.package_matches(by["flask"], "Flask") and not catalog.package_matches(by["flask"], "flask-login")
    assert catalog.import_matches(by["spring_web"], "org.springframework.web.bind.annotation.GetMapping")
    assert not catalog.import_matches(by["spring_web"], "org.springframework.webflux.Thing")
    # Hilt is not plain Dagger
    assert catalog.import_matches(by["dagger"], "dagger.Component")
    assert not catalog.import_matches(by["dagger"], "dagger.hilt.android.HiltAndroidApp")
    assert catalog.import_matches(by["hilt"], "dagger.hilt.android.HiltAndroidApp")
    assert catalog.import_matches(by["tokio"], "tokio::sync") and not catalog.import_matches(by["tokio"], "tokio_util")
    assert {f.key for f in catalog.frameworks_for_language("kotlin")} >= {"ktor", "compose", "spring_core"}
    assert "ktor" not in {f.key for f in catalog.frameworks_for_language("java")}
    assert len(catalog.BY_KEY) == len(catalog.FRAMEWORKS)


# ---------------------------------------------------------------------------------------------- support contract

@pytest.fixture(scope="module")
def contract():
    from analyzer.framework import support_contract as module
    return module


def test_required_surfaces_are_cumulative(contract):
    assert contract.required_surfaces("NONE") == []
    assert contract.required_surfaces("DETECTED") == ["detection_record"]
    reg = contract.required_surfaces("REGISTRATION_AWARE")
    assert reg[:2] == ["detection_record", "declarations_or_roles"] and "dead_code_projection" in reg
    assert set(reg) < set(contract.required_surfaces("INTEGRATED"))
    with pytest.raises(ValueError):
        contract.required_surfaces("PLATINUM")


def test_shipped_contract_names_known_frameworks_and_levels(contract):
    from analyzer.framework import catalog

    shipped = contract.load_contract()
    assert shipped["schema"] == contract.SCHEMA
    keys = [row["framework"] for row in shipped["frameworks"]]
    # every catalog framework has a row (the contract also has rows for the language runtimes)
    assert len(keys) == len(set(keys)) and {f.key for f in catalog.CHARTER_FRAMEWORKS} <= set(keys)
    assert {row["claimed_level"] for row in shipped["frameworks"]} <= set(contract.LEVELS)


def test_contract_claims_need_evidence(contract):
    def problems(*rows, schema=None):
        return contract.check_contract({"schema": schema or contract.SCHEMA, "frameworks": list(rows)})

    ok = {"framework": "gin", "claimed_level": "STRUCTURAL", "surfaces": {
        "detection_record": ["catalog"], "declarations_or_roles": ["module:analyzer.framework.go_adapter",
                                                                    "adapter:analyzer.framework.go_adapter",
                                                                    "model:relations"]}}
    assert problems(ok) == []
    assert problems({"framework": "gin", "claimed_level": "NONE"}) == []
    # a level above its evidence
    assert problems(dict(ok, claimed_level="REGISTRATION_AWARE")) == [
        f"gin: claimed REGISTRATION_AWARE lacks surface {s}"
        for s in ("registration_records", "status_encoding", "dead_code_projection", "diagnostics_rows")]
    assert problems(dict(ok, claimed_level="GOLD")) == ["gin: unknown claimed level 'GOLD'"]
    assert problems(ok, ok) == ["missing or duplicate framework key 'gin'"]
    assert problems(ok, schema="other") == [f"schema 'other' != {contract.SCHEMA}"]

    def bad(pointer, framework="gin", surface="detection_record"):
        row = {"framework": framework, "claimed_level": "DETECTED", "surfaces": {surface: [pointer]}}
        out = problems(row)
        assert len(out) == 1, out
        return out[0]

    assert "has no catalog row" in bad("catalog", framework="not_a_framework")
    assert "module analyzer.framework.nope not found" in bad("module:analyzer.framework.nope")
    # an adapter pointer must name the framework key
    assert "does not name 'gin'" in bad("adapter:analyzer.framework.rails_adapter")
    assert "unknown model element" in bad("model:vibes")
    assert "unknown liveness projection" in bad("liveness:made_up")
    assert "test file nope_test.py not found" in bad("test:nope_test.py::test_x")
    assert "unknown pointer kind" in bad("rumour:someone said so")
    # `not_applicable` is for entry points only, and only beside a test pointer
    assert "cannot be not_applicable" in bad("not_applicable:n/a")
    entry = {"framework": "gin", "claimed_level": "RUNTIME_AWARE", "surfaces": {
        s: ["catalog"] for s in contract.required_surfaces("RUNTIME_AWARE")}}
    entry["surfaces"]["entry_points"] = ["not_applicable:a router creates no entry"]
    assert problems(entry) == ["gin: not_applicable entry_points needs a test pointer"]
