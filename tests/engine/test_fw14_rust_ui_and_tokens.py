# SPDX-License-Identifier: AGPL-3.0-only
"""Framework adapter coverage: Rust UI macro components (`analyzer/framework/rust_ui_macros.py`) and the
bounded token scans they are read with (`analyzer/framework/rust_tokens.py`).

One inline Cargo workspace (a Leptos, a Dioxus and a Yew crate), analyzed once. Covered behaviours:

* Leptos / Dioxus `#[component]` fns and Yew `#[function_component(Tag)]` fns are COMPONENT declarations; a Yew
  `impl Component for T` is a struct component with LIFECYCLE_HOOK registrations for its contract methods.
* `view! {..}` / `rsx! {..}` / `html! {..}` bodies: every component tag that names a component of the crate is a
  COMPONENT_USES relation from the enclosing fn (aggregated with a use count); an external tag is not a
  relation.
* Look-alikes that are not components: lowercase element tags, tags written in a comment or a string literal, a
  `#[component]` attribute of another crate, a local `Component` trait.

`rust_tokens` is also exercised directly (pure text functions): comment stripping that keeps offsets and string
contents, delimiter matching, top-level splitting, call-argument and macro-body location, item bodies and
plain paths.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"
WEB, DESK, SITE = "crates/web/", "crates/desk/", "crates/site/"
LEPTOS, WIDGETS, FOREIGN = WEB + "src/lib.rs", WEB + "src/widgets.rs", WEB + "src/foreign.rs"
DIOXUS = DESK + "src/main.rs"
YEW, GADGET = SITE + "src/lib.rs", SITE + "src/gadget.rs"

FILES = {
    "Cargo.toml": '[workspace]\nmembers = ["crates/web", "crates/desk", "crates/site"]\nresolver = "2"\n',
    # ---------------------------------------------------------------- Leptos
    WEB + "Cargo.toml":
        '[package]\nname = "web"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nleptos = "0.7"\nleptos_router = "0.7"\nother_ui = "0.1"\n',
    LEPTOS: """\
mod foreign;
mod widgets;

use leptos::prelude::*;
use leptos_router::components::Router;

use crate::widgets::Counter;

#[component]
pub fn App() -> impl IntoView {
    // <Ghost/> is only a comment
    view! {
        <Router>
            <main class="app">
                <NavBar title="Home"/>
                <Counter initial=0/>
                <Counter initial=10/>
                <widgets::Footer/>
                <p>"a <Phantom/> in a string"</p>
            </main>
        </Router>
    }
}

#[component]
fn NavBar(title: &'static str) -> impl IntoView {
    view! {
        <nav>
            <h1>{title}</h1>
        </nav>
    }
}
""",
    WIDGETS: """\
use leptos::prelude::*;

#[component]
pub fn Counter(initial: i32) -> impl IntoView {
    let (count, set_count) = signal(initial);
    view! {
        <button on:click=move |_| set_count.update(|n| *n += 1)>{count}</button>
    }
}

#[component]
pub fn Footer() -> impl IntoView {
    view! { <footer>"made with leptos"</footer> }
}
""",
    # not Leptos: `component` here is another crate's attribute
    FOREIGN: """\
use other_ui::component;

#[component]
pub fn Widget() -> u32 {
    7
}
""",
    # ---------------------------------------------------------------- Dioxus
    DESK + "Cargo.toml":
        '[package]\nname = "desk"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\ndioxus = { version = "0.6", features = ["desktop"] }\n',
    DIOXUS: """\
use dioxus::prelude::*;

fn main() {
    dioxus::launch(App);
}

#[component]
fn App() -> Element {
    rsx! {
        div { class: "app",
            Header { title: "Tasks" }
            TaskList {}
            TaskList {}
            p { "a Phantom {} in a string" }
        }
    }
}

#[component]
fn Header(title: String) -> Element {
    rsx! {
        h1 { "{title}" }
    }
}

#[component]
fn TaskList() -> Element {
    rsx! {
        ul {
            li { "one" }
            li { "two" }
        }
    }
}
""",
    # ---------------------------------------------------------------- Yew
    SITE + "Cargo.toml":
        '[package]\nname = "site"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nyew = { version = "0.21", features = ["csr"] }\n',
    YEW: """\
mod gadget;

use yew::prelude::*;

#[derive(Properties, PartialEq)]
pub struct HeaderProps {
    pub title: AttrValue,
}

#[function_component(Header)]
fn header(props: &HeaderProps) -> Html {
    html! { <h1>{ &props.title }</h1> }
}

pub struct Clock {
    ticks: u32,
}

pub enum Msg {
    Tick,
}

impl Component for Clock {
    type Message = Msg;
    type Properties = ();

    fn create(_ctx: &Context<Self>) -> Self {
        Self { ticks: 0 }
    }

    fn update(&mut self, _ctx: &Context<Self>, msg: Self::Message) -> bool {
        match msg {
            Msg::Tick => self.ticks += 1,
        }
        true
    }

    fn view(&self, _ctx: &Context<Self>) -> Html {
        html! {
            <section class="clock">
                <Header title="Clock" />
                <p>{ self.ticks }</p>
            </section>
        }
    }
}

#[function_component(App)]
pub fn app() -> Html {
    html! {
        <div>
            <Header title="Hello" />
            <Clock />
        </div>
    }
}
""",
    # not Yew: a local trait that happens to be called Component
    GADGET: """\
pub trait Component {
    fn view(&self) -> String;
}

pub struct Gadget;

impl Component for Gadget {
    fn view(&self) -> String {
        String::from("<Gadget />")
    }
}
""",
}


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw14-rust-ui")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw14-rust-ui")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


@pytest.fixture(scope="module")
def rt():
    sys.path.insert(0, ANALYZER)
    try:
        from analyzer.framework import rust_tokens
        yield rust_tokens
    finally:
        sys.path.remove(ANALYZER)


def _decls(framework, fw):
    return [d for d in framework["population"]["declarations"] if d["framework"] == fw and d["kind"] == "COMPONENT"]


def _uses(framework, fw):
    return sorted((r["src"], r["dst"], r["attributes"]["tag"], r["attributes"]["uses"], r["status"])
                  for r in framework["population"]["relations"]
                  if r["framework"] == fw and r["kind"] == "COMPONENT_USES")


def test_detected_frameworks(framework):
    got = sorted((d["framework"], d["scope"], d["status"]) for d in framework["population"]["detections"])
    assert got == [("dioxus", "crates/desk", "EXACT"), ("leptos", "crates/web", "EXACT"),
                   ("yew", "crates/site", "EXACT")]


# ---------------------------------------------------------------------------------------------------- Leptos
def test_leptos_components_are_declared(framework):
    got = sorted((d["symbol"], d["attributes"]["name"], d["attributes"]["component_kind"],
                  tuple(d["attributes"]["props"]), d["status"]) for d in _decls(framework, "leptos"))
    assert got == [
        (LEPTOS + "#App", "App", "function", (), "EXACT"),
        (LEPTOS + "#NavBar", "NavBar", "function", ("title",), "EXACT"),
        (WIDGETS + "#Counter", "Counter", "function", ("initial",), "EXACT"),
        (WIDGETS + "#Footer", "Footer", "function", (), "EXACT"),
    ]
    assert all(d["evidence"]["rule"] == "leptos.component_attribute" for d in _decls(framework, "leptos"))


def test_leptos_view_macro_component_uses(framework):
    app = LEPTOS + "#App"
    assert _uses(framework, "leptos") == [
        (app, LEPTOS + "#NavBar", "NavBar", 1, "EXACT"),
        (app, WIDGETS + "#Counter", "Counter", 2, "EXACT"),            # `use crate::widgets::Counter`, used twice
        (app, WIDGETS + "#Footer", "widgets::Footer", 1, "EXACT"),     # module-qualified tag
    ]
    rels = [r for r in framework["population"]["relations"] if r["kind"] == "COMPONENT_USES"]
    assert all(r["attributes"]["declared_component"] is True and r["attributes"]["scan_status"] == "PARTIAL"
               for r in rels)


def test_leptos_external_tag_is_reported_not_related(framework):
    rows = [(d["raw"], d["status"], d["external_symbol"], d["site"]["caller_symbol"])
            for d in framework["population"]["diagnostics"]
            if d["framework"] == "leptos" and d["kind"] == "COMPONENT_USES"]
    assert rows == [("Router", "EXTERNAL", "leptos_router::components::Router", LEPTOS + "#App")]


def test_leptos_look_alikes(framework):
    pop = framework["population"]
    # tags in a comment (`<Ghost/>`) and in a string literal (`<Phantom/>`) and lowercase elements are not uses
    tags = {r["attributes"]["tag"] for r in pop["relations"]
            if r["framework"] == "leptos" and r["kind"] == "COMPONENT_USES"}
    tags |= {d["raw"] for d in pop["diagnostics"] if d["framework"] == "leptos" and d["kind"] == "COMPONENT_USES"}
    assert tags == {"NavBar", "Counter", "widgets::Footer", "Router"}
    # other_ui's `#[component]` declares nothing
    assert FOREIGN not in json.dumps([pop["registrations"], pop["relations"], pop["declarations"]])
    unproven = [(d["raw"], d["site"]["caller_symbol"]) for d in pop["diagnostics"]
                if d["framework"] == "leptos" and d.get("reason") == "registrar_unproven"]
    assert unproven == [("#[component] fn Widget", FOREIGN + "#Widget")]


# ---------------------------------------------------------------------------------------------------- Dioxus
def test_dioxus_components_and_rsx_uses(framework):
    got = sorted((d["symbol"], d["attributes"]["component_kind"], tuple(d["attributes"]["props"]))
                 for d in _decls(framework, "dioxus"))
    assert got == [
        (DIOXUS + "#App", "function", ()),
        (DIOXUS + "#Header", "function", ("title",)),
        (DIOXUS + "#TaskList", "function", ()),
    ]
    # `div {..}`, `p {..}`, `ul {..}`, `li {..}` are elements; "a Phantom {} in a string" is text
    assert _uses(framework, "dioxus") == [
        (DIOXUS + "#App", DIOXUS + "#Header", "Header", 1, "EXACT"),
        (DIOXUS + "#App", DIOXUS + "#TaskList", "TaskList", 2, "EXACT"),
    ]
    assert not [d for d in framework["population"]["diagnostics"] if d["framework"] == "dioxus"]


# ---------------------------------------------------------------------------------------------------- Yew
def test_yew_function_and_struct_components(framework):
    got = sorted((d["symbol"], d["attributes"]["name"], d["attributes"]["component_kind"], d["evidence"]["rule"])
                 for d in _decls(framework, "yew"))
    assert got == [
        (YEW + "#Clock", "Clock", "type", "yew.component_trait"),
        # `#[function_component(App)] fn app()`: the fn is the component, its tag is `App`
        (YEW + "#app", "App", "function", "yew.component_attribute"),
        (YEW + "#header", "Header", "function", "yew.component_attribute"),
    ]


def test_yew_component_trait_methods_are_lifecycle_hooks(framework):
    hooks = [r for r in framework["population"]["registrations"] if r["framework"] == "yew"]
    got = sorted((r["attributes"]["lifecycle"]["rank"], r["attributes"]["lifecycle"]["phase"], r["target"]["symbol"],
                  r["kind"], r["status"]) for r in hooks)
    clock = YEW + "#Clock"
    assert got == [
        (1, "create", clock + ".create", "LIFECYCLE_HOOK", "EXACT"),
        (3, "update", clock + ".update", "LIFECYCLE_HOOK", "EXACT"),
        (4, "view", clock + ".view", "LIFECYCLE_HOOK", "EXACT"),
    ]
    assert all(r["attributes"]["lifecycle"]["owner"] == clock and r["provenance"]["rule"] == "yew.Component"
               for r in hooks)
    life = sorted((r["src"], r["dst"], r["order"]) for r in framework["population"]["relations"]
                  if r["framework"] == "yew" and r["kind"] == "FRAMEWORK_LIFECYCLE")
    assert life == [(clock, clock + ".create", 1), (clock, clock + ".update", 3), (clock, clock + ".view", 4)]


def test_yew_html_macro_component_uses(framework):
    assert _uses(framework, "yew") == [
        # inside `impl Component for Clock { fn view(..) }`
        (YEW + "#Clock.view", YEW + "#header", "Header", 1, "EXACT"),
        (YEW + "#app", YEW + "#Clock", "Clock", 1, "EXACT"),
        (YEW + "#app", YEW + "#header", "Header", 1, "EXACT"),
    ]


def test_a_local_component_trait_is_not_yew(framework):
    pop = framework["population"]
    assert GADGET not in json.dumps([pop["registrations"], pop["relations"], pop["declarations"]])
    unproven = [(d["raw"], d["site"]["caller_symbol"]) for d in pop["diagnostics"]
                if d["framework"] == "yew" and d.get("reason") == "registrar_unproven"]
    assert unproven == [("impl Component for Gadget", GADGET + "#Gadget")]


def test_declaration_totals(framework):
    decls = framework["population"]["declarations"]
    assert len(decls) == 10 and {d["kind"] for d in decls} == {"COMPONENT"}
    assert framework["summary"]["registrations_by_kind"]["LIFECYCLE_HOOK"] == 3


# ---------------------------------------------------------------------------------------------------- rust_tokens
def test_tokens_strip_comments_keeps_offsets_and_literals(rt):
    src = ('let url = "https://x.io/a"; // trailing note\n'
           "/* outer /* nested */ still outer */ let q = '\"'; // after a char literal\n"
           "fn f<'a>(s: &'a str) -> &'a str { s } // lifetimes are not char literals\n"
           'let raw = r#"// kept "quoted" /* kept */"#; /* gone */\n')
    out = rt.strip_comments(src)
    assert len(out) == len(src)
    assert [len(ln) for ln in out.split("\n")] == [len(ln) for ln in src.split("\n")]
    for kept in ('"https://x.io/a"', "let q = '\"';", "fn f<'a>(s: &'a str) -> &'a str { s }",
                 'r#"// kept "quoted" /* kept */"#;'):
        assert kept in out, kept
        assert out.index(kept) == src.index(kept), kept
    for gone in ("trailing", "outer", "nested", "after a char", "lifetimes are not", "gone"):
        assert gone not in out, gone


def test_tokens_matching_delimiters(rt):
    text = 'f(a, [b, (c)], ")", \')\', r"]")'
    assert rt.matching(text, 1) == len(text) - 1
    assert rt.matching(text, text.index("[")) == text.index("]")
    assert rt.matching("(a]", 0) is None          # mismatched closer
    assert rt.matching("(a, b", 0) is None        # never closed
    assert rt.matching("abc", 0) is None          # not an opening delimiter
    assert rt.matching("(a)", 7) is None          # out of range


def test_tokens_split_top(rt):
    assert rt.split_top('a, (b, c), "x,y", d') == [("a", 0), ("(b, c)", 3), ('"x,y"', 11), ("d", 18)]
    assert rt.split_top("  ") == []
    assert rt.split_top("a,, b,") == [("a", 0), ("b", 4)]
    ty = "Query<(&A, &B), With<C>>, Res<T>"
    assert [p for p, _ in rt.split_top(ty, angle=True)] == ["Query<(&A, &B), With<C>>", "Res<T>"]
    assert [p for p, _ in rt.split_top(ty)] == ["Query<(&A, &B)", "With<C>>", "Res<T>"]
    # the `>` of `->` closes nothing
    assert [p for p, _ in rt.split_top("fn(A) -> B, C", angle=True)] == ["fn(A) -> B", "C"]


def test_tokens_lines_and_offsets(rt):
    offs = rt.line_offsets("ab\ncd\n\nef")
    assert offs == [0, 3, 6, 7]
    assert rt.offset_of(offs, 2, 1) == 4
    assert rt.offset_of(offs, 0, 0) is None and rt.offset_of(offs, 5, 0) is None
    assert [rt.line_of(offs, o) for o in (0, 2, 3, 5, 6, 7, 8)] == [1, 1, 2, 2, 3, 4, 4]


def test_tokens_call_args_at(rt):
    text = ("fn main() {\n"
            "    app.add_systems(Update, (a, b).chain())\n"
            "        .init_resource::<Score>()\n"
            "        .insert_resource(Limit(3));\n"
            "}\n")
    offs = rt.line_offsets(text)

    def col(line, name):
        return text.split("\n")[line - 1].index(name)

    args = rt.call_args_at(text, offs, 2, col(2, "add_systems"), "add_systems")
    assert [a for a, _ in args] == ["Update", "(a, b).chain()"]
    assert all(text[o:o + len(a)] == a for a, o in args)
    # a turbofish between the name and the arguments
    assert rt.call_args_at(text, offs, 3, col(3, "init_resource"), "init_resource") == []
    assert [a for a, _ in rt.call_args_at(text, offs, 4, col(4, "insert_resource"), "insert_resource")] == ["Limit(3)"]
    # the text at the position is not that name, or the position does not exist
    assert rt.call_args_at(text, offs, 2, col(2, "add_systems"), "add_plugins") is None
    assert rt.call_args_at(text, offs, 2, col(2, "app"), "app") is None       # a name, not a call
    assert rt.call_args_at(text, offs, 99, 0, "add_systems") is None


def test_tokens_macro_body(rt):
    text = "mount(\"/\", routes![index, m::hello]); view! { <p>{x}</p> }; html!(<a/>); routes(index)"
    start = text.index("routes") + len("routes")
    open_idx, close = rt.macro_body(text, start)
    assert text[open_idx:close + 1] == "[index, m::hello]"
    open_idx, close = rt.macro_body(text, text.index("view") + len("view"))
    assert text[open_idx:close + 1] == "{ <p>{x}</p> }"
    open_idx, close = rt.macro_body(text, text.index("html") + len("html"))
    assert text[open_idx:close + 1] == "(<a/>)"
    assert rt.macro_body(text, text.rindex("routes") + len("routes")) is None    # a call, not a macro
    assert rt.macro_body("routes![a, b", len("routes")) is None                   # never closed


def test_tokens_item_body(rt):
    text = ("fn first(x: Vec<u8>) -> Option<u8> { x.first().copied() }\n"
            "fn declared(x: u8) -> u8;\n"
            "impl<T: Clone> Wrapper<T> for Thing { fn get(&self) -> T { self.0.clone() } }\n")
    start, open_idx, close = rt.item_body(text, r"\bfn\s+first\b")
    assert (start, text[open_idx:close + 1]) == (0, "{ x.first().copied() }")
    assert rt.item_body(text, r"\bfn\s+declared\b") is None            # `;` before any body
    assert rt.item_body(text, r"\bfn\s+missing\b") is None
    start, open_idx, close = rt.item_body(text, r"\bimpl\b")
    assert text[start:open_idx].strip() == "impl<T: Clone> Wrapper<T> for Thing"
    assert text[open_idx:close + 1] == "{ fn get(&self) -> T { self.0.clone() } }"
    # searching from an offset finds the next item
    start, open_idx, close = rt.item_body(text, r"\bfn\s+\w+", text.index("impl"))
    assert text[open_idx:close + 1] == "{ self.0.clone() }"


def test_tokens_plain_path(rt):
    assert rt.plain_path("handler") == "handler"
    assert rt.plain_path(" a :: b::c ") == "a::b::c"
    assert rt.plain_path("parse::<u32>") == "parse"
    assert rt.plain_path("::std::mem::swap") == "std::mem::swap"
    for not_a_path in ("a.b()", "f(x)", "x + y", "|| ()", "&handler", "", "3"):
        assert rt.plain_path(not_a_path) is None, not_a_path
