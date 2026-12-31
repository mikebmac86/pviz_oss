# SPDX-License-Identifier: AGPL-3.0-only
"""Framework adapter coverage: Bevy ECS (`analyzer/framework/rust_ecs.py`).

One inline Bevy crate, analyzed once. Covered behaviours:

* `App::new()` builder chains (prelude glob proof) and `Plugin::build(&self, app: &mut App)` bodies (explicit
  `use` proof, app-parameter proof): every `add_systems` leaf is one ECS_SYSTEM registration with its schedule
  (built-in label, `OnEnter(..)` state schedule), `.chain()` / `.after(..)` ordering, `.run_if(..)` conditions
  (registered as run-condition systems), `.in_set(..)` sets, and a closure system that has no target.
* ECS_ACCESS relations from the system fn's parameter types (`Query<(&mut A, &B), With<C>>`, `Res`, `ResMut`,
  `EventReader`, `EventWriter`, `Option<&T>`, `Without`).
* `impl Plugin for T` lifecycle hooks (+ FRAMEWORK_LIFECYCLE), `add_plugins((DefaultPlugins, CombatPlugin))`
  on the app entry, and `.run()` as the RUNTIME_ENTRY of the fn that runs the app.
* Look-alikes that are not Bevy: a local `App` / `Plugin` / `Update` with the same method names, text inside a
  comment and a string literal, a `Component` derive from another crate.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

MAIN, COMBAT, COMPONENTS, DEBUG, LOOKALIKE = (
    "src/main.rs", "src/combat.rs", "src/components.rs", "src/debug.rs", "src/lookalike.rs")

FILES = {
    "Cargo.toml":
        '[package]\nname = "game"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nbevy = "0.14"\nshipyard = "0.7"\n',
    MAIN: """\
mod combat;
mod components;
mod debug;
mod lookalike;

use bevy::prelude::*;

use crate::combat::CombatPlugin;
use crate::components::{Enemy, Health, Hit, Player, Position, Score, Velocity};

#[derive(SystemSet, Debug, Clone, PartialEq, Eq, Hash)]
enum Phase {
    Simulate,
}

#[derive(States, Debug, Clone, PartialEq, Eq, Hash, Default)]
enum GameState {
    #[default]
    Menu,
    Playing,
}

fn setup(mut commands: Commands) {
    commands.spawn((Player, Position { x: 0.0, y: 0.0 }, Velocity { dx: 1.0, dy: 0.0 }));
}

fn movement(time: Res<Time>, mut query: Query<(&mut Position, &Velocity), With<Player>>) {
    for (mut pos, vel) in &mut query {
        pos.x += vel.dx * time.delta_secs();
        pos.y += vel.dy * time.delta_secs();
    }
}

fn scoring(
    mut score: ResMut<Score>,
    mut hits: EventReader<Hit>,
    enemies: Query<&Health, (With<Enemy>, Without<Player>)>,
) {
    for _hit in hits.read() {
        score.0 += enemies.iter().count() as u32;
    }
}

fn game_running(score: Res<Score>) -> bool {
    score.0 < 100
}

fn spawn_enemies(mut commands: Commands) {
    commands.spawn((Enemy, Health(10)));
}

fn main() {
    App::new()
        .add_plugins((DefaultPlugins, CombatPlugin))
        .init_resource::<Score>()
        .init_state::<GameState>()
        .add_systems(Startup, setup)
        .add_systems(Update, (movement, scoring).chain().run_if(game_running))
        .add_systems(OnEnter(GameState::Playing), spawn_enemies.in_set(Phase::Simulate))
        .add_systems(Last, |mut commands: Commands| {
            commands.spawn(Enemy);
        })
        .run();
    lookalike::run_local();
    debug::install(setup_noop);
}

fn setup_noop() {}
""",
    COMBAT: """\
use bevy::prelude::{App, EventWriter, Plugin, Query, Update, With};

use crate::components::{Enemy, Health, Hit};

pub struct CombatPlugin;

impl Plugin for CombatPlugin {
    fn build(&self, app: &mut App) {
        app.add_event::<Hit>();
        app.add_systems(Update, (detect_hits, apply_damage.after(detect_hits)));
    }

    fn cleanup(&self, _app: &mut App) {}
}

fn detect_hits(mut writer: EventWriter<Hit>, enemies: Query<&Health, With<Enemy>>) {
    for health in &enemies {
        if health.0 == 0 {
            writer.send(Hit);
        }
    }
}

fn apply_damage(mut targets: Query<(&mut Health, Option<&Enemy>)>) {
    for (mut health, enemy) in &mut targets {
        if enemy.is_some() {
            health.0 = health.0.saturating_sub(1);
        }
    }
}
""",
    COMPONENTS: """\
use bevy::prelude::{Component, Event, Resource};

#[derive(Component)]
pub struct Player;

#[derive(Component)]
pub struct Enemy;

#[derive(Component, Debug)]
pub struct Position {
    pub x: f32,
    pub y: f32,
}

#[derive(Component)]
pub struct Velocity {
    pub dx: f32,
    pub dy: f32,
}

#[derive(Component)]
pub struct Health(pub u32);

#[derive(Resource, Default)]
pub struct Score(pub u32);

#[derive(Event)]
pub struct Hit;
""",
    DEBUG: """\
use bevy::ecs::schedule::ScheduleLabel;
use bevy::prelude::*;

use crate::components::{Health, Player, Score};

#[derive(ScheduleLabel, Debug, Clone, PartialEq, Eq, Hash)]
pub struct Autosave;

pub struct DebugPlugin {
    pub verbose: bool,
}

impl Plugin for DebugPlugin {
    fn build(&self, app: &mut App) {
        if self.verbose {
            app.add_systems(Autosave, save_scores);
        }
    }
}

fn save_scores(
    score: Option<Res<Score>>,
    mut healths: ParamSet<(Query<&mut Health>, Query<&Health, With<Player>>)>,
) {
    if score.is_some() {
        for mut health in &mut healths.p0() {
            health.0 += 1;
        }
    }
}

fn log_health(changed: Query<Ref<Health>, Changed<Health>>) {
    for health in &changed {
        println!("{}", health.0);
    }
}

pub fn install(extra: fn()) {
    let mut app = App::new();
    app.add_plugins(DebugPlugin { verbose: true });
    app.add_systems(Update, (log_health.before(save_scores), extra));
    app.add_systems(PostUpdate, bevy::window::close_when_requested);
    app.run();
}
""",
    # nothing in this file is Bevy: it declares its own App / Update / Plugin and derives another crate's Component
    LOOKALIKE: """\
pub struct App {
    systems: Vec<fn()>,
}

pub struct Update;

impl App {
    pub fn new() -> Self {
        App { systems: Vec::new() }
    }

    pub fn add_systems(mut self, _schedule: Update, system: fn()) -> Self {
        self.systems.push(system);
        self
    }

    pub fn run(self) {
        for system in &self.systems {
            system();
        }
    }
}

pub trait Plugin {
    fn build(&self, app: &mut App);
}

pub struct LocalPlugin;

impl Plugin for LocalPlugin {
    fn build(&self, app: &mut App) {
        let _ = app.systems.len();
    }
}

#[derive(shipyard::Component)]
pub struct Marker;

fn tick() {}

pub fn run_local() {
    // App::new().add_systems(Update, ghost_in_comment).run();
    let banner = "App::new().add_systems(Update, ghost_in_string).run();";
    println!("{banner}");
    App::new().add_systems(Update, tick).run();
}
""",
}


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw11-rust-ecs")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw11-rust-ecs")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


M, C, K, D = MAIN + "#", COMBAT + "#", COMPONENTS + "#", DEBUG + "#"


def _bevy(framework, kind):
    return [r for r in framework["population"]["registrations"] if r["framework"] == "bevy" and r["kind"] == kind]


def _systems(framework, role="system"):
    return [r for r in _bevy(framework, "ECS_SYSTEM") if r["attributes"]["ecs"]["role"] == role]


def _system(framework, symbol):
    hits = [r for r in _systems(framework) if r["target"].get("symbol") == symbol]
    assert len(hits) == 1, (symbol, hits)
    return hits[0]


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if marker in ln)


def test_bevy_is_detected_from_the_cargo_manifest(framework):
    assert framework["summary"]["frameworks_detected"] == ["bevy"]
    assert [(d["framework"], d["scope"], d["status"]) for d in framework["population"]["detections"]] == \
        [("bevy", ".", "EXACT")]


def test_every_add_systems_leaf_is_one_system_registration(framework):
    got = sorted((r["site"]["caller_symbol"], r["site"]["line"], r["attributes"]["ecs"]["schedule"], r["status"],
                  r["target"].get("symbol") or r["target"].get("external_symbol") or r["target"]["reason"])
                 for r in _systems(framework))
    assert got == sorted([
        (M + "main", _line(MAIN, "(Startup, setup)"), "Startup", "EXACT", M + "setup"),
        (M + "main", _line(MAIN, "(movement, scoring)"), "Update", "EXACT", M + "movement"),
        (M + "main", _line(MAIN, "(movement, scoring)"), "Update", "EXACT", M + "scoring"),
        (M + "main", _line(MAIN, "OnEnter(GameState::Playing)"), "OnEnter(GameState::Playing)", "EXACT",
         M + "spawn_enemies"),
        (M + "main", _line(MAIN, "add_systems(Last"), "Last", "UNRESOLVED", "unsupported_form"),
        (C + "CombatPlugin.build", _line(COMBAT, "app.add_systems"), "Update", "EXACT", C + "detect_hits"),
        (C + "CombatPlugin.build", _line(COMBAT, "app.add_systems"), "Update", "EXACT", C + "apply_damage"),
        (D + "DebugPlugin.build", _line(DEBUG, "(Autosave, save_scores)"), "Autosave", "EXACT", D + "save_scores"),
        (D + "install", _line(DEBUG, "log_health.before"), "Update", "EXACT", D + "log_health"),
        (D + "install", _line(DEBUG, "log_health.before"), "Update", "UNRESOLVED", "parameter_value"),
        (D + "install", _line(DEBUG, "PostUpdate"), "PostUpdate", "EXTERNAL", "bevy::window::close_when_requested"),
    ])
    for r in _systems(framework):
        assert r["provenance"]["rule"] == "bevy.add_systems.system", r
        assert r["site"]["registrar"] == "bevy::app::App::add_systems", r


def test_the_app_value_is_proven_by_constructor_binding_or_parameter(framework):
    assert _system(framework, M + "setup")["attributes"]["ecs"]["app_proof"] == "app_constructor"
    assert _system(framework, C + "detect_hits")["attributes"]["ecs"]["app_proof"] == "app_parameter"
    assert _system(framework, D + "log_health")["attributes"]["ecs"]["app_proof"] == "app_binding"


def test_schedule_labels(framework):
    def label(symbol):
        s = _system(framework, symbol)["attributes"]["schedule"]
        return s["value"], s["label_kind"], s["schedule_status"]

    assert label(M + "setup") == ("Startup", "builtin", "EXACT")
    assert label(M + "spawn_enemies") == ("OnEnter(GameState::Playing)", "state", "EXACT")
    # a `#[derive(ScheduleLabel)]` struct of the crate is a custom schedule
    assert label(D + "save_scores") == ("Autosave", "custom", "EXACT")


def test_chain_before_and_after_order_the_systems(framework):
    def order(symbol):
        ecs = _system(framework, symbol)["attributes"]["ecs"]
        return ecs["before"], ecs["after"], ecs["ordering_status"]

    def ref(symbol):
        return {"system": symbol, "status": "EXACT"}

    # `(movement, scoring).chain()`
    assert order(M + "movement") == ([ref(M + "scoring")], [], "EXACT")
    assert order(M + "scoring") == ([], [ref(M + "movement")], "EXACT")
    # `(detect_hits, apply_damage.after(detect_hits))`: no chain, so only the explicit constraint
    assert order(C + "detect_hits") == ([], [], "EXACT")
    assert order(C + "apply_damage") == ([], [ref(C + "detect_hits")], "EXACT")
    # `log_health.before(save_scores)`
    assert order(D + "log_health") == ([ref(D + "save_scores")], [], "EXACT")


def test_run_conditions_are_scheduler_run_systems(framework):
    conds = _systems(framework, role="run_condition")
    assert {r["target"]["symbol"] for r in conds} == {M + "game_running"}
    assert {r["attributes"]["ecs"]["condition_of"] for r in conds} == {M + "movement", M + "scoring"}
    assert all(r["provenance"]["rule"] == "bevy.add_systems.run_condition" and r["status"] == "EXACT" for r in conds)
    for symbol in (M + "movement", M + "scoring"):
        run_if = _system(framework, symbol)["attributes"]["ecs"]["run_if"]
        assert [(c["status"], c["symbol"]) for c in run_if] == [("EXACT", M + "game_running")]
    assert _system(framework, M + "setup")["attributes"]["ecs"]["run_if"] == []


def test_in_set_is_kept_on_the_system(framework):
    assert _system(framework, M + "spawn_enemies")["attributes"]["ecs"]["sets"] == ["Phase::Simulate"]
    # the label is a variant of a `#[derive(SystemSet)]` enum: the set is that enum
    ids = _system(framework, M + "spawn_enemies")["attributes"]["ecs"]["set_ids"]
    assert len(ids) == 1 and ids[0].endswith("#Phase"), ids
    assert _system(framework, M + "setup")["attributes"]["ecs"]["sets"] == []


def test_closure_parameter_and_external_systems(framework):
    by_reason = {r["target"]["reason"]: r for r in _systems(framework) if r["status"] == "UNRESOLVED"}
    assert set(by_reason) == {"unsupported_form", "parameter_value"}
    assert by_reason["unsupported_form"]["target"]["raw"] == "closure"
    assert by_reason["parameter_value"]["target"]["raw"] == "extra"
    assert all("symbol" not in r["target"] for r in by_reason.values())
    ext = [r for r in _systems(framework) if r["status"] == "EXTERNAL"]
    assert [r["target"]["external_symbol"] for r in ext] == ["bevy::window::close_when_requested"]


def test_access_relations_from_system_parameter_types(framework):
    rels = [r for r in framework["population"]["relations"] if r["kind"] == "ECS_ACCESS"]
    assert all(r["framework"] == "bevy" and r["status"] == "EXACT" for r in rels)
    got = sorted((r["src"], r["attributes"]["param"], r["attributes"]["param_kind"], r["attributes"]["mode"], r["dst"],
                  bool(r["attributes"].get("optional"))) for r in rels)
    assert got == sorted([
        # fn movement(time: Res<Time>, mut query: Query<(&mut Position, &Velocity), With<Player>>)
        (M + "movement", "time", "resource", "read", "ext:bevy::prelude::Time", False),
        (M + "movement", "query", "query", "write", K + "Position", False),
        (M + "movement", "query", "query", "read", K + "Velocity", False),
        (M + "movement", "query", "query", "filter", K + "Player", False),
        # fn scoring(ResMut<Score>, EventReader<Hit>, Query<&Health, (With<Enemy>, Without<Player>)>)
        (M + "scoring", "score", "resource", "write", K + "Score", False),
        (M + "scoring", "hits", "event", "read", K + "Hit", False),
        (M + "scoring", "enemies", "query", "read", K + "Health", False),
        (M + "scoring", "enemies", "query", "filter", K + "Enemy", False),
        (M + "scoring", "enemies", "query", "exclude", K + "Player", False),
        # the run condition is a system too
        (M + "game_running", "score", "resource", "read", K + "Score", False),
        # fn detect_hits(EventWriter<Hit>, Query<&Health, With<Enemy>>)
        (C + "detect_hits", "writer", "event", "write", K + "Hit", False),
        (C + "detect_hits", "enemies", "query", "read", K + "Health", False),
        (C + "detect_hits", "enemies", "query", "filter", K + "Enemy", False),
        # fn apply_damage(Query<(&mut Health, Option<&Enemy>)>)
        (C + "apply_damage", "targets", "query", "write", K + "Health", False),
        (C + "apply_damage", "targets", "query", "read", K + "Enemy", True),
        # fn save_scores(Option<Res<Score>>, ParamSet<(Query<&mut Health>, Query<&Health, With<Player>>)>)
        (D + "save_scores", "score", "resource", "read", K + "Score", True),
        (D + "save_scores", "healths", "query", "write", K + "Health", False),
        (D + "save_scores", "healths", "query", "read", K + "Health", False),
        (D + "save_scores", "healths", "query", "filter", K + "Player", False),
        # fn log_health(Query<Ref<Health>, Changed<Health>>)
        (D + "log_health", "changed", "query", "read", K + "Health", False),
        (D + "log_health", "changed", "query", "filter", K + "Health", False),
    ])


def test_commands_is_a_deferred_write_and_never_a_relation(framework):
    access = _system(framework, M + "setup")["attributes"]["ecs"]["access"]
    assert [(a["param"], a["param_kind"], a["mode"]) for a in access] == [("commands", "commands", "write")]
    rels = framework["population"]["relations"]
    assert not [r for r in rels if r["kind"] == "ECS_ACCESS" and r["src"] in (M + "setup", M + "spawn_enemies")]


def test_plugin_impls_are_lifecycle_hooks(framework):
    hooks = _bevy(framework, "LIFECYCLE_HOOK")
    got = sorted((r["target"]["symbol"], r["attributes"]["lifecycle"]["phase"], r["attributes"]["lifecycle"]["owner"],
                  tuple(r["attributes"]["lifecycle"]["added_by"]), r["status"]) for r in hooks)
    assert got == [
        (C + "CombatPlugin.build", "build", C + "CombatPlugin", (M + "main",), "EXACT"),
        (C + "CombatPlugin.cleanup", "cleanup", C + "CombatPlugin", (M + "main",), "EXACT"),
        (D + "DebugPlugin.build", "build", D + "DebugPlugin", (D + "install",), "EXACT"),
    ]
    assert all(r["provenance"]["rule"] == "bevy.Plugin" and r["site"]["registrar"] == "bevy::app::Plugin" for r in hooks)
    life = sorted((r["src"], r["dst"], r["attributes"]["phase"]) for r in framework["population"]["relations"]
                  if r["kind"] == "FRAMEWORK_LIFECYCLE")
    assert life == [
        (C + "CombatPlugin", C + "CombatPlugin.build", "build"),
        (C + "CombatPlugin", C + "CombatPlugin.cleanup", "cleanup"),
        (D + "DebugPlugin", D + "DebugPlugin.build", "build"),
    ]


def test_run_is_the_runtime_entry_of_the_fn_that_runs_the_app(framework):
    entries = {r["target"]["symbol"]: r for r in _bevy(framework, "RUNTIME_ENTRY")}
    assert set(entries) == {M + "main", D + "install"}
    main = entries[M + "main"]
    assert (main["status"], main["provenance"]["rule"], main["site"]["line"]) == \
        ("EXACT", "bevy.App.run", _line(MAIN, ".run();"))
    entry = main["attributes"]["entry"]
    assert (entry["entry_kind"], entry["runtime"]) == ("app", "bevy")
    assert entry["schedules"] == ["Last", "OnEnter(GameState::Playing)", "Startup", "Update"]
    plugins = sorted((p["status"], p.get("plugin") or p.get("external_symbol")) for p in entry["plugins"])
    assert plugins == [("EXACT", C + "CombatPlugin"), ("EXTERNAL", "bevy::prelude::DefaultPlugins")]
    # `app.add_plugins(DebugPlugin { verbose: true })` on a `let mut app = App::new()` binding
    install = entries[D + "install"]["attributes"]["entry"]
    assert [(p["status"], p.get("plugin")) for p in install["plugins"]] == [("EXACT", D + "DebugPlugin")]
    assert install["schedules"] == ["PostUpdate", "Update"]


def test_derived_components_resources_events_and_states_are_declared(framework):
    decls = [d for d in framework["population"]["declarations"] if d["kind"] == "ECS_COMPONENT"]
    assert sorted((d["symbol"], tuple(d["attributes"]["ecs_kinds"]), d["status"]) for d in decls) == sorted([
        (K + "Player", ("component",), "EXACT"),
        (K + "Enemy", ("component",), "EXACT"),
        (K + "Position", ("component",), "EXACT"),
        (K + "Velocity", ("component",), "EXACT"),
        (K + "Health", ("component",), "EXACT"),
        (K + "Score", ("resource",), "EXACT"),
        (K + "Hit", ("event",), "EXACT"),
        (M + "GameState", ("states",), "EXACT"),
    ])
    assert framework["summary"]["declarations_by_kind"] == {"ECS_COMPONENT": 8}


def test_a_local_app_plugin_and_foreign_derive_are_not_bevy(framework):
    pop = framework["population"]
    text = json.dumps([pop["registrations"], pop["relations"], pop["declarations"]])
    # the local scheduler's `App::new().add_systems(Update, tick).run()`, its `impl Plugin`, a `shipyard`
    # Component derive, and the calls written in a comment and in a string literal
    for name in ("tick", "LocalPlugin", "Marker", "ghost_in_comment", "ghost_in_string", "run_local"):
        assert name not in text, name
    assert not [r for r in pop["registrations"] if r["framework"] == "bevy" and r["site"]["file"] == LOOKALIKE]
    # the unproven look-alikes are disclosed, never registered
    unproven = sorted((d["kind"], d["raw"]) for d in pop["diagnostics"]
                      if d.get("reason") == "registrar_unproven" and d["site"]["file"] == LOOKALIKE)
    assert unproven == [("ECS_SYSTEM", "App::new().add_systems"), ("LIFECYCLE_HOOK", "impl Plugin for LocalPlugin")]


def test_registration_totals(framework):
    by_kind = framework["summary"]["registrations_by_kind"]
    assert by_kind["ECS_SYSTEM"] == len(_bevy(framework, "ECS_SYSTEM")) == 13
    assert by_kind["LIFECYCLE_HOOK"] == 3
