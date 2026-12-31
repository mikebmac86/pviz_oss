# SPDX-License-Identifier: AGPL-3.0-only
"""Python queues and Celery: names are read in their scope, and an import denotes the nearest module (review of
2026-12-03).

- a parameter, or a name bound to something else, hides a queue object of that name (the module-level
  `client = redis.Redis()` made the `client` parameter of another library's callback a Redis client);
- pika: the queue of `basic_consume` is its string argument, in either argument order;
- Celery: `from tasks import add` in one application is that application's `tasks.py`, not another application's
  task of the same module suffix; a parameter named like an imported task is not the task; a relative import in a
  package's `__init__.py` resolves inside the package.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

FILES = {
    "requirements.txt": "celery==5.3.6\nkafka-python==2.0.2\nredis==5.0.1\npika==1.3.2\n",
    "bus/mqtt.py": """\
import redis

client = redis.Redis()


def on_connect(client, userdata, flags, rc):
    client.publish("status", "online")  # PARAM-SHADOW


def reassigned(make):
    c = redis.Redis()
    c = make()
    c.publish("status", "x")  # REASSIGNED


def announce():
    client.publish("status", "up")  # MODULE-OBJECT
""",
    "bus/amqp.py": """\
import pika


def on_new(ch, method, props, body):
    return body


def on_old(ch, method, props, body):
    return body


def on_kw(ch, method, props, body):
    return body


def work():
    ch = pika.BlockingConnection(pika.ConnectionParameters("mq")).channel()
    ch.basic_consume("jobs-new", on_new)
    ch.basic_consume(on_old, "jobs-old")
    ch.basic_consume(on_kw, queue="jobs-kw")


def send(body):
    ch = pika.BlockingConnection(pika.ConnectionParameters("mq")).channel()
    ch.basic_publish(exchange="", routing_key="jobs-new", body=body)  # PIKA-NEW-ORDER
    ch.basic_publish(exchange="", routing_key="jobs-old", body=body)  # PIKA-OLD-ORDER
    ch.basic_publish(exchange="", routing_key="jobs-kw", body=body)  # PIKA-KEYWORD-QUEUE
""",
    "svc_a/celery_app.py": "from celery import Celery\n\napp = Celery(\"a\")\n",
    "svc_a/tasks.py": "from svc_a.celery_app import app\n\n\n@app.task\ndef add(x, y):\n    return x + y\n",
    "svc_a/worker.py": """\
from tasks import add


def run():
    add.delay(1, 2)  # CELERY-OWN-APP


def run_with(add):
    add.delay(1, 2)  # CELERY-PARAM
""",
    "svc_b/tasks.py": "def add(x, y):\n    return x - y\n",
    "svc_b/worker.py": """\
from tasks import add


def run():
    add.delay(1, 2)  # CELERY-OTHER-APP
""",
    "pkg/tasks.py": "from svc_a.celery_app import app\n\n\n@app.task\ndef mul(x):\n    return x * 2\n",
    "pkg/__init__.py": """\
from .tasks import mul


def go():
    mul.delay(2)  # CELERY-INIT-RELATIVE
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr39")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr39-python-queue-scope")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _rows(calls, marker):
    file, line = next((f, i) for f, t in FILES.items() for i, ln in enumerate(t.splitlines(), 1)
                      if ln.rstrip().endswith("# " + marker))
    return [c for c in calls if c["client"]["file"] == file and c["client"]["line"] == line
            and c["channel"] in ("queue", "job")]


@pytest.mark.parametrize("marker", ["PARAM-SHADOW", "REASSIGNED", "CELERY-PARAM"])
def test_a_name_bound_to_something_else_is_no_queue_object(calls, marker):
    assert _rows(calls, marker) == []


def test_the_module_level_object_is_still_a_queue_client(calls):
    rows = _rows(calls, "MODULE-OBJECT")
    assert len(rows) == 1 and rows[0]["key"] == "queue:redis:status", rows


@pytest.mark.parametrize("marker, handler", [
    ("PIKA-NEW-ORDER", "bus/amqp.py#on_new"), ("PIKA-OLD-ORDER", "bus/amqp.py#on_old"),
    ("PIKA-KEYWORD-QUEUE", "bus/amqp.py#on_kw"),
])
def test_pika_consumers_are_read_in_either_argument_order(calls, marker, handler):
    rows = _rows(calls, marker)
    assert len(rows) == 1 and (rows[0]["status"], rows[0]["server"]["handler"]) == ("EXACT", handler), rows


def test_a_celery_import_denotes_the_module_of_its_own_application(calls):
    own = _rows(calls, "CELERY-OWN-APP")
    assert len(own) == 1 and (own[0]["status"], own[0]["server"]["handler"]) == ("EXACT", "svc_a/tasks.py#add"), own
    other = _rows(calls, "CELERY-OTHER-APP")
    assert len(other) == 1 and other[0]["status"] != "EXACT", other
    assert other[0]["key"] == "job:celery:fn:svc_b.tasks.add", other


def test_a_relative_import_in_a_package_init_resolves_inside_the_package(calls):
    rows = _rows(calls, "CELERY-INIT-RELATIVE")
    assert len(rows) == 1 and (rows[0]["status"], rows[0]["server"]["handler"]) == ("EXACT", "pkg/tasks.py#mul"), rows
