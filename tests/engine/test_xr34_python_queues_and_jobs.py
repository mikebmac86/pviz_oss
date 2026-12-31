# SPDX-License-Identifier: AGPL-3.0-only
"""Message queues and background jobs as cross-runtime calls: Python (2026-12-02, analyzer/framework/queues.py).

    producer.send("orders", v)  ->  KafkaConsumer("orders") / consumer.subscribe(["orders"])   (fan-out)
    r.publish("events", m)      ->  p.subscribe("events")
    ch.basic_publish(exchange="", routing_key="jobs")  ->  ch.basic_consume(queue="jobs", on_message_callback=h)
    add.delay(1, 2) / app.send_task("shop.tasks.add")  ->  @app.task def add
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    "requirements.txt": "kafka-python==2.0.2\nredis==5.0.0\npika==1.3.2\ncelery==5.3.0\n",
    "shop/__init__.py": "",
    "shop/celery_app.py": """\
from celery import Celery

app = Celery("shop")
""",
    "shop/tasks.py": """\
from shop.celery_app import app


@app.task
def add(x, y):
    return x + y


@app.task(name="shop.reports.build")
def build_report(day):
    return day
""",
    "shop/publish.py": """\
import redis
import pika
from kafka import KafkaProducer
from shop.celery_app import app
from shop.tasks import add
from . import tasks as t
from .tasks import build_report

TOPIC = "orders"


class Publisher:
    def __init__(self):
        self.producer = KafkaProducer(bootstrap_servers="k:9092")

    def order_placed(self, order):
        self.producer.send(TOPIC, order)  # KAFKA-SEND


def notify(msg):
    r = redis.Redis()
    r.publish("events", msg)  # REDIS-PUBLISH


def enqueue(body):
    ch = pika.BlockingConnection(pika.ConnectionParameters("mq")).channel()
    ch.basic_publish(exchange="", routing_key="jobs", body=body)  # AMQP-QUEUE
    ch.basic_publish(exchange="audit", routing_key="x", body=body)  # AMQP-EXCHANGE


def schedule(name):
    add.delay(1, 2)  # CELERY-DELAY
    build_report.apply_async(args=["mon"])  # CELERY-RELATIVE
    app.send_task("shop.reports.build")  # CELERY-NAME
    app.send_task(name)  # CELERY-DYNAMIC
""",
    "shop/consume.py": """\
import redis
import pika
from kafka import KafkaConsumer


def billing_loop():
    consumer = KafkaConsumer("orders", bootstrap_servers="k:9092")
    for m in consumer:
        print(m)


def shipping_loop():
    c = KafkaConsumer(bootstrap_servers="k:9092")
    c.subscribe(["orders"])


def listen():
    p = redis.Redis().pubsub()
    p.subscribe("events")


def on_job(ch, method, props, body):
    return body


def work():
    ch = pika.BlockingConnection(pika.ConnectionParameters("mq")).channel()
    ch.basic_consume(queue="jobs", on_message_callback=on_job)
""",
}
PUB = "shop/publish.py"


@pytest.fixture(scope="module")
def xr(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr34")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr34-python-queues")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return {**bundle["framework"]["population"]["cross_runtime"], "_population": bundle["framework"]["population"]}


def _rows(xr, marker):
    line = next(i for i, ln in enumerate(FILES[PUB].splitlines(), 1) if ln.rstrip().endswith("# " + marker))
    return [c for c in xr["calls"] if c["client"]["file"] == PUB and c["client"]["line"] == line]


def test_a_kafka_topic_with_two_consumers_fans_out(xr):
    rows = _rows(xr, "KAFKA-SEND")
    assert {r["status"] for r in rows} == {"EXACT"} and len(rows) == 2, rows
    assert {r["key"] for r in rows} == {"queue:kafka:orders"}
    assert {r["server"]["handler"] for r in rows} == {"shop/consume.py#billing_loop", "shop/consume.py#shipping_loop"}
    assert all(r["attributes"]["fanout"] == 2 for r in rows)
    assert rows[0]["client"]["caller_symbol"] == PUB + "#Publisher.order_placed"


@pytest.mark.parametrize("marker, key, handler", [
    ("REDIS-PUBLISH", "queue:redis:events", "shop/consume.py#listen"),
    ("AMQP-QUEUE", "queue:amqp:jobs", "shop/consume.py#on_job"),
    ("CELERY-DELAY", "job:celery:fn:shop.tasks.add", "shop/tasks.py#add"),
    ("CELERY-RELATIVE", "job:celery:fn:shop.tasks.build_report", "shop/tasks.py#build_report"),
    ("CELERY-NAME", "job:celery:name:shop.reports.build", "shop/tasks.py#build_report"),
])
def test_a_producer_joins_its_consumer(xr, marker, key, handler):
    rows = _rows(xr, marker)
    assert len(rows) == 1, rows
    assert (rows[0]["key"], rows[0]["status"], rows[0]["server"]["handler"]) == (key, "EXACT", handler), rows[0]


@pytest.mark.parametrize("marker, status", [("AMQP-EXCHANGE", "PARTIAL"), ("CELERY-DYNAMIC", "UNRESOLVED")])
def test_an_unknown_destination_never_joins(xr, marker, status):
    rows = _rows(xr, marker)
    assert len(rows) == 1 and rows[0]["status"] == "UNRESOLVED" and rows[0]["key_status"] == status, rows


def test_the_relations_and_file_edges_carry_the_queue_channels(xr):
    chans = {r["attributes"]["channel"] for r in xr["relations"]}
    assert {"queue", "job"} <= chans, chans
    edges = {(e["src"], e["dst"]) for e in xr.get("file_edges") or ()}
    assert (PUB, "shop/consume.py") in edges and (PUB, "shop/tasks.py") in edges



def test_a_task_of_an_imported_celery_app_is_registered_not_unproven(xr):
    """`@app.task` with `app` imported from shop/celery_app.py: a SCHEDULED_ENTRY with job keys, and no longer a
    `registrar_unproven` decorator-leaf diagnostic."""
    pop = xr["_population"]
    tasks = [r for r in pop["registrations"] if r.get("kind") == "SCHEDULED_ENTRY" and (r.get("attributes") or {}).get("job")]
    assert {r["target"]["symbol"] for r in tasks} == {"shop/tasks.py#add", "shop/tasks.py#build_report"}
    assert [d for d in pop["diagnostics"] if d.get("framework") == "python_decorator_leaf"] == []
