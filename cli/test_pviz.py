# SPDX-License-Identifier: AGPL-3.0-only
"""Tests of the host CLI (cli/pviz.py) with a fake `docker`: the commands it builds. Standard library only:

    python -I -B -m unittest discover -s cli -p "test_*.py"

The analysis itself is tested inside the image (tests/engine/test_cl01_local_analysis.py)."""
from __future__ import annotations

import importlib.util
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_REAL_GIT = shutil.which("git")
_spec = importlib.util.spec_from_file_location("pviz_cli", Path(__file__).with_name("pviz.py"))
pviz = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pviz)


class CliTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp())
        self.calls = []
        self.rc = 0
        self.on_call = None
        p1 = mock.patch.object(pviz.shutil, "which", return_value="/usr/bin/docker")
        p2 = mock.patch.object(pviz.subprocess, "call", side_effect=self._call)
        p1.start()
        p2.start()
        self.addCleanup(p1.stop)
        self.addCleanup(p2.stop)

    def _call(self, cmd, env=None):
        self.calls.append(cmd)
        if self.on_call:
            self.on_call(cmd)
        return self.rc

    def test_analyze_runs_offline_with_the_source_read_only(self):
        src = self.tmp / "repo"
        src.mkdir()
        out = self.tmp / "out"
        self.on_call = lambda _cmd: (out / "run.json").write_text(json.dumps({"status": "ok", "files": 1}))
        rc = pviz.main(["--image", "img:1", "analyze", str(src), "--out", str(out), "--cache", str(self.tmp / "c")])
        self.assertEqual(rc, 0)
        cmd = self.calls[-1]
        self.assertEqual(cmd[:5], ["/usr/bin/docker", "run", "--rm", "--network", "none"])
        self.assertTrue(any(x.endswith(":/src:ro") for x in cmd))
        self.assertIn("PVIZ_INCREMENTAL_CACHE=/cache", cmd)
        self.assertIn("img:1", cmd)
        self.assertEqual(cmd[-4:], ["services.local_analysis", "/src", "/out", "--name=repo"])

    # --- 2026-12-03 (review) ---------------------------------------------------------------------------------------
    def test_an_earlier_runs_record_is_not_reported_when_this_run_dies(self):
        import contextlib
        import io
        src, out = self.tmp / "repo", self.tmp / "out"
        src.mkdir()
        out.mkdir()
        (out / "run.json").write_text(json.dumps({"status": "ok", "files": 99, "health": "complete", "seconds": 1}))
        self.rc = 137                                   # the container was killed before it wrote anything
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            rc = pviz.main(["analyze", str(src), "--out", str(out)])
        self.assertEqual(rc, 137)
        self.assertNotIn("99 files", stdout.getvalue())
        self.assertIn("did not finish", stderr.getvalue())
        self.assertFalse((out / "run.json").exists())

    def test_a_failed_analysis_is_a_failure_even_when_docker_exits_zero(self):
        src, out = self.tmp / "repo", self.tmp / "out"
        src.mkdir()
        self.on_call = lambda _cmd: (out / "run.json").write_text(json.dumps({"status": "error", "error": "x"}))
        self.assertEqual(pviz.main(["analyze", str(src), "--out", str(out)]), 1)

    def test_output_inside_the_source_must_be_the_skipped_directory(self):
        src = self.tmp / "repo"
        src.mkdir()
        with self.assertRaises(SystemExit):
            pviz.main(["analyze", str(src), "--out", str(src / "results")])
        with self.assertRaises(SystemExit):
            pviz.main(["analyze", str(src), "--out", str(self.tmp / "o"), "--cache", str(src / ".cache")])
        self.on_call = lambda _cmd: (src / "pviz-out" / "run.json").write_text(json.dumps({"status": "ok"}))
        self.assertEqual(pviz.main(["analyze", str(src), "--out", str(src / "pviz-out")]), 0)

    def test_a_directory_named_like_an_option_is_passed_as_a_value(self):
        src = self.tmp / "-x"
        src.mkdir()
        self.rc = 1
        pviz.main(["analyze", str(src), "--out", str(self.tmp / "o")])
        self.assertEqual(self.calls[-1][-1], "--name=-x")

    def test_slice_passes_the_command_and_the_exit_code(self):
        (self.tmp / "bundle.json").write_text("{}")
        self.rc = 3
        rc = pviz.main(["slice", str(self.tmp / "bundle.json"), "hub-summary", "--out", str(self.tmp / "h.json")])
        self.assertEqual(rc, 3)
        cmd = self.calls[-1]
        self.assertEqual(cmd[cmd.index("/b/bundle.json") + 1], "hub-summary")
        self.assertIn("/o/h.json", cmd)

    def test_docker_is_required(self):
        (self.tmp / "bundle.json").write_text("{}")
        with mock.patch.object(pviz.shutil, "which", return_value=None):
            with self.assertRaises(SystemExit) as e:
                pviz.main(["slice", str(self.tmp / "bundle.json"), "hub-summary", "--out", str(self.tmp / "h.json")])
        self.assertIn("Docker is required", str(e.exception))

    def test_diff_mounts_both_bundles(self):
        for n in ("old", "new"):
            (self.tmp / n).mkdir()
            (self.tmp / n / "bundle.json").write_text("{}")
        out = self.tmp / "d.json"
        out.write_text(json.dumps({"result": {"summary": {"files": {}}}}))
        pviz.main(["diff", str(self.tmp / "old" / "bundle.json"), str(self.tmp / "new" / "bundle.json"),
                   "--out", str(out)])
        cmd = self.calls[-1]
        self.assertIn("/b/bundle.json", cmd)
        self.assertIn("diff", cmd)
        self.assertIn("/base/bundle.json", cmd)
        self.assertTrue(any(x.endswith(":/base:ro") for x in cmd))

    def test_export_writes_where_asked(self):
        (self.tmp / "bundle.json").write_text("{}")
        pviz.main(["export", str(self.tmp / "bundle.json"), "--format", "sarif", "--to", str(self.tmp / "x" / "r.sarif")])
        cmd = self.calls[-1]
        self.assertEqual(cmd[cmd.index("--format") + 1], "sarif")
        self.assertEqual(cmd[cmd.index("--to") + 1], "/x/r.sarif")

    # --- 2026-12-03: the development-loop commands ------------------------------------------------------------------
    def _bundle(self, name="bundle.json"):
        b = self.tmp / name
        b.parent.mkdir(parents=True, exist_ok=True)
        b.write_text("{}")
        return b

    def test_a_query_runs_the_flow_script_of_the_checkout_on_the_host(self):
        import sys
        b = self._bundle()
        self.assertEqual(pviz.main(["query", str(b), "callers", "pkg.fn", "--depth", "2"]), 0)
        cmd = self.calls[-1]
        self.assertEqual(cmd[:3], [sys.executable, "-I", "-B"])
        self.assertTrue(cmd[3].replace("\\", "/").endswith("backend/pviz_engine/slicer/pviz_flow.py"))
        self.assertEqual(cmd[4:], ["callers", str(b), "pkg.fn", "--limit", "40", "--depth", "2"])

    def test_the_other_queries_pass_their_arguments(self):
        b = self._bundle()
        pviz.main(["query", str(b), "path", "a.py", "b.py"])
        self.assertEqual(self.calls[-1][4:], ["path", str(b), "a.py", "b.py"])
        pviz.main(["query", str(b), "routes"])
        self.assertEqual(self.calls[-1][4:], ["routes", str(b), "--limit", "40"])
        pviz.main(["query", str(b), "unused", "src/"])
        self.assertEqual(self.calls[-1][4:], ["unused", str(b), "src/", "--limit", "40"])
        pviz.main(["query", str(b), "cycle", "a.py"])
        self.assertEqual(self.calls[-1][4:], ["cycle", str(b), "a.py", "--limit", "40"])
        for bad in (["path", "a.py"], ["find"], ["cycle"]):
            with self.assertRaises(SystemExit):
                pviz.main(["query", str(b), *bad])

    def test_in_image_mounts_the_bundle_and_the_change(self):
        b = self._bundle()
        d = self.tmp / "c.diff"
        d.write_text("M\ta.py\n")
        pviz.main(["--image", "img:2", "tests", str(b), "--diff", str(d), "--runner", "pytest", "--in-image"])
        cmd = self.calls[-1]
        self.assertEqual(cmd[:5], ["/usr/bin/docker", "run", "--rm", "--network", "none"])
        self.assertIn("/app/pviz_engine/slicer/pviz_flow.py", cmd)
        self.assertIn("/b0/bundle.json", cmd)
        self.assertEqual(cmd[cmd.index("--diff") + 1], "/d/change.diff")
        self.assertTrue(any(x.endswith(":/d:ro") for x in cmd) and any(x.endswith(":/b0:ro") for x in cmd))
        self.assertEqual(cmd[cmd.index("--runner") + 1], "pytest")

    def test_the_change_given_as_a_file_reaches_the_flow_script(self):
        b = self._bundle()
        d = self.tmp / "c.diff"
        d.write_text("M\tshop/api.py\n")
        seen = []
        self.on_call = lambda cmd: seen.append(Path(cmd[cmd.index("--diff") + 1]).read_text())
        self.assertEqual(pviz.main(["review", str(b), "--diff", str(d), "--out", str(self.tmp / "r" / "review.md")]), 0)
        self.assertEqual(seen, ["M\tshop/api.py\n"])
        cmd = self.calls[-1]
        self.assertEqual(cmd[cmd.index("-o") + 1], str(self.tmp / "r" / "review.md"))

    def test_check_passes_the_exit_code_of_a_failed_revision(self):
        base, head = self._bundle("a/bundle.json"), self._bundle("b/bundle.json")
        self.rc = 1
        self.assertEqual(pviz.main(["check", str(base), str(head), "--fail-on", "cycles"]), 1)
        cmd = self.calls[-1]
        self.assertEqual(cmd[4:7], ["check", str(base), str(head)])
        self.assertEqual(cmd[cmd.index("--fail-on") + 1], "cycles")
        with self.assertRaises(SystemExit):
            pviz.main(["check", str(base), str(self.tmp / "missing.json")])

    def _git_repo(self):
        import subprocess
        git = _REAL_GIT                    # found before `which` is patched in setUp
        if not git:
            self.skipTest("git is not installed")
        repo = self.tmp / "shop"
        repo.mkdir()
        run = lambda *a: subprocess.run([git, "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                                         "-c", "commit.gpgsign=false", *a], check=True, capture_output=True)
        run("init", "-q")
        (repo / "a.py").write_text("def a():\n    return 1\n")
        (repo / ".gitignore").write_text("pviz-out/\n")
        run("add", "-A")
        run("commit", "-q", "-m", "one")
        (repo / "a.py").write_text("def a():\n    return 2\n")
        (repo / "new.py").write_text("x = 1\n")
        return repo, git, run

    def test_revision_analyzes_the_base_once_and_writes_one_report(self):
        import contextlib
        import io
        repo, git, run = self._git_repo()
        which = lambda name: git if name == "git" else "/usr/bin/docker"
        analyses, flows = [], []

        def on_call(cmd):
            if "services.local_analysis" in cmd:
                out = Path(next(x for x in cmd if x.endswith(":/out"))[:-len(":/out")])
                src = next(x for x in cmd if x.endswith(":/src:ro"))[:-len(":/src:ro")]
                analyses.append((src, cmd[-1]))
                (out / "run.json").write_text(json.dumps({"status": "ok", "files": 1}))
                (out / "bundle.json").write_text("{}")
            else:
                flows.append(cmd[4])
                Path(cmd[cmd.index("-o") + 1]).write_text(
                    {"check": "## check\n", "review": "## review\n", "tests": "tests/test_a.py\n"}[cmd[4]])

        self.on_call = on_call
        with mock.patch.object(pviz.shutil, "which", side_effect=which), contextlib.redirect_stdout(io.StringIO()) as so:
            self.assertEqual(pviz.main(["revision", str(repo), "--base", "HEAD"]), 0)
            self.assertEqual(len(analyses), 2)
            # the base is analyzed from a clean copy that carries the repository's name, then the working tree
            self.assertTrue(analyses[0][0].endswith("/shop") and analyses[0][0] != analyses[1][0])
            self.assertEqual([a[1] for a in analyses], ["--name=shop", "--name=shop"])
            self.assertEqual(flows, ["check", "review", "tests"])
            out = repo / "pviz-out"
            report = (out / "revision.md").read_text()
            self.assertIn("## check", report)
            self.assertIn("## review", report)
            self.assertIn("1 test files to run", report)
            change = (out / "change.diff").read_text()
            self.assertIn("+++ b/a.py", change)
            self.assertIn("+++ b/new.py", change)          # not tracked yet: an added file
            self.assertNotIn("pviz-out", change)
            self.assertIn("passed", so.getvalue())
            # the copy of the base is gone, and a second run does not analyze the base again
            self.assertEqual(len(run("worktree", "list").stdout.decode().strip().splitlines()), 1)
            self.assertEqual(pviz.main(["revision", str(repo), "--base", "HEAD"]), 0)
            self.assertEqual(len(analyses), 3)

    def test_revision_fails_when_the_check_fails_and_stops_when_an_analysis_fails(self):
        import contextlib
        import io
        repo, git, _run = self._git_repo()
        which = lambda name: git if name == "git" else "/usr/bin/docker"
        state = {"analysis_ok": True}

        def call(cmd, env=None):
            self.calls.append(cmd)
            if "services.local_analysis" in cmd:
                if not state["analysis_ok"]:
                    return 2
                out = Path(next(x for x in cmd if x.endswith(":/out"))[:-len(":/out")])
                (out / "run.json").write_text(json.dumps({"status": "ok"}))
                (out / "bundle.json").write_text("{}")
                return 0
            Path(cmd[cmd.index("-o") + 1]).write_text("ALL\n" if cmd[4] == "tests" else "x\n")
            return 1 if cmd[4] == "check" else 0

        with mock.patch.object(pviz.shutil, "which", side_effect=which), \
                mock.patch.object(pviz.subprocess, "call", side_effect=call), \
                contextlib.redirect_stdout(io.StringIO()) as so, contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(pviz.main(["revision", str(repo), "--base", "HEAD"]), 1)
            self.assertIn("FAILED", so.getvalue())
            self.assertIn("run the whole suite", (repo / "pviz-out" / "revision.md").read_text())
            state["analysis_ok"] = False
            n = len(self.calls)
            self.assertEqual(pviz.main(["revision", str(repo), "--base", "HEAD", "--out", str(self.tmp / "o2")]), 2)
            self.assertEqual(len(self.calls), n + 1)        # the base analysis failed: nothing else ran

    def test_a_missing_directory_is_refused(self):
        with self.assertRaises(SystemExit):
            pviz.main(["analyze", str(self.tmp / "nope")])


if __name__ == "__main__":
    unittest.main()
