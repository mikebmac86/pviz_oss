# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: the three language-independent engines the adapters feed.

analyzer/framework/orm.py       the Spring Data derived-query grammar and property-path resolution, the ORM
                                accumulator's joins (shared tables, relations that name a table, relations
                                that are not edges, inverse pairing) and the default naming helpers
analyzer/framework/ordering.py  path matchers (prefix / glob / ant / servlet) and the middleware composition:
                                positional stacks, reversed stacks, several registering bodies, declared
                                precedence, nested stacks, route-local middleware, unknown scopes
analyzer/framework/events.py    event keys, the publisher / subscriber join and schedule values

The JVM adapters exercise these through whole analyses (test_fw31 / test_fw32); the cases here are the ones
only other languages' adapters reach (table-name relations, positional and reversed middleware stacks) and
the grammar corners, so the engines are driven directly, in-process, with records built by the engine's own
`make_registration`.
"""
from __future__ import annotations

import sys

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def orm():
    from analyzer.framework import orm as module
    return module


@pytest.fixture(scope="module")
def ordering():
    from analyzer.framework import ordering as module
    return module


@pytest.fixture(scope="module")
def events():
    from analyzer.framework import events as module
    return module


@pytest.fixture(scope="module")
def ff():
    from analyzer_store import framework_facts as module
    return module


# ---------------------------------------------------------------------------------------------- derived queries

def _preds(q):
    return [(p["property"], p["operator"], p["or_group"]) for p in q["predicates"]]


def test_derived_query_subjects(orm):
    subjects = {name: orm.parse_derived_query(name)["subject"] for name in (
        "findByName", "readByName", "getByName", "queryByName", "searchByName", "streamByName", "countByName",
        "existsByName", "deleteByName", "removeByName")}
    assert subjects == {"findByName": "find", "readByName": "find", "getByName": "find", "queryByName": "find",
                        "searchByName": "find", "streamByName": "find", "countByName": "count",
                        "existsByName": "exists", "deleteByName": "delete", "removeByName": "delete"}
    # a subject between the prefix and By is ignored
    assert _preds(orm.parse_derived_query("findUsersByName")) == [("Name", "SIMPLE_PROPERTY", 0)]


def test_names_that_are_no_derived_query(orm):
    for name in ("save", "findAll", "flush", "byName", "lookupByName", "findby", "refresh"):
        assert orm.parse_derived_query(name) is None, name


def test_derived_query_and_or_groups(orm):
    q = orm.parse_derived_query("findByFirstNameAndLastNameOrEmail")
    assert _preds(q) == [("FirstName", "SIMPLE_PROPERTY", 0), ("LastName", "SIMPLE_PROPERTY", 0),
                         ("Email", "SIMPLE_PROPERTY", 1)]
    # `Or` / `And` inside a property name are not connectors
    assert _preds(orm.parse_derived_query("findByNameAndOrderDateAfter")) == \
        [("Name", "SIMPLE_PROPERTY", 0), ("OrderDate", "AFTER", 0)]
    assert _preds(orm.parse_derived_query("findByAndroidVersion")) == [("AndroidVersion", "SIMPLE_PROPERTY", 0)]


def test_derived_query_operator_keywords(orm):
    cases = {
        "findByAgeBetween": ("Age", "BETWEEN"), "findByAgeLessThan": ("Age", "LESS_THAN"),
        "findByAgeLessThanEqual": ("Age", "LESS_THAN_EQUAL"), "findByAgeGreaterThanEqual": ("Age", "GREATER_THAN_EQUAL"),
        "findByNameIsNull": ("Name", "IS_NULL"), "findByNameIsNotNull": ("Name", "IS_NOT_NULL"),
        "findByNameNotNull": ("Name", "IS_NOT_NULL"), "findByNameLike": ("Name", "LIKE"),
        "findByNameNotLike": ("Name", "NOT_LIKE"), "findByNameStartingWith": ("Name", "STARTING_WITH"),
        "findByNameEndsWith": ("Name", "ENDING_WITH"), "findByNameContaining": ("Name", "CONTAINING"),
        "findByAgeIn": ("Age", "IN"), "findByAgeNotIn": ("Age", "NOT_IN"), "findByActiveTrue": ("Active", "TRUE"),
        "findByActiveIsFalse": ("Active", "FALSE"), "findByStatusNot": ("Status", "NEGATING_SIMPLE_PROPERTY"),
        "findByCreatedBefore": ("Created", "BEFORE"), "findByNameIs": ("Name", "SIMPLE_PROPERTY"),
        "findByNameEquals": ("Name", "SIMPLE_PROPERTY"), "findByTagsIsEmpty": ("Tags", "IS_EMPTY"),
    }
    for name, (prop, op) in cases.items():
        assert _preds(orm.parse_derived_query(name)) == [(prop, op, 0)], name


def test_derived_query_ignore_case_distinct_limit_and_order(orm):
    q = orm.parse_derived_query("findByEmailContainingIgnoreCase")
    assert q["predicates"] == [{"property": "Email", "operator": "CONTAINING", "or_group": 0, "ignore_case": True}]
    q = orm.parse_derived_query("findDistinctTop5ByLastNameOrFirstNameAllIgnoreCase")
    assert (q["distinct"], q["limit"], q["all_ignore_case"]) == (True, 5, True)
    assert [(p["property"], p["or_group"], p["ignore_case"]) for p in q["predicates"]] == \
        [("LastName", 0, True), ("FirstName", 1, True)]
    q = orm.parse_derived_query("findFirstByOrderByCreatedAtDesc")
    assert q == {"subject": "find", "limit": 1, "predicates": [],
                 "order_by": [{"property": "CreatedAt", "direction": "DESC"}]}
    q = orm.parse_derived_query("findByNameOrderByAgeAscIdDesc")
    assert q["order_by"] == [{"property": "Age", "direction": "ASC"}, {"property": "Id", "direction": "DESC"}]
    plain = orm.parse_derived_query("findByName")
    assert "limit" not in plain and "distinct" not in plain and "order_by" not in plain
    # `Top` / `First` limit only directly after the prefix: a subject that merely contains them is not limited
    for name in ("findTopicsByName", "findAllTopicsByName", "findFirstnamesByAge", "countTopLevelByOwner"):
        q = orm.parse_derived_query(name)
        assert q is not None and ("limit" in q) == (name == "countTopLevelByOwner"), (name, q)
    assert orm.parse_derived_query("findTop3ByName")["limit"] == 3
    assert orm.parse_derived_query("findTopByName")["limit"] == 1


FIELDS = {
    "User": ["id", "name", "address", "addressZip", "manager", "createdAt"],
    "Address": ["city", "zipCode", "country"],
    "Country": ["code"],
    "Opaque": None,
}
LINKS = {("User", "address"): "Address", ("User", "manager"): "User", ("Address", "country"): "Country",
         ("User", "blob"): "Opaque"}


def _path(orm, prop, entity="User", fields=FIELDS):
    return orm.resolve_property_path(prop, entity, fields.get, lambda e, f: LINKS.get((e, f)))


def test_property_path_resolution(orm):
    assert _path(orm, "Name") == (["name"], "EXACT")
    assert _path(orm, "CreatedAt") == (["createdAt"], "EXACT")
    # nested through a relation / embedded field, several levels
    assert _path(orm, "AddressCity") == (["address", "city"], "EXACT")
    assert _path(orm, "AddressCountryCode") == (["address", "country", "code"], "EXACT")
    assert _path(orm, "ManagerAddressZipCode") == (["manager", "address", "zipCode"], "EXACT")
    # a direct property wins over a traversal of the same spelling
    assert _path(orm, "AddressZip") == (["addressZip"], "EXACT")
    # `_` forces the traversal point
    assert _path(orm, "Address_ZipCode") == (["address", "zipCode"], "EXACT")


def test_unknown_property_and_unknown_fields(orm):
    assert _path(orm, "Nickname") == (None, "UNRESOLVED")
    assert _path(orm, "AddressStreet") == (None, "UNRESOLVED")
    # a scalar field cannot be traversed
    assert _path(orm, "NameLength") == (None, "UNRESOLVED")
    assert _path(orm, "Missing_Thing") == (None, "UNRESOLVED")
    # an entity whose fields are not known: not wrong, not proven
    assert _path(orm, "Anything", "Opaque") == (None, "PARTIAL")


def test_derived_query_resolution_status(orm):
    def run(name):
        return orm.derived_query(name, "User", FIELDS.get, lambda e, f: LINKS.get((e, f)))

    q = run("findByNameAndAddressCityOrderByCreatedAtDesc")
    assert q["status"] == "EXACT" and "unknown" not in q
    assert [p["path"] for p in q["predicates"]] == [["name"], ["address", "city"]]
    assert q["order_by"] == [{"property": "CreatedAt", "direction": "DESC", "path": ["createdAt"], "status": "EXACT"}]
    q = run("findByNameAndNickname")
    assert (q["status"], q["unknown"]) == ("UNRESOLVED", ["Nickname"])
    assert [p["status"] for p in q["predicates"]] == ["EXACT", "UNRESOLVED"]
    # an unknown sort property is unknown too
    assert run("findByNameOrderByRankAsc")["unknown"] == ["Rank"]
    assert run("save") is None
    partial = orm.derived_query("findByName", "Opaque", FIELDS.get, lambda e, f: None)
    assert partial["status"] == "PARTIAL"


def test_default_naming_helpers(orm):
    assert [orm.snake(w) for w in ("OrderLine", "userID", "HTTPServer", "order_line", "A")] == \
        ["order_line", "user_id", "http_server", "order_line", "a"]
    assert [orm.plural(w) for w in ("user", "category", "day", "box", "bus", "dish", "")] == \
        ["users", "categories", "days", "boxes", "buses", "dishes", ""]
    assert [orm.uncap(w) for w in ("LastName", "URL", "x", "")] == ["lastName", "uRL", "x", ""]


# ---------------------------------------------------------------------------------------------- ORM accumulator

def _entity(acc, symbol, table, framework="gorm", **kw):
    acc.entity(framework=framework, symbol=symbol, file=symbol.split("#")[0], line=3, marker="m", rule=f"{framework}.model",
               table=table, table_status="EXACT" if table else "UNRESOLVED", table_source="literal", **kw)


def _relation(acc, src, field, target, cardinality="many_to_one", **kw):
    acc.relation(framework="gorm", src=src, field=field, file=src.split("#")[0], line=9, rule="gorm.field",
                 target=target, cardinality=cardinality, **kw)


def test_entities_sharing_a_table_name_each_other(orm):
    acc = orm.OrmFacts(language="go", adapter="t@1")
    _entity(acc, "a.go#User", "users", fields=["name", "id", "name"])
    _entity(acc, "b.go#LegacyUser", "Users")
    _entity(acc, "c.go#Order", "orders")
    _entity(acc, "d.go#OtherUser", "users", framework="other")
    # the first declaration of a symbol stays
    _entity(acc, "a.go#User", "renamed")
    out = acc.finish()
    decls = {d["symbol"]: d for d in out["declarations"]}
    assert list(decls) == sorted(decls) and len(decls) == 4
    assert decls["a.go#User"]["attributes"]["table"] == "users"
    assert decls["a.go#User"]["attributes"]["fields"] == ["id", "name"]
    assert decls["a.go#User"]["evidence"] == {"file": "a.go", "line": 3, "marker": "m", "rule": "gorm.model",
                                               "adapter": "t@1"}
    # case-insensitive, per framework
    assert decls["a.go#User"]["attributes"]["table_shared_with"] == ["b.go#LegacyUser"]
    assert decls["b.go#LegacyUser"]["attributes"]["table_shared_with"] == ["a.go#User"]
    assert "table_shared_with" not in decls["c.go#Order"]["attributes"]
    assert "table_shared_with" not in decls["d.go#OtherUser"]["attributes"]
    assert acc.tables() == {"users": ["a.go#User", "b.go#LegacyUser", "d.go#OtherUser"], "orders": ["c.go#Order"]}


def test_twin_models_of_an_exempt_framework_are_not_flagged(orm):
    acc = orm.OrmFacts(language="rust", adapter="t@1")
    acc.shared_table_exempt.add("diesel")
    _entity(acc, "m.rs#User", "users", framework="diesel")
    _entity(acc, "m.rs#NewUser", "users", framework="diesel")
    for d in acc.finish()["declarations"]:
        assert "table_shared_with" not in d["attributes"], d


def test_relations_become_edges_only_between_entities(orm):
    acc = orm.OrmFacts(language="go", adapter="t@1")
    for sym, table in (("a.go#User", "users"), ("a.go#Order", "orders"), ("a.go#Item", "items"),
                       ("a.go#ItemCopy", "items")):
        _entity(acc, sym, table)
    _relation(acc, "a.go#Order", "user", {"status": "EXACT", "symbol": "a.go#User"}, owning_side=True,
              extra={"fk": "user_id", "skip": None})
    _relation(acc, "a.go#User", "orders", {"status": "EXACT", "symbol": "a.go#Order"}, "one_to_many",
              owning_side=False, extra={"mapped_by": "user"})
    # a relation that names a TABLE: joined by name when exactly one entity maps it
    _relation(acc, "a.go#Item", "order", {"status": "EXACT", "table": "ORDERS"})
    _relation(acc, "a.go#Order", "items", {"status": "EXACT", "table": "items"}, "one_to_many")
    _relation(acc, "a.go#Order", "ghost", {"status": "EXACT", "table": "ghosts"})
    # not edges
    _relation(acc, "a.go#Order", "address", {"status": "EXACT", "symbol": "a.go#Address"})
    _relation(acc, "a.go#Order", "currency", {"status": "EXTERNAL", "external_symbol": "pkg.Currency",
                                               "reason": "external_unknown"})
    _relation(acc, "a.go#Order", "meta", {"status": "UNRESOLVED", "raw": "map[string]any", "reason": "unsupported_form"})
    _relation(acc, "a.go#Order", "buyer", {"status": "EXACT", "symbol": "a.go#User"}, cardinality=None)
    _relation(acc, "a.go#Helper", "user", {"status": "EXACT", "symbol": "a.go#User"})
    _relation(acc, "a.go#User", "items", {"status": "EXACT", "symbol": "a.go#Item"}, "one_to_many",
              extra={"mapped_by": "owner"})
    out = acc.finish()
    rels = {(r["src"], r["attributes"]["field"]): r for r in out["relations"]}
    assert set(rels) == {("a.go#Order", "user"), ("a.go#User", "orders"), ("a.go#Item", "order"), ("a.go#User", "items")}
    for r in rels.values():
        assert (r["kind"], r["status"], r["framework"], r["language"]) == ("ORM_RELATION", "EXACT", "gorm", "go")
    assert rels[("a.go#Order", "user")]["dst"] == "a.go#User"
    assert rels[("a.go#Order", "user")]["attributes"] == {"field": "user", "cardinality": "many_to_one",
                                                          "owning_side": True, "fk": "user_id"}
    # the inverse side is paired with the owning field it names
    assert rels[("a.go#User", "orders")]["attributes"] == {"field": "orders", "cardinality": "one_to_many",
                                                           "owning_side": False, "mapped_by": "user",
                                                           "inverse_field": "user"}
    assert rels[("a.go#Item", "order")]["dst"] == "a.go#Order"
    # `mappedBy` naming a field that is no relation back: the pairing is not proven
    assert rels[("a.go#User", "items")]["attributes"]["inverse_status"] == "UNRESOLVED"
    assert "inverse_field" not in rels[("a.go#User", "items")]["attributes"]
    diags = {d["raw"]: d for d in out["diagnostics"]}
    assert {k: (v["status"], v["reason"]) for k, v in diags.items()} == {
        "a.go#Order.items -> items": ("AMBIGUOUS", "string_target_ambiguous"),
        "a.go#Order.ghost -> ghosts": ("UNRESOLVED", "string_target_unmatched"),
        "a.go#Order.address": ("UNRESOLVED", "relation_target_not_entity"),
        "a.go#Order.currency -> pkg.Currency": ("EXTERNAL", "external_unknown"),
        "a.go#Order.meta -> map[string]any": ("UNRESOLVED", "unsupported_form"),
        "a.go#Order.buyer -> a.go#User": ("UNRESOLVED", "relation_cardinality_unresolved"),
        "a.go#Helper.user": ("UNRESOLVED", "relation_source_not_entity"),
    }
    assert diags["a.go#Order.items -> items"]["candidates"] == ["a.go#Item", "a.go#ItemCopy"]
    assert diags["a.go#Order.address"]["target"] == "a.go#Address"
    assert diags["a.go#Order.currency -> pkg.Currency"]["external_symbol"] == "pkg.Currency"
    for d in diags.values():
        assert d["kind"] == "ORM_RELATION" and d["rule"] == "t@1.gorm.field" and d["site"] == {"file": "a.go", "line": 9}


def test_entity_callback_and_generated_binding_records(orm):
    acc = orm.OrmFacts(language="go", adapter="t@1")
    acc.hook(framework="gorm", owner="a.go#User", symbol="a.go#User.BeforeCreate", file="a.go", line=12,
             phase="before_create", rank=1, registrar="gorm.io/gorm#BeforeCreate", mechanism="type_contract",
             rule="gorm.BeforeCreate", inputs=("go.methods",))
    acc.binding(framework="prisma", src="schema.prisma#User", dst="client.ts#user", generator="prisma-client-js",
                attributes={"binding": "client_delegate"})
    out = acc.finish()
    assert len(out["registrations"]) == 1
    reg = out["registrations"][0]
    assert (reg["kind"], reg["status"], reg["framework"]) == ("LIFECYCLE_HOOK", "EXACT", "gorm")
    assert reg["target"]["symbol"] == "a.go#User.BeforeCreate" and reg["site"]["caller_symbol"] == "a.go#User"
    assert reg["attributes"]["lifecycle"] == {"phase": "before_create", "rank": 1, "owner": "a.go#User",
                                              "contract": "gorm.io/gorm#BeforeCreate", "entity_callback": True}
    rels = {r["kind"]: r for r in out["relations"]}
    assert (rels["FRAMEWORK_LIFECYCLE"]["src"], rels["FRAMEWORK_LIFECYCLE"]["dst"], rels["FRAMEWORK_LIFECYCLE"]["order"]) == \
        ("a.go#User", "a.go#User.BeforeCreate", 1)
    assert rels["GENERATED_BINDING"]["attributes"] == {"binding": "client_delegate", "generator": "prisma-client-js",
                                                       "binding_status": "EXACT"}
    assert (rels["GENERATED_BINDING"]["src"], rels["GENERATED_BINDING"]["dst"]) == ("schema.prisma#User", "client.ts#user")


# ---------------------------------------------------------------------------------------------- path matchers

def test_matchers(ordering):
    m = ordering.matcher_applies
    # prefix: whole segments
    assert m("/api", "prefix", "/api/users") is True and m("/api", "prefix", "/api") is True
    assert m("/api", "prefix", "/apiary") is False and m("/", "prefix", "/anything") is True
    # glob
    assert m("*", "glob", "/x") is True and m("/api/*", "glob", "/api/users") is True
    assert m("/api/*", "glob", "/api") is True and m("/api/*", "glob", "/other") is False
    # ant: `**` any depth, `*` one segment, `?` one character
    assert m("/api/**", "ant", "/api") is True and m("/api/**", "ant", "/api/users/1") is True
    assert m("/api/**", "ant", "/apix") is False
    assert m("/api/*", "ant", "/api/users") is True and m("/api/*", "ant", "/api/users/1") is False
    assert m("/a?c", "ant", "/abc") is True and m("/a?c", "ant", "/abbc") is False
    assert m("/**", "ant", "/x/y") is True and m("/api/**/edit", "ant", "/api/a/b/edit") is True
    assert m("/*.html", "ant", "/a.html") is True and m("/*.html", "ant", "/a/b.html") is False
    # servlet: path prefix, extension, default, exact
    assert m("/", "servlet", "/x") is True and m("/*", "servlet", "/x/y") is True
    assert m("*.do", "servlet", "/x/run.do") is True and m("*.do", "servlet", "/x/run") is False
    assert m("/admin/*", "servlet", "/admin") is True and m("/admin/*", "servlet", "/admin/x/y") is True
    assert m("/admin/*", "servlet", "/administrator") is False
    assert m("/a", "servlet", "/a") is True and m("/a", "servlet", "/b") is False
    # not decidable
    assert m(None, "ant", "/a") is None and m("/a", "ant", None) is None and m("/a", "unknown-kind", "/a") is None


# ---------------------------------------------------------------------------------------------- middleware order

class _Builder:
    """Records as an adapter emits them: `make_registration` + the private ordering facts."""

    def __init__(self, ff, ordering, framework, language="typescript_javascript"):
        self.ff, self.ordering, self.framework, self.language = ff, ordering, framework, language
        self.regs = []

    def mw(self, name, scope, line, *, body="app.js#main", file="app.js", status="EXACT", index=0, **facts):
        target = {"status": "EXACT", "symbol": f"mw.js#{name}"} if status == "EXACT" else \
            {"status": "EXTERNAL", "external_symbol": name, "reason": "external_unknown"}
        rec = self.ff.make_registration(
            framework=self.framework, language=self.language, kind="MIDDLEWARE", mechanism="imperative_call",
            site={"file": file, "line": line, "col": 0, "caller_symbol": body, "registrar": f"{self.framework}.use"},
            target=target, adapter="t@1", rule=f"{self.framework}.use", inputs=("t",))
        rec["_mw"] = self.ordering.mw_facts(framework=self.framework, scope=scope, body=body,
                                            seq=(file, line, 0, index), **facts)
        self.regs.append(rec)
        return rec

    def route(self, path, line, levels, *, body="app.js#main", file="app.js", unknown=False, **ctx):
        rec = self.ff.make_registration(
            framework=self.framework, language=self.language, kind="ROUTE_HANDLER", mechanism="imperative_call",
            site={"file": file, "line": line, "col": 0, "caller_symbol": body, "registrar": f"{self.framework}.get"},
            target={"status": "EXACT", "symbol": f"h.js#{path.strip('/') or 'root'}"}, adapter="t@1",
            rule=f"{self.framework}.get", inputs=("t",),
            attributes={"route": {"protocol": "http", "method": "GET", "path": path, "path_status": "EXACT"}})
        rec["_mwctx"] = dict({"levels": [(k, None) for k in levels], "unknown": unknown}, **ctx)
        self.regs.append(rec)
        return rec

    def compose(self):
        rels = self.ordering.compose(self.regs)
        for r in self.regs:
            assert not [k for k in r if k in ("_mw", "_mwctx", "_mwlocal")], r
        return rels


def _chain(route):
    return [c["target"] if "target" in c else c["external_symbol"] for c in route["attributes"]["middleware_chain"]]


def test_positional_stack_applies_to_routes_registered_after_it(ff, ordering):
    b = _Builder(ff, ordering, "express")
    first = b.mw("auth", "root:app", 2)
    early = b.route("/early", 1, ["root:app"])
    users = b.route("/users", 3, ["root:app"])
    second = b.mw("log", "root:app", 4)
    late = b.route("/late", 5, ["root:app"])
    rels = b.compose()
    assert [(r["order"], r["order_status"]) for r in (first, second)] == [(1, "EXACT"), (2, "EXACT")]
    assert first["attributes"]["middleware"]["relation"] == "MIDDLEWARE_BEFORE"
    assert (first["attributes"]["middleware"]["applies"], first["attributes"]["middleware"]["stack"]) == \
        ("subsequent", "forward")
    assert _chain(early) == [] and _chain(users) == ["mw.js#auth"] and _chain(late) == ["mw.js#auth", "mw.js#log"]
    for r in (early, users, late):
        assert r["attributes"]["middleware_chain_status"] == "EXACT"
    entry = late["attributes"]["middleware_chain"][1]
    assert (entry["position"], entry["middleware"], entry["order_status"], entry["applies_status"]) == \
        (2, second["_ref"], "EXACT", "EXACT")
    got = sorted((r["src"], r["dst"], r["order"], r["kind"], r["order_status"], r["via"]) for r in rels)
    assert got == sorted([
        ("mw.js#auth", users["_ref"], 1, "MIDDLEWARE_BEFORE", "EXACT", first["_ref"]),
        ("mw.js#auth", late["_ref"], 1, "MIDDLEWARE_BEFORE", "EXACT", first["_ref"]),
        ("mw.js#log", late["_ref"], 2, "MIDDLEWARE_BEFORE", "EXACT", second["_ref"])])


def test_reversed_stack_wraps_only_routes_already_added(ff, ordering):
    b = _Builder(ff, ordering, "axum", "rust")
    inner_route = b.route("/users", 3, ["root:router"])
    trace = b.mw("trace", "root:router", 5)
    auth = b.mw("auth", "root:router", 6)
    later = b.route("/later", 8, ["root:router"])
    b.compose()
    assert (trace["attributes"]["middleware"]["applies"], trace["attributes"]["middleware"]["stack"]) == \
        ("preceding", "reverse")
    # the layer added last is the outermost one and runs first
    assert _chain(inner_route) == ["mw.js#auth", "mw.js#trace"]
    assert inner_route["attributes"]["middleware_chain_status"] == "EXACT"
    assert _chain(later) == []
    assert auth["attributes"]["middleware"]["relation"] == "MIDDLEWARE_WRAPS"


def test_middleware_from_several_bodies_has_no_proven_order(ff, ordering):
    b = _Builder(ff, ordering, "gin", "go")
    one = b.mw("one", "group:api", 4, body="a.go#setupA", file="a.go")
    two = b.mw("two", "group:api", 7, body="b.go#setupB", file="b.go")
    route = b.route("/x", 9, ["group:api"], body="b.go#setupB", file="b.go")
    rels = b.compose()
    assert (one["order_status"], two["order_status"]) == ("UNRESOLVED", "UNRESOLVED")
    by_target = {c["target"]: c for c in route["attributes"]["middleware_chain"]}
    assert set(by_target) == {"mw.js#one", "mw.js#two"}
    # registered in another body: whether it precedes the route is not known
    assert by_target["mw.js#one"]["applies_status"] == "UNRESOLVED"
    assert by_target["mw.js#two"]["applies_status"] == "EXACT"
    assert route["attributes"]["middleware_chain_status"] == "PARTIAL"
    assert {r["order_status"] for r in rels} == {"UNRESOLVED"}


def test_declared_precedence_orders_a_scope(ff, ordering):
    b = _Builder(ff, ordering, "spring_web", "java")
    last = b.mw("last", "global:servlet:.", 1, file="A.java", body="A.java#A", precedence=20, precedence_status="EXACT")
    first = b.mw("first", "global:servlet:.", 1, file="B.java", body="B.java#B", precedence=-5, precedence_status="EXACT")
    tie1 = b.mw("tie1", "global:servlet:.", 1, file="C.java", body="C.java#C", precedence=7, precedence_status="EXACT")
    tie2 = b.mw("tie2", "global:servlet:.", 1, file="D.java", body="D.java#D", precedence=7, precedence_status="EXACT")
    none = b.mw("none", "global:servlet:.", 1, file="E.java", body="E.java#E", precedence_status="UNRESOLVED")
    route = b.route("/x", 3, ["global:servlet:."], file="Z.java", body="Z.java#Z.x")
    b.compose()
    assert (first["order"], first["order_status"]) == (1, "EXACT")
    assert (last["order"], last["order_status"]) == (4, "EXACT")
    # equal values and a missing value are not ordered
    assert {tie1["order"], tie2["order"]} == {2, 3} and (tie1["order_status"], tie2["order_status"]) == ("UNRESOLVED",) * 2
    assert (none["order"], none["order_status"]) == (5, "UNRESOLVED")
    assert first["attributes"]["middleware"]["precedence"] == -5
    chain = _chain(route)
    assert chain[0] == "mw.js#first" and chain[3:] == ["mw.js#last", "mw.js#none"]
    assert route["attributes"]["middleware_chain_status"] == "PARTIAL"


def test_matcher_filters_the_chain_and_external_middleware_keeps_it_exact(ff, ordering):
    b = _Builder(ff, ordering, "hono")
    b.mw("cors", "root:app", 1, status="EXTERNAL")
    b.mw("admin", "root:app", 2, matcher=("/admin/*", "EXACT", "glob"))
    b.mw("dyn", "root:app", 3, matcher=(None, "UNRESOLVED", "glob"))
    users = b.route("/users", 5, ["root:app"])
    admin = b.route("/admin/panel", 6, ["root:app"])
    b.compose()
    assert _chain(admin) == ["cors", "mw.js#admin", "mw.js#dyn"]
    assert _chain(users) == ["cors", "mw.js#dyn"]
    by = {(c.get("target") or c["external_symbol"]): c for c in users["attributes"]["middleware_chain"]}
    assert (by["cors"]["status"], by["cors"]["applies_status"]) == ("EXTERNAL", "EXACT")
    # a matcher that is not literal may or may not apply
    assert by["mw.js#dyn"]["applies_status"] == "UNRESOLVED"
    assert users["attributes"]["middleware_chain_status"] == "PARTIAL"
    assert [c["applies_status"] for c in admin["attributes"]["middleware_chain"]][:2] == ["EXACT", "EXACT"]


def test_nested_stack_is_expanded_in_place(ff, ordering):
    b = _Builder(ff, ordering, "tower", "rust")
    b.mw("timeout", "stack:sb", 2)
    b.mw("compress", "stack:sb", 3)
    outer = b.mw("builder", "root:router", 6, expands="stack:sb")
    route = b.route("/x", 9, ["root:router"])
    b.compose()
    assert _chain(route) == ["mw.js#timeout", "mw.js#compress"]
    assert [c["via_stack"] for c in route["attributes"]["middleware_chain"]] == [outer["_ref"], outer["_ref"]]
    assert [c["position"] for c in route["attributes"]["middleware_chain"]] == [1, 2]


def test_route_local_middleware_follows_the_scope_levels(ff, ordering):
    b = _Builder(ff, ordering, "express")
    b.mw("global", "root:app", 1)
    b.mw("group", "scope:api", 2)
    b.mw("second", "<local:1>", 5, index=1, route_local="r1")
    b.mw("first", "<local:1>", 5, index=0, route_local="r1")
    b.mw("other", "<local:2>", 7, route_local="r2")
    route = b.route("/x", 5, ["root:app", "scope:api"])
    route["_mwlocal"] = "r1"
    plain = b.route("/y", 6, ["root:app"])
    b.compose()
    assert _chain(route) == ["mw.js#global", "mw.js#group", "mw.js#first", "mw.js#second"]
    assert [bool(c.get("route_local")) for c in route["attributes"]["middleware_chain"]] == [False, False, True, True]
    assert _chain(plain) == ["mw.js#global"]


def test_unknown_scope_and_routes_without_middleware(ff, ordering):
    b = _Builder(ff, ordering, "express")
    b.mw("auth", "root:app", 1)
    lost = b.route("/lost", 4, [ordering.UNKNOWN_LEVEL])
    half = b.route("/half", 5, ["root:app", ordering.UNKNOWN_LEVEL])
    flagged = b.route("/flag", 6, ["root:app"], unknown=True)
    b.compose()
    assert (_chain(lost), lost["attributes"]["middleware_chain_status"]) == ([], "UNRESOLVED")
    # what is proven is listed, the chain is not complete
    assert (_chain(half), half["attributes"]["middleware_chain_status"]) == (["mw.js#auth"], "PARTIAL")
    assert flagged["attributes"]["middleware_chain_status"] == "PARTIAL"
    # no middleware anywhere: only routes that ask for it are annotated
    b = _Builder(ff, ordering, "express")
    asked = b.route("/a", 1, ["root:app"], annotate_empty=True)
    silent = b.route("/b", 2, ["root:app"])
    unknown = b.route("/c", 3, ["root:app"], annotate_empty=True, unknown=True)
    assert b.compose() == []
    assert (asked["attributes"]["middleware_chain"], asked["attributes"]["middleware_chain_status"]) == ([], "EXACT")
    assert "middleware_chain" not in silent["attributes"]
    assert unknown["attributes"]["middleware_chain_status"] == "UNRESOLVED"


# ---------------------------------------------------------------------------------------------- events

def test_event_key_ids(events):
    assert events.key_id("spring_events", "type", "A.java#a.A") == "A.java#a.A"
    assert events.key_id("vertx_eventbus", "channel", "orders") == "event:vertx_eventbus:orders"
    assert events.key_id("electron_ipc", "string", "") is None and events.key_id("x", "type", None) is None


def _subscribe(ev, name, key, key_status="EXACT", bus="bus", key_kind="string"):
    return ev.subscriber(framework="nestjs", bus=bus, file="s.ts", line=3, caller=f"s.ts#{name}", registrar="OnEvent",
                         mechanism="annotation", target={"status": "EXACT", "symbol": f"s.ts#{name}"},
                         key_kind=key_kind, key=key, key_status=key_status, rule="nestjs.OnEvent", inputs=("t",))


def _publish(ev, caller, key, key_status="EXACT", bus="bus", line=1, key_kind="string"):
    ev.publisher(framework="nestjs", bus=bus, file="p.ts", line=line, caller=f"p.ts#{caller}", registrar="emit",
                 key_kind=key_kind, key=key, key_status=key_status, rule="nestjs.emit", raw=key)


def test_publishers_and_subscribers_join_on_exact_keys_of_one_bus(events):
    ev = events.EventFacts(language="typescript_javascript", adapter="t@1")
    a = _subscribe(ev, "onCreated", "user.created")
    b = _subscribe(ev, "audit", "user.created")
    other_bus = _subscribe(ev, "elsewhere", "user.created", bus="other")
    partial = _subscribe(ev, "prefix", "user.{?}", key_status="PARTIAL")
    external = _subscribe(ev, "ready", "ext:lib.Ready", key_kind="type")
    _publish(ev, "create", "user.created", line=5)
    _publish(ev, "create", "user.created", line=9)
    _publish(ev, "import", "user.created", line=2)
    _publish(ev, "remove", "user.removed")
    _publish(ev, "dynamic", None, key_status="UNRESOLVED")
    _publish(ev, "templated", "user.{?}", key_status="PARTIAL")
    out = ev.finish()
    assert a["_ref"] != b["_ref"]
    assert a["attributes"]["event"] == {"bus": "bus", "key_kind": "string", "key": "user.created", "key_status": "EXACT",
                                        "key_id": "event:bus:user.created",
                                        "publishers": ["p.ts#create", "p.ts#import"]}
    assert other_bus["attributes"]["event"]["publishers"] == []
    # a computed key has no key id and never joins
    assert "key_id" not in partial["attributes"]["event"] and "publishers" not in partial["attributes"]["event"]
    assert external["attributes"]["event"]["external_event"] is True
    assert external["attributes"]["event"]["key_id"] == "ext:lib.Ready"
    rels = {(r["src"], r["dst"]): r for r in out["relations"]}
    # one relation per publishing callable and key
    assert set(rels) == {("p.ts#create", "event:bus:user.created"), ("p.ts#import", "event:bus:user.created"),
                         ("p.ts#remove", "event:bus:user.removed")}
    joined = rels[("p.ts#create", "event:bus:user.created")]
    assert (joined["kind"], joined["status"]) == ("EVENT_PUBLISHES", "EXACT")
    assert joined["attributes"]["subscriber"] == sorted([a["_ref"], b["_ref"]])
    assert rels[("p.ts#remove", "event:bus:user.removed")]["attributes"]["subscriber"] == []
    diags = sorted((d["reason"], d["site"]["caller_symbol"], d["status"]) for d in out["diagnostics"])
    assert diags == [("dynamic_expression", "p.ts#dynamic", "UNRESOLVED"),
                     ("dynamic_expression", "p.ts#templated", "UNRESOLVED"),
                     ("event_no_subscriber", "p.ts#remove", "UNRESOLVED")]
    assert len(out["registrations"]) == 5


def test_schedule_values(events):
    sv = events.schedule_value
    assert sv("cron", {"kind": "string", "value": "0 * * * *"}) == \
        {"kind": "cron", "value": "0 * * * *", "schedule_status": "EXACT"}
    assert sv("fixed_rate", {"kind": "number", "value": 5000}) == \
        {"kind": "fixed_rate", "value": "5000", "schedule_status": "EXACT"}
    assert sv("interval", 30) == {"kind": "interval", "value": "30", "schedule_status": "EXACT"}
    # property placeholders and non-literal members are not exact values
    for raw in ("${jobs.cron}", "#{@config.cron}"):
        assert sv("cron", {"kind": "string", "value": raw}) == \
            {"kind": "cron", "value": raw, "schedule_status": "PARTIAL", "note": "property_placeholder"}
    assert sv("cron", {"kind": "name", "value": "CRON"})["schedule_status"] == "PARTIAL"
    assert sv("cron", {"kind": "string", "value": "0 *", "partial": True})["schedule_status"] == "PARTIAL"
    assert sv("cron", None) == {"kind": "cron", "value": None, "schedule_status": "UNRESOLVED"}


def test_scheduled_and_command_records(events):
    ev = events.EventFacts(language="rust", adapter="t@1")
    job = ev.scheduled(framework="tokio", file="m.rs", line=4, caller="m.rs#main", registrar="tokio::time::interval",
                       mechanism="imperative_call", target={"status": "EXACT", "symbol": "m.rs#tick"},
                       schedule=events.schedule_value("interval", 30), rule="tokio.interval", inputs=("t",))
    cmd = ev.command(framework="clap", file="m.rs", line=9, caller="m.rs#Cli", registrar="clap::Subcommand",
                     mechanism="annotation", target={"status": "EXACT", "symbol": "m.rs#Cli::Serve"},
                     command={"channel": "cli", "name": "serve", "path": "app serve", "path_status": "EXACT"},
                     rule="clap.subcommand", inputs=("t",), col=5)
    out = ev.finish()
    assert out["registrations"] == [job, cmd] and out["relations"] == [] and out["diagnostics"] == []
    assert (job["kind"], job["attributes"]["schedule"]["kind"], job["status"]) == ("SCHEDULED_ENTRY", "interval", "EXACT")
    assert (cmd["kind"], cmd["attributes"]["command"]["path"], cmd["site"]["col"]) == ("COMMAND_ENTRY", "app serve", 5)
