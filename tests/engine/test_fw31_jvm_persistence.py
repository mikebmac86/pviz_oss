# SPDX-License-Identifier: AGPL-3.0-only
"""Framework coverage: JVM persistence (analyzer/framework/jvm_persistence.py) and the shared ORM engine
(analyzer/framework/orm.py), Java.

One inline Gradle project, analyzed once:

JPA / Hibernate. `@Entity` classes become ORM_ENTITY declarations: the table is the `@Table(name)` literal
(EXACT) or the entity name (PARTIAL, a naming strategy may rename it); `@Embeddable` and `@MappedSuperclass`
keep their own kind; an entity with `org.hibernate.annotations.*` markers is reported for Hibernate. Field
annotations give ORM_RELATION rows (cardinality, owning side, `mappedBy` pairing, join column / join table);
a relation whose target is no entity is a diagnostics row. `@PrePersist` / `@PostLoad` are lifecycle hooks.

Spring Data. An interface reaching `org.springframework.data..Repository` (directly or through an internal
base interface) is bound to its domain type, and each derived-query method is parsed against the entity's
fields (nested through an embedded value and a relation, inherited from a mapped superclass); an unknown
property and a name that is no query are diagnostics rows; `@Query` methods are declared queries.

MyBatis. `@Mapper` methods are bound to their `@Select` / `@Insert` statement or to the statement of the
mapper XML; a method without a statement, a statement without a method and an XML naming no mapper are rows.

Look-alikes that must stay silent: an `@Entity` annotation and a `Repository` interface declared by the
repository itself.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
D = "src/main/java/shop/"
F = "src/main/java/shop/fake/"
M = "src/main/java/shop/mybatis/"
XML = "src/main/resources/mappers/CustomerMapper.xml"
XML_UNKNOWN = "src/main/resources/mappers/LegacyMapper.xml"

FILES = {
    "build.gradle":
        "plugins {\n    id 'java'\n}\n\n"
        "dependencies {\n"
        "    implementation 'org.springframework.boot:spring-boot-starter-data-jpa:3.2.0'\n"
        "    implementation 'jakarta.persistence:jakarta.persistence-api:3.1.0'\n"
        "    implementation 'org.hibernate.orm:hibernate-core:6.4.0.Final'\n"
        "    implementation 'org.mybatis:mybatis:3.5.15'\n"
        "}\n",
    D + "Audited.java":
        "package shop;\n\nimport jakarta.persistence.MappedSuperclass;\nimport java.time.Instant;\n\n"
        "@MappedSuperclass\npublic abstract class Audited {\n"
        "    protected Instant createdAt;\n}\n",
    D + "Address.java":
        "package shop;\n\nimport jakarta.persistence.Embeddable;\n\n"
        "@Embeddable\npublic class Address {\n"
        "    private String city;\n    private String zip;\n}\n",
    D + "Customer.java":
        "package shop;\n\n"
        "import jakarta.persistence.Embedded;\nimport jakarta.persistence.Entity;\nimport jakarta.persistence.Id;\n"
        "import jakarta.persistence.OneToMany;\nimport jakarta.persistence.PostLoad;\n"
        "import jakarta.persistence.PrePersist;\nimport jakarta.persistence.Table;\nimport java.util.List;\n\n"
        "@Entity\n@Table(name = \"customers\")\npublic class Customer extends Audited {\n"
        "    @Id\n    private Long id;\n"
        "    private String email;\n"
        "    private String lastName;\n"
        "    @Embedded\n    private Address address;\n"
        "    @OneToMany(mappedBy = \"customer\")\n    private List<Order> orders;\n\n"
        "    @PrePersist\n    void stamp() {\n    }\n\n"
        "    @PostLoad\n    void loaded() {\n    }\n\n"
        "    void plain() {\n    }\n}\n",
    D + "Order.java":
        "package shop;\n\n"
        "import jakarta.persistence.Entity;\nimport jakarta.persistence.Id;\nimport jakarta.persistence.JoinColumn;\n"
        "import jakarta.persistence.JoinTable;\nimport jakarta.persistence.ManyToMany;\n"
        "import jakarta.persistence.ManyToOne;\nimport jakarta.persistence.OneToOne;\nimport java.util.Set;\n\n"
        "@Entity(name = \"PurchaseOrder\")\npublic class Order {\n"
        "    @Id\n    private Long id;\n"
        "    private long total;\n"
        "    @ManyToOne\n    @JoinColumn(name = \"customer_id\")\n    private Customer customer;\n"
        "    @ManyToMany\n    @JoinTable(name = \"order_tags\")\n    private Set<Tag> tags;\n"
        "    @OneToOne\n    private Invoice invoice;\n}\n",
    D + "Tag.java":
        "package shop;\n\nimport jakarta.persistence.Entity;\nimport jakarta.persistence.Id;\n"
        "import org.hibernate.annotations.Immutable;\n\n"
        "@Entity\n@Immutable\npublic class Tag {\n"
        "    @Id\n    private Long id;\n    private String label;\n}\n",
    # not an entity: the relation naming it is not an ORM relation
    D + "Invoice.java": "package shop;\n\npublic class Invoice {\n    private long amount;\n}\n",
    D + "CustomerRepository.java":
        "package shop;\n\n"
        "import java.time.Instant;\nimport java.util.List;\nimport java.util.Optional;\n"
        "import org.springframework.data.jpa.repository.JpaRepository;\n"
        "import org.springframework.data.jpa.repository.Query;\n\n"
        "public interface CustomerRepository extends JpaRepository<Customer, Long> {\n"
        "    Optional<Customer> findByEmail(String email);\n\n"
        "    List<Customer> findByLastNameIgnoreCaseOrderByEmailDesc(String lastName);\n\n"
        "    List<Customer> findByAddressCity(String city);\n\n"
        "    long countByCreatedAtAfter(Instant since);\n\n"
        "    List<Customer> findByNickname(String nickname);\n\n"
        "    @Query(\"select c from Customer c\")\n    List<Customer> everyone();\n\n"
        "    void refresh();\n}\n",
    D + "BaseRepository.java":
        "package shop;\n\nimport org.springframework.data.repository.CrudRepository;\n\n"
        "public interface BaseRepository<T> extends CrudRepository<T, Long> {\n}\n",
    D + "OrderRepository.java":
        "package shop;\n\nimport java.util.List;\n\n"
        "public interface OrderRepository extends BaseRepository<Order> {\n"
        "    List<Order> findTop3ByCustomerEmail(String email);\n\n"
        "    boolean existsByTotalGreaterThanAndTagsLabelIn(long total, List<String> labels);\n}\n",
    # look-alikes declared by the repository itself
    F + "Entity.java": "package shop.fake;\n\npublic @interface Entity {\n}\n",
    F + "Ghost.java": "package shop.fake;\n\n@Entity\npublic class Ghost {\n    private String name;\n}\n",
    F + "Repository.java": "package shop.fake;\n\npublic interface Repository<T> {\n}\n",
    F + "GhostRepository.java":
        "package shop.fake;\n\npublic interface GhostRepository extends Repository<Ghost> {\n"
        "    Ghost findByName(String name);\n}\n",
    M + "CustomerMapper.java":
        "package shop.mybatis;\n\n"
        "import java.util.List;\nimport org.apache.ibatis.annotations.Insert;\n"
        "import org.apache.ibatis.annotations.Mapper;\nimport org.apache.ibatis.annotations.Select;\n"
        "import shop.Customer;\n\n"
        "@Mapper\npublic interface CustomerMapper {\n"
        "    @Select(\"SELECT id, email FROM customers WHERE id = #{id}\")\n    Customer findById(long id);\n\n"
        "    @Insert(\"INSERT INTO customers (email) VALUES (#{email})\")\n    int insert(Customer customer);\n\n"
        "    List<Customer> search(String term);\n\n"
        "    int orphan();\n}\n",
    XML:
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<!DOCTYPE mapper PUBLIC \"-//mybatis.org//DTD Mapper 3.0//EN\" \"http://mybatis.org/dtd/mybatis-3-mapper.dtd\">\n"
        "<mapper namespace=\"shop.mybatis.CustomerMapper\">\n"
        "  <select id=\"search\" resultType=\"shop.Customer\">\n"
        "    SELECT c.id FROM customers c JOIN order_lines l ON l.customer_id = c.id WHERE c.email LIKE #{term}\n"
        "  </select>\n"
        "  <delete id=\"purge\">\n    DELETE FROM customers WHERE id = #{id}\n  </delete>\n"
        "</mapper>\n",
    XML_UNKNOWN:
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
        "<mapper namespace=\"shop.mybatis.LegacyMapper\">\n"
        "  <select id=\"all\">SELECT 1 FROM legacy</select>\n"
        "</mapper>\n",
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
    tmp = tmp_path_factory.mktemp("fw31")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    work = tmp / "work"
    os.environ["PVIZ_WORK_DIR"] = str(work)
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw31-jvm-persistence")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    section = bundle["framework"]
    assert section["population"]["embedded"] is True and section["population"]["complete"] is True
    return section


def _sym(rel, fq):
    return f"{rel}#{fq}"


CUSTOMER = _sym(D + "Customer.java", "shop.Customer")
ORDER = _sym(D + "Order.java", "shop.Order")
TAG = _sym(D + "Tag.java", "shop.Tag")
CUSTOMER_REPO = _sym(D + "CustomerRepository.java", "shop.CustomerRepository")
ORDER_REPO = _sym(D + "OrderRepository.java", "shop.OrderRepository")
MAPPER = _sym(M + "CustomerMapper.java", "shop.mybatis.CustomerMapper")


def _decls(fw, kind):
    return {d["symbol"]: d for d in fw["population"]["declarations"] if d["kind"] == kind}


def _rels(fw, kind):
    return [r for r in fw["population"]["relations"] if r["kind"] == kind]


def _binding(fw, src):
    hits = [r for r in _rels(fw, "GENERATED_BINDING") if r["src"] == src]
    assert len(hits) == 1, (src, hits)
    assert hits[0]["status"] == "EXACT" and hits[0]["attributes"]["binding_status"] == "EXACT", hits[0]
    return hits[0]


def _diag(fw, reason, raw):
    hits = [d for d in fw["population"]["diagnostics"] if d.get("reason") == reason and d.get("raw") == raw]
    assert len(hits) == 1, (reason, raw, fw["population"]["diagnostics"])
    return hits[0]


def test_frameworks_are_detected_from_manifest_and_imports(fw):
    status = {d["framework"]: d["status"] for d in fw["population"]["detections"]}
    for key in ("jakarta_persistence", "hibernate", "spring_data", "mybatis"):
        assert status.get(key) == "EXACT", status
    assert {"jakarta_persistence", "hibernate", "spring_data", "mybatis"} <= set(fw["summary"]["frameworks_detected"])
    assert fw["summary"]["declarations_by_kind"] == {"ORM_ENTITY": 5, "MAPPED_STATEMENT": 4}


def test_entities_tables_and_kinds(fw):
    ents = _decls(fw, "ORM_ENTITY")
    assert set(ents) == {CUSTOMER, ORDER, TAG, _sym(D + "Address.java", "shop.Address"),
                         _sym(D + "Audited.java", "shop.Audited")}
    c = ents[CUSTOMER]
    assert (c["framework"], c["status"], c["language"]) == ("jakarta_persistence", "EXACT", "java")
    assert c["attributes"] == {"entity_kind": "model", "table": "customers", "table_status": "EXACT",
                               "table_source": "@Table(name)",
                               "fields": ["address", "email", "id", "lastName", "orders"]}
    assert c["evidence"]["marker"] == "jakarta.persistence.Entity" and c["evidence"]["file"] == D + "Customer.java"
    # no @Table: the entity name, which a naming strategy may rename
    o = ents[ORDER]["attributes"]
    assert (o["table"], o["table_status"], o["table_source"]) == ("PurchaseOrder", "PARTIAL", "entity_name_default")
    assert ents[_sym(D + "Address.java", "shop.Address")]["attributes"]["entity_kind"] == "embeddable"
    assert "table" not in ents[_sym(D + "Address.java", "shop.Address")]["attributes"]
    assert ents[_sym(D + "Audited.java", "shop.Audited")]["attributes"]["entity_kind"] == "mapped_superclass"


def test_hibernate_marker_selects_the_hibernate_framework(fw):
    t = _decls(fw, "ORM_ENTITY")[TAG]
    assert t["framework"] == "hibernate" and t["evidence"]["rule"] == "hibernate.entity"
    assert (t["attributes"]["table"], t["attributes"]["table_status"]) == ("Tag", "PARTIAL")


def test_relations_between_entities(fw):
    rels = {(r["src"], r["attributes"]["field"]): r for r in _rels(fw, "ORM_RELATION")}
    assert set(rels) == {(CUSTOMER, "orders"), (ORDER, "customer"), (ORDER, "tags")}
    inverse = rels[(CUSTOMER, "orders")]
    assert inverse["dst"] == ORDER and inverse["status"] == "EXACT"
    assert inverse["attributes"] == {"field": "orders", "cardinality": "one_to_many", "owning_side": False,
                                     "mapped_by": "customer", "inverse_field": "customer"}
    owning = rels[(ORDER, "customer")]
    assert owning["dst"] == CUSTOMER
    assert owning["attributes"] == {"field": "customer", "cardinality": "many_to_one", "owning_side": True,
                                    "fk": "customer_id"}
    many = rels[(ORDER, "tags")]
    assert many["dst"] == TAG
    assert many["attributes"] == {"field": "tags", "cardinality": "many_to_many", "owning_side": True,
                                  "join_table": "order_tags"}


def test_a_relation_to_a_non_entity_is_a_diagnostics_row_not_an_edge(fw):
    d = _diag(fw, "relation_target_not_entity", ORDER + ".invoice")
    assert (d["kind"], d["status"], d["framework"]) == ("ORM_RELATION", "UNRESOLVED", "jakarta_persistence")
    assert d["target"] == _sym(D + "Invoice.java", "shop.Invoice")
    assert not [r for r in _rels(fw, "ORM_RELATION") if "Invoice" in r["dst"]]


def test_entity_callbacks_are_lifecycle_hooks(fw):
    hooks = {r["target"]["symbol"]: r for r in fw["population"]["registrations"] if r["kind"] == "LIFECYCLE_HOOK"}
    assert set(hooks) == {CUSTOMER + ".stamp", CUSTOMER + ".loaded"}
    pre = hooks[CUSTOMER + ".stamp"]
    assert (pre["framework"], pre["status"], pre["provenance"]["rule"]) == \
        ("jakarta_persistence", "EXACT", "jakarta_persistence.PrePersist")
    assert pre["site"]["file"] == D + "Customer.java" and pre["site"]["registrar"] == "jakarta.persistence.PrePersist"
    assert pre["attributes"]["lifecycle"] == {"phase": "pre_persist", "rank": 1, "owner": CUSTOMER,
                                              "contract": "jakarta.persistence.PrePersist", "entity_callback": True}
    assert hooks[CUSTOMER + ".loaded"]["attributes"]["lifecycle"]["phase"] == "post_load"
    order = {r["dst"]: r["order"] for r in _rels(fw, "FRAMEWORK_LIFECYCLE") if r["src"] == CUSTOMER}
    assert order == {CUSTOMER + ".stamp": 1, CUSTOMER + ".loaded": 7}


def test_repository_is_bound_to_its_domain_type(fw):
    b = _binding(fw, CUSTOMER_REPO)
    assert b["dst"] == CUSTOMER and b["framework"] == "spring_data"
    assert b["attributes"]["binding"] == "repository_domain"
    assert b["attributes"]["base"] == "org.springframework.data.jpa.repository.JpaRepository"
    assert b["attributes"]["id_type"] == "Long" and b["attributes"]["domain_is_entity"] is True
    assert b["attributes"]["generator"] == "spring_data_repository_proxy"
    # through an internal generic base interface: the domain type is the argument written on the repository
    via_base = _binding(fw, ORDER_REPO)
    assert via_base["dst"] == ORDER
    assert via_base["attributes"]["base"] == "org.springframework.data.repository.CrudRepository"


def test_repository_proxy_is_a_di_provider(fw):
    provs = {r["target"]["symbol"]: r for r in fw["population"]["registrations"] if r["kind"] == "DI_PROVIDER"}
    r = provs[CUSTOMER_REPO]
    assert (r["framework"], r["status"], r["provenance"]["rule"]) == ("spring_data", "EXACT", "spring_data.repository_proxy")
    assert r["target"]["target_kind"] == "type"
    assert r["attributes"]["di"]["provided_types"] == [CUSTOMER_REPO]
    assert r["attributes"]["di"]["names"] == ["customerRepository"]
    m = provs[MAPPER]
    assert (m["framework"], m["provenance"]["rule"]) == ("mybatis", "mybatis.mapper_proxy")


def test_a_repository_behind_its_own_base_interface_is_the_provider_and_the_generic_base_is_not(fw):
    """`OrderRepository extends BaseRepository<Order>`, `BaseRepository<T> extends CrudRepository<T, Long>`: the
    bean is OrderRepository; the generic base is neither a bean nor a problem to report."""
    providers = {r["target"]["symbol"] for r in fw["population"]["registrations"]
                 if r["kind"] == "DI_PROVIDER" and r["provenance"]["rule"] == "spring_data.repository_proxy"}
    assert any(sym.endswith("OrderRepository") for sym in providers), providers
    assert not any(sym.endswith("BaseRepository") for sym in providers), providers
    assert not [d for d in fw["population"]["diagnostics"] if "BaseRepository" in str(d.get("raw"))]



def test_derived_queries_resolve_properties(fw):
    q = _binding(fw, CUSTOMER_REPO + ".findByEmail")["attributes"]["query"]
    assert q == {"query_kind": "derived_query", "subject": "find", "status": "EXACT",
                 "predicates": [{"property": "Email", "path": ["email"], "operator": "SIMPLE_PROPERTY",
                                 "or_group": 0, "status": "EXACT"}]}
    q = _binding(fw, CUSTOMER_REPO + ".findByLastNameIgnoreCaseOrderByEmailDesc")["attributes"]["query"]
    assert q["predicates"] == [{"property": "LastName", "path": ["lastName"], "operator": "SIMPLE_PROPERTY",
                                "or_group": 0, "ignore_case": True, "status": "EXACT"}]
    assert q["order_by"] == [{"property": "Email", "path": ["email"], "direction": "DESC", "status": "EXACT"}]
    # nested through the embedded value
    q = _binding(fw, CUSTOMER_REPO + ".findByAddressCity")["attributes"]["query"]
    assert q["predicates"][0]["path"] == ["address", "city"] and q["status"] == "EXACT"
    # a field inherited from the mapped superclass, with an operator keyword
    q = _binding(fw, CUSTOMER_REPO + ".countByCreatedAtAfter")["attributes"]["query"]
    assert q["subject"] == "count"
    assert (q["predicates"][0]["path"], q["predicates"][0]["operator"]) == (["createdAt"], "AFTER")
    # nested through relations, limit, And
    q = _binding(fw, ORDER_REPO + ".findTop3ByCustomerEmail")["attributes"]["query"]
    assert q["limit"] == 3 and q["predicates"][0]["path"] == ["customer", "email"]
    q = _binding(fw, ORDER_REPO + ".existsByTotalGreaterThanAndTagsLabelIn")["attributes"]["query"]
    assert q["subject"] == "exists"
    assert [(p["path"], p["operator"], p["or_group"]) for p in q["predicates"]] == \
        [(["total"], "GREATER_THAN", 0), (["tags", "label"], "IN", 0)]
    for src in (CUSTOMER_REPO + ".findByEmail", ORDER_REPO + ".findTop3ByCustomerEmail"):
        assert _binding(fw, src)["attributes"]["binding"] == "query_method"
    assert _binding(fw, ORDER_REPO + ".findTop3ByCustomerEmail")["dst"] == ORDER


def test_declared_query_method(fw):
    b = _binding(fw, CUSTOMER_REPO + ".everyone")
    assert b["dst"] == CUSTOMER
    assert b["attributes"]["query"] == {"query_kind": "declared_query",
                                        "annotation": "org.springframework.data.jpa.repository.Query"}


def test_unknown_property_and_non_query_names_are_diagnostics_rows(fw):
    d = _diag(fw, "derived_query_unknown_property", "findByNickname")
    assert (d["framework"], d["kind"], d["status"]) == ("spring_data", "GENERATED_BINDING", "UNRESOLVED")
    assert d["unknown"] == ["Nickname"]
    assert d["site"] == {"file": D + "CustomerRepository.java", "caller_symbol": CUSTOMER_REPO + ".findByNickname"}
    d = _diag(fw, "derived_query_unparsed", "refresh")
    assert d["site"]["caller_symbol"] == CUSTOMER_REPO + ".refresh"
    bound = {r["src"] for r in _rels(fw, "GENERATED_BINDING")}
    assert CUSTOMER_REPO + ".findByNickname" not in bound and CUSTOMER_REPO + ".refresh" not in bound


def test_mybatis_statements_and_bindings(fw):
    st = _decls(fw, "MAPPED_STATEMENT")
    select, insert = MAPPER + ".findById:@Select", MAPPER + ".insert:@Insert"
    search, purge = XML + "#shop.mybatis.CustomerMapper.search", XML + "#shop.mybatis.CustomerMapper.purge"
    assert set(st) == {select, insert, search, purge}
    assert st[select]["attributes"] == {"statement_kind": "select", "source": "annotation", "id": "findById",
                                        "namespace": "shop.mybatis.CustomerMapper", "tables": ["customers"],
                                        "entities": [CUSTOMER]}
    assert st[insert]["attributes"]["statement_kind"] == "insert" and st[insert]["attributes"]["tables"] == ["customers"]
    # the XML statement (a DOCTYPE with a public id only is tolerated); table names joined to entity tables
    assert st[search]["attributes"]["source"] == "xml" and st[search]["evidence"]["file"] == XML
    assert st[search]["attributes"]["tables"] == ["customers", "order_lines"]
    assert st[search]["attributes"]["entities"] == [CUSTOMER]
    assert st[purge]["attributes"]["statement_kind"] == "delete"
    for method, statement, source in (("findById", select, "annotation"), ("insert", insert, "annotation"),
                                      ("search", search, "xml")):
        b = _binding(fw, f"{MAPPER}.{method}")
        assert (b["dst"], b["framework"]) == (statement, "mybatis")
        assert b["attributes"]["binding"] == "mapped_statement" and b["attributes"]["source"] == source
        assert b["attributes"]["generator"] == "mybatis_mapper_proxy"


def test_mybatis_unmatched_method_statement_and_namespace(fw):
    d = _diag(fw, "mapper_statement_missing", "shop.mybatis.CustomerMapper.orphan")
    assert (d["framework"], d["status"]) == ("mybatis", "UNRESOLVED")
    assert d["site"]["caller_symbol"] == MAPPER + ".orphan"
    d = _diag(fw, "string_target_unmatched", XML + "#shop.mybatis.CustomerMapper.purge")
    assert d["rule"].endswith("mybatis.statement_without_method") and d["site"] == {"file": XML}
    d = _diag(fw, "string_target_unmatched", "shop.mybatis.LegacyMapper")
    assert d["rule"].endswith("mybatis.namespace") and d["site"] == {"file": XML_UNKNOWN}
    assert MAPPER + ".orphan" not in {r["src"] for r in _rels(fw, "GENERATED_BINDING")}


def test_same_named_local_annotation_and_interface_prove_nothing(fw):
    text = json.dumps(fw["population"])
    for name in ("shop.fake.Ghost", "GhostRepository", "shop/fake/"):
        assert name not in text, name
