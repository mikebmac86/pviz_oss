# SPDX-License-Identifier: AGPL-3.0-only
"""Component model adapter (analyzer/framework/components.py, `ts.components@1`) and the value-reference
resolver it uses (analyzer/framework/ts_values.py).

One npm scope per UI framework:

  react/    JSX component declarations (functions, a class with render) and uses: an imported component, a
            namespace member, a package component (EXTERNAL), a local dynamic binding and an unbound name
            (UNRESOLVED), intrinsic elements (nothing); root render entries (createRoot().render, a root
            binding, hydrateRoot, legacy ReactDOM.render) and a look-alike `render`
  preact/   JSX attributed to Preact by the file's own import
  solid/    JSX attributed to Solid by the file's own import
  nojsx/    JSX in a scope with no JSX framework: no fact at all
  vue/      SFC declarations, script-setup imports, kebab-case tags, options-API `components`, a global
            `app.component` registration, vue-router globals, `<component :is>`, built-ins, unknown tags
  nuxt/     auto-imported components/ (directory prefix, Lazy prefix), Nuxt built-ins
  svelte/   imported components, `<svelte:component>`, special elements
  astro/    frontmatter imports of an Astro component and a React island, `<Fragment>` / `<slot>`
  lit/      `@customElement` and `customElements.define` classes, uses in html templates, look-alikes
  angular/  `@Component` selectors, uses in inline templates and templateUrl files, a missing template file

A use is a COMPONENT_USES relation (never a call) when it is bound to exactly one internal component; every
other use is a diagnostic row with its status.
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
    # ------------------------------------------------------------------ React
    "react/package.json": _pkg("react-app", react="18.3.0", **{"react-dom": "18.3.0", "react-router-dom": "6.23.0"}),
    "react/src/main.tsx":
        "import { createRoot } from 'react-dom/client';\n"
        "import App from './App';\n\n"
        "createRoot(document.getElementById('root')!).render(<App />);\n",
    "react/src/App.tsx":
        "import { Component } from 'react';\n"
        "import { Link } from 'react-router-dom';\n"
        "import { Button } from './Button';\n"
        "import Header from './Header';\n"
        "import * as ui from './ui';\n\n"
        "export default function App(props: { as: any }) {\n"
        "  const Dyn = props.as;\n"
        "  return (\n"
        "    <div className=\"app\">\n"
        "      <Header />\n"
        "      <Button label=\"save\" />\n"
        "      <Button label=\"cancel\" />\n"
        "      <ui.Card />\n"
        "      <Link to=\"/\">home</Link>\n"
        "      <Dyn />\n"
        "      <Missing />\n"
        "    </div>\n"
        "  );\n}\n\n"
        "export class Legacy extends Component {\n"
        "  render() {\n    return <Button label=\"old\" />;\n  }\n}\n\n"
        "export function formatTitle(title: string) {\n  return title.trim();\n}\n",
    "react/src/Button.tsx":
        "export function Button(props: { label: string }) {\n  return <button>{props.label}</button>;\n}\n",
    "react/src/Header.tsx":
        "export default function Header() {\n  return <header>shop</header>;\n}\n",
    "react/src/ui.tsx":
        "export function Card() {\n  return <section />;\n}\n",
    "react/src/hydrate.tsx":
        "import { hydrateRoot } from 'react-dom/client';\n"
        "import App from './App';\n\n"
        "hydrateRoot(document.getElementById('root')!, <App as=\"div\" />);\n",
    "react/src/admin.tsx":
        "import { createRoot } from 'react-dom/client';\n"
        "import Header from './Header';\n\n"
        "const root = createRoot(document.getElementById('admin')!);\n"
        "root.render(<Header />);\n",
    "react/src/legacy.jsx":
        "import ReactDOM from 'react-dom';\n"
        "import Header from './Header';\n\n"
        "ReactDOM.render(<Header />, document.getElementById('legacy'));\n",
    # `render` of a test helper is not react-dom's, even in a file that imports react-dom
    "react/src/preview.tsx":
        "import { createPortal } from 'react-dom';\n"
        "import Header from './Header';\n"
        "import { render } from './test-utils';\n\n"
        "export const portal = createPortal;\n"
        "render(<Header />, document.body);\n",
    "react/src/test-utils.ts":
        "export function render(node: unknown, container: unknown) {\n  return [node, container];\n}\n",
    # ------------------------------------------------------------------ Preact / Solid by import
    "preact/package.json": _pkg("preact-app", preact="10.22.0"),
    "preact/src/app.jsx":
        "import { h } from 'preact';\n"
        "import { Badge } from './badge';\n\n"
        "export function App() {\n  return <main><Badge /></main>;\n}\n",
    "preact/src/badge.jsx":
        "import { h } from 'preact';\n\n"
        "export function Badge() {\n  return <span>new</span>;\n}\n",
    "solid/package.json": _pkg("solid-app", **{"solid-js": "1.8.0"}),
    "solid/src/App.tsx":
        "import { createSignal } from 'solid-js';\n"
        "import { Counter } from './Counter';\n\n"
        "export function App() {\n"
        "  const [count] = createSignal(0);\n"
        "  return <Counter value={count()} />;\n}\n",
    "solid/src/Counter.tsx":
        "export function Counter(props: { value: number }) {\n  return <p>{props.value}</p>;\n}\n",
    # ------------------------------------------------------------------ JSX with no JSX framework
    "nojsx/package.json": _pkg("custom-jsx", **{"snabbdom": "3.6.0"}),
    "nojsx/src/view.tsx":
        "import { Row } from './row';\n\n"
        "export function View() {\n  return <Row />;\n}\n",
    "nojsx/src/row.tsx":
        "export function Row() {\n  return <li />;\n}\n",
    # ------------------------------------------------------------------ Vue
    "vue/package.json": _pkg("vue-app", vue="3.4.0", **{"vue-router": "4.3.0"}),
    "vue/src/main.ts":
        "import { createApp } from 'vue';\n"
        "import App from './App.vue';\n"
        "import BaseButton from './components/BaseButton.vue';\n\n"
        "const app = createApp(App);\n"
        "app.component('BaseButton', BaseButton);\n"
        "app.mount('#app');\n",
    "vue/src/App.vue":
        "<script setup lang=\"ts\">\n"
        "import TodoList from './components/TodoList.vue';\n"
        "import UserCard from './components/UserCard.vue';\n"
        "const current = 'TodoList';\n"
        "</script>\n\n"
        "<template>\n"
        "  <div>\n"
        "    <TodoList />\n"
        "    <user-card />\n"
        "    <BaseButton />\n"
        "    <RouterLink to=\"/\">home</RouterLink>\n"
        "    <component :is=\"current\" />\n"
        "    <transition><p>x</p></transition>\n"
        "    <UnknownWidget />\n"
        "  </div>\n"
        "</template>\n",
    "vue/src/components/TodoList.vue":
        "<script>\n"
        "import TodoItem from './TodoItem.vue';\n\n"
        "export default {\n  components: { ItemRow: TodoItem },\n};\n"
        "</script>\n\n"
        "<template>\n  <ul>\n    <item-row />\n  </ul>\n</template>\n",
    "vue/src/components/TodoItem.vue": "<template>\n  <li>item</li>\n</template>\n",
    "vue/src/components/UserCard.vue": "<template>\n  <article>user</article>\n</template>\n",
    "vue/src/components/BaseButton.vue": "<template>\n  <button><slot /></button>\n</template>\n",
    # ------------------------------------------------------------------ Nuxt
    "nuxt/package.json": _pkg("nuxt-app", nuxt="3.12.0", vue="3.4.0"),
    "nuxt/components/AppHeader.vue": "<template>\n  <header>nuxt</header>\n</template>\n",
    "nuxt/components/base/Button.vue": "<template>\n  <button><slot /></button>\n</template>\n",
    "nuxt/pages/index.vue":
        "<template>\n"
        "  <div>\n"
        "    <AppHeader />\n"
        "    <BaseButton>ok</BaseButton>\n"
        "    <LazyAppHeader />\n"
        "    <NuxtLink to=\"/about\">about</NuxtLink>\n"
        "  </div>\n"
        "</template>\n",
    # ------------------------------------------------------------------ Svelte
    "svelte/package.json": _pkg("svelte-app", svelte="4.2.0"),
    "svelte/src/App.svelte":
        "<script>\n"
        "  import Card from './Card.svelte';\n"
        "  export let view;\n"
        "</script>\n\n"
        "<svelte:head><title>app</title></svelte:head>\n"
        "<Card />\n"
        "<Card />\n"
        "<svelte:component this={view} />\n"
        "<Ghost />\n"
        "<p>text</p>\n",
    "svelte/src/Card.svelte": "<div class=\"card\"><slot /></div>\n",
    # ------------------------------------------------------------------ Astro
    "astro/package.json": _pkg("astro-site", astro="4.8.0", react="18.3.0", **{"@astrojs/react": "3.3.0"}),
    "astro/src/pages/index.astro":
        "---\n"
        "import Layout from '../layouts/Layout.astro';\n"
        "import Counter from '../components/Counter.tsx';\n"
        "---\n"
        "<Layout>\n"
        "  <Fragment>\n"
        "    <Counter client:load />\n"
        "  </Fragment>\n"
        "</Layout>\n",
    "astro/src/layouts/Layout.astro": "---\n---\n<html>\n  <body><slot /></body>\n</html>\n",
    "astro/src/components/Counter.tsx":
        "import { useState } from 'react';\n\n"
        "export default function Counter() {\n"
        "  const [n] = useState(0);\n"
        "  return <button>{n}</button>;\n}\n",
    # ------------------------------------------------------------------ Lit
    "lit/package.json": _pkg("lit-app", lit="3.1.0"),
    "lit/src/my-app.ts":
        "import { LitElement, html } from 'lit';\n"
        "import { customElement } from 'lit/decorators.js';\n"
        "import './my-badge';\n\n"
        "@customElement('my-app')\n"
        "export class MyApp extends LitElement {\n"
        "  render() {\n"
        "    return html`<div><my-badge></my-badge><third-party-chip></third-party-chip>"
        "<status-chip></status-chip><plain-clock></plain-clock></div>`;\n"
        "  }\n}\n",
    # two elements registered under one tag: a use of the tag cannot name one of them
    "lit/src/chip-a.ts":
        "import { LitElement } from 'lit';\n"
        "import { customElement } from 'lit/decorators.js';\n\n"
        "@customElement('status-chip')\n"
        "export class ChipA extends LitElement {}\n",
    "lit/src/chip-b.ts":
        "import { LitElement } from 'lit';\n"
        "import { customElement } from 'lit/decorators.js';\n\n"
        "@customElement('status-chip')\n"
        "export class ChipB extends LitElement {}\n",
    "lit/src/my-badge.ts":
        "import { LitElement, html } from 'lit';\n\n"
        "export class MyBadge extends LitElement {\n"
        "  render() {\n    return html`<span>new</span>`;\n  }\n}\n\n"
        "customElements.define('my-badge', MyBadge);\n",
    # a native custom element is not a Lit component; a decorator named customElement from the project is not Lit's
    "lit/src/plain-clock.ts":
        "export class PlainClock extends HTMLElement {\n"
        "  connectedCallback() {\n    this.textContent = 'now';\n  }\n}\n\n"
        "customElements.define('plain-clock', PlainClock);\n",
    "lit/src/fake.ts":
        "import { customElement } from './decorators';\n\n"
        "@customElement('fake-element')\n"
        "export class FakeElement {\n  name = 'fake';\n}\n",
    "lit/src/decorators.ts":
        "export function customElement(tag: string) {\n"
        "  return (target: unknown) => {\n    void tag;\n    void target;\n  };\n}\n",
    # ------------------------------------------------------------------ Angular
    "angular/package.json": _pkg("ng-app", **{"@angular/core": "17.3.0", "@angular/router": "17.3.0"}),
    "angular/src/app/app.component.ts":
        "import { Component } from '@angular/core';\n\n"
        "@Component({\n"
        "  selector: 'app-root',\n"
        "  template: '<app-header></app-header><router-outlet></router-outlet>',\n"
        "})\n"
        "export class AppComponent {\n  title = 'shop';\n}\n",
    "angular/src/app/header.component.ts":
        "import { Component } from '@angular/core';\n\n"
        "@Component({\n"
        "  selector: 'app-header',\n"
        "  templateUrl: './header.component.html',\n"
        "})\n"
        "export class HeaderComponent {}\n",
    "angular/src/app/header.component.html": "<nav>\n  <app-nav-link></app-nav-link>\n  <app-nav-link></app-nav-link>\n</nav>\n",
    "angular/src/app/nav-link.component.ts":
        "import { Component } from '@angular/core';\n\n"
        "@Component({\n"
        "  selector: 'app-nav-link',\n"
        "  template: '<a>link</a>',\n"
        "})\n"
        "export class NavLinkComponent {}\n",
    "angular/src/app/footer.component.ts":
        "import { Component } from '@angular/core';\n\n"
        "@Component({\n"
        "  selector: 'app-footer',\n"
        "  templateUrl: './footer.component.html',\n"
        "})\n"
        "export class FooterComponent {}\n",
    # a decorator named Component from the project is not Angular's
    "angular/src/app/widget.ts":
        "import { Component } from './registry';\n\n"
        "@Component({ selector: 'app-widget', template: '<app-header></app-header>' })\n"
        "export class Widget {}\n",
    "angular/src/app/registry.ts":
        "export function Component(options: { selector: string; template: string }) {\n"
        "  return (target: unknown) => {\n    void options;\n    void target;\n  };\n}\n",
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
    tmp = tmp_path_factory.mktemp("fw02-components")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw02-ts-components")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    framework = bundle["framework"]
    assert framework["population"]["embedded"] is True
    return framework


def _decls(fw, framework=None):
    return {(d["framework"], d["symbol"], d["attributes"]["component_kind"]): d
            for d in fw["population"]["declarations"]
            if d["kind"] == "COMPONENT" and framework in (None, d["framework"])}


def _uses(fw):
    return {(r["framework"], r["src"], r["dst"]): r for r in fw["population"]["relations"]
            if r["kind"] == "COMPONENT_USES"}


def _use(fw, framework, src, dst):
    rel = _uses(fw)[(framework, src, dst)]
    assert rel["status"] == "EXACT", rel
    return rel["attributes"]


def _diags(fw, framework=None):
    return {(d["framework"], d["site"]["file"], d["raw"], d["status"], d["reason"])
            for d in fw["population"]["diagnostics"]
            if d["kind"] == "COMPONENT_USES" and framework in (None, d["framework"])}


def _entries(fw):
    return {r["site"]["file"]: r for r in fw["population"]["registrations"]
            if r["kind"] == "RUNTIME_ENTRY" and r["provenance"]["rule"] == "react.root_render"}


R = "react/src/"


def test_react_components_are_declared_by_returning_jsx(fw):
    assert set(_decls(fw, "react")) == {
        ("react", R + "App.tsx#App", "function"), ("react", R + "App.tsx#Legacy", "class"),
        ("react", R + "Button.tsx#Button", "function"), ("react", R + "Header.tsx#Header", "function"),
        ("react", R + "ui.tsx#Card", "function"),
        # a React island of the Astro site: React by its own import
        ("react", "astro/src/components/Counter.tsx#Counter", "function"),
    }
    decl = _decls(fw)[("react", R + "Button.tsx#Button", "function")]
    assert decl["status"] == "EXACT" and decl["attributes"]["name"] == "Button"
    assert decl["evidence"]["adapter"] == "ts.components@1" and decl["evidence"]["rule"] == "react.jsx_function"
    assert _decls(fw)[("react", R + "App.tsx#Legacy", "class")]["evidence"]["rule"] == "react.jsx_class_render"


def test_react_uses_bound_to_one_component(fw):
    button = _use(fw, "react", R + "App.tsx#App", R + "Button.tsx#Button")
    assert (button["tag"], button["uses"], button["rule"], button["file"]) == \
        ("Button", 2, "react.jsx_element", R + "App.tsx")
    assert _use(fw, "react", R + "App.tsx#App", R + "Header.tsx#Header")["uses"] == 1
    # `<ui.Card />` through `import * as ui`
    assert _use(fw, "react", R + "App.tsx#App", R + "ui.tsx#Card")["tag"] == "ui.Card"
    # the class component's use is its render method's
    assert _use(fw, "react", R + "App.tsx#Legacy.render", R + "Button.tsx#Button")["uses"] == 1
    # module-level JSX
    assert _use(fw, "react", R + "main.tsx#<module>", R + "App.tsx#App")["uses"] == 1


def test_react_uses_that_are_not_one_internal_component_are_diagnostics(fw):
    assert _diags(fw, "react") == {
        ("react", R + "App.tsx", "Link", "EXTERNAL", "ts_js_external_import_value"),
        ("react", R + "App.tsx", "Dyn", "UNRESOLVED", "dynamic_expression"),
        ("react", R + "App.tsx", "Missing", "UNRESOLVED", "external_unknown"),
    }
    link = next(d for d in fw["population"]["diagnostics"] if d["kind"] == "COMPONENT_USES" and d["raw"] == "Link")
    assert link["external_symbol"] == "react-router-dom:Link"
    assert link["site"]["caller_symbol"] == R + "App.tsx#App" and link["count"] == 1
    # intrinsic elements are not uses
    assert not [k for k in _uses(fw) if k[2].endswith(("#div", "#button", "#header"))]


def test_react_root_render_entries(fw):
    entries = _entries(fw)
    got = {file: (r["status"], r["framework"], r["site"]["registrar"], r["target"].get("symbol"),
                  r["attributes"]["entry"]["entry_kind"], r["attributes"]["entry"]["component"])
           for file, r in entries.items()}
    assert got == {
        R + "main.tsx": ("EXACT", "react", "react-dom/client:createRoot().render", R + "App.tsx#App", "root_render",
                         "App"),
        # `const root = createRoot(..); root.render(<Header />)`
        R + "admin.tsx": ("EXACT", "react", "react-dom/client:createRoot().render", R + "Header.tsx#Header",
                          "root_render", "Header"),
        R + "hydrate.tsx": ("EXACT", "react", "react-dom/client:hydrateRoot", R + "App.tsx#App", "root_render", "App"),
        R + "legacy.jsx": ("EXACT", "react", "react-dom:render", R + "Header.tsx#Header", "root_render", "Header"),
    }
    assert entries[R + "main.tsx"]["site"]["line"] == 4
    # preview.tsx calls a project `render` (and imports react-dom for something else): not an entry
    assert R + "preview.tsx" not in entries
    assert fw["summary"]["registrations_by_kind"]["RUNTIME_ENTRY"] == 4


def test_jsx_is_attributed_by_the_files_own_import_or_the_manifest(fw):
    assert set(_decls(fw, "preact")) == {("preact", "preact/src/app.jsx#App", "function"),
                                         ("preact", "preact/src/badge.jsx#Badge", "function")}
    assert _use(fw, "preact", "preact/src/app.jsx#App", "preact/src/badge.jsx#Badge")["rule"] == "preact.jsx_element"
    # Counter.tsx imports nothing from solid-js: Solid by the scope's manifest
    assert set(_decls(fw, "solid")) == {("solid", "solid/src/App.tsx#App", "function"),
                                        ("solid", "solid/src/Counter.tsx#Counter", "function")}
    assert _use(fw, "solid", "solid/src/App.tsx#App", "solid/src/Counter.tsx#Counter")["uses"] == 1


def test_jsx_without_a_jsx_framework_is_no_fact(fw):
    everything = json.dumps([fw["population"]["declarations"], fw["population"]["relations"],
                             fw["population"]["diagnostics"], fw["population"]["registrations"]])
    assert "nojsx/" not in everything


def test_vue_single_file_components(fw):
    v = "vue/src/"
    assert {k[1] for k in _decls(fw, "vue") if k[1].startswith("vue/")} == {
        v + "App.vue", v + "components/TodoList.vue", v + "components/TodoItem.vue", v + "components/UserCard.vue",
        v + "components/BaseButton.vue"}
    assert _decls(fw)[("vue", v + "App.vue", "sfc")]["evidence"]["rule"] == "vue.sfc_file"
    # script-setup import, PascalCase and kebab-case tags
    assert _use(fw, "vue", v + "App.vue", v + "components/TodoList.vue")["tag"] == "TodoList"
    assert _use(fw, "vue", v + "App.vue", v + "components/UserCard.vue")["tag"] == "user-card"
    # `app.component('BaseButton', BaseButton)` in main.ts
    assert _use(fw, "vue", v + "App.vue", v + "components/BaseButton.vue")["rule"] == "vue.global_component"
    # options API `components: { ItemRow: TodoItem }`
    item = _use(fw, "vue", v + "components/TodoList.vue", v + "components/TodoItem.vue")
    assert (item["tag"], item["rule"], item["uses"]) == ("item-row", "vue.options_components", 1)
    assert _diags(fw, "vue") == {
        ("vue", v + "App.vue", "RouterLink", "EXTERNAL", "framework_global_component"),
        ("vue", v + "App.vue", "component", "UNRESOLVED", "dynamic_expression"),
        ("vue", v + "App.vue", "UnknownWidget", "UNRESOLVED", "external_unknown"),
    }
    router_link = next(d for d in fw["population"]["diagnostics"] if d["raw"] == "RouterLink")
    assert router_link["external_symbol"] == "vue-router:RouterLink"


def test_nuxt_auto_imported_components(fw):
    page = "nuxt/pages/index.vue"
    header = _use(fw, "nuxt", page, "nuxt/components/AppHeader.vue")
    # `<AppHeader />` and `<LazyAppHeader />` are the same component
    assert (header["uses"], header["resolution"]) == (2, "nuxt_auto_import_component")
    # components/base/Button.vue is `<BaseButton>`
    assert _use(fw, "nuxt", page, "nuxt/components/base/Button.vue")["tag"] == "BaseButton"
    assert _diags(fw, "nuxt") == {("nuxt", page, "NuxtLink", "EXTERNAL", "framework_global_component")}
    # the vue scope has no such auto import: its BaseButton is the global registration, not Nuxt's
    assert not [k for k in _uses(fw) if k[0] == "nuxt" and not k[1].startswith("nuxt/")]


def test_svelte_and_astro_templates(fw):
    card = _use(fw, "svelte", "svelte/src/App.svelte", "svelte/src/Card.svelte")
    assert (card["tag"], card["uses"], card["rule"]) == ("Card", 2, "svelte.template_element")
    assert _diags(fw, "svelte") == {
        ("svelte", "svelte/src/App.svelte", "svelte:component", "UNRESOLVED", "dynamic_expression"),
        ("svelte", "svelte/src/App.svelte", "Ghost", "UNRESOLVED", "external_unknown"),
    }
    assert set(_decls(fw, "svelte")) == {("svelte", "svelte/src/App.svelte", "sfc"),
                                         ("svelte", "svelte/src/Card.svelte", "sfc")}
    page = "astro/src/pages/index.astro"
    assert set(_decls(fw, "astro")) == {("astro", page, "sfc"), ("astro", "astro/src/layouts/Layout.astro", "sfc")}
    assert _use(fw, "astro", page, "astro/src/layouts/Layout.astro")["resolution"] == "ts_js_sfc_default_import"
    # a React island used from the Astro template
    assert _use(fw, "astro", page, "astro/src/components/Counter.tsx#Counter")["tag"] == "Counter"
    # `<Fragment>` and `<slot>` are built in
    assert _diags(fw, "astro") == set()


def test_lit_custom_elements(fw):
    lit = "lit/src/"
    decls = _decls(fw, "lit")
    assert set(decls) == {("lit", lit + "my-app.ts#MyApp", "custom_element"),
                          ("lit", lit + "my-badge.ts#MyBadge", "custom_element"),
                          ("lit", lit + "chip-a.ts#ChipA", "custom_element"),
                          ("lit", lit + "chip-b.ts#ChipB", "custom_element")}
    app = decls[("lit", lit + "my-app.ts#MyApp", "custom_element")]
    assert (app["attributes"]["tag"], app["evidence"]["rule"]) == ("my-app", "lit.customElement")
    badge = decls[("lit", lit + "my-badge.ts#MyBadge", "custom_element")]
    assert (badge["attributes"]["tag"], badge["evidence"]["rule"]) == ("my-badge", "lit.customElements.define")
    use = _use(fw, "lit", lit + "my-app.ts#MyApp.render", lit + "my-badge.ts#MyBadge")
    assert (use["tag"], use["rule"], use["resolution"]) == ("my-badge", "lit.html_template", "custom_element_registration")
    assert _diags(fw, "lit") >= {
        ("lit", lit + "my-app.ts", "third-party-chip", "UNRESOLVED", "external_unknown"),
        ("lit", lit + "my-app.ts", "status-chip", "AMBIGUOUS", "custom_element_registration"),
    }
    ambiguous = next(d for d in fw["population"]["diagnostics"] if d["raw"] == "status-chip")
    assert ambiguous["candidates"] == [lit + "chip-a.ts#ChipA", lit + "chip-b.ts#ChipB"]
    # a native HTMLElement class and a class under a project decorator named customElement are not Lit components
    assert not [k for k in _decls(fw) if "PlainClock" in k[1] or "FakeElement" in k[1]]
    assert not [k for k in _uses(fw) if "PlainClock" in k[2]]


def test_angular_components_and_templates(fw):
    ng = "angular/src/app/"
    decls = _decls(fw, "angular")
    assert set(decls) == {("angular", ng + "app.component.ts#AppComponent", "class"),
                          ("angular", ng + "header.component.ts#HeaderComponent", "class"),
                          ("angular", ng + "nav-link.component.ts#NavLinkComponent", "class"),
                          ("angular", ng + "footer.component.ts#FooterComponent", "class")}
    header = decls[("angular", ng + "header.component.ts#HeaderComponent", "class")]
    assert header["attributes"]["selector"] == "app-header"
    assert header["attributes"]["template_url"] == "./header.component.html"
    # inline template
    inline = _use(fw, "angular", ng + "app.component.ts#AppComponent", ng + "header.component.ts#HeaderComponent")
    assert (inline["tag"], inline["rule"], inline["file"], inline["uses"]) == \
        ("app-header", "angular.template", ng + "app.component.ts", 1)
    # templateUrl: the uses are in the HTML file, of the component class
    external = _use(fw, "angular", ng + "header.component.ts#HeaderComponent",
                    ng + "nav-link.component.ts#NavLinkComponent")
    assert (external["tag"], external["file"], external["line"], external["uses"]) == \
        ("app-nav-link", ng + "header.component.html", 2, 2)
    # a templateUrl whose file is missing
    assert ("angular", ng + "footer.component.ts", "./footer.component.html", "UNRESOLVED",
            "string_target_unmatched") in _diags(fw, "angular")
    # `Component` imported from a project module declares nothing and its template is not read
    assert not [k for k in _decls(fw) if "Widget" in k[1]]
    assert not [k for k in _uses(fw) if "widget.ts" in k[1]]


def test_every_use_relation_is_accounted_for(fw):
    by_framework = {}
    for (framework, _src, _dst), rel in _uses(fw).items():
        by_framework[framework] = by_framework.get(framework, 0) + rel["attributes"]["uses"]
    assert by_framework == {"react": 10, "preact": 1, "solid": 1, "vue": 4, "nuxt": 3, "svelte": 2, "astro": 2,
                            "lit": 1, "angular": 3}
    assert all(r["status"] == "EXACT" for r in _uses(fw).values())
    assert fw["population"]["complete"] is True
