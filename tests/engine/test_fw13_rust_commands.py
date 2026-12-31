# SPDX-License-Identifier: AGPL-3.0-only
"""Framework adapter coverage: Rust commands and runtime tasks (`analyzer/framework/rust_commands.py`).

One inline Cargo workspace (a clap + Tokio CLI crate, a Tauri desktop crate), analyzed once. Covered behaviours:

* clap derive: one COMMAND_ENTRY per `#[derive(Subcommand)]` variant under its `#[derive(Parser)]` root
  (root name from `#[command(name = "..")]` or the Cargo package name; kebab-case variant names, a literal
  `#[command(name = "..")]` override, nested subcommand enums) and the `match` arm fn each variant dispatches to.
* clap builder: `Command::new("x").subcommand(Command::new("y"))` subcommands (dispatched by name at run time).
* Tauri: `#[tauri::command]` / use-proven `#[command]` fns and their `generate_handler![..]` registration; a
  command that no handler list names is reported unregistered.
* Tokio: `tokio::spawn(f(..))`, `task::spawn(..)`, `task::spawn_blocking(|| ..)`, an `async` block.
* Look-alikes that are not the framework: a `Subcommand` derive and a `command` attribute of other crates,
  `std::process::Command::new`, `std::thread::spawn`, a local `spawn` fn.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

CLI, DESK = "crates/cli/", "crates/desktop/"
MAIN, ADMIN, BUILDER, JOBS, SHELL = (CLI + "src/main.rs", CLI + "src/bin/admin.rs", CLI + "src/builder.rs",
                                     CLI + "src/jobs.rs", CLI + "src/shell.rs")
APP, SETTINGS, PLUGIN = DESK + "src/main.rs", DESK + "src/settings.rs", DESK + "src/plugin.rs"

FILES = {
    "Cargo.toml": '[workspace]\nmembers = ["crates/cli", "crates/desktop"]\nresolver = "2"\n',
    CLI + "Cargo.toml":
        '[package]\nname = "projtool"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\nclap = { version = "4", features = ["derive"] }\n'
        'tokio = { version = "1", features = ["full"] }\nother_cli = "0.2"\n',
    MAIN: """\
mod builder;
mod jobs;
mod shell;

use clap::{Parser, Subcommand};

#[derive(Parser)]
#[command(name = "tool", version, about = "Project tool")]
struct Cli {
    #[arg(short, long)]
    verbose: bool,

    #[command(subcommand)]
    command: Commands,
}

#[derive(Subcommand)]
enum Commands {
    /// Start the server
    Serve {
        #[arg(long, default_value_t = 8080)]
        port: u16,
    },
    /// Apply pending migrations
    #[command(name = "db-migrate")]
    Migrate,
    DryRun,
    /// Manage remotes
    Remote {
        #[command(subcommand)]
        action: RemoteAction,
    },
}

#[derive(Subcommand)]
enum RemoteAction {
    Add { name: String, url: String },
    Remove { name: String },
}

// not clap: another crate's derive of the same name, and a plain enum
#[derive(other_cli::Subcommand)]
enum Legacy {
    Old,
}

enum Mode {
    Fast,
    Slow,
}

fn serve(port: u16, mode: Mode) {
    match mode {
        Mode::Fast => println!("fast on {port}"),
        Mode::Slow => println!("slow on {port}"),
    }
}

fn migrate() {
    let _ = Legacy::Old;
}

fn add_remote(name: &str, url: &str) {
    println!("{name} {url}");
}

fn main() {
    let cli = Cli::parse();
    if cli.verbose {
        shell::list_files();
    }
    match cli.command {
        Commands::Serve { port } => serve(port, Mode::Fast),
        Commands::Migrate => migrate(),
        Commands::DryRun => println!("dry run"),
        Commands::Remote { action } => match action {
            RemoteAction::Add { name, url } => add_remote(&name, &url),
            RemoteAction::Remove { name } => println!("removed {name}"),
        },
    }
    let _ = builder::cli();
}
""",
    # a second binary of the same package: no `#[command(name)]`, so clap names it after the Cargo package
    ADMIN: """\
use clap::Parser;

const REINDEX: &str = "reindex";

#[derive(Parser)]
struct Args {
    #[command(subcommand)]
    task: Task,
}

#[derive(clap::Subcommand)]
enum Task {
    Vacuum,
    #[command(name = REINDEX)]
    Reindex,
}

fn main() {
    match Args::parse().task {
        Task::Vacuum => println!("vacuum"),
        Task::Reindex => println!("reindex"),
    }
}
""",
    BUILDER: """\
use clap::Command;

pub fn cli() -> Command {
    Command::new("git")
        .subcommand_required(true)
        .subcommand(Command::new("clone"))
        .subcommand(Command::new("push"))
        .subcommand(
            Command::new("stash")
                .about("Stash changes")
                .subcommand(Command::new("save").about("Save a stash"))
                .subcommand(Command::new("pop")),
        )
}
""",
    JOBS: """\
use tokio::task;

async fn worker(id: u32) -> u32 {
    id
}

fn checksum() -> u64 {
    42
}

fn spawn(label: &str) {
    println!("{label}");
}

pub async fn start() {
    tokio::spawn(worker(1));
    let handle = task::spawn(worker(2));
    let sum = task::spawn_blocking(|| checksum());
    tokio::spawn(async move {
        worker(3).await;
    });
    // not Tokio: an OS thread and the local `spawn` fn above
    std::thread::spawn(|| checksum());
    spawn("tokio::spawn(worker(9))");
    let _ = (handle.await, sum.await);
}
""",
    # `Command` here is std's process builder, not clap's
    SHELL: """\
use std::process::Command;

pub fn list_files() {
    let _ = Command::new("ls").arg("-l").status();
}
""",
    # ---------------------------------------------------------------- Tauri
    DESK + "Cargo.toml":
        '[package]\nname = "desktop"\nversion = "0.1.0"\nedition = "2021"\n\n'
        '[dependencies]\ntauri = { version = "2", features = [] }\nother_macros = "0.1"\n\n'
        '[build-dependencies]\ntauri-build = "2"\n',
    APP: """\
mod plugin;
mod settings;

#[tauri::command]
fn greet(name: &str) -> String {
    format!("Hello, {name}!")
}

#[tauri::command]
async fn save_file(path: String, contents: String) -> Result<(), String> {
    std::fs::write(path, contents).map_err(|e| e.to_string())
}

// a command nobody registered: `invoke("forgotten")` fails at run time
#[tauri::command]
fn forgotten() {}

fn main() {
    tauri::Builder::default()
        .invoke_handler(tauri::generate_handler![greet, save_file, settings::open_settings])
        .run(tauri::generate_context!())
        .expect("error while running tauri application");
    plugin::register();
}
""",
    SETTINGS: """\
use tauri::command;

#[command]
pub fn open_settings() -> bool {
    true
}
""",
    # not Tauri: `command` here is another crate's attribute
    PLUGIN: """\
use other_macros::command;

#[command]
pub fn register() {}
""",
}


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw13-rust-commands")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw13-rust-commands")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


M = MAIN + "#"


def _commands(framework, fw, rule=None):
    return [r for r in framework["population"]["registrations"]
            if r["framework"] == fw and r["kind"] == "COMMAND_ENTRY" and rule in (None, r["provenance"]["rule"])]


def _line(rel, marker):
    return next(i for i, ln in enumerate(FILES[rel].splitlines(), 1) if marker in ln)


def test_detected_frameworks(framework):
    got = sorted((d["framework"], d["scope"], d["status"]) for d in framework["population"]["detections"])
    assert got == [("clap", "crates/cli", "EXACT"), ("tauri", "crates/desktop", "EXACT"),
                   ("tokio", "crates/cli", "EXACT")]


# ---------------------------------------------------------------------------------------------------- clap
def test_clap_derive_subcommand_variants(framework):
    regs = _commands(framework, "clap", "clap.derive.subcommand")
    got = sorted((r["target"]["symbol"], r["attributes"]["command"]["path"], r["attributes"]["command"]["path_status"],
                  r["status"]) for r in regs)
    assert got == sorted([
        (M + "Commands.Serve", "tool serve", "EXACT", "EXACT"),
        (M + "Commands.Migrate", "tool db-migrate", "EXACT", "EXACT"),      # #[command(name = "db-migrate")]
        (M + "Commands.DryRun", "tool dry-run", "EXACT", "EXACT"),          # kebab-case of the variant name
        (M + "Commands.Remote", "tool remote", "EXACT", "EXACT"),
        (M + "RemoteAction.Add", "tool remote add", "EXACT", "EXACT"),      # nested `#[command(subcommand)]`
        (M + "RemoteAction.Remove", "tool remote remove", "EXACT", "EXACT"),
        # src/bin/admin.rs: the root has no `name`, clap uses the Cargo package name
        (ADMIN + "#Task.Vacuum", "projtool vacuum", "EXACT", "EXACT"),
        # `#[command(name = REINDEX)]` is not a literal: the name is not known
        (ADMIN + "#Task.Reindex", "projtool {?}", "PARTIAL", "EXACT"),
    ])
    for r in regs:
        cmd = r["attributes"]["command"]
        assert (cmd["channel"], r["target"]["target_kind"], r["site"]["registrar"]) == \
            ("cli", "member", "clap::Subcommand"), r
        assert r["site"]["caller_symbol"] == r["target"]["symbol"].rsplit(".", 1)[0], r
        assert cmd["path"].split(" ")[-1] == (cmd["name"] or "{?}"), r


def test_clap_variant_fields_are_the_command_args(framework):
    args = {r["target"]["symbol"].split("#")[1]: r["attributes"]["command"]["args"]
            for r in _commands(framework, "clap", "clap.derive.subcommand")}
    assert args["Commands.Serve"] == ["port"]
    assert args["Commands.Migrate"] == []
    assert args["RemoteAction.Add"] == ["name", "url"]


def test_clap_match_arm_dispatch(framework):
    dispatch = {r["target"]["symbol"].split("#")[1]: (r["attributes"]["command"].get("dispatch") or {}).get("symbol")
                for r in _commands(framework, "clap", "clap.derive.subcommand")}
    assert dispatch == {
        "Commands.Serve": M + "serve",                # Commands::Serve { port } => serve(port, Mode::Fast)
        "Commands.Migrate": M + "migrate",            # Commands::Migrate => migrate()
        "Commands.DryRun": None,                      # => println!(..)
        "Commands.Remote": None,                      # => match action { .. }
        "RemoteAction.Add": M + "add_remote",
        "RemoteAction.Remove": None,
        "Task.Vacuum": None,
        "Task.Reindex": None,
    }


def test_clap_builder_subcommands(framework):
    regs = _commands(framework, "clap", "clap.builder.subcommand")
    got = sorted((r["attributes"]["command"]["path"], r["attributes"]["command"]["path_status"], r["status"],
                  r["target"]["reason"], r["site"]["caller_symbol"], r["site"]["line"]) for r in regs)
    # clap dispatches builder subcommands by name: there is no handler to point at
    assert got == [
        ("git clone", "EXACT", "UNRESOLVED", "unsupported_form", BUILDER + "#cli", _line(BUILDER, '"clone"')),
        ("git push", "EXACT", "UNRESOLVED", "unsupported_form", BUILDER + "#cli", _line(BUILDER, '"push"')),
        # a subcommand written as a chain (`Command::new("stash").about(..).subcommand(..)`) and its children
        ("git stash", "EXACT", "UNRESOLVED", "unsupported_form", BUILDER + "#cli", _line(BUILDER, '"stash"')),
        ("git stash pop", "EXACT", "UNRESOLVED", "unsupported_form", BUILDER + "#cli", _line(BUILDER, '"pop"')),
        ("git stash save", "EXACT", "UNRESOLVED", "unsupported_form", BUILDER + "#cli", _line(BUILDER, '"save"')),
    ]
    assert all(r["attributes"]["command"]["builder"] is True for r in regs)


def test_clap_look_alikes_are_not_commands(framework):
    text = json.dumps(_commands(framework, "clap"))
    # other_cli's Subcommand derive, a plain enum, and std::process::Command::new("ls")
    for name in ("Legacy", "Mode", '"ls"', SHELL):
        assert name not in text, name
    assert len(_commands(framework, "clap")) == 13


# ---------------------------------------------------------------------------------------------------- Tauri
def test_tauri_commands_and_their_handler_registration(framework):
    regs = _commands(framework, "tauri")
    got = sorted((r["target"]["symbol"], r["attributes"]["command"]["key"], r["attributes"]["command"]["registered"],
                  tuple(r["attributes"]["command"].get("registered_by") or ()), r["status"]) for r in regs)
    main = APP + "#main"
    assert got == sorted([
        (APP + "#greet", "tauri:greet", True, (main,), "EXACT"),
        (APP + "#save_file", "tauri:save_file", True, (main,), "EXACT"),
        # `use tauri::command;` + `#[command]`, listed as `settings::open_settings`
        (SETTINGS + "#open_settings", "tauri:open_settings", True, (main,), "EXACT"),
        # in no `generate_handler![..]`
        (APP + "#forgotten", "tauri:forgotten", False, (), "EXACT"),
    ])
    for r in regs:
        assert (r["provenance"]["rule"], r["site"]["registrar"], r["attributes"]["command"]["channel"]) == \
            ("tauri.command", "tauri::command", "tauri_invoke"), r


def test_tauri_unregistered_command_and_foreign_attribute_are_reported(framework):
    rows = sorted((d["reason"], d["raw"], d["site"]["caller_symbol"]) for d in framework["population"]["diagnostics"]
                  if d["framework"] == "tauri")
    assert rows == [
        ("registrar_unproven", "#[command]", PLUGIN + "#register"),          # other_macros::command
        ("tauri_command_unregistered", "forgotten", APP + "#forgotten"),
    ]
    assert PLUGIN not in json.dumps(_commands(framework, "tauri"))


# ---------------------------------------------------------------------------------------------------- Tokio
def test_tokio_spawned_tasks(framework):
    regs = [r for r in framework["population"]["registrations"]
            if r["framework"] == "tokio" and r["provenance"]["rule"] == "tokio.spawn"]
    got = sorted((r["site"]["line"], r["site"]["registrar"], r["status"],
                  r["target"].get("symbol") or r["target"]["reason"]) for r in regs)
    start = JOBS + "#start"
    assert got == [
        (_line(JOBS, "tokio::spawn(worker(1))"), "tokio::spawn", "EXACT", JOBS + "#worker"),
        (_line(JOBS, "task::spawn(worker(2))"), "tokio::task::spawn", "EXACT", JOBS + "#worker"),
        (_line(JOBS, "task::spawn_blocking(||"), "tokio::task::spawn_blocking", "EXACT", start + ".<closure#1>"),
        # an `async` block has no fn of its own
        (_line(JOBS, "tokio::spawn(async move"), "tokio::spawn", "UNRESOLVED", "unsupported_form"),
    ]
    for r in regs:
        assert r["kind"] == "RUNTIME_ENTRY" and r["site"]["caller_symbol"] == start, r
        assert (r["attributes"]["entry"]["entry_kind"], r["attributes"]["entry"]["runtime"]) == ("task", "tokio"), r
    closure = next(r for r in regs if r["site"]["registrar"] == "tokio::task::spawn_blocking")
    assert closure["target"]["anonymous"] is True and closure["attributes"]["handler"] == {"anonymous": True}


def test_std_thread_spawn_and_a_local_spawn_are_not_tokio_tasks(framework):
    lines = {r["site"].get("line") for r in framework["population"]["registrations"]
             if r["framework"] == "tokio" and r["site"]["file"] == JOBS}
    assert _line(JOBS, "std::thread::spawn") not in lines
    assert _line(JOBS, 'spawn("tokio::spawn(worker(9))")') not in lines
