# SPDX-License-Identifier: AGPL-3.0-only
"""Cobra command trees: `framework/go_commands.py` (driven from `framework/go_adapter.py`).

A `&cobra.Command{..}` literal is a command when `cobra` is the file's import of `github.com/spf13/cobra`
(vendored here, so `AddCommand` / `Execute` have their external identity). One COMMAND_ENTRY per command
with a `Run` / `RunE` handler that is reachable from an executed root.

Covered: package-level command variables and commands local to one function; `Use` (first word = the
name; a computed `Use` is not exact); handler forms (function, function of another package, method
value, function literal); the path root .. leaf through `AddCommand`, several children in one call,
nested parents, a command under two parents; `Execute` and `ExecuteContext` roots; a handler command that
is attached to nothing (a diagnostics row, no registration); a group command without a handler.

Not reported: a `Command` type of the application, a package of this module named `cobra`, a command
in a comment.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

ANALYZER = "/app/pviz_engine/saas_analyzer"

GO_MOD = """module example.com/shopctl

go 1.22

require github.com/spf13/cobra v1.8.0
"""

MODULES_TXT = """# github.com/spf13/cobra v1.8.0
## explicit; go 1.15
github.com/spf13/cobra
"""

VENDOR_COBRA = """package cobra

import "context"

type Command struct {
    Use   string
    Short string
    Args  func(cmd *Command, args []string) error
    Run   func(cmd *Command, args []string)
    RunE  func(cmd *Command, args []string) error
}

func (c *Command) AddCommand(cmds ...*Command) {}

func (c *Command) Execute() error { return nil }

func (c *Command) ExecuteContext(ctx context.Context) error { return nil }

func (c *Command) Help() error { return nil }
"""

ROOT_GO = """package cmd

import "github.com/spf13/cobra"

var rootCmd = &cobra.Command{
    Use:   "shopctl",
    Short: "Operate the shop",
}

// Execute runs the root command.
func Execute() error {
    return rootCmd.Execute()
}

func init() {
    rootCmd.AddCommand(serveCmd)
    rootCmd.AddCommand(migrateCmd, versionCmd)
    migrateCmd.AddCommand(migrateUpCmd, migrateStatusCmd)
    rootCmd.AddCommand(cacheCmd)
    cacheCmd.AddCommand(flushCmd)
    migrateCmd.AddCommand(flushCmd)
}
"""

SERVE_GO = """package cmd

import "github.com/spf13/cobra"

var serveCmd = &cobra.Command{
    Use:   "serve [flags]",
    Short: "Start the HTTP server",
    RunE:  runServe,
}

func runServe(cmd *cobra.Command, args []string) error {
    return nil
}

// var legacyCmd = &cobra.Command{Use: "legacy", Run: runLegacy}
"""

MIGRATE_GO = """package cmd

import (
    "example.com/shopctl/internal/tasks"

    "github.com/spf13/cobra"
)

type reporter struct{}

func (r *reporter) Print(cmd *cobra.Command, args []string) {}

var status = &reporter{}

// migrateCmd only groups its sub-commands: it has no handler.
var migrateCmd = &cobra.Command{
    Use:   "migrate",
    Short: "Database migrations",
}

var migrateUpCmd = &cobra.Command{
    Use:   "up",
    Short: "Apply pending migrations",
    Run: func(cmd *cobra.Command, args []string) {
        tasks.Apply()
    },
}

var migrateStatusCmd = &cobra.Command{
    Use: "status",
    Run: status.Print,
}

var versionCmd = &cobra.Command{
    Use: "version",
    Run: tasks.PrintVersion,
}

var cacheCmd = &cobra.Command{Use: "cache"}

// flushCmd is attached under both `cache` and `migrate`.
var flushCmd = &cobra.Command{
    Use:  "flush",
    RunE: runFlush,
}

func runFlush(cmd *cobra.Command, args []string) error { return nil }

// orphanCmd is never added to a parent.
var orphanCmd = &cobra.Command{
    Use:  "orphan",
    RunE: runOrphan,
}

func runOrphan(cmd *cobra.Command, args []string) error { return nil }
"""

TASKS_GO = """package tasks

import "github.com/spf13/cobra"

func Apply() {}

func PrintVersion(cmd *cobra.Command, args []string) {}
"""

ADMIN_GO = """package main

import (
    "context"
    "os"

    "github.com/spf13/cobra"
)

const toolName = "shop-admin"

func runExport(cmd *cobra.Command, args []string) error { return nil }

func runSync(cmd *cobra.Command, args []string) error { return nil }

type verifier struct{}

func (v *verifier) Verify(cmd *cobra.Command, args []string) error { return nil }

func newDoctorCmd() *cobra.Command {
    return &cobra.Command{
        Use: "doctor",
        RunE: func(cmd *cobra.Command, args []string) error {
            return nil
        },
    }
}

func runPrune(cmd *cobra.Command, args []string) error { return nil }

func newPruneCmd() *cobra.Command {
    cmd := &cobra.Command{
        Use:  "prune",
        RunE: runPrune,
    }
    cmd.Flags().Bool("dry-run", false, "only print")
    return cmd
}

func main() {
    root := &cobra.Command{Use: "shop-admin"}
    prune := newPruneCmd()
    root.AddCommand(prune)
    check := &verifier{}
    verify := &cobra.Command{Use: "verify", RunE: check.Verify}
    root.AddCommand(verify)
    root.AddCommand(newDoctorCmd())
    export := &cobra.Command{
        Use:  "export <file>",
        RunE: runExport,
    }
    sync := &cobra.Command{
        Use:  toolName + "-sync",
        RunE: runSync,
    }
    root.AddCommand(export, sync)
    if err := root.ExecuteContext(context.Background()); err != nil {
        os.Exit(1)
    }
}
"""

MAIN_GO = """package main

import (
    "os"

    "example.com/shopctl/cmd"
)

func main() {
    if err := cmd.Execute(); err != nil {
        os.Exit(1)
    }
}
"""

# An application type named Command, in a package that does not import Cobra.
PLUGIN_GO = """package plugin

type Command struct {
    Use string
    Run func(args []string)
}

func (c *Command) AddCommand(children ...*Command) {}

func (c *Command) Execute() error { return nil }

func showHelp(args []string) {}

var helpCmd = &Command{Use: "help", Run: showHelp}

var pluginRoot = &Command{Use: "plugin"}

func Start() error {
    pluginRoot.AddCommand(helpCmd)
    return pluginRoot.Execute()
}
"""

# A package of this module whose last path element is `cobra`.
LOCAL_COBRA_GO = """package cobra

type Command struct {
    Use string
    Run func()
}

func (c *Command) AddCommand(children ...*Command) {}

func (c *Command) Execute() error { return nil }
"""

SNAKE_GO = """package snake

import "example.com/shopctl/internal/cobra"

func hiss() {}

var snakeRoot = &cobra.Command{Use: "snake"}

var hissCmd = &cobra.Command{Use: "hiss", Run: hiss}

func Start() error {
    snakeRoot.AddCommand(hissCmd)
    return snakeRoot.Execute()
}
"""

FILES = {
    "go.mod": GO_MOD,
    "vendor/modules.txt": MODULES_TXT,
    "vendor/github.com/spf13/cobra/command.go": VENDOR_COBRA,
    "main.go": MAIN_GO,
    "cmd/root.go": ROOT_GO,
    "cmd/serve.go": SERVE_GO,
    "cmd/migrate.go": MIGRATE_GO,
    "internal/tasks/tasks.go": TASKS_GO,
    "tools/admin/main.go": ADMIN_GO,
    "internal/plugin/plugin.go": PLUGIN_GO,
    "internal/cobra/cobra.go": LOCAL_COBRA_GO,
    "internal/snake/snake.go": SNAKE_GO,
}


@pytest.fixture(scope="module", autouse=True)
def engine_path():
    sys.path.insert(0, ANALYZER)
    yield
    sys.path.remove(ANALYZER)


@pytest.fixture(scope="module")
def framework(tmp_path_factory):
    sys.path.insert(0, "/app")
    from services.analyzer import run_pviz_analyzer
    tmp = tmp_path_factory.mktemp("fw22-go-commands")
    root = tmp / "repo"
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text)
    os.environ["PVIZ_WORK_DIR"] = str(tmp / "work")
    result = run_pviz_analyzer(repo_path=str(root), job_id="fw22-go-commands")
    bundle = json.loads(Path(result.standard_json).read_text(encoding="utf-8"))
    assert bundle["meta"]["analysis_health"] == "complete"
    fw = bundle["framework"]
    assert fw["population"]["embedded"] is True
    return fw


def _line(rel, needle):
    hits = [i for i, ln in enumerate(FILES[rel].splitlines(), 1) if needle in ln]
    assert len(hits) == 1, (rel, needle, hits)
    return hits[0]


def _commands(fw):
    """variable -> registration, for every COMMAND_ENTRY (each test command has its own variable)."""
    regs = fw["population"]["registrations"]
    assert {(r["framework"], r["kind"]) for r in regs} == {("cobra", "COMMAND_ENTRY")}
    out = {}
    for r in regs:
        var = r["attributes"]["command"].get("variable") or r["attributes"]["command"]["factory"]
        assert var not in out, var
        assert r["attributes"]["command"]["channel"] == "cli"
        assert r["provenance"]["rule"] == "cobra.command"
        out[var] = r
    return out


def _row(r):
    c = r["attributes"]["command"]
    t = r["target"]
    return (c["name"], c["path"], c["path_status"], c["handler_field"], r["site"]["file"], r["site"]["line"],
            t["symbol"] if t["status"] == "EXACT" else t["status"])


def test_cobra_is_detected_and_only_real_commands_are_entries(framework):
    assert framework["summary"]["frameworks_detected"] == ["cobra"]
    assert [(d["framework"], d["status"]) for d in framework["detections"]] == [("cobra", "EXACT")]
    assert sorted(_commands(framework)) == [
        "cmd", "export", "flushCmd", "migrateStatusCmd", "migrateUpCmd", "newDoctorCmd", "serveCmd", "sync", "verify",
        "versionCmd"]
    assert framework["summary"]["registrations_by_kind"] == {"COMMAND_ENTRY": 10}


def test_package_level_commands_with_function_handlers(framework):
    cmds = _commands(framework)
    assert _row(cmds["serveCmd"]) == (
        "serve", "shopctl serve", "EXACT", "RunE", "cmd/serve.go", _line("cmd/serve.go", "var serveCmd"),
        "cmd/serve.go#runServe")
    # a function of another package of the module
    assert _row(cmds["versionCmd"]) == (
        "version", "shopctl version", "EXACT", "Run", "cmd/migrate.go", _line("cmd/migrate.go", "var versionCmd"),
        "internal/tasks/tasks.go#PrintVersion")
    assert cmds["serveCmd"]["site"]["registrar"] == "github.com/spf13/cobra.Command{RunE}"


def test_function_literal_handler_under_a_nested_parent(framework):
    up = _commands(framework)["migrateUpCmd"]
    assert _row(up) == (
        "up", "shopctl migrate up", "EXACT", "Run", "cmd/migrate.go", _line("cmd/migrate.go", "var migrateUpCmd"),
        "cmd/migrate.go#<pkgvar:migrateUpCmd>.<closure#1>")
    assert up["attributes"]["handler"] == {"anonymous": True}


def test_method_value_handler_keeps_its_command_path(framework):
    """A method value in a field of the command (`Run: status.Print` on a package variable, `RunE: check.Verify`
    on a local) is the method of the value's type: the Go helper records the binding of such a field value
    like that of a method-value argument (it recorded none, so the handler was UNRESOLVED)."""
    cmds = _commands(framework)
    assert (cmds["migrateStatusCmd"]["target"]["status"], cmds["migrateStatusCmd"]["target"]["symbol"]) == (
        "EXACT", "cmd/migrate.go#reporter.Print")
    assert (cmds["verify"]["target"]["status"], cmds["verify"]["target"]["symbol"]) == (
        "EXACT", "tools/admin/main.go#verifier.Verify")
    assert _row(cmds["migrateStatusCmd"])[:4] == ("status", "shopctl migrate status", "EXACT", "Run")
    assert _row(cmds["verify"])[:4] == ("verify", "shop-admin verify", "EXACT", "RunE")
    for var, wrong in (("migrateStatusCmd", "runFlush"), ("verify", "runExport")):
        assert wrong not in str(cmds[var]["target"].get("symbol", ""))


def test_a_command_under_two_parents_has_both_paths_and_no_exact_one(framework):
    c = _commands(framework)["flushCmd"]
    cmd = c["attributes"]["command"]
    assert cmd["paths"] == ["shopctl cache flush", "shopctl migrate flush"]
    assert cmd["path"] in cmd["paths"] and cmd["path_status"] == "PARTIAL" and cmd["name"] == "flush"
    assert c["target"]["symbol"] == "cmd/migrate.go#runFlush"


def test_commands_local_to_one_function_with_an_execute_context_root(framework):
    a = "tools/admin/main.go"
    cmds = _commands(framework)
    assert _row(cmds["export"]) == (
        "export", "shop-admin export", "EXACT", "RunE", a, _line(a, "export := &cobra.Command{"), a + "#runExport")
    assert cmds["export"]["site"]["caller_symbol"] == a + "#main"
    # `Use: toolName + "-sync"` is computed: the name is unknown and the path is not exact
    sync = cmds["sync"]["attributes"]["command"]
    assert sync["path_status"] == "PARTIAL" and sync["path"].startswith("shop-admin ")
    assert cmds["sync"]["target"]["symbol"] == a + "#runSync"


def test_commands_built_by_a_factory_function_are_attached_where_its_result_is_added(framework):
    """`root.AddCommand(newDoctorCmd())` with `return &cobra.Command{..}`, and `prune := newPruneCmd();
    root.AddCommand(prune)` with `cmd := &cobra.Command{..}; ..; return cmd`."""
    a = "tools/admin/main.go"
    cmds = _commands(framework)
    doctor = cmds["newDoctorCmd"]["attributes"]["command"]
    assert (doctor["path"], doctor["path_status"], doctor["factory"]) == ("shop-admin doctor", "EXACT", "newDoctorCmd")
    assert cmds["newDoctorCmd"]["target"]["symbol"] == a + "#newDoctorCmd.<closure#1>"
    prune = cmds["cmd"]["attributes"]["command"]
    assert (prune["path"], prune["path_status"], prune["factory"]) == ("shop-admin prune", "EXACT", "newPruneCmd")
    assert cmds["cmd"]["target"]["symbol"] == a + "#runPrune"
    assert not [d for d in framework["population"]["diagnostics"]
                if d.get("reason") == "cobra_command_unattached" and d.get("raw") in ("doctor", "prune")]


def test_a_handler_command_attached_to_nothing_is_a_diagnostic_not_an_entry(framework):
    m = "cmd/migrate.go"
    rows = [d for d in framework["population"]["diagnostics"]
            if d.get("reason") == "cobra_command_unattached" and d["site"]["file"] == m]
    assert [(d["framework"], d["kind"], d["status"], d["raw"], d["site"]["line"]) for d in rows] == [
        ("cobra", "COMMAND_ENTRY", "UNRESOLVED", "orphan", _line(m, "var orphanCmd"))]
    assert "runOrphan" not in json.dumps(framework["population"]["registrations"])


def test_group_commands_without_a_handler_and_comments_are_not_entries(framework):
    cmds = _commands(framework)
    assert not {"rootCmd", "migrateCmd", "cacheCmd", "root", "legacyCmd"} & set(cmds)
    names = {r["attributes"]["command"]["name"] for r in cmds.values()}
    assert not {"shopctl", "migrate", "cache", "legacy"} & names


def test_application_command_types_and_a_local_cobra_package_are_not_cobra(framework):
    files = {r["site"]["file"] for r in framework["population"]["registrations"]}
    files |= {(d.get("site") or {}).get("file") for d in framework["population"]["diagnostics"]}
    assert not {"internal/plugin/plugin.go", "internal/snake/snake.go", "internal/cobra/cobra.go"} & files
    names = {r["attributes"]["command"]["name"] for r in framework["population"]["registrations"]}
    assert not {"help", "hiss", "plugin", "snake"} & names

