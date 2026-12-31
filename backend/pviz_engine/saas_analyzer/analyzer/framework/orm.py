# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/orm.py
"""
Shared ORM / persistence engine (FP15 ORM_ENTITY, FP16 ORM_RELATION, FP17
GENERATED_BINDING for persistence proxies; FW-25, campaign
PVIZ-FRAMEWORK-20261020, pass F06).

Adapters (go_persistence, jvm_persistence, rust_persistence,
ts_persistence) prove the registrar (an import-proven annotation /
decorator / derive / embedded type / registrar call) and name every entity
by its language's own declaration id; this module only records and joins:

  ORM_ENTITY      declaration {symbol, attributes {table, table_status,
                  table_source, entity_kind, fields?, table_shared_with?}}.
                  table_status EXACT = a literal in the source (`@Table(name
                  = "users")`, `TableName() string { return "x" }`,
                  `@@map("x")`, `#[sea_orm(table_name = "x")]`, the
                  `table!` name, `pgTable('x', ..)`); PARTIAL = derived by the
                  framework's DEFAULT naming rule (JPA: the entity name; GORM:
                  snake_case plural; Diesel: snake_case plural) which a
                  configured naming strategy may override; UNRESOLVED = no
                  literal. Two entities mapped to the same table keep their
                  own status and name each other in `table_shared_with`; a
                  relation that names a TABLE (Diesel `joinable!`) is then
                  AMBIGUOUS.
  ORM_RELATION    relation entity -> entity (EXACT endpoints only) with
                  attributes {field, cardinality one_to_one | one_to_many |
                  many_to_one | many_to_many, owning_side, fk?, mapped_by?,
                  inverse_field?, join_table?}. A relation whose target is
                  not a declared entity (an embedded value, a non-entity
                  class, an external type) is a diagnostics row
                  (`relation_target_not_entity` / EXTERNAL), never an edge.
  LIFECYCLE_HOOK  entity callbacks the ORM invokes (`@PrePersist`, GORM
                  `BeforeCreate(tx *gorm.DB)`, TypeORM `@BeforeInsert`,
                  SeaORM `ActiveModelBehavior::before_save`): registrations
                  with liveness framework_registration.
  GENERATED_BINDING  persistence code the framework generates at runtime
                  (Spring Data repository proxies, MyBatis mapper proxies,
                  Prisma client delegates): relation declaration -> bound
                  declaration, EXACT only.

Spring Data derived queries (the documented PartTree grammar, subset):
`parse_derived_query` splits a repository method name into subject
(find|read|get|query|search|stream / count / exists / delete|remove, with
Distinct / First<N> / Top<N>), `By`, `Or`/`And` predicates with operator
keywords, and `OrderBy<Prop><Asc|Desc>`; `resolve_property_path` resolves
each property against the entity's fields (camel-case traversal, `_`
explicit separator, nested through relation field types). An unknown
property makes the method UNRESOLVED (`derived_query_unknown_property`).
"""
from __future__ import annotations

import re
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff

CARDINALITIES = ("one_to_one", "one_to_many", "many_to_one", "many_to_many")


def snake(name: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])([A-Z])", r"_\1", name)
    s = re.sub(r"(?<=[A-Z])([A-Z][a-z])", r"_\1", s)
    return s.lower()


def plural(word: str) -> str:
    """English plural of a snake_case word's last segment (the inflection
    rule GORM / Diesel apply by default; irregular nouns are not modelled)."""
    if not word:
        return word
    if re.search(r"[^aeiou]y$", word):
        return word[:-1] + "ies"
    if re.search(r"(s|x|z|ch|sh)$", word):
        return word + "es"
    return word + "s"


def uncap(name: str) -> str:
    return name[:1].lower() + name[1:] if name else name


class OrmFacts:
    """Accumulator for one adapter run (one language)."""

    def __init__(self, *, language: str, adapter: str) -> None:
        self.language = language
        self.adapter = adapter
        self.entities: Dict[str, Dict[str, Any]] = {}
        self._rels: List[Dict[str, Any]] = []
        self.regs: List[Dict[str, Any]] = []
        self.rels: List[Dict[str, Any]] = []
        self.decls: List[Dict[str, Any]] = []
        self.diags: List[Dict[str, Any]] = []
        # frameworks where several model structs per table are idiomatic
        # (Diesel Queryable / Insertable twins): no `table_shared_with`
        self.shared_table_exempt: set = set()

    # ---------------------------------------------------------------- records
    def entity(self, *, framework: str, symbol: str, file: str, line: Optional[int], marker: str, rule: str,
               table: Optional[str], table_status: str, table_source: str, entity_kind: str = "model",
               fields: Optional[Sequence[str]] = None, extra: Optional[Mapping[str, Any]] = None) -> None:
        if symbol in self.entities:
            return
        attrs: Dict[str, Any] = {"entity_kind": entity_kind, "table_status": table_status, "table_source": table_source}
        if table is not None:
            attrs["table"] = table
        if fields is not None:
            attrs["fields"] = sorted(set(str(f) for f in fields))
        attrs.update(extra or {})
        ev: Dict[str, Any] = {"file": file, "marker": marker, "rule": rule, "adapter": self.adapter}
        if isinstance(line, int):
            ev["line"] = line
        self.entities[symbol] = {"kind": "ORM_ENTITY", "framework": framework, "language": self.language,
                                 "symbol": symbol, "status": ff.EXACT, "attributes": attrs, "evidence": ev}

    def relation(self, *, framework: str, src: str, field: str, file: str, line: Optional[int], rule: str,
                 target: Mapping[str, Any], cardinality: Optional[str], owning_side: Optional[bool] = None,
                 extra: Optional[Mapping[str, Any]] = None) -> None:
        """`target`: {status EXACT, symbol} | {status EXACT, table} (joined by
        table name at finish) | {status UNRESOLVED|EXTERNAL, raw, reason}."""
        self._rels.append({"framework": framework, "src": src, "field": field, "file": file, "line": line,
                           "rule": rule, "target": dict(target), "cardinality": cardinality,
                           "owning_side": owning_side, "extra": dict(extra or {})})

    def hook(self, *, framework: str, owner: str, symbol: str, file: str, line: Optional[int], phase: str,
             rank: int, registrar: str, mechanism: str, rule: str, inputs: Sequence[str]) -> None:
        self.regs.append(ff.make_registration(
            framework=framework, language=self.language, kind="LIFECYCLE_HOOK", mechanism=mechanism,
            site={"file": file, "line": line, "caller_symbol": owner, "registrar": registrar},
            target={"status": ff.EXACT, "symbol": symbol, "reason": "orm_entity_callback"},
            adapter=self.adapter, rule=rule, inputs=inputs,
            attributes={"lifecycle": {"phase": phase, "rank": rank, "owner": owner, "contract": registrar,
                                      "entity_callback": True}},
            registrar_leaf=re.split(r"[.:#]+", registrar)[-1]))
        self.rels.append({"kind": "FRAMEWORK_LIFECYCLE", "src": owner, "dst": symbol, "status": ff.EXACT,
                          "order": rank, "framework": framework, "language": self.language,
                          "attributes": {"phase": phase}})

    def binding(self, *, framework: str, src: str, dst: str, generator: str, attributes: Mapping[str, Any]) -> None:
        self.rels.append({"kind": "GENERATED_BINDING", "src": src, "dst": dst, "status": ff.EXACT,
                          "framework": framework, "language": self.language,
                          "attributes": dict(attributes, generator=generator, binding_status=ff.EXACT)})

    def diag(self, *, framework: str, kind: str, status: str, reason: str, file: str, line: Optional[int],
             raw: str, rule: str, **extra: Any) -> None:
        row = {"framework": framework, "language": self.language, "kind": kind, "status": status,
               "reason": reason, "raw": raw, "site": {k: v for k, v in {"file": file, "line": line}.items()
                                                       if v is not None},
               "rule": f"{self.adapter}.{rule}"}
        row.update({k: v for k, v in extra.items() if v is not None})
        self.diags.append(row)

    # ---------------------------------------------------------------- joins
    def tables(self, entity_kind: Optional[str] = None) -> Dict[str, List[str]]:
        """lower-cased table name -> entity symbols (literal / derived names);
        `entity_kind` restricts to one kind (Diesel `table` entities)."""
        out: Dict[str, List[str]] = {}
        for sym, e in sorted(self.entities.items()):
            t = e["attributes"].get("table")
            if entity_kind is not None and e["attributes"].get("entity_kind") != entity_kind:
                continue
            if t:
                out.setdefault(str(t).lower(), []).append(sym)
        return out

    def finish(self) -> Dict[str, List[Any]]:
        shared: Dict[str, List[str]] = {}
        for sym, e in sorted(self.entities.items()):
            t = e["attributes"].get("table")
            if t and e["attributes"].get("entity_kind") == "model" and e["framework"] not in self.shared_table_exempt:
                shared.setdefault(f"{e['framework']}\0{str(t).lower()}", []).append(sym)
        for t, syms in shared.items():
            if len(syms) > 1:
                for s in syms:
                    self.entities[s]["attributes"]["table_shared_with"] = sorted(x for x in syms if x != s)
        # field -> relation per entity (inverse pairing through mapped_by)
        by_field: Dict[Tuple[str, str], Dict[str, Any]] = {}
        resolved: List[Tuple[Dict[str, Any], str]] = []
        for r in self._rels:
            t = r["target"]
            if r["src"] not in self.entities:
                self.diag(framework=r["framework"], kind="ORM_RELATION", status=ff.UNRESOLVED,
                          reason="relation_source_not_entity", file=r["file"], line=r["line"],
                          raw=f"{r['src']}.{r['field']}", rule=r["rule"])
                continue
            dst: Optional[str] = None
            if t.get("status") == ff.EXACT and t.get("symbol"):
                if str(t["symbol"]) in self.entities:
                    dst = str(t["symbol"])
                else:
                    self.diag(framework=r["framework"], kind="ORM_RELATION", status=ff.UNRESOLVED,
                              reason="relation_target_not_entity", file=r["file"], line=r["line"],
                              raw=f"{r['src']}.{r['field']}", rule=r["rule"], target=t.get("symbol"))
                    continue
            elif t.get("status") == ff.EXACT and t.get("table"):
                syms = self.tables(t.get("entity_kind")).get(str(t["table"]).lower(), [])
                if len(syms) == 1:
                    dst = syms[0]
                else:
                    self.diag(framework=r["framework"], kind="ORM_RELATION",
                              status=ff.AMBIGUOUS if len(syms) > 1 else ff.UNRESOLVED,
                              reason="string_target_ambiguous" if len(syms) > 1 else "string_target_unmatched",
                              file=r["file"], line=r["line"], raw=f"{r['src']}.{r['field']} -> {t['table']}",
                              rule=r["rule"], candidates=syms if len(syms) > 1 else None)
                    continue
            else:
                self.diag(framework=r["framework"], kind="ORM_RELATION", status=str(t.get("status") or ff.UNRESOLVED),
                          reason=str(t.get("reason") or "unsupported_form"), file=r["file"], line=r["line"],
                          raw=f"{r['src']}.{r['field']} -> {t.get('raw') or t.get('external_symbol') or '?'}",
                          rule=r["rule"], external_symbol=t.get("external_symbol"))
                continue
            if r["cardinality"] not in CARDINALITIES:
                self.diag(framework=r["framework"], kind="ORM_RELATION", status=ff.UNRESOLVED,
                          reason="relation_cardinality_unresolved", file=r["file"], line=r["line"],
                          raw=f"{r['src']}.{r['field']} -> {dst}", rule=r["rule"])
                continue
            by_field[(r["src"], r["field"])] = r
            resolved.append((r, dst))
        for r, dst in resolved:
            attrs: Dict[str, Any] = {"field": r["field"], "cardinality": r["cardinality"]}
            if r["owning_side"] is not None:
                attrs["owning_side"] = bool(r["owning_side"])
            attrs.update({k: v for k, v in r["extra"].items() if v is not None})
            mb = r["extra"].get("mapped_by")
            if mb:
                inv = by_field.get((dst, str(mb)))
                if inv is not None and inv["target"].get("symbol") == r["src"]:
                    attrs["inverse_field"] = str(mb)
                else:
                    attrs["inverse_status"] = ff.UNRESOLVED
            self.rels.append({"kind": "ORM_RELATION", "src": r["src"], "dst": dst, "status": ff.EXACT,
                              "framework": r["framework"], "language": self.language, "attributes": attrs})
        decls = [self.entities[k] for k in sorted(self.entities)] + self.decls
        return {"registrations": self.regs, "relations": self.rels, "declarations": decls, "diagnostics": self.diags}


# ---------------------------------------------------------------------------
# Spring Data derived queries (PartTree grammar subset)
# ---------------------------------------------------------------------------

_SUBJECTS = (("find", "find"), ("read", "find"), ("get", "find"), ("query", "find"), ("search", "find"),
             ("stream", "find"), ("count", "count"), ("exists", "exists"), ("delete", "delete"), ("remove", "delete"))
# longest keyword first (suffix match)
_OPERATORS = sorted((
    ("IsNotNull", "IS_NOT_NULL"), ("NotNull", "IS_NOT_NULL"), ("IsNull", "IS_NULL"), ("Null", "IS_NULL"),
    ("IsLessThanEqual", "LESS_THAN_EQUAL"), ("LessThanEqual", "LESS_THAN_EQUAL"), ("IsLessThan", "LESS_THAN"),
    ("LessThan", "LESS_THAN"), ("IsGreaterThanEqual", "GREATER_THAN_EQUAL"), ("GreaterThanEqual", "GREATER_THAN_EQUAL"),
    ("IsGreaterThan", "GREATER_THAN"), ("GreaterThan", "GREATER_THAN"), ("IsBefore", "BEFORE"), ("Before", "BEFORE"),
    ("IsAfter", "AFTER"), ("After", "AFTER"), ("IsBetween", "BETWEEN"), ("Between", "BETWEEN"),
    ("IsNotLike", "NOT_LIKE"), ("NotLike", "NOT_LIKE"), ("IsLike", "LIKE"), ("Like", "LIKE"),
    ("IsStartingWith", "STARTING_WITH"), ("StartingWith", "STARTING_WITH"), ("StartsWith", "STARTING_WITH"),
    ("IsEndingWith", "ENDING_WITH"), ("EndingWith", "ENDING_WITH"), ("EndsWith", "ENDING_WITH"),
    ("IsNotContaining", "NOT_CONTAINING"), ("NotContaining", "NOT_CONTAINING"), ("NotContains", "NOT_CONTAINING"),
    ("IsContaining", "CONTAINING"), ("Containing", "CONTAINING"), ("Contains", "CONTAINING"),
    ("IsNotIn", "NOT_IN"), ("NotIn", "NOT_IN"), ("IsIn", "IN"), ("In", "IN"),
    ("IsNotEmpty", "IS_NOT_EMPTY"), ("NotEmpty", "IS_NOT_EMPTY"), ("IsEmpty", "IS_EMPTY"), ("Empty", "IS_EMPTY"),
    ("IsTrue", "TRUE"), ("True", "TRUE"), ("IsFalse", "FALSE"), ("False", "FALSE"),
    ("MatchesRegex", "REGEX"), ("Matches", "REGEX"), ("Regex", "REGEX"), ("IsNear", "NEAR"), ("Near", "NEAR"),
    ("IsWithin", "WITHIN"), ("Within", "WITHIN"), ("Exists", "EXISTS"),
    ("IsNot", "NEGATING_SIMPLE_PROPERTY"), ("Not", "NEGATING_SIMPLE_PROPERTY"), ("Is", "SIMPLE_PROPERTY"),
    ("Equals", "SIMPLE_PROPERTY"),
), key=lambda kv: -len(kv[0]))
_SUBJECT_RE = re.compile(r"^(?P<prefix>find|read|get|query|search|stream|count|exists|delete|remove)"
                         r"(?P<subject>[A-Z\d]\w*?)??By(?P<rest>[A-Z_].*)$")


def _split_kw(text: str, kw: str) -> List[str]:
    return re.split(kw + r"(?=[A-Z_])", text)


def parse_derived_query(name: str) -> Optional[Dict[str, Any]]:
    """Grammar parse of a repository method name; None when the name is not
    a derived query (no subject prefix + `By`)."""
    m = _SUBJECT_RE.match(name)
    if not m:
        return None
    subject = dict(_SUBJECTS)[m.group("prefix")]
    subj_text = m.group("subject") or ""
    out: Dict[str, Any] = {"subject": subject}
    if "Distinct" in subj_text:
        out["distinct"] = True
    # Spring's PartTree reads `First` / `Top` only directly after the prefix (or after `Distinct`), followed by
    # digits, a capital or the end: `findTop3ByName`, `findFirstByName`, not `findTopicsByName`.
    lim = re.match(r"(?:Distinct)?(?:First|Top)(\d*)(?=[A-Z]|$)", subj_text)
    if lim:
        out["limit"] = int(lim.group(1)) if lim.group(1) else 1
    rest = m.group("rest")
    order_text = ""
    if "OrderBy" in rest:
        rest, order_text = rest.rsplit("OrderBy", 1)
    all_ic = rest.endswith("AllIgnoreCase") or rest.endswith("AllIgnoringCase")
    if all_ic:
        rest = re.sub(r"AllIgnor(?:e|ing)Case$", "", rest)
        out["all_ignore_case"] = True
    preds: List[Dict[str, Any]] = []
    for oi, or_part in enumerate(_split_kw(rest, "Or")):
        for and_part in _split_kw(or_part, "And"):
            p = and_part
            if not p:
                continue  # `findFirstByOrderByIdAsc`: no criteria
            ic = False
            for suf in ("IgnoreCase", "IgnoringCase"):
                if p.endswith(suf) and len(p) > len(suf):
                    p, ic = p[: -len(suf)], True
            op = "SIMPLE_PROPERTY"
            for kw, opname in _OPERATORS:
                if p.endswith(kw) and len(p) > len(kw):
                    p, op = p[: -len(kw)], opname
                    break
            pred = {"property": p, "operator": op, "or_group": oi}
            if ic or all_ic:
                pred["ignore_case"] = True
            preds.append(pred)
    out["predicates"] = preds
    orders: List[Dict[str, Any]] = []
    if order_text:
        for om in re.finditer(r"([A-Z_][A-Za-z0-9_]*?)(Asc|Desc)(?=[A-Z_]|$)", order_text):
            orders.append({"property": om.group(1), "direction": om.group(2).upper()})
        if not orders:
            orders.append({"property": order_text, "direction": "ASC"})
    if orders:
        out["order_by"] = orders
    return out


def resolve_property_path(prop: str, entity: str, fields_of: Callable[[str], Optional[Sequence[str]]],
                          field_entity: Callable[[str, str], Optional[str]]) -> Tuple[Optional[List[str]], str]:
    """Spring Data PropertyPath resolution of `prop` (capitalized, e.g.
    `OwnerEmail`) from `entity`: ([field names], status). `fields_of(entity)`
    -> the entity's field names (None: unknown); `field_entity(entity,
    field)` -> the entity id a relation / embedded field leads to. status
    EXACT | UNRESOLVED (unknown property) | PARTIAL (fields unknown)."""
    def walk(text: str, ent: str, depth: int) -> Tuple[Optional[List[str]], str]:
        fields = fields_of(ent)
        if fields is None:
            return None, ff.PARTIAL
        if depth > 6 or not text:
            return None, ff.UNRESOLVED
        if "_" in text:
            head, _, tail = text.partition("_")
            f = uncap(head)
            if f not in fields:
                return None, ff.UNRESOLVED
            if not tail:
                return [f], ff.EXACT
            nxt = field_entity(ent, f)
            if nxt is None:
                return None, ff.UNRESOLVED
            sub, st = walk(tail, nxt, depth + 1)
            return ([f] + sub if sub else None), st
        if uncap(text) in fields:
            return [uncap(text)], ff.EXACT
        # longest head that is a field (camel-case boundaries from the right)
        cuts = [i for i in range(len(text) - 1, 0, -1) if text[i].isupper()]
        for i in cuts:
            head, tail = text[:i], text[i:]
            f = uncap(head)
            if f in fields:
                nxt = field_entity(ent, f)
                if nxt is None:
                    continue
                sub, st = walk(tail, nxt, depth + 1)
                if sub:
                    return [f] + sub, st
                if st == ff.PARTIAL:
                    return None, st
        return None, ff.UNRESOLVED

    return walk(prop, entity, 0)


def derived_query(name: str, entity: str, fields_of: Callable[[str], Optional[Sequence[str]]],
                  field_entity: Callable[[str, str], Optional[str]]) -> Optional[Dict[str, Any]]:
    """Parsed + resolved derived query (None: not a derived query name):
    {subject, predicates [{property, path, operator, status}], order_by?,
    status EXACT | UNRESOLVED | PARTIAL, unknown [properties]}."""
    q = parse_derived_query(name)
    if q is None:
        return None
    statuses: List[str] = []
    unknown: List[str] = []
    for row in list(q.get("predicates") or ()) + list(q.get("order_by") or ()):
        path, st = resolve_property_path(str(row["property"]), entity, fields_of, field_entity)
        row["status"] = st
        if path:
            row["path"] = path
        else:
            unknown.append(str(row["property"]))
        statuses.append(st)
    if any(s == ff.UNRESOLVED for s in statuses):
        q["status"] = ff.UNRESOLVED
    elif any(s == ff.PARTIAL for s in statuses):
        q["status"] = ff.PARTIAL
    else:
        q["status"] = ff.EXACT
    if unknown:
        q["unknown"] = unknown
    return q
