# SPDX-License-Identifier: AGPL-3.0-only
"""Message queues and background jobs as cross-runtime calls: TS / JS (2026-12-02, analyzer/framework/ts_queues.py).

    producer.send({ topic: "orders" })   ->  consumer.subscribe({ topic: "orders" })        (kafkajs)
    ch.sendToQueue("jobs", buf)          ->  ch.consume("jobs", onJob)                      (amqplib)
    emails.add("welcome", data)          ->  new Worker("emails", sendEmail)                (BullMQ)
    pub.publish("events", m)             ->  sub.subscribe("events")                        (ioredis)
    nc.publish("audit.log", m)           ->  nc.subscribe("audit.log")                      (NATS)
A Python consumer of the same Kafka topic also receives the message (fan-out across languages).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

PUB = "web/src/publish.ts"
FILES = {
    "web/package.json": '{"name": "web", "dependencies": {"kafkajs": "2.2.4", "amqplib": "0.10.3", "bullmq": "5.1.0", '
                        '"ioredis": "5.3.2", "nats": "2.18.0"}}\n',
    PUB: """\
import { Kafka } from "kafkajs";
import amqp from "amqplib";
import { Queue } from "bullmq";
import Redis from "ioredis";
import { connect } from "nats";

const kafka = new Kafka({ clientId: "web", brokers: ["k:9092"] });
const producer = kafka.producer();
const emails = new Queue("emails");
const pub = new Redis();

export async function placeOrder(order: unknown) {
  await producer.send({ topic: "orders", messages: [{ value: JSON.stringify(order) }] }); // KAFKA-SEND
  await emails.add("welcome", { order }); // BULL-ADD
  await pub.publish("events", "placed"); // REDIS-PUBLISH
}

export async function enqueue(body: Buffer, topic: string) {
  const conn = await amqp.connect("amqp://mq");
  const ch = await conn.createChannel();
  ch.sendToQueue("jobs", body); // AMQP-QUEUE
  ch.publish("audit", "x", body); // AMQP-EXCHANGE
  await producer.send({ topic, messages: [] }); // KAFKA-DYNAMIC
}

export async function audit() {
  const nc = await connect({ servers: "nats://n" });
  nc.publish("audit.log", new Uint8Array()); // NATS-PUBLISH
}
""",
    "worker/package.json": '{"name": "worker", "dependencies": {"kafkajs": "2.2.4", "amqplib": "0.10.3", '
                           '"bullmq": "5.1.0", "ioredis": "5.3.2", "nats": "2.18.0"}}\n',
    "worker/src/consume.ts": """\
import { Kafka } from "kafkajs";
import amqp from "amqplib";
import { Worker } from "bullmq";
import Redis from "ioredis";
import { connect } from "nats";

const kafka = new Kafka({ clientId: "worker", brokers: ["k:9092"] });

export async function billing() {
  const consumer = kafka.consumer({ groupId: "billing" });
  await consumer.subscribe({ topic: "orders" });
}

function onJob(msg: unknown) {
  return msg;
}

export async function work() {
  const conn = await amqp.connect("amqp://mq");
  const ch = await conn.createChannel();
  await ch.consume("jobs", onJob);
}

async function sendEmail(job: unknown) {
  return job;
}

export const mailer = new Worker("emails", sendEmail);

export async function listen() {
  const sub = new Redis();
  await sub.subscribe("events");
}

export async function auditor() {
  const nc = await connect({ servers: "nats://n" });
  nc.subscribe("audit.log");
}
""",
    "py/requirements.txt": "kafka-python==2.0.2\n",
    "py/shipping.py": """\
from kafka import KafkaConsumer


def shipping_loop():
    for m in KafkaConsumer("orders"):
        print(m)
""",
}


@pytest.fixture(scope="module")
def xr(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr35")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr35-ts-queues")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]


def _rows(xr, marker):
    line = next(i for i, ln in enumerate(FILES[PUB].splitlines(), 1) if ln.rstrip().endswith("// " + marker))
    return [c for c in xr["calls"] if c["client"]["file"] == PUB and c["client"]["line"] == line]


def test_kafka_fans_out_to_a_ts_and_a_python_consumer(xr):
    rows = _rows(xr, "KAFKA-SEND")
    assert len(rows) == 2 and {r["status"] for r in rows} == {"EXACT"}, rows
    assert {r["server"]["handler"] for r in rows} == {"worker/src/consume.ts#billing", "py/shipping.py#shipping_loop"}
    assert {r["server"]["language"] for r in rows} == {"typescript_javascript", "python"}


@pytest.mark.parametrize("marker, key, handler", [
    ("AMQP-QUEUE", "queue:amqp:jobs", "worker/src/consume.ts#onJob"),
    ("BULL-ADD", "job:bullmq:emails", "worker/src/consume.ts#sendEmail"),
    ("REDIS-PUBLISH", "queue:redis:events", "worker/src/consume.ts#listen"),
    ("NATS-PUBLISH", "queue:nats:audit.log", "worker/src/consume.ts#auditor"),
])
def test_a_producer_joins_its_consumer(xr, marker, key, handler):
    rows = _rows(xr, marker)
    assert len(rows) == 1, rows
    assert (rows[0]["key"], rows[0]["status"], rows[0]["server"]["handler"]) == (key, "EXACT", handler), rows[0]


@pytest.mark.parametrize("marker, key_status", [("AMQP-EXCHANGE", "PARTIAL"), ("KAFKA-DYNAMIC", "UNRESOLVED")])
def test_an_unknown_destination_never_joins(xr, marker, key_status):
    rows = _rows(xr, marker)
    assert len(rows) == 1 and rows[0]["status"] == "UNRESOLVED" and rows[0]["key_status"] == key_status, rows
