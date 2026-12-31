# SPDX-License-Identifier: AGPL-3.0-only
"""Decorator routes + dependency injection (analyzer/framework/ts_declarative.py) and ordering / lifecycle /
events / schedules (analyzer/framework/ts_runtime_hooks.py).

  nest/      NestJS: `@Controller` x method decorators (string, none, array paths, a namespace import of
             `@nestjs/common`), `@Injectable` providers, `@Module({providers})` with `useClass` / `useValue`,
             `@Inject('TOKEN')`, an interface-typed parameter; the request pipeline (`@UseGuards` /
             `@UseInterceptors` on class and method, `app.useGlobalPipes(..)`); `@OnEvent` subscribers (literal
             and wildcard) with an `EventEmitter2.emit` publisher; `@Cron` / `@Interval` schedules; and the same
             decorator names imported from a project module (nothing)
  angular/   `@Injectable` services, constructor injection and `inject(T)` fields, component `providers`,
             lifecycle contract methods (`implements OnInit`)
  react/     class component lifecycle methods and `useEffect` callbacks
  vue/       `onMounted` in a composable
  solid/     `onMount` / `onCleanup`
  electron/  `ipcMain.handle / on` and `ipcRenderer.on` subscribers, `ipcRenderer.invoke / send` and
             `webContents.send` publishers on the electron_ipc bus; a project object named ipcMain
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"


def _pkg(name, **deps):
    return json.dumps({"name": name, "version": "1.0.0", "private": True, "dependencies": deps}, indent=2) + "\n"


FILES = {
    # ------------------------------------------------------------------ NestJS
    "nest/package.json": _pkg("nest-app", **{"@nestjs/common": "10.3.0", "@nestjs/core": "10.3.0",
                                             "@nestjs/event-emitter": "2.0.4", "@nestjs/schedule": "4.0.2",
                                             "reflect-metadata": "0.2.2", "rxjs": "7.8.1"}),
    "nest/src/main.ts":
        "import { ValidationPipe } from '@nestjs/common';\n"
        "import { NestFactory } from '@nestjs/core';\n"
        "import { AppModule } from './app.module';\n"
        "import { AuthGuard } from './auth/auth.guard';\n\n"
        "async function bootstrap() {\n"
        "  const app = await NestFactory.create(AppModule);\n"
        "  app.useGlobalPipes(new ValidationPipe());\n"
        "  app.useGlobalGuards(new AuthGuard());\n"
        "  await app.listen(3000);\n"
        "}\n\n"
        "bootstrap();\n",
    "nest/src/app.module.ts":
        "import { Module } from '@nestjs/common';\n"
        "import { AuthGuard } from './auth/auth.guard';\n"
        "import { HealthController } from './health.controller';\n"
        "import { Mailer, SmtpMailer } from './mailer';\n"
        "import { ReportsService } from './reports.service';\n"
        "import { UsersController } from './users/users.controller';\n"
        "import { UsersListener } from './users/users.listener';\n"
        "import { UsersService } from './users/users.service';\n\n"
        "@Module({\n"
        "  controllers: [UsersController, HealthController],\n"
        "  providers: [\n"
        "    UsersService,\n"
        "    UsersListener,\n"
        "    ReportsService,\n"
        "    AuthGuard,\n"
        "    { provide: 'CONFIG', useValue: { region: 'eu' } },\n"
        "    { provide: Mailer, useClass: SmtpMailer },\n"
        "  ],\n"
        "})\n"
        "export class AppModule {}\n",
    "nest/src/auth/auth.guard.ts":
        "import { CanActivate, Injectable } from '@nestjs/common';\n\n"
        "@Injectable()\n"
        "export class AuthGuard implements CanActivate {\n"
        "  canActivate() {\n    return true;\n  }\n}\n",
    "nest/src/logging.interceptor.ts":
        "import { CallHandler, ExecutionContext, Injectable, NestInterceptor } from '@nestjs/common';\n\n"
        "@Injectable()\n"
        "export class LoggingInterceptor implements NestInterceptor {\n"
        "  intercept(context: ExecutionContext, next: CallHandler) {\n    return next.handle();\n  }\n}\n",
    "nest/src/mailer.ts":
        "import { Injectable } from '@nestjs/common';\n\n"
        "export abstract class Mailer {\n  abstract send(to: string): void;\n}\n\n"
        "@Injectable()\n"
        "export class SmtpMailer extends Mailer {\n"
        "  send(to: string) {\n    void to;\n  }\n}\n",
    "nest/src/clock.ts": "export interface Clock {\n  now(): number;\n}\n",
    "nest/src/users/users.controller.ts":
        "import { Body, Controller, Delete, Get, Param, Post, UseGuards, UseInterceptors } from '@nestjs/common';\n"
        "import { AuthGuard } from '../auth/auth.guard';\n"
        "import { LoggingInterceptor } from '../logging.interceptor';\n"
        "import { UsersService } from './users.service';\n\n"
        "@Controller('users')\n"
        "@UseGuards(AuthGuard)\n"
        "export class UsersController {\n"
        "  constructor(private readonly usersService: UsersService) {}\n\n"
        "  @Get()\n"
        "  findAll() {\n    return this.usersService.findAll();\n  }\n\n"
        "  @Get(':id')\n"
        "  @UseInterceptors(LoggingInterceptor)\n"
        "  findOne(@Param('id') id: string) {\n    return this.usersService.findOne(id);\n  }\n\n"
        "  @Post()\n"
        "  create(@Body() body: { name: string }) {\n    return this.usersService.create(body.name);\n  }\n\n"
        "  @Delete([':id', ':id/purge'])\n"
        "  remove(@Param('id') id: string) {\n    return id;\n  }\n\n"
        "  describe() {\n    return 'users';\n  }\n"
        "}\n",
    "nest/src/users/users.service.ts":
        "import { Inject, Injectable } from '@nestjs/common';\n"
        "import { EventEmitter2 } from '@nestjs/event-emitter';\n"
        "import type { Clock } from '../clock';\n"
        "import { Mailer } from '../mailer';\n\n"
        "@Injectable()\n"
        "export class UsersService {\n"
        "  constructor(\n"
        "    @Inject('CONFIG') private readonly config: { region: string },\n"
        "    private readonly mailer: Mailer,\n"
        "    private readonly events: EventEmitter2,\n"
        "    private readonly clock: Clock,\n"
        "  ) {}\n\n"
        "  findAll() {\n    this.events.emit('user.listed', { region: this.config.region });\n    return [];\n  }\n\n"
        "  findOne(id: string) {\n    return { id, at: this.clock.now() };\n  }\n\n"
        "  create(name: string) {\n    this.mailer.send(name);\n    this.events.emit('user.created', { name });\n    return { name };\n  }\n"
        "}\n",
    "nest/src/users/users.listener.ts":
        "import { Injectable } from '@nestjs/common';\n"
        "import { OnEvent } from '@nestjs/event-emitter';\n\n"
        "@Injectable()\n"
        "export class UsersListener {\n"
        "  @OnEvent('user.created')\n"
        "  welcome(payload: { name: string }) {\n    return payload.name;\n  }\n\n"
        "  @OnEvent('order.*')\n"
        "  anyOrder() {\n    return true;\n  }\n"
        "}\n",
    "nest/src/reports.service.ts":
        "import { Injectable } from '@nestjs/common';\n"
        "import { Cron, Interval } from '@nestjs/schedule';\n\n"
        "@Injectable()\n"
        "export class ReportsService {\n"
        "  @Cron('0 3 * * *')\n"
        "  nightly() {\n    return 'report';\n  }\n\n"
        "  @Interval(60000)\n"
        "  heartbeat() {\n    return 'beat';\n  }\n\n"
        "  manual() {\n    return 'manual';\n  }\n"
        "}\n",
    "nest/src/health.controller.ts":
        "import * as common from '@nestjs/common';\n\n"
        "@common.Controller({ path: 'health' })\n"
        "export class HealthController {\n"
        "  @common.Get('live')\n"
        "  live() {\n    return { ok: true };\n  }\n"
        "}\n",
    # the same decorator names from a project module: no route, no schedule, no subscriber
    "nest/src/legacy/legacy.controller.ts":
        "import { Controller, Cron, Get, OnEvent } from './decorators';\n\n"
        "@Controller('legacy')\n"
        "export class LegacyController {\n"
        "  @Get('items')\n"
        "  items() {\n    return [];\n  }\n\n"
        "  @Cron('* * * * *')\n"
        "  tick() {\n    return 1;\n  }\n\n"
        "  @OnEvent('user.created')\n"
        "  seen() {\n    return 2;\n  }\n"
        "}\n",
    "nest/src/legacy/decorators.ts":
        "type Decorator = (target: unknown, key?: string) => void;\n\n"
        "export function Controller(path: string): Decorator {\n  return () => void path;\n}\n\n"
        "export function Get(path: string): Decorator {\n  return () => void path;\n}\n\n"
        "export function Cron(spec: string): Decorator {\n  return () => void spec;\n}\n\n"
        "export function OnEvent(name: string): Decorator {\n  return () => void name;\n}\n",
    # ------------------------------------------------------------------ Angular
    "angular/package.json": _pkg("ng-app", **{"@angular/core": "17.3.0"}),
    "angular/src/app/data.service.ts":
        "import { Injectable } from '@angular/core';\n\n"
        "@Injectable({ providedIn: 'root' })\n"
        "export class DataService {\n"
        "  load() {\n    return [];\n  }\n}\n",
    "angular/src/app/local-store.ts":
        "import { Injectable } from '@angular/core';\n\n"
        "@Injectable()\n"
        "export class LocalStore {\n"
        "  items: string[] = [];\n\n"
        "  reset() {\n    this.items = [];\n  }\n}\n",
    "angular/src/app/list.component.ts":
        "import { Component, OnDestroy, OnInit, inject } from '@angular/core';\n"
        "import { DataService } from './data.service';\n"
        "import { LocalStore } from './local-store';\n\n"
        "@Component({\n"
        "  selector: 'app-list',\n"
        "  template: '<ul></ul>',\n"
        "  providers: [LocalStore],\n"
        "})\n"
        "export class ListComponent implements OnInit, OnDestroy {\n"
        "  private readonly store = inject(LocalStore);\n\n"
        "  constructor(private readonly data: DataService) {}\n\n"
        "  ngOnInit() {\n    this.data.load();\n  }\n\n"
        "  ngOnDestroy() {\n    this.store.reset();\n  }\n\n"
        "  refresh() {\n    return this.data.load();\n  }\n"
        "}\n",
    # ------------------------------------------------------------------ React lifecycle
    "react/package.json": _pkg("react-app", react="18.3.0", **{"react-dom": "18.3.0"}),
    "react/src/Clock.tsx":
        "import { Component, useEffect, useState } from 'react';\n\n"
        "export class Clock extends Component {\n"
        "  componentDidMount() {\n    document.title = 'clock';\n  }\n\n"
        "  componentWillUnmount() {\n    document.title = '';\n  }\n\n"
        "  tick() {\n    return Date.now();\n  }\n\n"
        "  render() {\n    return <time>{this.tick()}</time>;\n  }\n"
        "}\n\n"
        "function syncTitle() {\n  document.title = 'timer';\n}\n\n"
        "export function Timer() {\n"
        "  const [n, setN] = useState(0);\n"
        "  useEffect(() => {\n    setN(1);\n  }, []);\n"
        "  useEffect(syncTitle);\n"
        "  return <span>{n}</span>;\n"
        "}\n",
    # useEffect of a project module is not React's
    "react/src/Fake.tsx":
        "import { useEffect } from './hooks';\n\n"
        "export function Fake() {\n"
        "  useEffect(() => {\n    document.title = 'fake';\n  });\n"
        "  return <span>fake</span>;\n"
        "}\n",
    "react/src/hooks.ts": "export function useEffect(fn: () => void) {\n  fn();\n}\n",
    # ------------------------------------------------------------------ Vue / Solid callback hooks
    "vue/package.json": _pkg("vue-app", vue="3.4.0"),
    "vue/src/useClock.ts":
        "import { onMounted, onUnmounted, ref } from 'vue';\n\n"
        "function stop() {\n  return 0;\n}\n\n"
        "export function useClock() {\n"
        "  const now = ref(0);\n"
        "  onMounted(() => {\n    now.value = Date.now();\n  });\n"
        "  onUnmounted(stop);\n"
        "  return now;\n"
        "}\n",
    "solid/package.json": _pkg("solid-app", **{"solid-js": "1.8.0"}),
    "solid/src/Ticker.tsx":
        "import { createSignal, onCleanup, onMount } from 'solid-js';\n\n"
        "export function Ticker() {\n"
        "  const [n, setN] = createSignal(0);\n"
        "  onMount(() => {\n    setN(1);\n  });\n"
        "  onCleanup(() => {\n    setN(0);\n  });\n"
        "  return <span>{n()}</span>;\n"
        "}\n",
    # ------------------------------------------------------------------ Electron IPC
    "electron/package.json": _pkg("electron-app", electron="30.0.0"),
    "electron/src/main.ts":
        "import { BrowserWindow, app, ipcMain } from 'electron';\n"
        "import { readFile } from 'node:fs/promises';\n\n"
        "function handleLog(_event: unknown, message: string) {\n  console.log(message);\n}\n\n"
        "ipcMain.handle('read-file', async (_event, path: string) => {\n  return readFile(path, 'utf8');\n});\n"
        "ipcMain.on('log', handleLog);\n\n"
        "app.whenReady().then(() => {\n"
        "  const win = new BrowserWindow();\n"
        "  win.webContents.send('menu-open', 'file');\n"
        "});\n",
    "electron/src/renderer.ts":
        "import { ipcRenderer } from 'electron';\n\n"
        "export async function open(path: string) {\n"
        "  ipcRenderer.send('log', 'opening');\n"
        "  return ipcRenderer.invoke('read-file', path);\n"
        "}\n\n"
        "ipcRenderer.on('menu-open', (_event, menu: string) => {\n  console.log(menu);\n});\n",
    # a project object named ipcMain is not Electron's
    "electron/src/bus.ts":
        "const ipcMain = {\n  handle(channel: string, fn: () => void) {\n    return [channel, fn];\n  },\n};\n\n"
        "ipcMain.handle('fake-channel', () => undefined);\n",
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw05-declarative-hooks")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw05-ts-declarative-hooks")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    framework = bundle["framework"]
    assert framework["population"]["embedded"] is True
    return framework


def _regs(fw, kind, framework):
    return [r for r in fw["population"]["registrations"] if r["kind"] == kind and r["framework"] == framework]


def _rels(fw, kind, framework):
    return [r for r in fw["population"]["relations"] if r["kind"] == kind and r["framework"] == framework]


N = "nest/src/"
UC = N + "users/users.controller.ts#UsersController"
GUARD = N + "auth/auth.guard.ts#AuthGuard"


def test_nest_decorator_routes(fw):
    routes = sorted((r["attributes"]["route"]["method"], r["attributes"]["route"]["path"], r["target"]["symbol"],
                     r["status"], r["provenance"]["rule"]) for r in _regs(fw, "ROUTE_HANDLER", "nestjs"))
    assert routes == [
        # one route per path of `@Delete([':id', ':id/purge'])`
        ("DELETE", "/users/:id", UC + ".remove", "EXACT", "nestjs.Delete"),
        ("DELETE", "/users/:id/purge", UC + ".remove", "EXACT", "nestjs.Delete"),
        # `import * as common from '@nestjs/common'` and `@common.Controller({ path: 'health' })`
        ("GET", "/health/live", N + "health.controller.ts#HealthController.live", "EXACT", "nestjs.Get"),
        ("GET", "/users", UC + ".findAll", "EXACT", "nestjs.Get"),
        ("GET", "/users/:id", UC + ".findOne", "EXACT", "nestjs.Get"),
        ("POST", "/users", UC + ".create", "EXACT", "nestjs.Post"),
    ]
    one = next(r for r in _regs(fw, "ROUTE_HANDLER", "nestjs") if r["target"]["symbol"] == UC + ".findOne")
    assert one["attributes"]["route"]["join"] == "http:GET:/users/:id"
    assert (one["site"]["file"], one["site"]["line"], one["site"]["registrar"]) == \
        (N + "users/users.controller.ts", 16, "@nestjs/common:Get")
    scopes = {r["target"]["symbol"]: r["attributes"]["scope"]["prefix"] for r in _regs(fw, "ROUTE_SCOPE", "nestjs")}
    assert scopes == {UC: "users", N + "health.controller.ts#HealthController": "health"}
    # decorators of the same names imported from a project module register nothing at all
    assert "nest/src/legacy/" not in json.dumps([fw["population"]["registrations"], fw["population"]["relations"]])


def test_nest_request_pipeline_order(fw):
    middleware = {(r["provenance"]["rule"], r["attributes"]["middleware"]["scope_kind"]): r
                  for r in _regs(fw, "MIDDLEWARE", "nestjs")}
    assert set(middleware) == {("nestjs.useGlobalPipes", "global"), ("nestjs.useGlobalGuards", "global"),
                               ("nestjs.UseGuards", "declared_type"), ("nestjs.UseInterceptors", "method")}
    assert middleware[("nestjs.UseGuards", "declared_type")]["target"]["symbol"] == GUARD
    assert middleware[("nestjs.UseGuards", "declared_type")]["attributes"]["middleware"]["scope"] == "decl:" + UC
    assert middleware[("nestjs.UseInterceptors", "method")]["attributes"]["middleware"]["scope"] == \
        "method:" + UC + ".findOne"
    # `new ValidationPipe()` is a package class; `new AuthGuard()` is the project's class
    pipe = middleware[("nestjs.useGlobalPipes", "global")]
    assert (pipe["status"], pipe["target"]["external_symbol"]) == ("EXTERNAL", "@nestjs/common:ValidationPipe")
    assert middleware[("nestjs.useGlobalGuards", "global")]["target"]["symbol"] == GUARD
    assert pipe["attributes"]["middleware"]["scope"] == "global:nestjs:nest"

    def chain(symbol):
        reg = next(r for r in _regs(fw, "ROUTE_HANDLER", "nestjs") if r["target"]["symbol"] == symbol)
        assert reg["attributes"]["middleware_chain_status"] == "EXACT"
        return [(m["position"], m["phase"], m.get("target") or m.get("external_symbol"))
                for m in reg["attributes"]["middleware_chain"]]

    # guards (global, then controller) < interceptors < pipes
    assert chain(UC + ".findOne") == [
        (1, "guard", GUARD), (2, "guard", GUARD),
        (3, "interceptor", N + "logging.interceptor.ts#LoggingInterceptor"),
        (4, "pipe", "@nestjs/common:ValidationPipe")]
    assert chain(UC + ".findAll") == [(1, "guard", GUARD), (2, "guard", GUARD),
                                      (3, "pipe", "@nestjs/common:ValidationPipe")]
    # the other controller has only the global chain
    assert chain(N + "health.controller.ts#HealthController.live") == [
        (1, "guard", GUARD), (2, "pipe", "@nestjs/common:ValidationPipe")]
    wraps = [(r["src"], r["dst"].split(":ROUTE_HANDLER:")[1]) for r in _rels(fw, "MIDDLEWARE_WRAPS", "nestjs")]
    assert wraps == [(N + "logging.interceptor.ts#LoggingInterceptor", UC + ".findOne:Get#1")]


def test_nest_dependency_injection(fw):
    providers = {(r["provenance"]["rule"], r["target"]["symbol"]): r["attributes"]["di"]
                 for r in _regs(fw, "DI_PROVIDER", "nestjs")}
    service = N + "users/users.service.ts#UsersService"
    assert ("nestjs.Injectable", service) in providers and ("nestjs.module_provider", service) in providers
    assert providers[("nestjs.Injectable", service)]["provided_types"] == [service]
    # `{ provide: Mailer, useClass: SmtpMailer }`: SmtpMailer provides the Mailer token
    use_class = providers[("nestjs.module_provider.useClass", N + "mailer.ts#SmtpMailer")]
    assert (use_class["provided_types"], use_class["binding"]) == ([N + "mailer.ts#Mailer"], "useClass")
    # an @Injectable class provides only its own token
    assert providers[("nestjs.Injectable", N + "mailer.ts#SmtpMailer")]["provided_types"] == [N + "mailer.ts#SmtpMailer"]
    points = {(d["symbol"], d["attributes"]["name"]): d for d in fw["population"]["declarations"]
              if d["kind"] == "DI_INJECTION_POINT" and d["framework"] == "nestjs"}
    got = {name: (d["status"], d["attributes"]["resolution"].get("provider"), d["attributes"]["resolution"]["reason"])
           for (_symbol, name), d in points.items()}
    assert got == {
        "usersService": ("EXACT", service, "di_single_provider"),
        "mailer": ("EXACT", N + "mailer.ts#SmtpMailer", "di_single_provider"),
        # a `useValue` token has no class behind it
        "config": ("UNRESOLVED", None, "dynamic_expression"),
        "events": ("EXTERNAL", None, "external_type"),
        # an interface has no runtime token
        "clock": ("UNRESOLVED", None, "unsupported_form"),
    }
    assert points[(service + ".constructor", "events")]["attributes"]["type"] == "ext:@nestjs/event-emitter:EventEmitter2"
    injects = sorted((r["src"], r["dst"]) for r in _rels(fw, "DI_INJECTS", "nestjs"))
    assert injects == [(UC + ".constructor", service), (service + ".constructor", N + "mailer.ts#SmtpMailer")]


def test_nest_events_and_schedules(fw):
    subs = {r["attributes"]["event"]["key"]: r for r in _regs(fw, "EVENT_SUBSCRIBER", "nestjs")}
    listener = N + "users/users.listener.ts#UsersListener"
    assert {k: (r["target"]["symbol"], r["attributes"]["event"]["key_status"]) for k, r in subs.items()} == {
        "user.created": (listener + ".welcome", "EXACT"),
        # a wildcard key is partial and never joined
        "order.*": (listener + ".anyOrder", "PARTIAL"),
    }
    assert subs["user.created"]["attributes"]["event"]["bus"] == "nestjs_events"
    assert "key_id" not in subs["order.*"]["attributes"]["event"]
    service = N + "users/users.service.ts#UsersService"
    publishes = {(r["src"], r["attributes"]["key"]): r["attributes"]["subscriber"]
                 for r in _rels(fw, "EVENT_PUBLISHES", "nestjs")}
    assert publishes == {(service + ".create", "user.created"): [subs["user.created"]["id"]],
                         (service + ".findAll", "user.listed"): []}
    assert subs["user.created"]["attributes"]["event"]["publishers"] == [service + ".create"]
    lonely = [(d["raw"], d["reason"]) for d in fw["population"]["diagnostics"]
              if d["framework"] == "nestjs" and d["kind"] == "EVENT_PUBLISHES"]
    assert lonely == [("user.listed", "event_no_subscriber")]
    schedules = {r["target"]["symbol"]: r["attributes"]["schedule"] for r in _regs(fw, "SCHEDULED_ENTRY", "nestjs")}
    reports = N + "reports.service.ts#ReportsService"
    assert schedules == {
        reports + ".nightly": {"kind": "cron", "schedule_status": "EXACT", "value": "0 3 * * *"},
        reports + ".heartbeat": {"kind": "interval", "schedule_status": "EXACT", "value": "60000"},
    }


def test_angular_injection_and_lifecycle(fw):
    ng = "angular/src/app/"
    providers = {(r["provenance"]["rule"], r["target"]["symbol"]): r["attributes"]["di"]
                 for r in _regs(fw, "DI_PROVIDER", "angular")}
    assert set(providers) == {("angular.Injectable", ng + "data.service.ts#DataService"),
                              ("angular.Injectable", ng + "local-store.ts#LocalStore"),
                              # component-level `providers: [LocalStore]`
                              ("angular.module_provider", ng + "local-store.ts#LocalStore")}
    assert providers[("angular.Injectable", ng + "data.service.ts#DataService")]["provided_in"] == "root"
    component = ng + "list.component.ts#ListComponent"
    injects = {(r["src"], r["dst"]): r["attributes"]["site_kind"] for r in _rels(fw, "DI_INJECTS", "angular")}
    assert injects == {(component + ".constructor", ng + "data.service.ts#DataService"): "constructor_param",
                       # `private readonly store = inject(LocalStore)`
                       (component + ".store", ng + "local-store.ts#LocalStore"): "inject_call"}
    hooks = {r["target"]["symbol"]: r["attributes"]["lifecycle"] for r in _regs(fw, "LIFECYCLE_HOOK", "angular")}
    assert {k: (v["phase"], v["owner"]) for k, v in hooks.items()} == {
        component + ".ngOnInit": ("init", component), component + ".ngOnDestroy": ("destroy", component)}
    assert hooks[component + ".ngOnInit"]["rank"] < hooks[component + ".ngOnDestroy"]["rank"]


def test_component_lifecycle_methods_and_callback_hooks(fw):
    def hooks(framework):
        return {r["target"]["symbol"]: (r["provenance"]["rule"], r["attributes"]["lifecycle"]["phase"],
                                        r["attributes"]["lifecycle"]["owner"], r["site"]["registrar"])
                for r in _regs(fw, "LIFECYCLE_HOOK", framework)}

    clock, timer = "react/src/Clock.tsx#Clock", "react/src/Clock.tsx#Timer"
    assert hooks("react") == {
        clock + ".componentDidMount": ("react.lifecycle_contract", "mount", clock, "react:Component"),
        clock + ".componentWillUnmount": ("react.lifecycle_contract", "unmount", clock, "react:Component"),
        clock + ".render": ("react.lifecycle_contract", "render", clock, "react:Component"),
        # `useEffect(() => ..)` and `useEffect(syncTitle)`; `tick()` is no contract method, and useEffect imported
        # from a project module (Fake.tsx) is not React's
        timer + ".<anonymous#1>": ("react.hook_callback", "effect", timer, "react:useEffect"),
        "react/src/Clock.tsx#syncTitle": ("react.hook_callback", "effect", timer, "react:useEffect"),
    }
    use_clock = "vue/src/useClock.ts#useClock"
    assert hooks("vue") == {
        use_clock + ".<anonymous#1>": ("vue.hook_callback", "mount", use_clock, "vue:onMounted"),
        "vue/src/useClock.ts#stop": ("vue.hook_callback", "unmount", use_clock, "vue:onUnmounted"),
    }
    ticker = "solid/src/Ticker.tsx#Ticker"
    assert hooks("solid") == {
        ticker + ".<anonymous#1>": ("solid.hook_callback", "mount", ticker, "solid-js:onMount"),
        ticker + ".<anonymous#2>": ("solid.hook_callback", "unmount", ticker, "solid-js:onCleanup"),
    }
    owned = sorted((r["src"], r["dst"], r["attributes"]["phase"]) for r in _rels(fw, "FRAMEWORK_LIFECYCLE", "react"))
    assert (timer, "react/src/Clock.tsx#syncTitle", "effect") in owned and len(owned) == 5


def test_electron_ipc_channels(fw):
    main, renderer = "electron/src/main.ts", "electron/src/renderer.ts"
    subs = {r["attributes"]["event"]["key"]: r for r in _regs(fw, "EVENT_SUBSCRIBER", "electron")}
    got = {k: (r["target"]["symbol"], r["provenance"]["rule"], r["attributes"]["event"]["mode"],
               r["attributes"]["event"]["publishers"]) for k, r in subs.items()}
    assert got == {
        "read-file": (main + "#<anonymous#1>", "electron.ipcMain.handle", "invoke", [renderer + "#open"]),
        "log": (main + "#handleLog", "electron.ipcMain.on", "send", [renderer + "#open"]),
        "menu-open": (renderer + "#<anonymous#1>", "electron.ipcRenderer.on", "main_send", [main + "#<module>"]),
    }
    assert all(r["attributes"]["event"]["bus"] == "electron_ipc" and r["status"] == "EXACT" for r in subs.values())
    publishes = {(r["src"], r["attributes"]["key"]): (r["attributes"]["registrar"], r["attributes"]["subscriber"])
                 for r in _rels(fw, "EVENT_PUBLISHES", "electron")}
    assert publishes == {
        (renderer + "#open", "read-file"): ("electron:ipcRenderer.invoke", [subs["read-file"]["id"]]),
        (renderer + "#open", "log"): ("electron:ipcRenderer.send", [subs["log"]["id"]]),
        (main + "#<module>", "menu-open"): ("electron:WebContents.send", [subs["menu-open"]["id"]]),
    }
    # `ipcMain.handle('fake-channel', ..)` on a project object
    assert "fake-channel" not in json.dumps([fw["population"]["registrations"], fw["population"]["relations"],
                                             fw["population"]["diagnostics"]])


def test_summary(fw):
    by_kind = fw["summary"]["registrations_by_kind"]
    assert (by_kind["ROUTE_HANDLER"], by_kind["ROUTE_SCOPE"], by_kind["MIDDLEWARE"], by_kind["SCHEDULED_ENTRY"]) == \
        (6, 2, 4, 2)
    assert by_kind["EVENT_SUBSCRIBER"] == 5 and by_kind["LIFECYCLE_HOOK"] == 11
    assert set(fw["summary"]["frameworks_detected"]) >= {"nestjs", "angular", "react", "vue", "solid", "electron"}
