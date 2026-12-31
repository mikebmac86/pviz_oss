# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/events.py
"""
Events, schedules and commands engine (FW-24, campaign
PVIZ-FRAMEWORK-20261020, pass F05; FRAMEWORK_SEMANTIC_MODEL.md FP11 /
FP12 / FP13). Nothing here is framework-specific; the language adapters
(jvm_runtime_hooks, ts_runtime_hooks, rust_commands, go_commands) feed it.

Event keys (FP11)
  A key lives on one BUS (`spring_events`, `cdi_events`, `micronaut_events`,
  `vertx_eventbus`, `nestjs_events`, `electron_ipc`, `android_broadcast`):
    type keys    the event TYPE identity (internal type id `<file>#<fq>`, or
                 `ext:<fq>` for an external type) -- EXACT through the
                 language's own type resolution
    string keys  a literal channel / address / event name -- EXACT only
                 when literal; a computed key is PARTIAL (`{?}`) or
                 UNRESOLVED and never joins
  key_id = the type id, or `event:<bus>:<key>` for a string key.

  EVENT_SUBSCRIBER registration: attributes.event {bus, key_kind, key,
  key_status, key_id, publishers (in-tree EXACT publisher callers)}.
  EVENT_PUBLISHES relation (EXACT key only): src = the publishing callable,
  dst = key_id, attributes {bus, key, subscribers: [subscriber registration
  ids]} -- the join. Controls: a publisher whose key has no in-tree
  subscriber is a diagnostics row `event_no_subscriber`; a subscriber of an
  external event type is marked `external_event` (no in-tree publisher is
  expected); a non-literal key is a diagnostics row / PARTIAL subscriber
  that never joins.

Schedules (FP12): SCHEDULED_ENTRY attributes.schedule {kind (cron /
  fixed_rate / fixed_delay / every / interval / timeout / initial_delay),
  value, schedule_status: EXACT literal | PARTIAL property placeholder
  (`${..}`) / non-literal | UNRESOLVED none}.

Commands (FP13): COMMAND_ENTRY attributes.command {channel (cli /
  tauri_invoke / spring_runner), name, path (space-joined command path from
  the tree root), path_status, ...}.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from analyzer_store import framework_facts as ff


def key_id(bus: str, key_kind: str, key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    if key_kind == "type":
        return key
    return f"event:{bus}:{key}"


@dataclass
class _Pub:
    framework: str
    bus: str
    file: str
    line: Optional[int]
    caller: str
    key_kind: str
    key: Optional[str]
    key_status: str
    registrar: str
    rule: str
    raw: Optional[str]
    adapter: str


@dataclass
class EventFacts:
    language: str
    adapter: str
    regs: List[Dict[str, Any]] = field(default_factory=list)
    diags: List[Dict[str, Any]] = field(default_factory=list)
    pubs: List[_Pub] = field(default_factory=list)
    _n: int = 0

    # ---- FP11 -------------------------------------------------------------------
    def subscriber(self, *, framework: str, bus: str, file: str, line: Optional[int], caller: str, registrar: str,
                   mechanism: str, target: Mapping[str, Any], key_kind: str, key: Optional[str], key_status: str,
                   rule: str, inputs: Sequence[str], liveness: Optional[str] = None,
                   extra: Optional[Mapping[str, Any]] = None, registrar_leaf: Optional[str] = None,
                   col: Optional[int] = None) -> Dict[str, Any]:
        ev: Dict[str, Any] = {"bus": bus, "key_kind": key_kind, "key": key, "key_status": key_status}
        kid = key_id(bus, key_kind, key) if key_status == ff.EXACT else None
        if kid:
            ev["key_id"] = kid
        if key_kind == "type" and str(key or "").startswith("ext:"):
            ev["external_event"] = True
        ev.update(dict(extra or {}))
        site = {"file": file, "line": line, "caller_symbol": caller, "registrar": registrar}
        if col is not None:
            site["col"] = col
        rec = ff.make_registration(
            framework=framework, language=self.language, kind="EVENT_SUBSCRIBER", mechanism=mechanism,
            site=site, target=dict(target), adapter=self.adapter, rule=rule, inputs=inputs,
            attributes={"event": ev}, registrar_leaf=registrar_leaf, liveness=liveness,
        )
        self._n += 1
        # pass F08: the adapter is part of the token -- several adapters of
        # one language run (ts_runtime_hooks + ts_unique) each number from 1
        rec["_ref"] = f"<ref:event_sub:{self.adapter}:{self._n}>"
        self.regs.append(rec)
        return rec

    def publisher(self, *, framework: str, bus: str, file: str, line: Optional[int], caller: str, registrar: str,
                  key_kind: str, key: Optional[str], key_status: str, rule: str, raw: Optional[str] = None) -> None:
        self.pubs.append(_Pub(framework, bus, file, line, caller, key_kind, key, key_status, registrar, rule, raw,
                              self.adapter))

    # ---- FP12 / FP13 ------------------------------------------------------------
    def scheduled(self, *, framework: str, file: str, line: Optional[int], caller: str, registrar: str, mechanism: str,
                  target: Mapping[str, Any], schedule: Mapping[str, Any], rule: str, inputs: Sequence[str],
                  liveness: Optional[str] = None, registrar_leaf: Optional[str] = None) -> Dict[str, Any]:
        rec = ff.make_registration(
            framework=framework, language=self.language, kind="SCHEDULED_ENTRY", mechanism=mechanism,
            site={"file": file, "line": line, "caller_symbol": caller, "registrar": registrar}, target=dict(target),
            adapter=self.adapter, rule=rule, inputs=inputs, attributes={"schedule": dict(schedule)},
            registrar_leaf=registrar_leaf, liveness=liveness,
        )
        self.regs.append(rec)
        return rec

    def command(self, *, framework: str, file: str, line: Optional[int], caller: str, registrar: str, mechanism: str,
                target: Mapping[str, Any], command: Mapping[str, Any], rule: str, inputs: Sequence[str],
                liveness: Optional[str] = None, registrar_leaf: Optional[str] = None,
                col: Optional[int] = None) -> Dict[str, Any]:
        site = {"file": file, "line": line, "caller_symbol": caller, "registrar": registrar}
        if col is not None:
            site["col"] = col
        rec = ff.make_registration(
            framework=framework, language=self.language, kind="COMMAND_ENTRY", mechanism=mechanism,
            site=site, target=dict(target), adapter=self.adapter, rule=rule, inputs=inputs,
            attributes={"command": dict(command)}, registrar_leaf=registrar_leaf, liveness=liveness,
        )
        self.regs.append(rec)
        return rec

    def diag(self, *, framework: str, kind: str, status: str, reason: str, file: str, line: Optional[int],
             raw: Optional[str], rule: str, caller: Optional[str] = None, **extra: Any) -> None:
        site: Dict[str, Any] = {"file": file}
        if isinstance(line, int):
            site["line"] = line
        if caller:
            site["caller_symbol"] = caller
        row = {"framework": framework, "language": self.language, "kind": kind, "status": status, "reason": reason,
               "site": site, "raw": raw, "rule": rule}
        row.update(extra)
        self.diags.append(row)

    # ---- join -------------------------------------------------------------------
    def finish(self) -> Dict[str, List[Dict[str, Any]]]:
        subs_by_key: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
        for r in self.regs:
            ev = (r.get("attributes") or {}).get("event")
            if r.get("kind") == "EVENT_SUBSCRIBER" and isinstance(ev, Mapping) and ev.get("key_id"):
                subs_by_key.setdefault((str(ev["bus"]), str(ev["key_id"])), []).append(r)
        rels: List[Dict[str, Any]] = []
        pubs_by_key: Dict[Tuple[str, str], List[str]] = {}
        seen: set = set()
        for p in sorted(self.pubs, key=lambda x: (x.file, x.line or 0, x.caller, str(x.key))):
            kid = key_id(p.bus, p.key_kind, p.key) if p.key_status == ff.EXACT else None
            if kid is None:
                self.diag(framework=p.framework, kind="EVENT_PUBLISHES", status=ff.UNRESOLVED,
                          reason="dynamic_expression", file=p.file, line=p.line, raw=p.raw or p.key,
                          rule=p.rule, caller=p.caller, bus=p.bus)
                continue
            subs = subs_by_key.get((p.bus, kid)) or []
            pubs_by_key.setdefault((p.bus, kid), []).append(p.caller)
            k = (p.caller, kid, p.bus)
            if k in seen:
                continue
            seen.add(k)
            rels.append({
                "kind": "EVENT_PUBLISHES", "src": p.caller, "dst": kid, "status": ff.EXACT,
                "framework": p.framework, "language": self.language,
                "attributes": {"bus": p.bus, "key_kind": p.key_kind, "key": p.key, "registrar": p.registrar,
                               "subscriber": sorted(str(s["_ref"]) for s in subs)},
            })
            if not subs:
                self.diag(framework=p.framework, kind="EVENT_PUBLISHES", status=ff.UNRESOLVED,
                          reason="event_no_subscriber", file=p.file, line=p.line, raw=p.key, rule=p.rule,
                          caller=p.caller, bus=p.bus, key_id=kid)
        for (bus, kid), subs in subs_by_key.items():
            callers = sorted(set(pubs_by_key.get((bus, kid)) or ()))
            for s in subs:
                s["attributes"]["event"]["publishers"] = callers
        return {"registrations": self.regs, "relations": rels, "diagnostics": self.diags}


def schedule_value(kind: str, member: Any) -> Dict[str, Any]:
    """Annotation / decorator member -> schedule attribute dict."""
    if member is None:
        return {"kind": kind, "value": None, "schedule_status": ff.UNRESOLVED}
    if isinstance(member, Mapping):
        k = member.get("kind")
        v = member.get("value")
        if k in ("string", "str", "number", "int", "long", "const_ref") and v is not None and not member.get("partial"):
            sv = str(v)
            if "${" in sv or "#{" in sv:
                return {"kind": kind, "value": sv, "schedule_status": ff.PARTIAL, "note": "property_placeholder"}
            return {"kind": kind, "value": sv, "schedule_status": ff.EXACT}
        return {"kind": kind, "value": str(v) if v is not None else None, "schedule_status": ff.PARTIAL}
    return {"kind": kind, "value": str(member), "schedule_status": ff.EXACT}
