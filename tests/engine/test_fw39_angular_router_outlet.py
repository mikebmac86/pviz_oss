# SPDX-License-Identifier: AGPL-3.0-only
"""Angular `<router-outlet>`: the components a router outlet renders are its component uses (REMEDIATION_PLAN,
framework gaps re-checked 2026-12-02: "Open: Angular `<router-outlet>`: the engine does not read Angular router
configuration (`Routes` arrays given to `provideRouter` / `RouterModule.forRoot`) at all").

    // app.routes.ts                                            // app.config.ts
    export const routes: Routes = [                             providers: [provideRouter(routes)]
      { path: '', component: HomeComponent },
      { path: 'about', loadComponent: () => import('./about.component').then(m => m.AboutComponent) },
      { path: 'shop', component: ShopComponent, children: [{ path: 'cart', component: CartComponent }] },
      { path: 'admin', loadChildren: () => import('./admin/admin.routes').then(m => m.ADMIN_ROUTES) },
    ];

The outlet of the bootstrap component (no route renders it) shows the root routes; the outlet of a routed
component shows that route's children; a lazily loaded child array (named or `default`) nests where it is
loaded. Each routed component is a COMPONENT_USES of the outlet's host with tag `router-outlet`. An outlet whose
host has nothing routed into it, and every outlet of a repository without a router configuration, stays an
unresolved use (as before).
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

NG = "web/src/app/"


def _pkg():
    return json.dumps({"name": "ng-app", "dependencies": {"@angular/core": "17.3.0", "@angular/router": "17.3.0"}})


def _component(cls, selector, template, extra_import=""):
    return (f"import {{ Component }} from '@angular/core';\n{extra_import}\n"
            f"@Component({{\n  selector: '{selector}',\n  template: '{template}',\n}})\n"
            f"export class {cls} {{}}\n")


FILES = {
    "web/package.json": _pkg(),
    NG + "app.component.ts": _component("AppComponent", "app-root", "<h1>shop</h1><router-outlet></router-outlet>"),
    NG + "home.component.ts": _component("HomeComponent", "app-home", "<p>home</p>"),
    NG + "about.component.ts": _component("AboutComponent", "app-about", "<p>about</p>"),
    NG + "shop.component.ts": _component("ShopComponent", "app-shop", "<nav></nav><router-outlet></router-outlet>"),
    NG + "cart.component.ts": _component("CartComponent", "app-cart", "<p>cart</p>"),
    NG + "orders.component.ts": _component("OrdersComponent", "app-orders", "<p>orders</p>"),
    NG + "leaf.component.ts": _component("LeafComponent", "app-leaf", "<router-outlet></router-outlet>"),
    NG + "admin/admin.component.ts": _component("AdminComponent", "app-admin", "<router-outlet></router-outlet>"),
    NG + "admin/users.component.ts": _component("UsersComponent", "app-users", "<p>users</p>"),
    NG + "admin/admin.routes.ts": """\
import { Routes } from '@angular/router';
import { AdminComponent } from './admin.component';

export const ADMIN_ROUTES: Routes = [
  {
    path: '',
    component: AdminComponent,
    children: [
      { path: 'users', loadComponent: () => import('./users.component').then((m) => m.UsersComponent) },
    ],
  },
];
""",
    NG + "shop.routes.ts": """\
import { Routes } from '@angular/router';
import { CartComponent } from './cart.component';
import { OrdersComponent } from './orders.component';

export default [
  { path: 'cart', component: CartComponent },
  { path: 'orders', component: OrdersComponent },
] satisfies Routes;
""",
    NG + "app.routes.ts": """\
import { Routes } from '@angular/router';
import { HomeComponent } from './home.component';
import { ShopComponent } from './shop.component';
import { LeafComponent } from './leaf.component';

export const routes: Routes = [
  { path: '', component: HomeComponent },
  { path: 'about', loadComponent: () => import('./about.component').then(m => m.AboutComponent) },
  { path: 'shop', component: ShopComponent, loadChildren: () => import('./shop.routes') },
  { path: 'leaf', component: LeafComponent },
  { path: 'admin', loadChildren: () => import('./admin/admin.routes').then(m => m.ADMIN_ROUTES) },
  { path: '**', redirectTo: '' },
];
""",
    NG + "app.config.ts": """\
import { ApplicationConfig } from '@angular/core';
import { provideRouter } from '@angular/router';
import { routes } from './app.routes';

export const appConfig: ApplicationConfig = {
  providers: [provideRouter(routes)],
};
""",
    # a second app without any router configuration: its outlet stays unresolved
    "other/package.json": _pkg(),
    "other/src/shell.component.ts": _component("ShellComponent", "app-shell", "<router-outlet></router-outlet>"),
}


@pytest.fixture(scope="module")
def fw(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw39")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw39-angular-router-outlet")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    return bundle["framework"]


def _outlet_uses(fw):
    return {(r["src"].split("#")[-1], r["dst"].split("#")[-1]) for r in fw["population"]["relations"]
            if r["kind"] == "COMPONENT_USES" and r["attributes"].get("tag") == "router-outlet"
            and r["status"] == "EXACT"}


def _outlet_diags(fw):
    return {d["site"]["caller_symbol"].split("#")[-1] for d in fw["population"]["diagnostics"]
            if d["kind"] == "COMPONENT_USES" and d["raw"] == "router-outlet"}


def test_the_bootstrap_outlet_renders_the_root_routes(fw):
    uses = _outlet_uses(fw)
    assert {d for s, d in uses if s == "AppComponent"} == {
        "HomeComponent", "AboutComponent", "ShopComponent", "LeafComponent", "AdminComponent"}


def test_a_routed_component_outlet_renders_its_children(fw):
    uses = _outlet_uses(fw)
    assert {d for s, d in uses if s == "ShopComponent"} == {"CartComponent", "OrdersComponent"}   # default export
    assert {d for s, d in uses if s == "AdminComponent"} == {"UsersComponent"}       # a lazy array's own children


def test_an_outlet_with_nothing_routed_into_it_stays_unresolved(fw):
    assert not [u for u in _outlet_uses(fw) if u[0] in ("LeafComponent", "ShellComponent")]
    assert {"LeafComponent", "ShellComponent"} <= _outlet_diags(fw)
    assert not {"AppComponent", "ShopComponent", "AdminComponent"} & _outlet_diags(fw)


def test_every_outlet_use_is_accounted_for(fw):
    uses = [r for r in fw["population"]["relations"]
            if r["kind"] == "COMPONENT_USES" and r["attributes"].get("tag") == "router-outlet"]
    assert all(r["attributes"]["rule"] == "angular.router_outlet" for r in uses)
    assert len(_outlet_uses(fw)) == 8
