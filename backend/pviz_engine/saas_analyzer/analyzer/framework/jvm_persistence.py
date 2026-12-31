# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/jvm_persistence.py
"""
JVM persistence, generated components and FXML bindings (FW-25 / FW-26,
campaign PVIZ-FRAMEWORK-20261020, pass F06), Java and Kotlin.

Registrar proof = the annotation / supertype fully qualified identity
(javaparser / kotlinparser annotation facts, the F03 import-proven type
resolution reused through the F05 owner model): a same-named local
`@Entity` / `Repository<T>` proves nothing.

JPA / Hibernate  `@Entity` (jakarta / javax) -> ORM_ENTITY (framework
        `hibernate` when the entity carries `org.hibernate.annotations.*`
        markers, else `jakarta_persistence`); table = literal `@Table(name)`
        (EXACT) else the entity name (`@Entity(name)` / simple class name,
        PARTIAL: a physical naming strategy may rename it); `@Embeddable` /
        `@MappedSuperclass` are entity_kind embeddable / mapped_superclass.
        Relations from field annotations `@OneToMany / @ManyToOne /
        @OneToOne / @ManyToMany` (collection element type for to-many),
        `mappedBy` (inverse side), `@JoinColumn(name)` (fk), `@JoinTable(name)`.
        Kotlin entities: annotated primary-constructor parameters (names and
        types by a bounded scan of the class header: kotlinparser emits
        parameter annotations by index only). Entity callbacks `@PrePersist ..
        @PostLoad` -> LIFECYCLE_HOOK.
Spring Data  an interface whose (internal chain of) supertypes reaches
        `org.springframework.data.**Repository<T, ID>`: GENERATED_BINDING
        repository -> domain type T (the runtime proxy), one GENERATED_BINDING
        per derived-query method (orm.derived_query grammar, properties
        resolved against T's fields; unknown property -> UNRESOLVED
        `derived_query_unknown_property` row) or `@Query` method
        (query_kind declared_query). The repository is a DI provider (the
        proxy bean): jvm_declarative adds it through `repository_providers`
        so injections of the repository resolve.
MyBatis  `@Mapper` interfaces (DI providers, `repository_providers`) and
        mapper XML (`<mapper namespace="fq">` + select / insert / update /
        delete ids; a PUBLIC / SYSTEM DOCTYPE without internal subset is
        stripped, documents with ENTITY declarations are not read) and
        `@Select / @Insert / @Update / @Delete` methods -> MAPPED_STATEMENT
        declarations (literal SQL table names joined to entity tables);
        GENERATED_BINDING mapper method -> its statement; a method with no
        statement / a statement with no method are diagnostics rows.
Dagger / Hilt  `@dagger.Component` T -> its generated `Dagger<T>` when the
        class is in the tree with a `@Generated("dagger..")` marker
        (GENERATED_BINDING + GENERATED_FILE), else `generated_absent`; Hilt
        `@HiltAndroidApp` A -> RUNTIME_ENTRY (entry_kind hilt_application:
        the DI root the Android runtime instantiates) + generated `Hilt_A`
        binding / `generated_absent`; `@AndroidEntryPoint` X -> generated
        `Hilt_X` binding / `generated_absent`.
JavaFX FXML  `fx:controller` classes and `on*="#handler"` attributes ->
        EVENT_SUBSCRIBER (bus javafx_fxml) targeting the controller method
        (overloads AMBIGUOUS, missing UNRESOLVED, `$expr` handlers
        UNRESOLVED dynamic_expression); an unknown controller class is a
        `string_target_unmatched` row.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from analyzer.framework import idl
from analyzer.framework.events import EventFacts
from analyzer.framework.orm import OrmFacts, derived_query, uncap
from analyzer_store import framework_facts as ff

ADAPTER = "jvm.persistence@1"
JPA = ("jakarta.persistence", "javax.persistence")
ENTITY = {f"{p}.Entity" for p in JPA}
TABLE = {f"{p}.Table" for p in JPA}
EMBEDDABLE = {f"{p}.Embeddable" for p in JPA}
MAPPED_SUPER = {f"{p}.MappedSuperclass" for p in JPA}
RELATIONS = {f"{p}.{n}": c for p in JPA for n, c in (("OneToMany", "one_to_many"), ("ManyToOne", "many_to_one"),
                                                      ("OneToOne", "one_to_one"), ("ManyToMany", "many_to_many"))}
JOIN_COLUMN = {f"{p}.JoinColumn" for p in JPA}
JOIN_TABLE = {f"{p}.JoinTable" for p in JPA}
EMBEDDED = {f"{p}.Embedded" for p in JPA} | {f"{p}.EmbeddedId" for p in JPA}
CALLBACKS = {f"{p}.{n}": (snake, rank) for p in JPA for n, snake, rank in (
    ("PrePersist", "pre_persist", 1), ("PostPersist", "post_persist", 2), ("PreUpdate", "pre_update", 3),
    ("PostUpdate", "post_update", 4), ("PreRemove", "pre_remove", 5), ("PostRemove", "post_remove", 6),
    ("PostLoad", "post_load", 7))}
SD_QUERY = {"org.springframework.data.jpa.repository.Query", "org.springframework.data.mongodb.repository.Query",
            "org.springframework.data.jdbc.repository.query.Query", "org.springframework.data.r2dbc.repository.Query"}
MB = "org.apache.ibatis.annotations"
MB_MAPPER = f"{MB}.Mapper"
MB_STATEMENTS = {f"{MB}.{n}": n.lower() for n in ("Select", "Insert", "Update", "Delete")}
DAGGER_COMPONENT = "dagger.Component"
HILT_APP = "dagger.hilt.android.HiltAndroidApp"
HILT_ENTRY = "dagger.hilt.android.AndroidEntryPoint"
GENERATED_ANNS = {"javax.annotation.processing.Generated", "javax.annotation.Generated", "jakarta.annotation.Generated"}
EXTRA_KNOWN = (ENTITY | TABLE | EMBEDDABLE | MAPPED_SUPER | set(RELATIONS) | JOIN_COLUMN | JOIN_TABLE | EMBEDDED
               | set(CALLBACKS) | SD_QUERY | {MB_MAPPER} | set(MB_STATEMENTS) | {DAGGER_COMPONENT, HILT_APP, HILT_ENTRY}
               | GENERATED_ANNS)
MAX_XML_BYTES = 1_000_000
_DOCTYPE = re.compile(rb"<!DOCTYPE[^\[>]*>")


def _is_data_repository(fq: str) -> bool:
    return fq.startswith("org.springframework.data.") and fq.rsplit(".", 1)[-1].endswith("Repository")


def _is_type_variable(written: Optional[str]) -> bool:
    """`T`, `ID`, `E2`: the domain argument of a generic intermediate repository
    (`interface BaseRepository<T> extends CrudRepository<T, Long>`), which is not a repository bean itself."""
    return bool(re.fullmatch(r"[A-Z][A-Z0-9]{0,2}", str(written or "").strip()))


def _generic_args(raw: Optional[str]) -> List[str]:
    m = re.match(r"^[^<]*<(.*)>\s*$", str(raw or "").strip())
    if not m:
        return []
    out, depth, cur = [], 0, ""
    for ch in m.group(1):
        if ch == "<":
            depth += 1
        elif ch == ">":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _str(ann: Optional[Mapping[str, Any]], *names: str) -> Tuple[Optional[str], str]:
    """(literal, status) of an annotation member: EXACT literal, UNRESOLVED
    when present but not literal / absent (None, UNRESOLVED)."""
    if ann is None:
        return None, ff.UNRESOLVED
    members = ann.get("members") or {}
    for n in names:
        m = members.get(n)
        if isinstance(m, Mapping):
            if m.get("kind") == "string" and m.get("value") is not None:
                return str(m["value"]), ff.EXACT
            return None, ff.UNRESOLVED
    return None, "ABSENT"


def safe_xml(data: bytes) -> Optional[Any]:
    """ElementTree root of a bounded XML document; a DOCTYPE with an external
    id only is removed (never fetched), internal subsets / ENTITY are refused."""
    import xml.etree.ElementTree as ET

    if len(data) > MAX_XML_BYTES or b"<!ENTITY" in data:
        return None
    data = _DOCTYPE.sub(b"", data)
    if b"<!DOCTYPE" in data:
        return None
    try:
        return ET.fromstring(data)
    except Exception:
        return None


# ---------------------------------------------------------------------------
# DI providers for repository / mapper proxies (called by jvm_declarative)
# ---------------------------------------------------------------------------

def repository_providers(model: Any, language: str) -> List[Any]:
    """Spring Data repositories and MyBatis `@Mapper` interfaces as DI
    providers of their own type (the runtime proxy bean). `model` is the
    jvm_declarative `_Java` / `_Kotlin` instance (types, resolve_type, anns)."""
    from analyzer.framework.declarative import Provider

    out: List[Any] = []
    pc = model.pc

    def provider(fw: str, fid: str, fq: str, registrar: str, rule: str) -> None:
        tid = model.types.type_id(fq)
        if not tid or not model.detected(fw, fid):
            return
        provided = tuple(sorted({k for k in (model.types.type_id(t) for t in model.types.closure(fq)) if k}))
        out.append(Provider(framework=fw, language=language, mechanism="type_contract" if fw == "spring_data"
                            else "annotation", file=fid, line=None, symbol=tid, target_kind="type", provided=provided,
                            provided_status=ff.EXACT, registrar=registrar, rule=rule,
                            inputs=(f"{'javaparser' if language == 'java' else 'kotlinparser'}.supertypes",),
                            adapter=ADAPTER, names=(uncap(fq.rsplit(".", 1)[-1]),)))

    # interface -> (file, the supertypes as written). A repository may reach Spring Data's interface through a
    # base interface of the repository's own (`OrderRepository extends BaseRepository<Order>`): it is the bean;
    # the generic base (`BaseRepository<T> extends CrudRepository<T, Long>`) is not.
    supers: Dict[str, Tuple[str, List[str]]] = {}
    for fid in sorted(pc):
        pf = pc[fid]
        if language == "java":
            for ent in getattr(pf, "type_interfaces", None) or ():
                if isinstance(ent, Mapping) and ent.get("type_kind") == "interface" and ent.get("owner_fq"):
                    supers[str(ent["owner_fq"])] = (fid, [str(si.get("raw") or si.get("fq") or "")
                                                          for si in ent.get("superinterfaces") or ()
                                                          if isinstance(si, Mapping)])
        else:
            for c in getattr(pf, "interfaces", None) or ():
                if getattr(c, "fq_name", None):
                    supers[str(c.fq_name)] = (fid, [str(st) for st in getattr(c, "super_types", None) or ()])

    def resolve(fid: str, owner: str, written: str) -> Tuple[Optional[str], Optional[str]]:
        return model.resolve_type(fid, owner, written) if language == "java" else model.resolve_type(fid, written)

    def repo_base(owner: str, depth: int = 0) -> Optional[Tuple[str, Optional[str]]]:
        """(Spring Data interface, the domain argument as written at the nearest generic level) or None."""
        fid, written = supers.get(owner, ("", []))
        for w in written:
            k, fq = resolve(fid, owner, w)
            if k == "external" and fq and _is_data_repository(fq):
                return fq, (_generic_args(w) or [None])[0]
        if depth < 4:
            for w in written:
                k, fq = resolve(fid, owner, w)
                if k == "internal" and fq in supers:
                    hit = repo_base(str(fq), depth + 1)
                    if hit is not None:
                        args = _generic_args(w)
                        return hit[0], (args[0] if args else hit[1])
        return None

    for owner in sorted(supers):
        hit = repo_base(owner)
        if hit is not None and not _is_type_variable(hit[1]):
            provider("spring_data", supers[owner][0], owner, hit[0], "spring_data.repository_proxy")
    for fid in sorted(pc):
        pf = pc[fid]
        if language == "java":
            facts = getattr(pf, "annotation_facts", None) or ()
        else:
            raw = getattr(pf, "raw", None) or {}
            facts = raw.get("annotation_facts") if isinstance(raw, Mapping) else ()
        for f in facts or ():
            if isinstance(f, Mapping) and f.get("target_kind") == "type":
                if any(fq == MB_MAPPER for fq, _a in model.anns(fid, f)):
                    provider("mybatis", fid, str(f.get("owner_fq") or ""), MB_MAPPER, "mybatis.mapper_proxy")
    return out


# ---------------------------------------------------------------------------
# adapter
# ---------------------------------------------------------------------------

class _Type:
    __slots__ = ("fq", "file", "kind", "anns", "fields", "field_names", "methods", "isupers", "esupers", "line")

    def __init__(self, fq: str, file: str) -> None:
        self.fq, self.file = fq, file
        self.kind = "class"
        self.anns: List[Tuple[str, Mapping[str, Any]]] = []
        self.fields: Dict[str, Dict[str, Any]] = {}     # name -> {type, anns, line}
        self.field_names: Optional[Set[str]] = None
        self.methods: List[Dict[str, Any]] = []
        self.isupers: List[Tuple[str, Optional[str]]] = []   # (internal fq, raw)
        self.esupers: List[Tuple[str, Optional[str]]] = []   # (external fq, raw)
        self.line: Optional[int] = None


class _Persist:
    def __init__(self, *, language: str, parse_cache: Mapping[str, Any], detection: Any,
                 scan_root: Optional[Path]) -> None:
        self.language = language
        self.pc = parse_cache
        self.detection = detection
        self.root = Path(scan_root) if scan_root else None
        self.types: Dict[str, _Type] = {}
        self.orm = OrmFacts(language=language, adapter=ADAPTER)
        self.ev = EventFacts(language=language, adapter=ADAPTER)
        self.regs: List[Dict[str, Any]] = []
        self.rels: List[Dict[str, Any]] = []
        self.decls: List[Dict[str, Any]] = []
        self.diags: List[Dict[str, Any]] = []
        from analyzer.framework import jvm_runtime_hooks as jrh

        if language == "java":
            self.h = jrh._JavaHooks(parse_cache, self.detected, detection, scan_root)
            self.model = self.h.j
        else:
            self.h = jrh._KotlinHooks(parse_cache, self.detected, detection, scan_root)
            self.model = self.h.k
        self.inputs = (f"{'javaparser' if language == 'java' else 'kotlinparser'}.annotation_facts",
                       f"{'java' if language == 'java' else 'kotlin'}.imports")
        self._build()

    def detected(self, fw: str, rel: str) -> bool:
        return bool(self.detection is not None and self.detection.detected_for_file(fw, rel, "maven"))

    def type_id(self, fq: str) -> Optional[str]:
        return self.h.type_id(fq)

    def resolve(self, fid: str, owner: str, written: Optional[str]) -> Tuple[Optional[str], Optional[str]]:
        return self.h.resolve(fid, owner, written)

    # ------------------------------------------------------------------ model
    def _build(self) -> None:
        for fq, o in self.h.owners.items():
            t = _Type(fq, o.file)
            t.anns, t.methods, t.line = list(o.type_anns), list(o.methods), o.line
            t.isupers = [(s, None) for s in o.internal_supers]
            t.esupers = list(o.external_supers)
            self.types[fq] = t
        if self.language == "java":
            self._build_java()
        else:
            self._build_kotlin()

    def _build_java(self) -> None:
        for fid in sorted(self.pc):
            pf = self.pc[fid]
            for ent in getattr(pf, "type_interfaces", None) or ():
                if isinstance(ent, Mapping) and ent.get("owner_fq") in self.types:
                    t = self.types[str(ent["owner_fq"])]
                    t.kind = str(ent.get("type_kind") or "class")
                    # keep the raw generic text of internal superinterfaces
                    raws = {str(si.get("fq") or ""): si.get("raw") for si in ent.get("superinterfaces") or ()
                            if isinstance(si, Mapping)}
                    t.isupers = [(s, raws.get(s) or r) for s, r in t.isupers]
            owners_here = [fq for fq, t in self.types.items() if t.file == fid]
            names = [str(x) for x in getattr(pf, "fields", None) or ()]
            if len(owners_here) == 1 and names:
                self.types[owners_here[0]].field_names = set(names)
            for f in getattr(pf, "annotation_facts", None) or ():
                if not isinstance(f, Mapping) or f.get("target_kind") != "field":
                    continue
                t = self.types.get(str(f.get("owner_fq") or ""))
                if t is None:
                    continue
                t.fields[str(f.get("name") or "")] = {"type": f.get("field_type"), "anns": self.model.anns(fid, f),
                                                      "line": f.get("line")}

    def _build_kotlin(self) -> None:
        for fid in sorted(self.pc):
            pf = self.pc[fid]
            for c in getattr(pf, "interfaces", None) or ():
                fq = str(getattr(c, "fq_name", "") or "")
                if not fq:
                    continue
                t = self.types.setdefault(fq, _Type(fq, fid))
                t.kind = "interface"
                for st in getattr(c, "super_types", None) or ():
                    k, sfq = self.resolve(fid, fq, str(st))
                    if k == "external" and sfq:
                        t.esupers.append((sfq, str(st)))
                    elif k == "internal" and sfq:
                        t.isupers.append((sfq, str(st)))
            # interface members (kotlinparser functions with an interface owner)
            from analyzer_store.kotlin_symbol_identity import function_symbol_name, overloaded_groups

            functions = list(getattr(pf, "functions", None) or ())
            overloaded = overloaded_groups(functions)
            pkg = str(getattr(pf, "package_name", "") or "")
            raw = getattr(pf, "raw", None) or {}
            facts = [f for f in (raw.get("annotation_facts") if isinstance(raw, Mapping) else None) or ()
                     if isinstance(f, Mapping)]
            anns_by_fn: Dict[str, List[Tuple[str, Mapping[str, Any]]]] = {}
            for f in facts:
                if f.get("target_kind") == "function":
                    anns_by_fn.setdefault(str(f.get("name") or ""), []).extend(self.model.anns(fid, f))
                elif f.get("target_kind") == "type" and str(f.get("owner_fq") or "") in self.types:
                    t = self.types[str(f["owner_fq"])]
                    if not t.anns:
                        t.anns = self.model.anns(fid, f)
                        t.line = f.get("line")
            for fn in functions:
                fq = str(getattr(fn, "fq_name", "") or "")
                owner, _, mname = fq.rpartition(".")
                t = self.types.get(owner)
                if t is None or t.kind != "interface":
                    continue
                n = function_symbol_name(fn, pkg, overloaded)
                if n:
                    t.methods.append({"name": mname, "symbol": f"{fid}#{n}", "line": None,
                                      "params": list(getattr(fn, "value_parameter_types", None) or ()),
                                      "anns": anns_by_fn.get(fq, [])})
            # entity fields: member properties + primary-constructor parameters
            text = idl.read_text(self.root, fid) if self.root is not None else None
            ctor_params: Dict[str, List[Tuple[str, Optional[str]]]] = {}
            for f in facts:
                if f.get("target_kind") == "parameter" and f.get("name") == "<init>":
                    owner = str(f.get("owner_fq") or "")
                    t = self.types.get(owner)
                    if t is None:
                        continue
                    if owner not in ctor_params:
                        ctor_params[owner] = _kotlin_ctor_params(text or "", owner.rsplit(".", 1)[-1])
                    params = ctor_params[owner]
                    i = int(f.get("param_index") or 0)
                    if i < len(params):
                        name, ty = params[i]
                        t.fields[name] = {"type": ty, "anns": self.model.anns(fid, f), "line": f.get("line")}
            for fq, t in self.types.items():
                if t.file != fid or t.kind == "interface":
                    continue
                params = ctor_params.get(fq) or _kotlin_ctor_params(text or "", fq.rsplit(".", 1)[-1])
                names = {n for n, _ty in params}
                for p in getattr(pf, "properties", None) or ():
                    pfq = str(getattr(p, "fq_name", "") or "")
                    if pfq.rpartition(".")[0] == fq:
                        names.add(pfq.rpartition(".")[2])
                        t.fields.setdefault(pfq.rpartition(".")[2], {"type": getattr(p, "type_ref", None), "anns": [],
                                                                      "line": None})
                for n, ty in params:
                    t.fields.setdefault(n, {"type": ty, "anns": [], "line": None})
                t.field_names = names if names else None

    def type_of_field(self, t: _Type, written: Optional[str]) -> Tuple[Optional[str], Optional[str], bool]:
        """(kind, fq, is_collection) of a field's (element) type."""
        w = str(written or "").strip().rstrip("?")
        args = _generic_args(w)
        coll = bool(args) and w.split("<", 1)[0].rsplit(".", 1)[-1] in (
            "List", "Set", "Collection", "SortedSet", "Iterable", "MutableList", "MutableSet", "ArrayList", "HashSet",
            "LinkedHashSet")
        target = args[-1] if coll else w.split("<", 1)[0]
        k, fq = self.resolve(t.file, t.fq, target.rstrip("?"))
        return k, fq, coll

    # ------------------------------------------------------------------ run
    def run(self) -> Dict[str, List[Any]]:
        self.entities()
        self.repositories()
        self.mybatis()
        self.generated()
        self.fxml()
        o = self.orm.finish()
        e = self.ev.finish()
        return {"registrations": self.regs + o["registrations"] + e["registrations"],
                "relations": self.rels + o["relations"] + e["relations"],
                "declarations": self.decls + o["declarations"],
                "diagnostics": self.diags + o["diagnostics"] + e["diagnostics"]}

    # ------------------------------------------------------------------ JPA
    def entities(self) -> None:
        for fq in sorted(self.types):
            t = self.types[fq]
            afq = {a for a, _ in t.anns}
            kind = "model" if afq & ENTITY else ("embeddable" if afq & EMBEDDABLE else
                                                 ("mapped_superclass" if afq & MAPPED_SUPER else None))
            if kind is None:
                continue
            tid = self.type_id(fq)
            hib = any(a.startswith("org.hibernate.annotations.") for a, _ in t.anns) or any(
                a.startswith("org.hibernate.annotations.") for f in t.fields.values() for a, _ in f["anns"])
            fw = "hibernate" if hib and self.detected("hibernate", t.file) else "jakarta_persistence"
            if not tid or not (self.detected(fw, t.file) or self.detected("spring_data", t.file)):
                continue
            marker = next(a for a, _ in t.anns if a in ENTITY | EMBEDDABLE | MAPPED_SUPER)
            table, tst, src = None, ff.UNRESOLVED, "embedded_in_owner"
            if kind == "model":
                tann = next((a for f, a in t.anns if f in TABLE), None)
                lit, st = _str(tann, "name")
                if st == ff.EXACT:
                    table, tst, src = lit, ff.EXACT, "@Table(name)"
                elif tann is not None and st == ff.UNRESOLVED:
                    table, tst, src = None, ff.UNRESOLVED, "@Table(name)"
                else:
                    ename, est = _str(next((a for f, a in t.anns if f in ENTITY), None), "name")
                    table = ename if est == ff.EXACT else fq.rsplit(".", 1)[-1]
                    tst, src = ff.PARTIAL, "entity_name_default"
            fields = sorted(t.field_names or set(t.fields)) if (t.field_names or t.fields) else None
            self.orm.entity(framework=fw, symbol=tid, file=t.file, line=t.line, marker=marker,
                            rule=f"{fw}.entity", table=table, table_status=tst, table_source=src, entity_kind=kind,
                            fields=fields)
            for fname, f in sorted(t.fields.items()):
                rel = next(((a, ann) for a, ann in f["anns"] if a in RELATIONS), None)
                if rel is None:
                    continue
                card = RELATIONS[rel[0]]
                k, tfq, _coll = self.type_of_field(t, f.get("type"))
                if k == "internal" and tfq and self.type_id(tfq):
                    target = {"status": ff.EXACT, "symbol": self.type_id(tfq)}
                elif k == "external" and tfq:
                    target = {"status": ff.EXTERNAL, "external_symbol": tfq, "reason": "external_unknown"}
                else:
                    target = {"status": ff.UNRESOLVED, "raw": str(f.get("type")), "reason": "unsupported_form"}
                mapped_by, mst = _str(rel[1], "mappedBy")
                extra: Dict[str, Any] = {}
                if mst == ff.EXACT:
                    extra["mapped_by"] = mapped_by
                jc, jst = _str(next((a for x, a in f["anns"] if x in JOIN_COLUMN), None), "name")
                if jst == ff.EXACT:
                    extra["fk"] = jc
                jt, jtst = _str(next((a for x, a in f["anns"] if x in JOIN_TABLE), None), "name")
                if jtst == ff.EXACT:
                    extra["join_table"] = jt
                self.orm.relation(framework=fw, src=tid, field=fname, file=t.file, line=f.get("line"),
                                  rule=f"{fw}.{rel[0].rsplit('.', 1)[-1]}", target=target, cardinality=card,
                                  owning_side=mst != ff.EXACT, extra=extra)
            for m in t.methods:
                for a, _ann in m["anns"]:
                    if a in CALLBACKS:
                        phase, rank = CALLBACKS[a]
                        self.orm.hook(framework=fw, owner=tid, symbol=m["symbol"], file=t.file, line=m.get("line"),
                                      phase=phase, rank=rank, registrar=a, mechanism="annotation",
                                      rule=f"{fw}.{a.rsplit('.', 1)[-1]}", inputs=self.inputs)

    def fields_of(self, fq: str) -> Optional[List[str]]:
        t = self.types.get(fq)
        if t is None:
            return None
        names = set(t.field_names or ()) | set(t.fields)
        # inherited fields of internal superclasses (mapped superclasses)
        for s, _r in t.isupers:
            st = self.types.get(s)
            if st is not None:
                names |= set(st.field_names or ()) | set(st.fields)
        return sorted(names) if names else None

    def field_entity(self, fq: str, field: str) -> Optional[str]:
        t = self.types.get(fq)
        f = (t.fields.get(field) if t is not None else None)
        if t is None or f is None:
            return None
        k, tfq, _c = self.type_of_field(t, f.get("type"))
        return tfq if k == "internal" and tfq in self.types else None

    # ------------------------------------------------------------------ Spring Data
    def _repo_base(self, t: _Type, depth: int = 0) -> Optional[Tuple[str, Optional[str]]]:
        for efq, raw in t.esupers:
            if _is_data_repository(efq):
                return efq, raw
        if depth < 4:
            for s, raw in t.isupers:
                st = self.types.get(s)
                if st is None:
                    continue
                hit = self._repo_base(st, depth + 1)
                if hit is not None:
                    # the domain argument is the one written at THIS level when generic
                    args = _generic_args(raw)
                    return (hit[0], raw if args else hit[1])
        return None

    def repositories(self) -> None:
        for fq in sorted(self.types):
            t = self.types[fq]
            if t.kind != "interface":
                continue
            base = self._repo_base(t)
            if base is None or not self.detected("spring_data", t.file):
                continue
            tid = self.type_id(fq)
            if not tid:
                continue
            args = _generic_args(base[1])
            if args and _is_type_variable(args[0]):
                continue   # a generic base interface: its sub-interfaces are the repositories
            k, dfq = self.resolve(t.file, fq, args[0]) if args else (None, None)
            if k != "internal" or not dfq or not self.type_id(dfq):
                self.diags.append({"framework": "spring_data", "language": self.language, "kind": "GENERATED_BINDING",
                                   "status": ff.EXTERNAL if k == "external" else ff.UNRESOLVED,
                                   "reason": "external_unknown" if k == "external" else "unsupported_form",
                                   "raw": f"{fq} -> {args[0] if args else '?'}", "site": {"file": t.file},
                                   "rule": f"{ADAPTER}.spring_data.domain_type"})
                continue
            did = str(self.type_id(dfq))
            self.orm.binding(framework="spring_data", src=tid, dst=did, generator="spring_data_repository_proxy",
                             attributes={"binding": "repository_domain", "base": base[0],
                                         "id_type": args[1] if len(args) > 1 else None,
                                         "domain_is_entity": did in self.orm.entities} if len(args) > 1 else
                             {"binding": "repository_domain", "base": base[0],
                              "domain_is_entity": did in self.orm.entities})
            for m in sorted(t.methods, key=lambda x: (x["name"], x["symbol"])):
                q_ann = next((a for a, _x in m["anns"] if a in SD_QUERY), None)
                if q_ann is not None:
                    self.orm.binding(framework="spring_data", src=m["symbol"], dst=did,
                                     generator="spring_data_repository_proxy",
                                     attributes={"binding": "query_method", "query": {"query_kind": "declared_query",
                                                                                      "annotation": q_ann}})
                    continue
                q = derived_query(m["name"], dfq, self.fields_of, self.field_entity)
                if q is None:
                    self.diags.append({"framework": "spring_data", "language": self.language, "kind": "GENERATED_BINDING",
                                       "status": ff.UNRESOLVED, "reason": "derived_query_unparsed", "raw": m["name"],
                                       "site": {"file": t.file, "caller_symbol": m["symbol"]},
                                       "rule": f"{ADAPTER}.spring_data.derived_query"})
                    continue
                if q["status"] == ff.UNRESOLVED:
                    self.diags.append({"framework": "spring_data", "language": self.language, "kind": "GENERATED_BINDING",
                                       "status": ff.UNRESOLVED, "reason": "derived_query_unknown_property",
                                       "raw": m["name"], "unknown": q.get("unknown"),
                                       "site": {"file": t.file, "caller_symbol": m["symbol"]},
                                       "rule": f"{ADAPTER}.spring_data.derived_query"})
                    continue
                q["query_kind"] = "derived_query"
                self.orm.binding(framework="spring_data", src=m["symbol"], dst=did,
                                 generator="spring_data_repository_proxy",
                                 attributes={"binding": "query_method", "query": q})

    # ------------------------------------------------------------------ MyBatis
    def mybatis(self) -> None:
        from analyzer_store.call_graph_types import make_symbol_id

        statements: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        mappers: Dict[str, _Type] = {}
        for fq in sorted(self.types):
            t = self.types[fq]
            if t.kind == "interface" and any(a == MB_MAPPER for a, _ in t.anns) and self.detected("mybatis", t.file):
                mappers[fq] = t
            for m in t.methods:
                for a, ann in m["anns"]:
                    if a in MB_STATEMENTS and self.detected("mybatis", t.file):
                        sql = _ann_sql(ann)
                        sid = f"{m['symbol']}:@{a.rsplit('.', 1)[-1]}"
                        statements.setdefault((fq, m["name"]), []).append(
                            self._statement(sid, "annotation", MB_STATEMENTS[a], sql, t.file, m.get("line"), fq, m["name"]))
                        mappers.setdefault(fq, t)
        if self.root is not None:
            for rel in idl.find_files(self.root, (".xml",)):
                if not self.detected("mybatis", rel) or self._xml_owner(rel) is False:
                    continue
                try:
                    data = (self.root / rel).read_bytes()
                except Exception as _exc:
                    swallowed("analyzer/framework/jvm_persistence:mybatis", _exc)
                    continue
                if b"<mapper" not in data[:4096]:
                    continue
                root = safe_xml(data)
                if root is None or root.tag != "mapper":
                    if root is None:
                        self.diags.append({"framework": "mybatis", "language": self.language, "kind": "GENERATED_BINDING",
                                           "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": "xml_not_read",
                                           "site": {"file": rel}, "rule": f"{ADAPTER}.mybatis.xml"})
                    continue
                ns = str(root.get("namespace") or "")
                t = self.types.get(ns)
                if t is None:
                    self.diags.append({"framework": "mybatis", "language": self.language, "kind": "GENERATED_BINDING",
                                       "status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": ns,
                                       "site": {"file": rel}, "rule": f"{ADAPTER}.mybatis.namespace"})
                    continue
                mappers.setdefault(ns, t)
                for el in root:
                    if el.tag not in ("select", "insert", "update", "delete") or not el.get("id"):
                        continue
                    sql = "".join(el.itertext())
                    sid = f"{rel}#{ns}.{el.get('id')}"
                    statements.setdefault((ns, str(el.get("id"))), []).append(
                        self._statement(sid, "xml", el.tag, sql, rel, None, ns, str(el.get("id"))))
        for fq, t in sorted(mappers.items()):
            names = {m["name"] for m in t.methods}
            for name in sorted(names):
                syms = sorted({m["symbol"] for m in t.methods if m["name"] == name})
                sts = statements.get((fq, name)) or []
                if len(sts) == 1 and len(syms) == 1:
                    st = sts[0]
                    self.orm.binding(framework="mybatis", src=syms[0], dst=st["symbol"], generator="mybatis_mapper_proxy",
                                     attributes={"binding": "mapped_statement",
                                                 "statement_kind": st["attributes"]["statement_kind"],
                                                 "source": st["attributes"]["source"]})
                else:
                    self.diags.append({"framework": "mybatis", "language": self.language, "kind": "GENERATED_BINDING",
                                       "status": ff.AMBIGUOUS if sts else ff.UNRESOLVED,
                                       "reason": "string_target_ambiguous" if sts else "mapper_statement_missing",
                                       "raw": f"{fq}.{name}", "site": {"file": t.file, "caller_symbol": syms[0]},
                                       "rule": f"{ADAPTER}.mybatis.binding",
                                       **({"candidates": sorted(s["symbol"] for s in sts)} if sts else {})})
            for (ns, sid_name), sts in sorted(statements.items()):
                if ns == fq and sid_name not in names:
                    for st in sts:
                        self.diags.append({"framework": "mybatis", "language": self.language, "kind": "GENERATED_BINDING",
                                           "status": ff.UNRESOLVED, "reason": "string_target_unmatched",
                                           "raw": st["symbol"], "site": {"file": st["evidence"]["file"]},
                                           "rule": f"{ADAPTER}.mybatis.statement_without_method"})
        for sts in statements.values():
            self.decls.extend(sts)
        _ = make_symbol_id

    def _xml_owner(self, rel: str) -> bool:
        """Mapper XML is reported by the Java stage (or by Kotlin when the
        module has no Java sources)."""
        if self.language == "java":
            return True
        return not any(t.file.endswith(".java") for t in self.types.values())

    def _statement(self, sid: str, source: str, kind: str, sql: str, file: str, line: Optional[int], ns: str,
                   name: str) -> Dict[str, Any]:
        tables = sorted({m.lower() for m in re.findall(r"\b(?:FROM|JOIN|INTO|UPDATE)\s+([A-Za-z_][\w]*)", sql, re.I)})
        tab_map = self.orm.tables()
        ents = sorted({s for tb in tables for s in tab_map.get(tb, ()) if len(tab_map.get(tb, ())) == 1})
        attrs: Dict[str, Any] = {"statement_kind": kind, "source": source, "namespace": ns, "id": name,
                                 "tables": tables}
        if ents:
            attrs["entities"] = ents
        ev: Dict[str, Any] = {"file": file, "marker": "mybatis:" + source, "rule": "mybatis.statement", "adapter": ADAPTER}
        if isinstance(line, int):
            ev["line"] = line
        return {"kind": "MAPPED_STATEMENT", "framework": "mybatis", "language": self.language, "symbol": sid,
                "status": ff.EXACT, "attributes": attrs, "evidence": ev}

    # ------------------------------------------------------------------ Dagger / Hilt
    def generated(self) -> None:
        for fq in sorted(self.types):
            t = self.types[fq]
            afq = {a for a, _ in t.anns}
            pkg, _, simple = fq.rpartition(".")
            if DAGGER_COMPONENT in afq and self.detected("dagger", t.file):
                self._gen_binding("dagger", fq, f"{pkg}.Dagger{simple.replace('$', '_')}", "component_implementation")
            if HILT_APP in afq and self.detected("hilt", t.file):
                tid = self.type_id(fq)
                if tid:
                    self.regs.append(ff.make_registration(
                        framework="hilt", language=self.language, kind="RUNTIME_ENTRY", mechanism="annotation",
                        site={"file": t.file, "line": t.line, "caller_symbol": tid, "registrar": HILT_APP},
                        target={"status": ff.EXACT, "symbol": tid, "target_kind": "type", "reason": "jvm_annotated_type"},
                        adapter=ADAPTER, rule="hilt.HiltAndroidApp", inputs=self.inputs,
                        attributes={"entry": {"entry_kind": "hilt_application", "runtime": "android",
                                              "di_root": True}}, registrar_leaf="HiltAndroidApp"))
                self._gen_binding("hilt", fq, f"{pkg}.Hilt_{simple}", "hilt_application_base")
            if HILT_ENTRY in afq and self.detected("hilt", t.file):
                self._gen_binding("hilt", fq, f"{pkg}.Hilt_{simple}", "hilt_entry_point_base")

    def _gen_binding(self, fw: str, src_fq: str, gen_fq: str, binding: str) -> None:
        src = self.type_id(src_fq)
        t = self.types[src_fq]
        g = self.types.get(gen_fq)
        if src and g is not None:
            marker = next((a for a, _ in g.anns if a in GENERATED_ANNS), None)
            gen_val = None
            if marker is not None:
                gen_val, _st = _str(next(x for a, x in g.anns if a == marker), "value")
            if marker is not None and (gen_val or "").startswith("dagger"):
                dst = self.type_id(gen_fq)
                self.orm.binding(framework=fw, src=src, dst=str(dst), generator=str(gen_val),
                                 attributes={"binding": binding, "generated_file": g.file})
                self.decls.append(idl.generated_file_decl(
                    framework=fw, language=self.language, rel=g.file,
                    header={"generator": gen_val, "generator_family": idl.generator_family(gen_val),
                            "marker": f"jvm:@{marker.rsplit('.', 1)[-1]}"}, linked=[src], adapter=ADAPTER))
                return
            self.diags.append({"framework": fw, "language": self.language, "kind": "GENERATED_BINDING",
                               "status": ff.UNRESOLVED, "reason": "unsupported_form", "raw": gen_fq,
                               "note": "generated_name_without_marker", "site": {"file": g.file},
                               "rule": f"{ADAPTER}.{fw}.generated"})
            return
        self.diags.append(idl.generated_absent_row(framework=fw, language=self.language, kind="GENERATED_BINDING",
                                                   raw=f"{src_fq} -> {gen_fq}", file=t.file, line=t.line,
                                                   rule=f"{ADAPTER}.{fw}.generated", binding=binding))

    # ------------------------------------------------------------------ JavaFX FXML
    def fxml(self) -> None:
        if self.root is None:
            return
        for rel in idl.find_files(self.root, (".fxml",)):
            if not self.detected("javafx", rel) or self._xml_owner(rel) is False:
                continue
            try:
                root = safe_xml((self.root / rel).read_bytes())
            except Exception as _exc:
                swallowed("analyzer/framework/jvm_persistence:fxml", _exc)
                root = None
            if root is None:
                continue
            ctl = None
            for k, v in root.attrib.items():
                if k.endswith("}controller") or k == "fx:controller":
                    ctl = v
            if not ctl:
                continue
            t = self.types.get(ctl)
            if t is None:
                self.ev.diag(framework="javafx", kind="EVENT_SUBSCRIBER", status=ff.UNRESOLVED,
                             reason="string_target_unmatched", file=rel, line=None, raw=ctl,
                             rule=f"{ADAPTER}.fxml.controller")
                continue
            cid = self.type_id(ctl)
            for i, el in enumerate(root.iter()):
                fxid = next((v for k, v in el.attrib.items() if k.endswith("}id") or k == "fx:id"), None)
                for attr, val in sorted(el.attrib.items()):
                    if not attr.startswith("on") or not attr[2:3].isupper():
                        continue
                    tag = el.tag.rsplit("}", 1)[-1]
                    key = f"{rel}:{fxid or f'{tag}[{i}]'}.{attr}"
                    if val.startswith("#") and re.fullmatch(r"#[A-Za-z_$][\w$]*", val):
                        syms = sorted({m["symbol"] for m in t.methods if m["name"] == val[1:]})
                        if len(syms) == 1:
                            target = {"status": ff.EXACT, "symbol": syms[0], "reason": "fxml_controller_method"}
                        elif len(syms) > 1:
                            target = {"status": ff.AMBIGUOUS, "candidates": syms, "reason": "fxml_overloaded_handler"}
                        else:
                            target = {"status": ff.UNRESOLVED, "reason": "string_target_unmatched", "raw": val}
                    else:
                        target = {"status": ff.UNRESOLVED, "reason": "dynamic_expression", "raw": val}
                    self.ev.subscriber(framework="javafx", bus="javafx_fxml", file=rel, line=None, caller=str(cid),
                                       registrar=f"javafx.fxml:{attr}", mechanism="config_file", target=target,
                                       key_kind="fxml_event", key=key, key_status=ff.EXACT, rule="javafx.fxml.handler",
                                       inputs=("fxml", self.inputs[0]),
                                       extra={"fxml": rel, "controller": cid, "event_attribute": attr},
                                       registrar_leaf=f"{fxid or tag}.{attr}")


def _ann_sql(ann: Mapping[str, Any]) -> str:
    m = (ann.get("members") or {}).get("value")
    if isinstance(m, Mapping):
        if m.get("kind") == "string":
            return str(m.get("value") or "")
        if m.get("kind") == "array":
            return " ".join(str((x or {}).get("value") or "") for x in m.get("items") or () if isinstance(x, Mapping))
    return ""


def _kotlin_ctor_params(text: str, simple: str) -> List[Tuple[str, Optional[str]]]:
    """[(name, type)] of `class <simple>(...)` primary-constructor parameters
    (bounded scan; annotations and default values skipped)."""
    m = re.search(r"\bclass\s+" + re.escape(simple) + r"\b[^({\n]*\(", text)
    if not m:
        return []
    i = m.end() - 1
    depth, j = 0, i
    while j < len(text) and j < i + 20_000:
        if text[j] in "([{<":
            depth += 1
        elif text[j] in ")]}>":
            depth -= 1
            if depth == 0:
                break
        j += 1
    body = text[i + 1:j]
    parts, depth, cur = [], 0, ""
    for ch in body:
        if ch in "([{<":
            depth += 1
        elif ch in ")]}>":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append(cur)
            cur = ""
        else:
            cur += ch
    if cur.strip():
        parts.append(cur)
    out: List[Tuple[str, Optional[str]]] = []
    for p in parts:
        pm = re.search(r"(?:\bva[lr]\s+)?([A-Za-z_]\w*)\s*:\s*([^=]+?)\s*(?:=.*)?$", re.sub(r"@\w+(\([^)]*\))?", " ", p.strip()), re.S)
        out.append((pm.group(1), pm.group(2).strip()) if pm else ("", None))
    return out


def jvm_persistence(*, language: str, parse_cache: Mapping[str, Any], detection: Any = None,
                    scan_root: Optional[Path] = None, **_unused: Any) -> Dict[str, List[Any]]:
    if language not in ("java", "kotlin"):
        return {}
    return _Persist(language=language, parse_cache=parse_cache, detection=detection, scan_root=scan_root).run()
