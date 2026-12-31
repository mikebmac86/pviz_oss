# SPDX-License-Identifier: AGPL-3.0-only
# analyzer/framework/stage.py
"""
Per-language framework stage (pass F01): detection + the language's
adapters -> one canonical `framework_facts_<language>.json` beside the
language's call_graph / method_ownership artifacts.

Called best-effort at the end of each language run with that run's own
already-parsed inputs (no re-parsing of compiled-helper output). A failure
never blocks the language's nodes/edges/call graph; it is logged and the
artifact is simply absent (the bundle then reports no framework facts for
that language).
"""
from __future__ import annotations
try:  # trace component (docs/DEBUGGING.md)
    from diagnostics.logging import swallowed
except ImportError:  # pragma: no cover - used outside the engine process
    def swallowed(*_a, **_k):
        return None

from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from analyzer_store import framework_facts as ff

try:
    from diagnostics.logging import log_event
except Exception:  # pragma: no cover
    def log_event(*_a: Any, **_k: Any) -> None:
        return None


def _failed(event: str, language: str, e: BaseException, *, whole_language: bool = False) -> None:
    """Fork patch 0119: a framework-stage failure is logged as before AND recorded for the pipeline
    (core/stage_failures.py), so the bundle says the framework facts are incomplete."""
    log_event(event, language=language, err=f"{type(e).__name__}:{str(e)[:300]}")
    try:
        from core.stage_failures import record

        record(
            stage="framework", component=f"framework_stage:{language}:{event.split(':', 1)[-1]}", language=language,
            exc=e, affected_outputs=["framework"],
            fallback=("no framework facts for this language" if whole_language
                      else "this language's other framework facts are in the bundle; this part is missing"),
            severity="medium" if whole_language else "low",
        )
    except Exception:
        pass


def _write(language: str, artifact_dir: Path, detection: Any, regs: Iterable[Dict[str, Any]],
           diags: Iterable[Mapping[str, Any]], relations: Iterable[Mapping[str, Any]] = (),
           declarations: Iterable[Mapping[str, Any]] = (),
           client_sites: Iterable[Mapping[str, Any]] = (),
           config_reads: Iterable[Mapping[str, Any]] = ()) -> Path:
    payload = ff.build_artifact(
        language=language,
        detections=list(detection.detections) if detection is not None else [],
        registrations=list(regs),
        diagnostics=list(diags) + (list(detection.diagnostics) if detection is not None else []),
        extra_relations=list(relations),
        declarations=list(declarations),
        client_sites=list(client_sites),
        config_reads=list(config_reads),
    )
    path = ff.write_artifact(Path(artifact_dir), payload)
    log_event(
        "FRAMEWORK:facts_written", language=language, path=str(path),
        detections=len(payload["detections"]), registrations=len(payload["registrations"]),
        relations=len(payload["relations"]), diagnostics=len(payload["diagnostics"]),
        client_sites=len(payload.get("client_sites") or ()),
    )
    return path


def _imperative(language: str, regs: List[Dict[str, Any]], diags: List[Dict[str, Any]], fn: Any) -> None:
    """Run one imperative registration adapter (FW-12..FW-15); a failure is
    logged and never drops the language's other framework facts."""
    try:
        r, d = fn()
        regs.extend(r)
        diags.extend(d)
    except Exception as e:
        _failed("FRAMEWORK:imperative_failed", language, e)


def _declarative(language: str, acc: Dict[str, List[Any]], fn: Any) -> None:
    """Run one declarative / DI adapter (FW-16..FW-18, pass F03); its output
    is a mapping of registrations / diagnostics / relations / declarations /
    receiver_calls. A failure is logged and never drops other facts."""
    try:
        out = fn() or {}
        for k, v in out.items():
            acc.setdefault(k, []).extend(list(v or ()))
    except Exception as e:
        _failed("FRAMEWORK:declarative_failed", language, e)


def _ownership_records(ownership: Any) -> List[Mapping[str, Any]]:
    if ownership is None:
        return []
    data = ownership.to_dict() if hasattr(ownership, "to_dict") else ownership
    recs = data.get("records") if isinstance(data, Mapping) else None
    return [r for r in recs or () if isinstance(r, Mapping)]


def run_language_stage(
    *,
    language: str,
    scan_root: Path,
    artifact_dir: Path,
    files: Sequence[Any],
    parse_cache: Optional[Mapping[str, Any]] = None,
    ownership: Any = None,
    rails_events: Optional[Sequence[Mapping[str, Any]]] = None,
    language_inputs: Optional[Mapping[str, Any]] = None,
) -> Optional[Path]:
    """Detection + adapters for one language run; returns the artifact path
    (None when the stage failed -- logged, never raised).

    `language_inputs` (pass F02): the run's own already-built resolver
    inputs the imperative registration adapters need (Go: idx/bp/calls/
    external provider/interface payload; TS/JS: per-file call-site facts and
    call-graph inputs; Rust: parse cache + resolver inputs; JVM: parse
    results). An adapter failure is logged and leaves the other adapters'
    records in place."""
    try:
        from diagnostics.logging import stage as _trace_stage
    except ImportError:  # outside the engine process
        _trace_stage = None
    if _trace_stage is None:
        return _run_language_stage(language=language, scan_root=scan_root, artifact_dir=artifact_dir, files=files, parse_cache=parse_cache,
                                   ownership=ownership, rails_events=rails_events, language_inputs=language_inputs)
    with _trace_stage("framework_stage", language=language):
        return _run_language_stage(language=language, scan_root=scan_root, artifact_dir=artifact_dir, files=files, parse_cache=parse_cache,
                                   ownership=ownership, rails_events=rails_events, language_inputs=language_inputs)


def _run_language_stage(
    *,
    language: str,
    scan_root: Path,
    artifact_dir: Path,
    files: Sequence[Any],
    parse_cache: Optional[Mapping[str, Any]] = None,
    ownership: Any = None,
    rails_events: Optional[Sequence[Mapping[str, Any]]] = None,
    language_inputs: Optional[Mapping[str, Any]] = None,
) -> Optional[Path]:
    try:
        from analyzer.framework.detection import detect_frameworks
        from analyzer.framework.manifests import build_manifest_index, rel_posix

        root = Path(scan_root)
        manifests = build_manifest_index(root)
        detection = detect_frameworks(language=language, scan_root=root, files=files, manifests=manifests)
        regs: List[Dict[str, Any]] = []
        diags: List[Dict[str, Any]] = []
        acc: Dict[str, List[Any]] = {}
        li = dict(language_inputs or {})
        # pass F03 inputs consumed only by the declarative / DI adapters
        decorator_facts = li.pop("decorator_facts_by_file", None)
        # pass F04 inputs consumed only by the file-route / component adapters
        f04 = li.pop("f04_inputs", None)
        value_mounts: List[Any] = []
        if language == "go" and li:
            go_di: Dict[str, List[Any]] = {}
            _imperative(language, regs, diags, lambda: __import__(
                "analyzer.framework.go_adapter", fromlist=["go_registrations"]).go_registrations(
                    repo_root=root, detection=detection, di_out=go_di, **li))
            for k, v in go_di.items():
                acc.setdefault(k, []).extend(v)
            # FW-25 / FW-26 (pass F06): gRPC-Go / Kratos / go-zero / go-kit
            # IDL bindings, GORM entities, generated files
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.go_persistence", fromlist=["go_persistence"]).go_persistence(
                    repo_root=root, detection=detection, **li))
            # FW-27 (pass F07): net/http and generated gRPC client sites
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.go_crossruntime", fromlist=["go_crossruntime"]).go_crossruntime(
                    repo_root=root, detection=detection, **li))
            # FW-28 (pass F08): Beego comment-annotation routes, namespaces,
            # NSRouter mappings, controller lifecycle
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.go_beego", fromlist=["go_beego"]).go_beego(
                    repo_root=root, detection=detection, **li))
        elif language == "typescript_javascript" and li:
            _imperative(language, regs, diags, lambda: __import__(
                "analyzer.framework.ts_adapter", fromlist=["ts_registrations"]).ts_registrations(
                    detection=detection, **li))
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ts_declarative", fromlist=["ts_declarative"]).ts_declarative(
                    detection=detection, decorator_facts_by_file=decorator_facts or {}, **li))
            # FW-22 / FW-23 / FW-24 (pass F05): Nest pipeline middleware,
            # lifecycle contracts / hook callbacks, events, schedules, IPC
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ts_runtime_hooks", fromlist=["ts_runtime_hooks"]).ts_runtime_hooks(
                    detection=detection, decorator_facts_by_file=decorator_facts or {}, **li))
            if f04:
                # FW-19 / FW-20 / FW-21 (pass F04): file routes, SFC report, components
                _declarative(language, acc, lambda: __import__(
                    "analyzer.framework.ts_conventions", fromlist=["ts_conventions"]).ts_conventions(
                        detection=detection, scan_root=root, f04=f04,
                        decorator_facts_by_file=decorator_facts or {}, **li))
            # FW-25 / FW-26 (pass F06): Prisma / TypeORM / Drizzle entities,
            # tRPC procedures, generated route trees / clients
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ts_persistence", fromlist=["ts_persistence"]).ts_persistence(
                    detection=detection, scan_root=root, decorator_facts_by_file=decorator_facts or {}, **li))
            # FW-27 (pass F07): cross-runtime client sites (fetch / axios,
            # Tauri invoke, Electron IPC, tRPC clients, wasm imports) and
            # React server functions ('use server')
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ts_crossruntime", fromlist=["ts_crossruntime"]).ts_crossruntime(
                    detection=detection, scan_root=root, artifact_dir=Path(artifact_dir),
                    module_globals_by_file=(f04 or {}).get("module_globals_by_file"), **li))
            # gRPC Node services (`server.addService(x.Svc.service, {..})`, grpc_polyglot)
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.grpc_polyglot", fromlist=["grpc_node"]).grpc_node(
                    files=sorted((li.get("call_sites_by_file") or {}).keys()), scan_root=root, detection=detection,
                    call_sites_by_file=li.get("call_sites_by_file")))
            # 2026-12-02: message queues and background jobs (kafkajs, amqplib, BullMQ, Redis, NATS)
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ts_queues", fromlist=["ts_queue_facts"]).ts_queue_facts(
                    files=sorted((li.get("call_sites_by_file") or {}).keys()), scan_root=root,
                    call_sites_by_file=li.get("call_sites_by_file")))
            # FW-28 (pass F08): Redux Toolkit action-type keyed reducers,
            # TanStack Query keys, AdonisJS routes, Vite html entries, Strapi
            # content-type schemas
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ts_unique", fromlist=["ts_unique"]).ts_unique(
                    detection=detection, scan_root=root, f04=f04,
                    known_files=[rel_posix(Path(str(x)) if Path(str(x)).is_absolute() else root / str(x), root)
                                 for x in files], **li))
        elif language == "rust" and li:
            _imperative(language, regs, diags, lambda: __import__(
                "analyzer.framework.rust_adapter", fromlist=["rust_registrations"]).rust_registrations(
                    detection=detection, value_mounts_out=value_mounts, **li))
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.rust_declarative", fromlist=["rust_declarative"]).rust_declarative(
                    detection=detection, value_mounts=value_mounts, **li))
            # FW-24 (pass F05): clap / Tauri commands, Tokio tasks
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.rust_commands", fromlist=["rust_commands"]).rust_commands(
                    detection=detection, **li))
            # FW-25 / FW-26 (pass F06): tonic services, Diesel / SeaORM entities
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.rust_persistence", fromlist=["rust_persistence"]).rust_persistence(
                    detection=detection, scan_root=root, **li))
            # FW-27 (pass F07): reqwest / tonic client sites, Leptos / Dioxus
            # `#[server]` functions + their component callers, wasm_bindgen exports
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.rust_crossruntime", fromlist=["rust_crossruntime"]).rust_crossruntime(
                    detection=detection, scan_root=root, **li))
            # FW-28 (pass F08): Bevy ECS systems / access sets / plugins, and
            # Leptos / Dioxus / Yew macro-DSL components (bounded token scans)
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.rust_ecs", fromlist=["rust_ecs"]).rust_ecs(
                    detection=detection, scan_root=root, **li))
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.rust_ui_macros", fromlist=["rust_ui_macros"]).rust_ui_macros(
                    detection=detection, scan_root=root, **li))
        elif language in ("kotlin", "java") and li:
            _imperative(language, regs, diags, lambda: __import__(
                "analyzer.framework.jvm_adapter", fromlist=["jvm_registrations"]).jvm_registrations(
                    language=language, detection=detection, **li))
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.jvm_declarative", fromlist=["jvm_declarative"]).jvm_declarative(
                    language=language, detection=detection, **li))
            # FW-22 / FW-23 / FW-24 (pass F05): filters / interceptors / security,
            # lifecycle contracts, events, schedules, runners, manifests
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.jvm_runtime_hooks", fromlist=["jvm_runtime_hooks"]).jvm_runtime_hooks(
                    language=language, detection=detection, scan_root=root, **li))
            # FW-25 / FW-26 (pass F06): JPA / Hibernate entities, Spring Data
            # repositories, MyBatis mappers, Dagger / Hilt generated
            # components, JavaFX FXML handlers
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.jvm_persistence", fromlist=["jvm_persistence"]).jvm_persistence(
                    language=language, detection=detection, scan_root=root, **li))
            # Phase 7: HTTP client sites (RestTemplate, WebClient, OkHttp, java.net.http, Retrofit, Feign, Ktor)
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.jvm_crossruntime", fromlist=["jvm_crossruntime"]).jvm_crossruntime(
                    language=language, detection=detection, **li))
            # grpc-java services (`extends <Svc>Grpc.<Svc>ImplBase`)
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.grpc_polyglot", fromlist=["grpc_jvm"]).grpc_jvm(
                    language=language, detection=detection, scan_root=root, **li))
        regs.extend(acc.get("registrations") or ())
        diags.extend(acc.get("diagnostics") or ())
        if language == "kotlin":
            from analyzer.framework.runtime_entries import kotlin_runtime_entries

            regs.extend(kotlin_runtime_entries(parse_cache or {}, _ownership_records(ownership)))
            # FW-21 (pass F04): Jetpack Compose @Composable role marking
            try:
                from analyzer.framework.compose import compose_components

                c_decls, c_diags = compose_components(parse_cache or {}, _ownership_records(ownership), detection)
                acc.setdefault("declarations", []).extend(c_decls)
                diags.extend(c_diags)
            except Exception as e:
                _failed("FRAMEWORK:declarative_failed", language, e)
        elif language == "java":
            from analyzer.framework.runtime_entries import java_runtime_entries

            regs.extend(java_runtime_entries(parse_cache or {}, _ownership_records(ownership)))
        elif language == "rust":
            from analyzer.framework.runtime_entries import rust_runtime_entries

            r, d = rust_runtime_entries(parse_cache or {}, manifests, detection)
            regs.extend(r)
            diags.extend(d)
        elif language == "typescript_javascript":
            from analyzer.framework.runtime_entries import node_package_entries

            known = [rel_posix(Path(str(f)) if Path(str(f)).is_absolute() else root / str(f), root) for f in files]
            regs.extend(node_package_entries(manifests, known))
        elif language == "ruby":
            from analyzer.framework.rails_adapter import rails_registrations

            r, d = rails_registrations(list(rails_events or ()), detection)
            regs.extend(r)
            diags.extend(d)
            # Phase 7: Net::HTTP / Faraday / HTTParty / RestClient client sites
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.ruby_crossruntime", fromlist=["ruby_crossruntime"]).ruby_crossruntime(
                    parsed_files=li.get("parsed_files") or {}))
            # 2026-12-02: Sidekiq / ActiveJob workers and producers (this branch runs after the merge of `acc`
            # registrations above, so they are added here)
            try:
                from analyzer.framework.ruby_queues import ruby_queue_facts

                rq = ruby_queue_facts(parsed_files=li.get("parsed_files") or {})
                regs.extend(rq.get("registrations") or ())
                acc.setdefault("client_sites", []).extend(rq.get("client_sites") or ())
            except Exception as e:
                swallowed("analyzer/framework/stage:_run_language_stage", e)
                _failed("FRAMEWORK:declarative_failed", language, e)
        elif language == "python":
            from analyzer.framework.python_adapters import python_file_registrations

            texts: Dict[str, str] = {}
            for f in sorted({str(x) for x in files}):
                p = Path(f) if Path(f).is_absolute() else root / f
                rel = rel_posix(p, root)
                try:
                    texts[rel] = p.read_text(encoding="utf-8", errors="replace")
                except Exception as _exc:
                    swallowed("analyzer/framework/stage:_run_language_stage", _exc)
                    continue
            # Phase 7 (2026-12-02): string constants a client imports from another module
            try:
                from analyzer.framework.python_crossruntime import module_constants_index

                constants_index = module_constants_index(texts)
            except Exception as e:
                constants_index = {}
                _failed("FRAMEWORK:declarative_failed", language, e)
            celery_apps = None   # 2026-12-02: computed on first use (analyzer/framework/queues.py)
            py_modules = None
            for rel in sorted(texts):
                text = texts[rel]
                r, d = python_file_registrations(rel, text)
                regs.extend(r)
                diags.extend(d)
                # FW-27 (pass F07): requests / httpx client sites
                try:
                    from analyzer.framework.python_crossruntime import python_client_sites

                    acc.setdefault("client_sites", []).extend(python_client_sites(rel, text, constants_index))
                except Exception as e:
                    _failed("FRAMEWORK:declarative_failed", language, e)
                # 2026-12-02: message queues and background jobs (analyzer/framework/queues.py)
                try:
                    from analyzer.framework.queues import python_celery_apps, python_module_index, python_queue_facts

                    if celery_apps is None:
                        celery_apps = python_celery_apps(texts)
                        py_modules = python_module_index(texts)
                    qs, qr = python_queue_facts(rel, text, celery_apps, py_modules)
                    acc.setdefault("client_sites", []).extend(qs)
                    regs.extend(qr)
                    # a task proven through an imported Celery app is no longer an unproven decorator leaf
                    proven = {str((g.get("target") or {}).get("symbol")) for g in qr if (g.get("attributes") or {}).get("job")}
                    if proven:
                        diags[:] = [x for x in diags if not (x.get("framework") == "python_decorator_leaf"
                                                             and str((x.get("site") or {}).get("caller_symbol")) in proven)]
                except Exception as e:
                    swallowed("analyzer/framework/stage:_run_language_stage", e)
                    _failed("FRAMEWORK:declarative_failed", language, e)
            # gRPC servicers and stubs (grpc_polyglot)
            _declarative(language, acc, lambda: __import__(
                "analyzer.framework.grpc_polyglot", fromlist=["grpc_python"]).grpc_python(
                    texts=texts, scan_root=root, detection=detection))
            regs.extend(acc.pop("registrations", None) or ())
            diags.extend(acc.pop("diagnostics", None) or ())
        # FW-22 (pass F05): order indices, effective middleware chains per
        # route and MIDDLEWARE_* relations over every adapter's records
        relations = list(acc.get("relations") or ())
        try:
            from analyzer.framework.ordering import compose

            relations.extend(compose(regs))
        except Exception as e:
            from analyzer.framework.ordering import strip_private

            strip_private(regs)
            _failed("FRAMEWORK:ordering_failed", language, e)
        path = _write(language, Path(artifact_dir), detection, regs, diags,
                      relations=relations, declarations=acc.get("declarations") or (),
                      client_sites=acc.get("client_sites") or (),
                      config_reads=acc.get("config_reads") or ())
        if acc.get("receiver_calls"):
            # FW-17: injected-receiver call typing (own reason, real calls only)
            try:
                from analyzer.framework.di_receivers import apply_receiver_calls

                stats = apply_receiver_calls(Path(artifact_dir), language, acc["receiver_calls"])
                log_event("FRAMEWORK:di_receiver_calls", language=language, **stats)
            except Exception as e:
                _failed("FRAMEWORK:di_receiver_calls_failed", language, e)
        return path
    except Exception as e:  # never fatal for the language run
        swallowed("analyzer/framework/stage:_run_language_stage", e)
        _failed("FRAMEWORK:facts_failed", language, e, whole_language=True)
        return None
