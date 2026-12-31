# SPDX-License-Identifier: AGPL-3.0-only
"""Message queues as cross-runtime calls: Spring Kafka / AMQP in Java (2026-12-02, analyzer/framework/jvm_crossruntime.py).

    kafkaTemplate.send("orders", order)               ->  @KafkaListener(topics = "orders") void onOrder(..)
    rabbitTemplate.convertAndSend("jobs", job)         ->  @RabbitListener(queues = "jobs") void onJob(..)
    rabbitTemplate.convertAndSend("audit", "x", m)     ->  PARTIAL (a named exchange: bindings are not modeled)
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

PUB = "src/main/java/com/acme/OrderService.java"
FILES = {
    "pom.xml": """<project><modelVersion>4.0.0</modelVersion><groupId>a</groupId><artifactId>q</artifactId><version>1</version>
<dependencies>
<dependency><groupId>org.springframework.kafka</groupId><artifactId>spring-kafka</artifactId><version>3.1.0</version></dependency>
<dependency><groupId>org.springframework.amqp</groupId><artifactId>spring-rabbit</artifactId><version>3.1.0</version></dependency>
</dependencies></project>
""",
    PUB: """\
package com.acme;

import org.springframework.amqp.rabbit.core.RabbitTemplate;
import org.springframework.kafka.core.KafkaTemplate;

public class OrderService {
    private final KafkaTemplate<String, String> kafkaTemplate;
    private final RabbitTemplate rabbitTemplate;

    public OrderService(KafkaTemplate<String, String> kafkaTemplate, RabbitTemplate rabbitTemplate) {
        this.kafkaTemplate = kafkaTemplate;
        this.rabbitTemplate = rabbitTemplate;
    }

    public void place(String order) {
        kafkaTemplate.send("orders", order); // KAFKA-SEND
        rabbitTemplate.convertAndSend("jobs", order); // RABBIT-QUEUE
        rabbitTemplate.convertAndSend("audit", "x", order); // RABBIT-EXCHANGE
    }
}
""",
    "src/main/java/com/acme/Listeners.java": """\
package com.acme;

import org.springframework.amqp.rabbit.annotation.RabbitListener;
import org.springframework.kafka.annotation.KafkaListener;

public class Listeners {
    @KafkaListener(topics = "orders", groupId = "billing")
    public void onOrder(String order) {
    }

    @RabbitListener(queues = {"jobs"})
    public void onJob(String job) {
    }
}
""",
}


@pytest.fixture(scope="module")
def calls(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("xr36")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="xr36-jvm-queues")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]["population"]["cross_runtime"]["calls"]


def _rows(calls, marker):
    line = next(i for i, ln in enumerate(FILES[PUB].splitlines(), 1) if ln.rstrip().endswith("// " + marker))
    return [c for c in calls if c["client"]["file"] == PUB and c["client"]["line"] == line]


@pytest.mark.parametrize("marker, key, handler", [
    ("KAFKA-SEND", "queue:kafka:orders", "src/main/java/com/acme/Listeners.java#com.acme.Listeners.onOrder"),
    ("RABBIT-QUEUE", "queue:amqp:jobs", "src/main/java/com/acme/Listeners.java#com.acme.Listeners.onJob"),
])
def test_a_spring_producer_joins_its_listener(calls, marker, key, handler):
    rows = _rows(calls, marker)
    assert len(rows) == 1, rows
    assert (rows[0]["key"], rows[0]["status"]) == (key, "EXACT"), rows[0]
    assert rows[0]["server"]["handler"].startswith(handler), rows[0]


def test_a_named_exchange_never_joins(calls):
    rows = _rows(calls, "RABBIT-EXCHANGE")
    assert len(rows) == 1 and (rows[0]["status"], rows[0]["key_status"]) == ("UNRESOLVED", "PARTIAL"), rows
