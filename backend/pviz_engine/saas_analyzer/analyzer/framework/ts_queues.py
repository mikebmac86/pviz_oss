# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/ts_queues.py
"""
Message queues and background jobs of TS / JS files (2026-12-02; the model is analyzer/framework/queues.py).

  kafkajs        `new Kafka(..)` -> `.producer()` / `.consumer()`; `producer.send({ topic })`,
                 `consumer.subscribe({ topic | topics })`
  amqplib        `amqp.connect(..)` -> `.createChannel()`; `ch.sendToQueue(q)`, `ch.publish(exchange, key)` (PARTIAL
                 unless the default exchange ''), `ch.consume(q, handler)`
  BullMQ / Bull  `new Queue('n')` then `.add(..)` (job:bullmq:n); `new Worker('n', processor)`, `queue.process(handler)`
  Redis          `new Redis()` (ioredis) / `createClient()` (redis): `.publish(ch)`, `.subscribe(ch)`
  NATS           `connect(..)` -> `nc.publish(subject)`, `nc.subscribe(subject)`

The file must import the library; an object is proven by the variable (or `this.<field>`) it is assigned to in the
same file. Names must be string literals.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from analyzer.framework import crossruntime as xr
from analyzer.framework.queues import ADAPTER, consumer_registration, queue_key
from analyzer_store import framework_facts as ff

_LIBS = {
    "kafkajs": re.compile(r"""['"]kafkajs['"]"""),
    "amqplib": re.compile(r"""['"]amqplib(?:/callback_api)?['"]"""),
    "bullmq": re.compile(r"""['"](bullmq|bull)['"]"""),
    "ioredis": re.compile(r"""['"](ioredis|redis)['"]"""),
    "nats": re.compile(r"""['"]nats['"]"""),
}
_INPUTS = ("ts.call_sites",)
_EXT = (".js", ".ts", ".mjs", ".cjs", ".jsx", ".tsx", ".mts", ".cts")


_BULL_WORKER = re.compile(r"\bWorker\b[^;]{0,300}['\"](?:bullmq|bull)['\"]")


def _str(a: Optional[Mapping[str, Any]]) -> Tuple[Optional[str], str]:
    if isinstance(a, Mapping) and a.get("kind") == "string" and not a.get("truncated"):
        return str(a.get("value")), ff.EXACT
    return None, ff.UNRESOLVED


def _holder(rec: Mapping[str, Any]) -> Optional[str]:
    obj = rec.get("object") or {}
    if obj.get("kind") == "ident":
        return str(obj.get("name"))
    if obj.get("kind") == "member" and (obj.get("object") or {}).get("kind") == "this":
        return "this." + str(obj.get("name"))
    return None


def _object_kinds(recs: List[Mapping[str, Any]], libs: set) -> Dict[str, Tuple[str, Optional[str]]]:
    """variable -> (object kind, queue name) for the objects the file builds. A variable the file assigns objects of
    different kinds (or a queue object in one place and another call's result elsewhere) is none of them
    (2026-12-03, review: the last queue constructor won for the whole file)."""
    kinds: Dict[str, Tuple[str, Optional[str]]] = {}
    for _ in range(3):   # objects built from objects: `new Kafka()` -> `.producer()`
        made: Dict[str, set] = {}
        for rec in recs:
            var = (rec.get("assigned") or {}).get("name")
            if not var:
                continue
            cal = rec.get("callee") or {}
            name = str(cal.get("name") or "")
            h = kinds.get(_holder(rec) or "", (None, None))[0]
            args = rec.get("args") or []
            k: Optional[Tuple[str, Optional[str]]] = None
            if rec.get("new") and name == "Kafka" and "kafkajs" in libs:
                k = ("kafka", None)
            elif h == "kafka" and name in ("producer", "consumer"):
                k = ("kafka_" + name, None)
            elif "amqplib" in libs and name == "connect" and cal.get("kind") == "member":
                k = ("amqp_conn", None)
            elif h == "amqp_conn" and name in ("createChannel", "createConfirmChannel"):
                k = ("amqp_channel", None)
            elif rec.get("new") and name == "Queue" and "bullmq" in libs:
                k = ("bull_queue", _str(args[0] if args else None)[0])
            elif "ioredis" in libs and ((rec.get("new") and name in ("Redis", "IORedis"))
                                        or name == "createClient" or (h == "redis" and name == "duplicate")):
                k = ("redis", None)
            elif "nats" in libs and name == "connect" and cal.get("kind") == "ident":
                k = ("nats", None)
            made.setdefault(str(var), set()).add(k)
            if k:
                kinds[str(var)] = k
        for var, ks in made.items():
            if len(ks) > 1:
                kinds.pop(var, None)
    return kinds


def ts_queue_facts(*, files: Iterable[str], scan_root: Any,
                   call_sites_by_file: Optional[Mapping[str, Iterable[Mapping[str, Any]]]] = None,
                   **_unused: Any) -> Dict[str, List[Any]]:
    from analyzer_store.call_graph_types import make_symbol_id, ts_js_member_name

    sites: List[Dict[str, Any]] = []
    regs: List[Dict[str, Any]] = []
    root = Path(scan_root) if scan_root is not None else None
    for rel in sorted(set(files)):
        if root is None or not rel.endswith(_EXT):
            continue
        try:
            text = (root / rel).read_text(encoding="utf-8", errors="replace")
        except OSError as _exc:
            swallowed("analyzer/framework/ts_queues:ts_queue_facts", _exc)
            continue
        libs = {k for k, rx in _LIBS.items() if rx.search(text)}
        if not libs:
            continue
        recs = [r for r in (call_sites_by_file or {}).get(rel) or () if isinstance(r, Mapping)]
        kinds = _object_kinds(recs, libs)

        def caller_of(rec: Mapping[str, Any]) -> str:
            cname, owner = rec.get("caller"), rec.get("owner_class")
            if owner and cname:
                return make_symbol_id(rel, name=ts_js_member_name(str(owner), str(cname), bool(rec.get("is_static"))))
            return make_symbol_id(rel, name=str(cname or "<module>"))

        def handler_of(a: Optional[Mapping[str, Any]]) -> Optional[str]:
            if isinstance(a, Mapping) and a.get("kind") == "ident":
                n = str(a.get("name"))
                if re.search(r"\bfunction\s+" + re.escape(n) + r"\s*\(|\b(?:const|let|var)\s+" + re.escape(n) + r"\s*=",
                             text):
                    return make_symbol_id(rel, name=n)
            return None

        def client(rec: Mapping[str, Any], channel: str, framework: str, api: str, key: Optional[str], kst: str,
                   raw: Optional[str], attrs: Optional[Dict[str, Any]] = None) -> None:
            sites.append(xr.make_client_site(
                channel=channel, framework=framework, language="typescript_javascript", file=rel,
                line=rec.get("line"), col=rec.get("col"), caller=caller_of(rec), client=api, key=key, key_status=kst,
                raw=raw, attributes=attrs or {}, rule=f"{ADAPTER}.ts.{framework}", adapter=ADAPTER, inputs=_INPUTS))

        def consumer(rec: Mapping[str, Any], framework: str, registrar: str, topic: Optional[str],
                     handler: Optional[str]) -> None:
            if topic is None:
                return
            regs.append(consumer_registration(
                framework=framework, language="typescript_javascript", file=rel, line=rec.get("line"),
                caller=caller_of(rec), registrar=registrar, handler=handler, broker=framework, topic=topic,
                rule=f"{ADAPTER}.ts.{framework}.consumer", inputs=_INPUTS))

        def job(rec: Mapping[str, Any], qname: str, handler: Optional[str], registrar: str) -> None:
            caller = caller_of(rec)
            regs.append(ff.make_registration(
                framework="bullmq", language="typescript_javascript", kind="SCHEDULED_ENTRY",
                mechanism="imperative_call",
                site={"file": rel, "line": rec.get("line"), "caller_symbol": caller, "registrar": registrar},
                target={"status": ff.EXACT, "symbol": handler or caller, "target_kind": "callable"},
                adapter=ADAPTER, rule=f"{ADAPTER}.ts.bullmq.worker", inputs=list(_INPUTS),
                attributes={"job": {"system": "bullmq", "keys": [f"job:bullmq:{qname}"], "queue": qname}},
                registrar_leaf=registrar.rsplit(".", 1)[-1]))

        for rec in recs:
            cal = rec.get("callee") or {}
            name = str(cal.get("name") or "")
            args = rec.get("args") or []
            a0 = args[0] if args else None
            # 2026-12-03 (review): `Worker` must be BullMQ's: a `new Worker("./thread.js")` of worker_threads in a
            # file that also mentions bullmq was registered as the job queue "./thread.js"
            if rec.get("new") and name == "Worker" and "bullmq" in libs and _BULL_WORKER.search(text):
                q, _st = _str(a0)
                if q is not None:
                    job(rec, q, handler_of(args[1] if len(args) > 1 else None), "bullmq.Worker")
                continue
            if cal.get("kind") != "member":
                continue
            kind, qname = kinds.get(_holder(rec) or "", (None, None))
            if kind == "kafka_producer" and name in ("send", "sendBatch"):
                t, st = _str(((a0 or {}).get("fields") or {}).get("topic"))
                key, kst = queue_key("kafka", t, st)
                client(rec, "queue", "kafka", "kafkajs.send", key, kst, t)
            elif kind == "kafka_consumer" and name == "subscribe":
                fields = (a0 or {}).get("fields") or {}
                tops = [fields["topic"]] if fields.get("topic") else list((fields.get("topics") or {}).get("items") or ())
                for t in tops:
                    consumer(rec, "kafka", "kafkajs.subscribe", _str(t)[0], None)
            elif kind == "amqp_channel" and name == "sendToQueue":
                t, st = _str(a0)
                key, kst = queue_key("amqp", t, st)
                client(rec, "queue", "amqp", "amqplib.sendToQueue", key, kst, t)
            elif kind == "amqp_channel" and name == "publish":
                ex, exst = _str(a0)
                rk, rkst = _str(args[1] if len(args) > 1 else None)
                if ex == "" and exst == ff.EXACT:
                    key, kst = queue_key("amqp", rk, rkst)
                    client(rec, "queue", "amqp", "amqplib.publish", key, kst, rk)
                else:
                    raw = f"{ex if ex is not None else '{?}'}/{rk if rk is not None else '{?}'}"
                    client(rec, "queue", "amqp", "amqplib.publish", f"queue:amqp-exchange:{raw}",
                           ff.PARTIAL if ex is not None else ff.UNRESOLVED, raw, {"exchange": ex})
            elif kind == "amqp_channel" and name == "consume":
                consumer(rec, "amqp", "amqplib.consume", _str(a0)[0], handler_of(args[1] if len(args) > 1 else None))
            elif kind == "bull_queue" and name == "add":
                key = f"job:bullmq:{qname}" if qname else None
                client(rec, "job", "bullmq", "bullmq.Queue.add", key, ff.EXACT if key else ff.UNRESOLVED, qname)
            elif kind == "bull_queue" and name == "process" and qname:
                h = next((handler_of(a) for a in args if isinstance(a, Mapping) and a.get("kind") == "ident"), None)
                job(rec, qname, h, "bull.Queue.process")
            elif kind == "redis" and name == "publish":
                t, st = _str(a0)
                key, kst = queue_key("redis", t, st)
                client(rec, "queue", "redis", "redis.publish", key, kst, t)
            elif kind == "redis" and name == "subscribe":
                for a in args:
                    t, st = _str(a)
                    if st == ff.EXACT:
                        consumer(rec, "redis", "redis.subscribe", t, None)
            elif kind == "nats" and name == "publish":
                t, st = _str(a0)
                key, kst = queue_key("nats", t, st)
                client(rec, "queue", "nats", "nats.publish", key, kst, t)
            elif kind == "nats" and name == "subscribe":
                consumer(rec, "nats", "nats.subscribe", _str(a0)[0], None)
    return {"client_sites": sites, "registrations": regs}
