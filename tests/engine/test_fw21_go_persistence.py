# SPDX-License-Identifier: AGPL-3.0-only
"""GORM schemas: the ORM part of `framework/go_persistence.py` (`automigrate`, `gorm_embedding`,
`_gorm_entity`, `gorm_details`, and the `value_type` / `result_type` / `type_ref` helpers they use).

`gorm.io/gorm` is vendored, so `(*gorm.DB).AutoMigrate` is proven by the call's external identity and
`gorm.Model` / `*gorm.DB` by the file's import.

Covered: entities from `AutoMigrate(&T{}, ..)` (a type of another package, a constructor result) and
from embedding `gorm.Model`; table names (a literal `TableName()`, else the snake_case plural, which is
not exact); fields (with the columns `gorm.Model` adds); relations from field types and struct tags
(has many, belongs to, has one, many2many with its join table, an explicit foreignKey); hooks
(`BeforeCreate(tx *gorm.DB) error` ..); an `AutoMigrate` argument that is not a type literal.

Not reported: a struct embedding an application type named `Model`, an `AutoMigrate` method of an
application type, a hook-named method with another signature, a struct that is never migrated.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

GO_MOD = """module example.com/crm

go 1.22

require gorm.io/gorm v1.25.7
"""

MODULES_TXT = """# gorm.io/gorm v1.25.7
## explicit; go 1.18
gorm.io/gorm
"""

VENDOR_GORM = """package gorm

import "time"

type DeletedAt struct {
    Time  time.Time
    Valid bool
}

type Model struct {
    ID        uint
    CreatedAt time.Time
    UpdatedAt time.Time
    DeletedAt DeletedAt
}

type Config struct{}

type Dialector interface {
    Name() string
}

type DB struct {
    Error error
}

func Open(dialector Dialector, opts ...interface{}) (*DB, error) { return &DB{}, nil }

func (db *DB) AutoMigrate(dst ...interface{}) error { return nil }

func (db *DB) Create(value interface{}) *DB { return db }

func (db *DB) First(dest interface{}, conds ...interface{}) *DB { return db }
"""

USER_GO = """package models

import "gorm.io/gorm"

type User struct {
    gorm.Model
    Name    string
    Email   string `gorm:"uniqueIndex"`
    Orders  []Order
    Profile Profile
    Roles   []Role `gorm:"many2many:user_roles;"`
}

func (u *User) BeforeCreate(tx *gorm.DB) error {
    return nil
}

func (u *User) AfterFind(tx *gorm.DB) error {
    return nil
}

// BeforeSave has the name of a GORM hook but not its signature.
func (u *User) BeforeSave(reason string, force bool) error {
    return nil
}

func (u *User) DisplayName() string {
    return u.Name
}

type Profile struct {
    ID     uint
    UserID uint
    Bio    string
}

type Role struct {
    ID   uint
    Name string
}

// Settings is never migrated and embeds nothing: not an entity.
type Settings struct {
    Theme string
}
"""

ORDER_GO = """package models

import "gorm.io/gorm"

type Order struct {
    gorm.Model
    UserID uint
    User   User
    Total  int64
    Items  []LineItem `gorm:"foreignKey:OrderRef"`
}

func (Order) TableName() string {
    return "customer_orders"
}

func (o *Order) BeforeDelete(tx *gorm.DB) error {
    return nil
}

type LineItem struct {
    ID       uint
    OrderRef uint
    SKU      string
}

// ProductCategory is migrated nowhere: embedding gorm.Model makes it an entity.
type ProductCategory struct {
    gorm.Model
    Title string
}

type AuditLog struct {
    ID     uint
    Action string
}

// TableName depends on the environment: there is no single literal.
func (AuditLog) TableName() string {
    if archived {
        return "audit_logs_archive"
    }
    return "audit_logs"
}

var archived bool

func NewAuditLog() *AuditLog {
    return &AuditLog{}
}
"""

DATABASE_GO = """package database

import (
    "example.com/crm/internal/models"

    "gorm.io/gorm"
)

func Migrate(db *gorm.DB) error {
    return db.AutoMigrate(&models.User{}, &models.Order{}, &models.Profile{}, &models.Role{}, &models.LineItem{},
        models.NewAuditLog())
}

func MigrateExtra(db *gorm.DB, model interface{}) error {
    return db.AutoMigrate(model)
}
"""

# Same names, no GORM: an application `Model`, `DB` and `AutoMigrate`.
LEGACY_GO = """package legacy

type Model struct {
    ID int
}

type DB struct{}

type Invoice struct {
    Model
    Amount int
}

func (i *Invoice) BeforeCreate(tx *DB) error {
    return nil
}

type Receipt struct {
    ID int
}

type Migrator struct{}

func (m *Migrator) AutoMigrate(dst ...interface{}) error {
    return nil
}

func Run(m *Migrator) error {
    return m.AutoMigrate(&Invoice{}, &Receipt{})
}
"""

FILES = {
    "go.mod": GO_MOD,
    "vendor/modules.txt": MODULES_TXT,
    "vendor/gorm.io/gorm/gorm.go": VENDOR_GORM,
    "internal/models/user.go": USER_GO,
    "internal/models/order.go": ORDER_GO,
    "internal/database/database.go": DATABASE_GO,
    "internal/legacy/legacy.go": LEGACY_GO,
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw21-go-gorm")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw21-go-gorm")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


U, O = "internal/models/user.go#", "internal/models/order.go#"
MODEL_COLUMNS = ["CreatedAt", "DeletedAt", "ID", "UpdatedAt"]


def _line(rel, needle):
    hits = [i for i, ln in enumerate(FILES[rel].splitlines(), 1) if needle in ln]
    assert len(hits) == 1, (rel, needle, hits)
    return hits[0]


def _entities(fw):
    out = {}
    for d in fw["population"]["declarations"]:
        assert (d["kind"], d["framework"], d["language"], d["status"]) == ("ORM_ENTITY", "gorm", "go", "EXACT"), d
        assert d["symbol"] not in out
        out[d["symbol"]] = d
    return out


def _relations(fw, kind):
    return [r for r in fw["population"]["relations"] if r["kind"] == kind]


def test_gorm_is_detected(framework):
    assert framework["summary"]["frameworks_detected"] == ["gorm"]
    assert [(d["framework"], d["status"], d["scope"]) for d in framework["detections"]] == [("gorm", "EXACT", ".")]
    assert framework["summary"]["registrar_unproven_total"] == 0


def test_entities_are_the_migrated_types_and_the_model_embedders(framework):
    ents = _entities(framework)
    assert sorted(ents) == [
        O + "AuditLog", O + "LineItem", O + "Order", O + "ProductCategory",
        U + "Profile", U + "Role", U + "User"]
    assert framework["summary"]["declarations_by_kind"] == {"ORM_ENTITY": 7}
    # declared where the struct is, whatever registered it
    order = ents[O + "Order"]["evidence"]
    assert (order["file"], order["line"]) == ("internal/models/order.go", _line("internal/models/order.go", "type Order struct"))
    # a constructor result (`models.NewAuditLog()`) and a type nothing migrates but that embeds gorm.Model
    assert ents[O + "AuditLog"]["evidence"]["rule"] == "gorm.auto_migrate"
    assert ents[O + "ProductCategory"]["evidence"]["rule"] == "gorm.model_embedding"
    assert ents[O + "ProductCategory"]["evidence"]["marker"] == "gorm.Model"
    assert ents[U + "Profile"]["evidence"]["marker"] == "(*gorm.DB).AutoMigrate"


def test_table_names(framework):
    ents = _entities(framework)
    tables = {sym.split("#")[1]: (d["attributes"]["table"], d["attributes"]["table_status"], d["attributes"]["table_source"])
              for sym, d in ents.items()}
    assert tables == {
        "Order": ("customer_orders", "EXACT", "TableName"),
        # no TableName method: GORM's default naming, which a NamingStrategy may change
        "User": ("users", "PARTIAL", "naming_convention"),
        "Profile": ("profiles", "PARTIAL", "naming_convention"),
        "Role": ("roles", "PARTIAL", "naming_convention"),
        "LineItem": ("line_items", "PARTIAL", "naming_convention"),
        "ProductCategory": ("product_categories", "PARTIAL", "naming_convention"),
        # TableName() has two returns: no single literal, so the name is not exact
        "AuditLog": ("audit_logs", "PARTIAL", "naming_convention"),
    }


def test_entity_fields_include_the_columns_of_gorm_model(framework):
    ents = _entities(framework)
    fields = {sym.split("#")[1]: sorted(d["attributes"]["fields"]) for sym, d in ents.items()}
    assert fields["User"] == sorted(["Name", "Email", "Orders", "Profile", "Roles"] + MODEL_COLUMNS)
    assert fields["Order"] == sorted(["UserID", "User", "Total", "Items"] + MODEL_COLUMNS)
    assert fields["ProductCategory"] == sorted(["Title"] + MODEL_COLUMNS)
    assert fields["Profile"] == ["Bio", "ID", "UserID"]
    assert fields["LineItem"] == ["ID", "OrderRef", "SKU"]


def test_relations_from_field_types_and_tags(framework):
    rels = {(r["src"], r["attributes"]["field"]): r for r in _relations(framework, "ORM_RELATION")}
    got = {k: (r["dst"], r["attributes"]["cardinality"], r["attributes"]["owning_side"], r["attributes"].get("fk"),
               r["attributes"].get("join_table"), r["status"]) for k, r in rels.items()}
    assert got == {
        (U + "User", "Orders"): (O + "Order", "one_to_many", False, "UserID", None, "EXACT"),
        (U + "User", "Profile"): (U + "Profile", "one_to_one", False, "UserID", None, "EXACT"),
        (U + "User", "Roles"): (U + "Role", "many_to_many", True, None, "user_roles", "EXACT"),
        (O + "Order", "User"): (U + "User", "many_to_one", True, "UserID", None, "EXACT"),
        (O + "Order", "Items"): (O + "LineItem", "one_to_many", False, "OrderRef", None, "EXACT"),
    }
    assert rels[(O + "Order", "Items")]["attributes"]["tag"] == {"foreignKey": "OrderRef"}
    assert all(r["framework"] == "gorm" for r in rels.values())


def test_hooks_are_methods_with_the_gorm_signature(framework):
    regs = framework["population"]["registrations"]
    assert {(r["framework"], r["kind"]) for r in regs} == {("gorm", "LIFECYCLE_HOOK")}
    hooks = sorted((r["target"]["symbol"], r["attributes"]["lifecycle"]["owner"], r["attributes"]["lifecycle"]["phase"],
                    r["provenance"]["rule"], r["status"], r["site"]["line"]) for r in regs)
    u, o = "internal/models/user.go", "internal/models/order.go"
    assert hooks == [
        (O + "Order.BeforeDelete", O + "Order", "before_delete", "gorm.hook.BeforeDelete", "EXACT",
         _line(o, "BeforeDelete(tx *gorm.DB)")),
        (U + "User.AfterFind", U + "User", "after_find", "gorm.hook.AfterFind", "EXACT",
         _line(u, "AfterFind(tx *gorm.DB)")),
        (U + "User.BeforeCreate", U + "User", "before_create", "gorm.hook.BeforeCreate", "EXACT",
         _line(u, "BeforeCreate(tx *gorm.DB)")),
    ]
    life = sorted((r["src"], r["dst"], r["attributes"]["phase"]) for r in _relations(framework, "FRAMEWORK_LIFECYCLE"))
    assert life == [(O + "Order", O + "Order.BeforeDelete", "before_delete"),
                    (U + "User", U + "User.AfterFind", "after_find"),
                    (U + "User", U + "User.BeforeCreate", "before_create")]
    # `BeforeSave(reason string, force bool)` and an ordinary method are not hooks
    assert not [h for h in hooks if h[0].endswith((".BeforeSave", ".DisplayName", ".TableName"))]


def test_a_migrated_value_that_is_not_a_type_literal_is_a_diagnostic(framework):
    d = "internal/database/database.go"
    rows = [x for x in framework["population"]["diagnostics"] if x.get("framework") == "gorm"
            and x.get("reason") != "vendored_copy"]
    assert [(x["kind"], x["status"], x["reason"], x["raw"], x["site"]["file"], x["site"]["line"]) for x in rows] == [
        ("ORM_ENTITY", "UNRESOLVED", "parameter_value", "model", d, _line(d, "db.AutoMigrate(model)"))]


def test_application_types_named_like_gorm_are_not_entities(framework):
    dump = json.dumps(framework["population"])
    for name in ("legacy.go", "Invoice", "Receipt", "Migrator", "Settings"):
        assert name not in dump, name
