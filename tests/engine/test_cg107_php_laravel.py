# SPDX-License-Identifier: AGPL-3.0-only
"""Accuracy overhaul L2/L4 for PHP in a Laravel application (packs/laravel_api.json):

  * a name a Laravel class of the lineage answers (`validate` of ValidatesRequests) is the framework's, although the repository declares a
    method of that name elsewhere; a name nobody in the lineage answers stays open;
  * a chain that starts on an Eloquent model's static call (or the DB facade), also through a variable holding the chain, and goes only
    through names the builder / collection objects answer, stays inside the framework; one link the framework does not answer breaks it;
  * a typed closure parameter (`function (Blueprint $table)`) types the body;
  * a class without a constructor whose base is outside the repository: `new X` reaches the base's constructor;
  * nothing of this for a repository that does not declare Laravel.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, "/app")

MODEL = ("<?php\nnamespace App\Models;\n\nuse Illuminate\Database\Eloquent\Model;\nuse Illuminate\Database\Eloquent\Factories\HasFactory;\n"
         "use Illuminate\Database\Eloquent\Relations\HasMany;\n\n"
         "class Page extends Model {\n    use HasFactory;\n\n    public function bump() {}\n"
         "    public function tags(): HasMany { return $this->hasMany(Page::class); }\n}\n")
FACTORY = ("<?php\nnamespace Database\Factories;\n\nuse Illuminate\Database\Eloquent\Factories\Factory;\n\n"
           "class PageFactory extends Factory {\n    public function definition(): array { return []; }\n"
           "    public function draft(): static { return $this; }\n}\n")
BASE = ("<?php\nnamespace App\Http;\n\nuse Illuminate\Routing\Controller as BaseController;\n"
        "use Illuminate\Foundation\Validation\ValidatesRequests;\n\n"
        "abstract class Controller extends BaseController {\n    use ValidatesRequests;\n}\n")
HELPER = ("<?php\nnamespace App;\n\nclass Helper {\n    public function validate() {}\n    public function where() {}\n"
          "    public function first() {}\n    public function nonsense() {}\n    public function index() {}\n    public function get() {}\n"
          "    public function unique() {}\n    public function withErrors() {}\n    public function regenerate() {}\n"
          "    public function session() {}\n    public function string() {}\n}\n")
CTL = (
    "<?php\nnamespace App\Http;\n\n"
    "use App\Models\Page;\nuse Illuminate\Database\Schema\Blueprint;\nuse Illuminate\Support\Facades\DB;\n"
    "use Illuminate\Support\Facades\Schema;\nuse Illuminate\Http\Request;\nuse App\Helper;\n"
    "use Illuminate\\Notifications\\Messages\\MailMessage;\n\n"
    "class PageController extends Controller {\n"
    "    public function http(Request $request) {\n"
    "        $request->session()->regenerate(); // L-request-chain\n"
    "        redirect('/x')->withErrors(['a' => 'b']); // L-redirect-chain\n"
    "        app()->make(Page::class)->bump(); // L-app-make\n"
    "        $request->user()->bump(); // L-user-chain\n"
    "    }\n\n"
    "    public function mail(): MailMessage { return new MailMessage(); }\n\n"
    "    public function more() {\n"
    "        \\DB::table('x')->where('a', 1)->get(); // L-alias\n"
    "        auth()->check(); // L-auth\n"
    "        auth()->guard('web')->logout(); // L-auth-chain\n"
    "        app()->make(Helper::class)->first(); // L-container\n"
    "        app(Helper::class)->index(); // L-container-fn\n"
    "        app('helper')->index(); // L-container-name\n"
    "        svc()->index(); // L-noargs\n"
    "        svc('key')->index(); // L-withargs\n"
    "        $this->mail()->greeting('x')->line('y')->action('a', 'b'); // L-fluent\n"
    "        $this->mail()->greeting('x')->bogusName()->line('y'); // L-fluent-broken\n"
    "    }\n\n"
    "    public function rel(Page $p) {\n"
    "        Page::factory()->count(2)->create(); // L-factory\n"
    "        Page::factory()->draft()->create(); // L-factory-state\n"
    "        $p->tags()->orderBy('id')->first(); // L-relation-tail\n"
    "        $p->tags()->customThing()->first(); // L-relation-broken\n"
    "    }\n\n"
    "    public function go($r) {\n"
    "        $this->validate($r, []); // L-validate\n"
    "        $this->nonsense(); // L-unknown\n"
    "        Page::query()->where('a', 1)->first(); // L-chain\n"
    "        Page::query()->customScope()->get(); // L-chain-broken\n"
    "        $q = Page::query(); // L-var\n"
    "        $q->where('x', 1); // L-var-chain\n"
    "        DB::table('x')->where('a', 1)->get(); // L-facade\n"
    "        new Page(); // L-ctor\n"
    "        Schema::create('t', function (Blueprint $table) {\n"
    "            $table->index('a'); // L-closure\n"
    "            $table->string('email')->unique(); // L-schema-chain\n"
    "        });\n"
    "    }\n"
    "}\n"
)
HELPERS = ("<?php\n\nuse App\\Helper;\n\n"
           "function svc(?string $key = null, $default = null) {\n"
           "    $s = app()->make(Helper::class);\n"
           "    if (is_null($key)) {\n        return $s;\n    }\n"
           "    return $s->get($key, $default);\n}\n")
FILES = {"app/helpers.php": HELPERS, "app/Models/Page.php": MODEL, "database/factories/PageFactory.php": FACTORY, "app/Http/Controller.php": BASE, "app/Helper.php": HELPER, "app/Http/PageController.php": CTL}


def _run(tmp_path_factory, composer: str, job: str):
    os.environ["PVIZ_WORK_DIR"] = str(tmp_path_factory.mktemp("work"))
    repo = tmp_path_factory.mktemp("repo") / "lapp"
    for rel, text in {**FILES, "composer.json": composer}.items():
        p = repo / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    from services.analyzer import run_pviz_analyzer
    result = run_pviz_analyzer(repo_path=repo, job_id=job)
    cg = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))["call_graph"]
    out = [dict(r, status=st.upper()) for st in ("unresolved", "external", "ambiguous") for r in cg["diagnostics"].get(st, [])]
    out += [dict(e, line=ln, status="RESOLVED_INTERNAL") for e in cg["edges"] for ln in e.get("lines") or []]
    return out


@pytest.fixture(scope="module")
def rows(tmp_path_factory):
    return _run(tmp_path_factory, '{"require": {"laravel/framework": "^13.0"}}', "cg107-laravel")


def _at(rows, marker, name=None):
    line = next(i for i, ln in enumerate(CTL.splitlines(), 1) if marker in ln)
    return [r for r in rows if r.get("line") == line and r.get("caller_file") == "app/Http/PageController.php"
            and (name is None or r.get("callee_name") == name)]


def _reasons(rows, marker, name=None):
    return {r.get("reason") for r in _at(rows, marker, name)}


def test_a_name_the_lineages_framework_class_answers_is_the_frameworks(rows):
    assert "php_framework_inherited_call" in _reasons(rows, "L-validate", "validate"), _at(rows, "L-validate")


def test_a_name_nobody_in_the_lineage_answers_stays_open(rows):
    hits = _at(rows, "L-unknown", "nonsense")
    assert hits and all(r["status"] == "UNRESOLVED" for r in hits), hits


@pytest.mark.parametrize("name", ["where", "first"])
def test_a_chain_from_a_model_through_framework_names_stays_inside_the_framework(rows, name):
    assert "php_framework_chain_call" in _reasons(rows, "L-chain", name), _at(rows, "L-chain")


def test_a_link_the_framework_does_not_answer_breaks_the_chain(rows):
    assert "php_framework_chain_call" not in _reasons(rows, "L-chain-broken", "get"), _at(rows, "L-chain-broken")


def test_a_variable_holding_the_chain_continues_it(rows):
    assert "php_framework_chain_call" in _reasons(rows, "L-var-chain", "where"), _at(rows, "L-var-chain")


def test_the_db_facade_chain_is_the_frameworks(rows):
    assert "php_framework_chain_call" in _reasons(rows, "L-facade", "where"), _at(rows, "L-facade")


def test_a_typed_closure_parameter_types_its_body(rows):
    hits = _at(rows, "L-closure", "index")
    assert hits and all(r["status"] == "EXTERNAL" for r in hits), hits


def test_a_class_without_a_constructor_reaches_its_external_bases(rows):
    assert "php_inherited_constructor_of_external_base" in _reasons(rows, "L-ctor"), _at(rows, "L-ctor")


def test_a_repository_that_does_not_declare_laravel_is_not_taken(tmp_path_factory):
    rows = _run(tmp_path_factory, '{"require": {"monolog/monolog": "^3.0"}}', "cg107-nolaravel")
    for marker, name in (("L-validate", "validate"), ("L-chain", "where"), ("L-var-chain", "where"), ("L-facade", "where")):
        assert not _reasons(rows, marker, name) & {"php_framework_inherited_call", "php_framework_chain_call"}, (marker, _at(rows, marker))


@pytest.mark.parametrize("marker,name", [("L-schema-chain", "unique"), ("L-request-chain", "regenerate"), ("L-redirect-chain", "withErrors")])
def test_a_chain_that_starts_on_a_framework_object_and_stays_in_its_family_is_the_frameworks(rows, marker, name):
    assert "php_framework_family_call" in _reasons(rows, marker, name), _at(rows, marker)


def test_the_container_and_auth_helpers_are_not_claimed_for_the_framework(rows):
    for marker in ("L-app-make", "L-user-chain"):
        hits = [r for r in _at(rows, marker, "bump") if r["status"] == "EXTERNAL"]
        assert not hits, (marker, hits)
        assert "php_framework_family_call" not in _reasons(rows, marker, "bump"), marker


def test_a_framework_family_chain_needs_a_repository_that_declares_laravel(tmp_path_factory):
    rows = _run(tmp_path_factory, '{"require": {"monolog/monolog": "^3.0"}}', "cg107-nofamily")
    for marker, name in (("L-schema-chain", "unique"), ("L-request-chain", "regenerate"), ("L-redirect-chain", "withErrors")):
        assert "php_framework_family_call" not in _reasons(rows, marker, name), (marker, _at(rows, marker))


@pytest.mark.parametrize("marker,name", [("L-factory", "count"), ("L-factory", "create"), ("L-relation-tail", "first")])
def test_a_factory_chain_and_a_relation_tail_stay_inside_the_framework(rows, marker, name):
    assert "php_framework_chain_call" in _reasons(rows, marker, name), _at(rows, marker)


@pytest.mark.parametrize("marker,name", [("L-factory-state", "create"), ("L-relation-broken", "first")])
def test_a_repository_factory_state_or_an_unknown_relation_link_breaks_the_chain(rows, marker, name):
    assert "php_framework_chain_call" not in _reasons(rows, marker, name), _at(rows, marker)


def test_factory_and_relation_chains_need_a_repository_that_declares_laravel(tmp_path_factory):
    rows = _run(tmp_path_factory, '{"require": {"monolog/monolog": "^3.0"}}', "cg107-nofactory")
    for marker, name in (("L-factory", "create"), ("L-relation-tail", "first")):
        assert "php_framework_chain_call" not in _reasons(rows, marker, name), (marker, _at(rows, marker))


@pytest.mark.parametrize("marker,name,reason", [
    ("L-alias", "where", "php_framework_chain_call"), ("L-auth", "check", "php_framework_family_call"),
    ("L-auth-chain", "logout", "php_framework_family_call"), ("L-container", "make", "php_framework_family_call"),
    ("L-fluent", "action", "php_chain_external_type"), ("L-fluent", "line", "php_chain_external_type"),
])
def test_aliases_auth_the_container_and_fluent_framework_objects_are_the_frameworks(rows, marker, name, reason):
    assert reason in _reasons(rows, marker, name), _at(rows, marker)


@pytest.mark.parametrize("marker,name,target", [("L-container", "first", "Helper::first"), ("L-container-fn", "index", "Helper::index")])
def test_the_container_answers_the_class_it_is_asked_for(rows, marker, name, target):
    hits = _at(rows, marker)          # a resolved edge carries the callee's symbol, not its name
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith(target) for r in hits), hits


@pytest.mark.parametrize("marker,name", [("L-container-name", "index"), ("L-fluent-broken", "line")])
def test_a_container_name_or_an_unknown_fluent_link_leaves_the_call_open(rows, marker, name):
    hits = _at(rows, marker, name)
    assert hits and not any(r["status"] == "RESOLVED_INTERNAL" or r.get("reason") == "php_chain_external_type" for r in hits), hits


def test_a_helper_called_without_arguments_returns_its_service(rows):
    hits = _at(rows, "L-noargs")
    assert any(r["status"] == "RESOLVED_INTERNAL" and str(r.get("callee_symbol", "")).endswith("Helper::index") for r in hits), hits


def test_a_helper_called_with_a_key_is_not_its_service(rows):
    hits = _at(rows, "L-withargs", "index")
    assert hits and not any(r["status"] == "RESOLVED_INTERNAL" for r in hits), hits
