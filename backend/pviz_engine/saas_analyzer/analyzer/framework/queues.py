# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/queues.py
"""
Message queues and background jobs as cross-runtime calls (2026-12-02; analyzer/framework/crossruntime.py,
channels `queue` and `job`).

    producer.send("orders", value)                    # Kafka         client  queue:kafka:orders
    KafkaConsumer("orders")  /  c.subscribe(["orders"])                server  queue:kafka:orders
    ch.basic_publish(exchange="", routing_key="jobs")  # RabbitMQ      client  queue:amqp:jobs
    ch.basic_consume(queue="jobs", on_message_callback=handle)        server  queue:amqp:jobs
    r.publish("events", msg) / p.subscribe("events")   # Redis pub/sub          queue:redis:events
    add.delay(2, 3) / app.send_task("proj.tasks.add")  # Celery        client  job:celery:..
    @app.task def add(..)                                              server  job:celery:..

A producer is a client site, a consumer an EVENT_SUBSCRIBER registration on bus `queue` (a job: the task's
existing registration gains `attributes.job.keys`). Keys come from literals or module string constants only;
anything else is a PARTIAL / UNRESOLVED key that never joins. A RabbitMQ publish to a named exchange is
PARTIAL: which queues it reaches depends on bindings the analyzer does not model. A topic with several
consumers fans out (one EXACT row per consumer).

Proof of the client API: the object is built in the same function body (or assigned to `self.<attr>` in any
method of the class) by an import-resolved constructor (`kafka.KafkaProducer`, `confluent_kafka.Producer`,
`aiokafka.AIOKafkaProducer`, `redis.Redis` / `redis.from_url`, `pika.BlockingConnection(..).channel()`,
`celery.Celery`). A Celery `.delay` / `.apply_async` is proven on a name imported from a module of the
repository or a decorated function of the same module.
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

import ast
from typing import Any, Dict, Iterable, List, Mapping, Optional, Set, Tuple

from analyzer.framework import crossruntime as xr
from analyzer_store import framework_facts as ff

ADAPTER = "queues@1"
_PY_INPUTS = ("python.ast", "python.import_bindings")

# constructor fq -> object kind
_PY_CTORS = {
    "kafka.KafkaProducer": "kafka_producer", "kafka.producer.KafkaProducer": "kafka_producer",
    "aiokafka.AIOKafkaProducer": "kafka_producer",
    "kafka.KafkaConsumer": "kafka_consumer", "kafka.consumer.KafkaConsumer": "kafka_consumer",
    "aiokafka.AIOKafkaConsumer": "kafka_consumer",
    "confluent_kafka.Producer": "kafka_producer_c", "confluent_kafka.Consumer": "kafka_consumer",
    "redis.Redis": "redis", "redis.StrictRedis": "redis", "redis.from_url": "redis", "redis.Redis.from_url": "redis",
    "redis.asyncio.Redis": "redis", "redis.asyncio.from_url": "redis",
    "pika.BlockingConnection": "amqp_conn", "pika.SelectConnection": "amqp_conn",
    "celery.Celery": "celery_app",
}


def queue_key(broker: str, topic: Optional[str], status: str) -> Tuple[Optional[str], str]:
    if topic is None or status == ff.UNRESOLVED:
        return None, ff.UNRESOLVED
    return f"queue:{broker}:{topic}", (ff.EXACT if status == ff.EXACT and "{?}" not in topic else ff.PARTIAL)


def consumer_registration(*, framework: str, language: str, file: str, line: Optional[int], caller: str,
                          registrar: str, handler: Optional[str], broker: str, topic: str, rule: str,
                          inputs: Iterable[str]) -> Dict[str, Any]:
    """An EVENT_SUBSCRIBER on bus `queue` for one topic. The target is the handler when one is named, else the
    function that consumes (its loop reads the messages)."""
    target = {"status": ff.EXACT, "symbol": handler or caller, "target_kind": "callable"}
    return ff.make_registration(
        framework=framework, language=language, kind="EVENT_SUBSCRIBER", mechanism="imperative_call",
        site={"file": file, "line": line, "caller_symbol": caller, "registrar": registrar}, target=target,
        adapter=ADAPTER, rule=rule, inputs=list(inputs),
        attributes={"event": {"bus": "queue", "broker": broker, "key": f"queue:{broker}:{topic}",
                              "key_status": ff.EXACT, "topic": topic}},
        registrar_leaf=registrar.rsplit(".", 1)[-1])


def celery_job_keys(file_id: str, qualified: str, explicit_name: Optional[str]) -> List[str]:
    """Keys a Celery task answers: its function under every dotted module suffix (a producer imports it as
    `proj.tasks.add`, the file may be `src/proj/tasks.py`) and its task name (the explicit `name=` or Celery's
    default, the module path and function name)."""
    from adapters.canonical import moduleish_for_path

    parts = moduleish_for_path(file_id).split(".")
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    dotted = [".".join(parts[i:] + [qualified]) for i in range(len(parts))] or [qualified]
    keys = [f"job:celery:fn:{d}" for d in dotted]
    keys += [f"job:celery:name:{explicit_name}"] if explicit_name else [f"job:celery:name:{d}" for d in dotted]
    return sorted(set(keys))


# ---------------------------------------------------------------------------------------------- Python
def _abs_imports(tree: ast.Module, file_id: str) -> Dict[str, str]:
    """name -> imported fq, relative imports resolved against the file's module path."""
    from adapters.canonical import moduleish_for_path

    mod = moduleish_for_path(file_id).split(".")
    # 2026-12-03 (review): the module of `a/b/__init__.py` is already the package `a.b` (both branches dropped a
    # segment, so `from .tasks import add` there resolved to `a.tasks.add`)
    pkg = mod if file_id.endswith("__init__.py") else mod[:-1]
    out: Dict[str, str] = {}
    for stmt in tree.body:
        if isinstance(stmt, ast.Import):
            for a in stmt.names:
                out[a.asname or a.name.split(".", 1)[0]] = a.name if a.asname else a.name.split(".", 1)[0]
        elif isinstance(stmt, ast.ImportFrom):
            if stmt.level:
                base = pkg[:len(pkg) - (stmt.level - 1)] if stmt.level - 1 <= len(pkg) else []
                module = ".".join(base + ([stmt.module] if stmt.module else []))
            else:
                module = stmt.module or ""
            for a in stmt.names:
                if a.name != "*" and module:
                    out[a.asname or a.name] = f"{module}.{a.name}"
    return out


def _params(fn: Any) -> List[str]:
    a = fn.args
    return [x.arg for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x is not None]


def _chain(node: ast.AST) -> List[str]:
    out: List[str] = []
    while isinstance(node, ast.Attribute):
        out.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        out.append(node.id)
        return list(reversed(out))
    return []


def python_celery_apps(texts: Dict[str, str]) -> set:
    """Dotted names (every module suffix) of the module-level Celery apps of the repository: `app = Celery(..)` in
    `shop/celery_app.py` gives `shop.celery_app.app` and `celery_app.app`. Another module that imports one has a
    proven Celery app (the usual layout: the app in one module, tasks and producers in others)."""
    from adapters.canonical import moduleish_for_path

    out: set = set()
    for rel, text in texts.items():
        if "Celery" not in text:
            continue
        try:
            tree = ast.parse(text)
        except SyntaxError as _exc:
            swallowed("analyzer/framework/queues:python_celery_apps", _exc)
            continue
        imports = _abs_imports(tree, rel)
        parts = moduleish_for_path(rel).split(".")
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        for st in tree.body:
            if isinstance(st, ast.Assign) and len(st.targets) == 1 and isinstance(st.targets[0], ast.Name) \
                    and isinstance(st.value, ast.Call):
                ch = _chain(st.value.func)
                if ch and ch[0] in imports and ".".join([imports[ch[0]]] + ch[1:]) == "celery.Celery":
                    for i in range(len(parts)):
                        out.add(".".join(parts[i:] + [st.targets[0].id]))
    return out


def _nearest_module(dotted: str, rel: str, modules: Mapping[str, List[str]]) -> Optional[str]:
    """The repository module an absolute import `dotted` written in file `rel` denotes: of the files whose module path
    ends with it, the one sharing the most leading directories with the importing file (its own application);
    None when none or several are equally near."""
    files = modules.get(dotted) or []
    if not files:
        return None
    here = rel.split("/")[:-1]

    def shared(f: str) -> int:
        n = 0
        for x, y in zip(here, f.split("/")[:-1]):
            if x != y:
                break
            n += 1
        return n

    best = max(shared(f) for f in files)
    near = [f for f in files if shared(f) == best]
    return near[0] if len(near) == 1 else None


def python_module_index(files: Any) -> Dict[str, List[str]]:
    """dotted module suffix -> the Python files it can denote (`tasks` and `svc_a.tasks` for `svc_a/tasks.py`)."""
    from adapters.canonical import moduleish_for_path

    out: Dict[str, List[str]] = {}
    for f in sorted(files or ()):
        parts = moduleish_for_path(f).split(".")
        if parts and parts[-1] == "__init__":
            parts = parts[:-1]
        for i in range(len(parts)):
            out.setdefault(".".join(parts[i:]), []).append(f)
    return out


def python_queue_facts(rel: str, text: str, celery_apps: Optional[set] = None,
                       modules: Optional[Mapping[str, List[str]]] = None
                       ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(client sites, consumer registrations) of one Python file. `celery_apps`: python_celery_apps of the
    repository; a task decorated through an imported app is registered here (python_adapters registers the ones
    whose app is built in the same module). `modules`: python_module_index of the repository's Python files."""
    if not any(m in text for m in ("kafka", "redis", "pika", "celery", ".delay(", ".apply_async(", "send_task")):
        return [], []
    try:
        tree = ast.parse(text)
    except SyntaxError as _exc:
        swallowed("analyzer/framework/queues:python_queue_facts", _exc)
        return [], []
    from analyzer.framework.python_crossruntime import _module_string_constants, _str
    from analyzer_store.call_graph_types import make_symbol_id

    imports = _abs_imports(tree, rel)
    consts = _module_string_constants(tree)
    sites: List[Dict[str, Any]] = []
    regs: List[Dict[str, Any]] = []
    module_funcs = {s.name for s in tree.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef))}
    decorated = {s.name for s in tree.body if isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef)) and s.decorator_list}
    from adapters.canonical import moduleish_for_path
    module = moduleish_for_path(rel)

    def fq_of(expr: ast.AST) -> Optional[str]:
        ch = _chain(expr)
        if not ch or ch[0] not in imports:
            return None
        return ".".join([imports[ch[0]]] + ch[1:])

    def kind_of(value: ast.AST, scope: Dict[str, str]) -> Optional[str]:
        if not isinstance(value, ast.Call):
            return None
        k = _PY_CTORS.get(fq_of(value.func) or "")
        if k:
            return k
        f = value.func
        if isinstance(f, ast.Attribute):
            recv = _recv_kind(f.value, scope)
            if f.attr == "channel" and recv == "amqp_conn":
                return "amqp_channel"
            if f.attr == "pubsub" and recv == "redis":
                return "redis_pubsub"
        return None

    def _recv_kind(node: ast.AST, scope: Dict[str, str]) -> Optional[str]:
        if isinstance(node, ast.Call):   # `redis.Redis().pubsub()`, `pika.BlockingConnection(..).channel()`
            return kind_of(node, scope)
        if isinstance(node, ast.Name):
            return scope.get(node.id)
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
            return scope.get("self." + node.attr)
        return None

    def text_of(node: Optional[ast.AST]) -> Tuple[Optional[str], str]:
        return _str(node, consts) if node is not None else (None, ff.UNRESOLVED)

    def handler_of(node: Optional[ast.AST], cls: Optional[str]) -> Optional[str]:
        if isinstance(node, ast.Name) and node.id in module_funcs:
            return make_symbol_id(rel, name=node.id)
        if cls and isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
            return make_symbol_id(rel, qualifier_chain=[cls], name=node.attr)
        return None

    def client(call: ast.Call, caller: str, channel: str, framework: str, api: str, key: Optional[str],
               kst: str, raw: Optional[str], attrs: Optional[Dict[str, Any]] = None) -> None:
        sites.append(xr.make_client_site(
            channel=channel, framework=framework, language="python", file=rel, line=call.lineno,
            col=call.col_offset, caller=caller, client=api, key=key, key_status=kst, raw=raw,
            attributes=attrs or {}, rule=f"{ADAPTER}.python.{framework}", adapter=ADAPTER, inputs=_PY_INPUTS))

    def consumer(call: ast.Call, caller: str, framework: str, broker: str, registrar: str, topic_node: ast.AST,
                 handler: Optional[str]) -> None:
        t, st = text_of(topic_node)
        if t is None or st != ff.EXACT:
            return
        regs.append(consumer_registration(
            framework=framework, language="python", file=rel, line=call.lineno, caller=caller, registrar=registrar,
            handler=handler, broker=broker, topic=t, rule=f"{ADAPTER}.python.{framework}.consumer", inputs=_PY_INPUTS))

    def topics_of(node: Optional[ast.AST]) -> List[ast.AST]:
        if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
            return list(node.elts)
        return [node] if node is not None else []

    def bind(body: ast.AST, scope: Dict[str, str], params: Any = ()) -> Set[str]:
        """Sets the kind of each name the body binds and returns every name it binds (2026-12-03, review). A name is
        a queue object only when each of its bindings makes the same kind of object: a parameter, a loop variable or
        a second assignment of something else hides an object of that name from an outer scope. Before, the outer
        kind stayed (`client = redis.Redis()` at module level made the `client` parameter of an MQTT callback a
        Redis client) and the last queue constructor won."""
        kinds: Dict[str, Set[Optional[str]]] = {p: {None} for p in params}

        def names(target: ast.AST) -> List[str]:
            if isinstance(target, ast.Name):
                return [target.id]
            if isinstance(target, (ast.Tuple, ast.List)):
                return [n for e in target.elts for n in names(e)]
            if isinstance(target, ast.Starred):
                return names(target.value)
            return []

        for node in ast.walk(body):
            if isinstance(node, ast.Assign):
                one = len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                for t in node.targets:
                    for n in names(t):
                        kinds.setdefault(n, set()).add(kind_of(node.value, scope) if one else None)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
                for n in names(node.target):
                    value = getattr(node, "value", None)
                    kinds.setdefault(n, set()).add(
                        kind_of(value, scope) if isinstance(node, ast.AnnAssign) and value is not None else None)
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    for n in names(item.optional_vars) if item.optional_vars is not None else ():
                        kinds.setdefault(n, set()).add(
                            kind_of(item.context_expr, scope) if isinstance(item.optional_vars, ast.Name) else None)
            elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
                for n in names(node.target):
                    kinds.setdefault(n, set()).add(None)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                kinds.setdefault(node.name, set()).add(None)
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    kinds.setdefault((a.asname or a.name).split(".", 1)[0], set()).add(None)
        for name, ks in kinds.items():
            only = next(iter(ks)) if len(ks) == 1 else None
            if only:
                scope[name] = only
            else:
                scope.pop(name, None)
        return set(kinds)

    def visit(stmts: List[ast.stmt], caller: str, scope: Dict[str, str], cls: Optional[str],
              params: Any = ()) -> None:
        body = ast.Module(body=stmts, type_ignores=[])
        bound = bind(body, scope, params)
        for node in ast.walk(body):
            if not isinstance(node, ast.Call):
                continue
            f = node.func
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            ctor = _PY_CTORS.get(fq_of(f) or "")
            if ctor == "kafka_consumer" and node.args:
                for t in node.args:
                    consumer(node, caller, "kafka", "kafka", fq_of(f) or "KafkaConsumer", t, None)
                continue
            if not isinstance(f, ast.Attribute):
                continue
            recv = _recv_kind(f.value, scope)
            m = f.attr
            if recv == "kafka_producer" and m in ("send", "send_and_wait"):
                t, st = text_of(node.args[0] if node.args else kw.get("topic"))
                key, kst = queue_key("kafka", t, st)
                client(node, caller, "queue", "kafka", f"kafka.{m}", key, kst, t)
            elif recv == "kafka_producer_c" and m == "produce":
                t, st = text_of(node.args[0] if node.args else kw.get("topic"))
                key, kst = queue_key("kafka", t, st)
                client(node, caller, "queue", "kafka", "confluent_kafka.produce", key, kst, t)
            elif recv == "kafka_consumer" and m == "subscribe":
                for t in topics_of(node.args[0] if node.args else kw.get("topics")):
                    consumer(node, caller, "kafka", "kafka", "kafka.subscribe", t, None)
            elif recv == "redis" and m == "publish":
                t, st = text_of(node.args[0] if node.args else kw.get("channel"))
                key, kst = queue_key("redis", t, st)
                client(node, caller, "queue", "redis", "redis.publish", key, kst, t)
            elif recv == "redis_pubsub" and m == "subscribe":
                for t in node.args:
                    consumer(node, caller, "redis", "redis", "redis.subscribe", t, None)
                for name, h in kw.items():
                    consumer(node, caller, "redis", "redis", "redis.subscribe", ast.Constant(value=name),
                             handler_of(h, cls))
            elif recv == "amqp_channel" and m == "basic_publish":
                ex, exst = text_of(kw.get("exchange") if "exchange" in kw else (node.args[0] if node.args else None))
                rk, rkst = text_of(kw.get("routing_key") if "routing_key" in kw else
                                   (node.args[1] if len(node.args) > 1 else None))
                if ex == "" and exst == ff.EXACT:
                    key, kst = queue_key("amqp", rk, rkst)
                    client(node, caller, "queue", "amqp", "pika.basic_publish", key, kst, rk)
                else:
                    # a named exchange: the queues it reaches depend on bindings (not modeled)
                    raw = f"{ex if ex is not None else '{?}'}/{rk if rk is not None else '{?}'}"
                    client(node, caller, "queue", "amqp", "pika.basic_publish", f"queue:amqp-exchange:{raw}",
                           ff.PARTIAL if ex is not None else ff.UNRESOLVED, raw, {"exchange": ex})
            elif recv == "amqp_channel" and m == "basic_consume":
                q = kw.get("queue")
                cb = kw.get("on_message_callback") or kw.get("consumer_callback")
                if q is None and len(node.args) >= 2:
                    # 2026-12-03 (review): pika >= 1.0 is basic_consume(queue, on_message_callback), pika < 1.0 was
                    # basic_consume(callback, queue): the queue is the argument that is a string. The old order was
                    # assumed for every two-argument call, so `basic_consume("jobs", cb)` registered no consumer.
                    first_is_text = text_of(node.args[0])[1] == ff.EXACT
                    q, cb = (node.args[0], node.args[1]) if first_is_text else (node.args[1], node.args[0])
                elif q is None and node.args:
                    q = node.args[0]
                elif q is not None and cb is None and node.args:
                    cb = node.args[0]          # basic_consume(callback, queue="jobs")
                if q is not None:
                    consumer(node, caller, "amqp", "amqp", "pika.basic_consume", q, handler_of(cb, cls))
            elif recv == "celery_app" and m == "send_task":
                t, st = text_of(node.args[0] if node.args else kw.get("name"))
                key = f"job:celery:name:{t}" if t is not None and st == ff.EXACT else None
                client(node, caller, "job", "celery", "celery.send_task", key,
                       ff.EXACT if key else ff.UNRESOLVED, t)
            elif m in ("delay", "apply_async") and isinstance(f.value, ast.Name):
                name = f.value.id
                if name in bound:
                    continue        # a parameter or local of this name, not the imported task
                fq = imports.get(name)
                if fq is None and name in decorated:
                    fq = f"{module}.{name}"
                if fq is None or fq.split(".", 1)[0] in ("celery",):
                    continue
                # 2026-12-03 (review): `from tasks import add` in svc_b/worker.py is svc_b/tasks.py when that file
                # exists, not another application's `tasks.add`: the key names the module by its full path
                if modules is not None and name in imports and "." in fq:
                    mod_name, _, task = fq.rpartition(".")
                    target = _nearest_module(mod_name, rel, modules)
                    if target is not None:
                        parts = moduleish_for_path(target).split(".")
                        fq = ".".join((parts[:-1] if parts[-1] == "__init__" else parts) + [task])
                client(node, caller, "job", "celery", f"celery.{m}", f"job:celery:fn:{fq}", ff.EXACT, fq)

    # self.<attr> objects built in any method of a class are visible in every method of it
    module_scope: Dict[str, str] = {}
    # module-level objects first: a function may use one defined below it (function and class bodies are not module
    # bindings)
    bind(ast.Module(body=[s for s in tree.body if not isinstance(
        s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))], type_ignores=[]), module_scope)
    imported_apps = {n for n, fq in imports.items() if fq in (celery_apps or set())}
    for n in imported_apps:
        module_scope.setdefault(n, "celery_app")

    def task_registration(fn: ast.AST, qualified: str) -> None:
        """`@app.task` / `@app.task(name=..)` with `app` an imported Celery app of the repository."""
        for dec in getattr(fn, "decorator_list", None) or ():
            func = dec.func if isinstance(dec, ast.Call) else dec
            ch = _chain(func)
            if len(ch) == 2 and ch[0] in imported_apps and ch[1] == "task":
                name = None
                if isinstance(dec, ast.Call):
                    for k in dec.keywords:
                        if k.arg == "name" and isinstance(k.value, ast.Constant) and isinstance(k.value.value, str):
                            name = k.value.value
                symbol = make_symbol_id(rel, name=qualified) if "." not in qualified else \
                    make_symbol_id(rel, qualifier_chain=[qualified.split(".", 1)[0]], name=qualified.split(".", 1)[1])
                regs.append(ff.make_registration(
                    framework="celery", language="python", kind="SCHEDULED_ENTRY", mechanism="decorator",
                    site={"file": rel, "line": dec.lineno, "caller_symbol": symbol,
                          "registrar": f"{imports[ch[0]]}.task", "receiver": ch[0]},
                    target={"status": ff.EXACT, "symbol": symbol, "target_kind": "callable"},
                    adapter=ADAPTER, rule=f"{ADAPTER}.python.celery.imported_app_task", inputs=list(_PY_INPUTS),
                    attributes={"job": {"system": "celery", "keys": celery_job_keys(rel, qualified, name)}},
                    registrar_leaf="task"))
                return

    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            task_registration(stmt, stmt.name)
    module_stmts: List[ast.stmt] = []
    for stmt in tree.body:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
            visit(list(stmt.body), make_symbol_id(rel, name=stmt.name), dict(module_scope), None, _params(stmt))
        elif isinstance(stmt, ast.ClassDef):
            attrs: Dict[str, str] = {}
            for sub in ast.walk(stmt):
                if isinstance(sub, ast.Assign) and len(sub.targets) == 1 and isinstance(sub.targets[0], ast.Attribute) \
                        and isinstance(sub.targets[0].value, ast.Name) and sub.targets[0].value.id == "self":
                    k = kind_of(sub.value, {**module_scope, **attrs})
                    if k:
                        attrs["self." + sub.targets[0].attr] = k
            for sub in stmt.body:
                if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    visit(list(sub.body), make_symbol_id(rel, qualifier_chain=[stmt.name], name=sub.name),
                          {**module_scope, **attrs}, stmt.name, _params(sub))
        else:
            module_stmts.append(stmt)
    if module_stmts:
        visit(module_stmts, make_symbol_id(rel, name="<file>"), dict(module_scope), None)
    return sites, regs
