# SPDX-License-Identifier: AGPL-3.0-only
"""The bounded clone: a repository cannot fill the worker's disk, before or after the checkout.

Layers (services.git_safe, services.repo_clone, workers.analysis_task):
  1. run_git(watch=DirLimit(...)) measures the directory git writes into and kills git's whole process group
     when it passes its ceiling (GitTooLarge);
  2. the clone is two-phase: a --no-checkout download (watched), then the tree's exact size and file count are
     read from the object database (tree_totals) and compared with the limits, and only then are files written;
  3. the worker refuses to start a clone when the scratch volume is nearly full.

Real git against local repositories (the test-only file transport of test_p2a_repo_security) for 2; a stand-in
`git` on PATH, as in test_p8_clone_cancel, for the live watcher."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import time
from pathlib import Path

import pytest

from test_p2a_repo_security import _plain_git, allow_file_transport, fixture_repos  # noqa: F401
from test_p7o_worker_lifecycle import _alive, _wait

pytestmark = pytest.mark.current

MIB = 1024 * 1024

# a stand-in git: a helper child, then writes `count` files of `size` bytes into the clone's .git and blocks
GIT_WRITER = """#!/bin/sh
sleep 600 &
echo $$ >> "{pids}"
echo $! >> "{pids}"
for last; do :; done
mkdir -p "$last/.git"
i=0
while [ $i -lt {count} ]; do
  head -c {size} /dev/zero > "$last/.git/f$i"
  i=$((i+1))
done
echo written > "{marker}"
wait
"""


@pytest.fixture
def writer_git(tmp_path, monkeypatch):
    def make(count: int, size: int):
        bindir = tmp_path / "bin"
        bindir.mkdir(exist_ok=True)
        pids, marker = tmp_path / "git.pids", tmp_path / "git.marker"
        git = bindir / "git"
        git.write_text(GIT_WRITER.format(pids=pids, marker=marker, count=count, size=size))
        git.chmod(git.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        monkeypatch.setenv("PATH", f"{bindir}{os.pathsep}{os.environ['PATH']}")
        import services.git_safe as gs
        monkeypatch.setattr(gs, "WATCH_SECONDS", 0.2)

        class W:
            @staticmethod
            def pids():
                return [int(x) for x in pids.read_text().split()] if pids.exists() else []
        W.marker = marker
        return W
    return make


# ------------------------------------------------------------------------------------------ layer 1: the watcher

def test_measure_dir_counts_what_is_on_disk(tmp_path):
    from services.git_safe import measure_dir
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.bin").write_bytes(b"x" * 10_000)
    (tmp_path / "y.bin").write_bytes(b"y" * 5_000)
    os.symlink("/etc/passwd", tmp_path / "link")              # counted as an entry, never followed
    used, entries = measure_dir(str(tmp_path))
    assert entries == 4 and 15_000 <= used < 15_000 + 64 * 1024
    # stops counting once a ceiling is passed
    used, entries = measure_dir(str(tmp_path), max_entries=1)
    assert entries == 2
    assert measure_dir(str(tmp_path / "missing")) == (0, 0)


def test_watcher_kills_git_and_its_helpers_when_the_bytes_ceiling_is_passed(tmp_path, writer_git):
    from services.git_safe import DirLimit, GitTooLarge, run_git
    w = writer_git(count=40, size=MIB)                         # 40 MiB against a 3 MiB ceiling
    dest = tmp_path / "clone"
    dest.mkdir()
    t0 = time.monotonic()
    with pytest.raises(GitTooLarge) as e:
        run_git(["clone", "--", "https://example.invalid/x", str(dest)], timeout=60,
                watch=DirLimit(str(dest), max_bytes=3 * MIB))
    assert e.value.kind == "bytes" and e.value.limit == 3 * MIB and e.value.value > 3 * MIB
    assert time.monotonic() - t0 < 10
    assert len(w.pids()) == 2 and _wait(lambda: not any(_alive(p) for p in w.pids()), timeout=5)


def test_watcher_kills_git_when_the_entries_ceiling_is_passed(tmp_path, writer_git):
    from services.git_safe import DirLimit, GitTooLarge, run_git
    writer_git(count=300, size=1)
    dest = tmp_path / "clone"
    dest.mkdir()
    with pytest.raises(GitTooLarge) as e:
        run_git(["clone", "--", "https://example.invalid/x", str(dest)], timeout=60,
                watch=DirLimit(str(dest), max_entries=50))
    assert e.value.kind == "files" and e.value.value > 50


def test_a_git_within_its_ceiling_is_untouched(tmp_path, writer_git):
    from services.git_safe import DirLimit, run_git
    w = writer_git(count=2, size=1000)
    dest = tmp_path / "clone"
    dest.mkdir()
    import services.git_safe as gs
    # the stand-in blocks after writing; end it by timeout, which must be the only thing that stops it
    with pytest.raises(subprocess.TimeoutExpired):
        run_git(["clone", "--", "https://example.invalid/x", str(dest)], timeout=1.5,
                watch=DirLimit(str(dest), max_bytes=10 * MIB, max_entries=1000))
    assert w.marker.exists() and gs.WATCH_SECONDS == 0.2


# ------------------------------------------------------------------------- layer 2: the exact size before the checkout

def _commit_all(repo: Path, message: str) -> str:
    _plain_git("add", "-A", cwd=repo)
    _plain_git("commit", "-q", "-m", message, cwd=repo)
    return _plain_git("rev-parse", "HEAD", cwd=repo)


def _origin(tmp_path: Path, name: str, files: dict[str, bytes]) -> str:
    repo = tmp_path / name
    repo.mkdir()
    _plain_git("init", "-q", "-b", "main", str(repo))
    for rel, data in files.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_bytes(data)
    _commit_all(repo, "one")
    _plain_git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=repo)
    _plain_git("config", "uploadpack.allowFilter", "true", cwd=repo)
    return f"file://{repo}"


def test_tree_totals_equals_the_checkout_the_worker_measures(fixture_repos, allow_file_transport):
    """ls-tree's exact total is the number the worker's own _tree_bytes finds after the checkout, symlink
    (written as a plain file) and an unfetched submodule included, so the two limits are the same limit."""
    from services import repo_clone
    from services.git_safe import tree_totals
    from workers.analysis_task import _tree_bytes
    seen = {}
    real = repo_clone.tree_totals

    def spy(repo_dir, ref="HEAD", **kw):
        seen["totals"] = real(repo_dir, ref, **kw)
        seen["files_before_checkout"] = sorted(p.name for p in Path(repo_dir).iterdir() if p.name != ".git")
        return seen["totals"]
    mp = pytest.MonkeyPatch()
    mp.setattr(repo_clone, "tree_totals", spy)
    try:
        d = repo_clone.clone_repo_to_temp(f"file://{fixture_repos['origin']}", "main", max_bytes=MIB, max_files=100)
    finally:
        mp.undo()
    try:
        assert seen["files_before_checkout"] == []              # nothing was written before the size was known
        assert seen["totals"].bytes == _tree_bytes(d)
        assert seen["totals"].files == 4                        # a.py, b.py, passwd_link, .gitmodules (the submodule is not a file)
        assert (Path(d) / "a.py").is_file() and not (Path(d) / "passwd_link").is_symlink()
        assert tree_totals(d, "HEAD", timeout=30) == seen["totals"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


@pytest.mark.parametrize("ref_kind", ["branch", "tag", "commit", "tip", "default"])
def test_clone_within_the_limits_gives_the_same_checkout(fixture_repos, allow_file_transport, ref_kind):
    from services import repo_clone
    tip = _plain_git("rev-parse", "HEAD", cwd=fixture_repos["origin"])        # the default branch's own tip, as a hash
    ref = {"branch": "main", "tag": "v1", "commit": fixture_repos["first"], "tip": tip, "default": None}[ref_kind]
    d = Path(repo_clone.clone_repo_to_temp(f"file://{fixture_repos['origin']}", ref, max_bytes=MIB, max_files=100))
    try:
        assert (d / "a.py").read_text() == "a = 1\n"
        assert (d / "b.py").exists() is (ref_kind in ("branch", "tip", "default"))
        assert (d / "passwd_link").read_text() == "/etc/passwd" and not (d / "passwd_link").is_symlink()
        assert not any((d / "vendor" / "sub").iterdir())
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_small_pack_that_expands_past_the_limit_is_refused_before_any_file_is_written(tmp_path, allow_file_transport):
    """20 MiB of zeros packs to a few KiB, so the download watcher is nowhere near its ceiling; the exact size read
    from the tree is what stops it, and the working tree stays empty."""
    from services import repo_clone
    url = _origin(tmp_path, "bomb", {"zeros.bin": b"\0" * (20 * MIB), "ok.py": b"x = 1\n"})
    cloned, at_check = [], {}
    real = repo_clone.tree_totals

    def spy(repo_dir, ref="HEAD", **kw):
        at_check["files"] = sorted(p.name for p in Path(repo_dir).iterdir() if p.name != ".git")
        at_check["pack_bytes"] = sum(f.stat().st_size for f in Path(repo_dir, ".git").rglob("*") if f.is_file())
        return real(repo_dir, ref, **kw)
    mp = pytest.MonkeyPatch()
    mp.setattr(repo_clone, "tree_totals", spy)
    try:
        with pytest.raises(repo_clone.RepoTooLarge) as e:
            repo_clone.clone_repo_to_temp(url, "main", on_temp_dir=cloned.append, max_bytes=5 * MIB, max_files=100)
    finally:
        mp.undo()
    assert e.value.kind == "bytes" and e.value.exact and e.value.limit == 5 * MIB
    assert 20 * MIB < e.value.value < 20 * MIB + 100
    assert at_check["files"] == [] and at_check["pack_bytes"] < MIB       # tiny download, nothing checked out
    assert len(cloned) == 1 and not Path(cloned[0]).exists()               # and the partial clone is removed


def test_too_many_files_in_total_is_refused_before_the_checkout(tmp_path, allow_file_transport):
    from services import repo_clone
    url = _origin(tmp_path, "many", {f"d/f{i}.txt": b"x" for i in range(30)})
    cloned = []
    with pytest.raises(repo_clone.RepoTooLarge) as e:
        repo_clone.clone_repo_to_temp(url, "main", on_temp_dir=cloned.append, max_bytes=MIB, max_files=1)
    assert e.value.kind == "files" and e.value.exact and e.value.limit == repo_clone.WATCH_ENTRIES_FACTOR * 1
    assert e.value.value == 30
    assert not Path(cloned[0]).exists()


def test_the_commit_path_is_bounded_too(tmp_path, allow_file_transport):
    from services import repo_clone
    url = _origin(tmp_path, "bombc", {"zeros.bin": b"\0" * (8 * MIB)})
    sha = _plain_git("rev-parse", "HEAD", cwd=tmp_path / "bombc")
    with pytest.raises(repo_clone.RepoTooLarge) as e:
        repo_clone.clone_repo_to_temp(url, sha, max_bytes=MIB, max_files=100)
    assert e.value.exact and e.value.kind == "bytes"


def test_unbounded_callers_are_unchanged(fixture_repos, allow_file_transport):
    from services import repo_clone
    d = Path(repo_clone.clone_repo_to_temp(f"file://{fixture_repos['origin']}", "main"))
    try:
        assert (d / "a.py").is_file()
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_the_live_watcher_ends_a_clone_and_removes_it(tmp_path, writer_git, monkeypatch):
    """Through clone_repo_to_temp: a download that writes past 2 x the limit is killed and surfaces as RepoTooLarge
    (not exact), with the directory removed."""
    from services import repo_clone
    monkeypatch.setattr(repo_clone, "WATCH_SLACK_BYTES", 0)
    w = writer_git(count=40, size=MIB)
    seen = []
    with pytest.raises(repo_clone.RepoTooLarge) as e:
        repo_clone.clone_repo_to_temp("https://github.com/octo-org/hello-world", "main", on_temp_dir=seen.append,
                                      max_bytes=MIB, max_files=1000)          # ceiling 2 MiB
    assert e.value.kind == "bytes" and not e.value.exact and e.value.value > 2 * MIB and e.value.limit == 2 * MIB
    assert not Path(seen[0]).exists()
    assert _wait(lambda: not any(_alive(p) for p in w.pids()), timeout=5)


# ------------------------------------------------------------------------------------------------- unusual repositories

def test_an_empty_repository_is_reported_as_empty_not_as_a_failed_clone(tmp_path, allow_file_transport):
    """No commits means no HEAD: the clone helper says so (a refusal, not a retried 'clone failed'), with or without
    limits, and leaves nothing behind."""
    from services import repo_clone
    from workers.analysis_task import _classify_clone_error
    empty = tmp_path / "empty"
    empty.mkdir()
    _plain_git("init", "-q", "-b", "main", str(empty))
    for limits in ({"max_bytes": MIB, "max_files": 100}, {}):
        seen = []
        with pytest.raises(RuntimeError, match="the repository is empty") as e:
            repo_clone.clone_repo_to_temp(f"file://{empty}", None, on_temp_dir=seen.append, **limits)
        assert not Path(seen[0]).exists()
        out = _classify_clone_error(e.value)
        assert (out.code, out.usage) == ("INVALID_REPOSITORY", "rejected") and "no commits" in out.message


def _origin_with_refs(tmp_path):
    repo = tmp_path / "refs"
    repo.mkdir()
    _plain_git("init", "-q", "-b", "main", str(repo))
    (repo / "a.py").write_text("a = 1\n")
    _commit_all(repo, "one")
    _plain_git("tag", "-a", "v1.0", "-m", "release one", cwd=repo)                    # an annotated tag
    _plain_git("checkout", "-q", "-b", "release/1.0", cwd=repo)                        # a branch with a slash in its name
    (repo / "b.py").write_text("b = 2\n")
    _commit_all(repo, "two")
    _plain_git("checkout", "-q", "main", cwd=repo)
    _plain_git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=repo)
    return repo


@pytest.mark.parametrize("ref,has_b", [("v1.0", False), ("release/1.0", True), ("main", False)])
def test_annotated_tags_and_slashed_branch_names(tmp_path, allow_file_transport, ref, has_b):
    from services import repo_clone
    repo = _origin_with_refs(tmp_path)
    d = Path(repo_clone.clone_repo_to_temp(f"file://{repo}", ref, max_bytes=MIB, max_files=100))
    try:
        assert (d / "a.py").is_file() and (d / "b.py").exists() is has_b
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_a_commit_that_is_not_a_tip_is_fetched_by_hash(tmp_path, allow_file_transport):
    """The second commit of a branch's history, named only by its hash: not advertised by the server."""
    from services import repo_clone
    repo = tmp_path / "hist"
    repo.mkdir()
    _plain_git("init", "-q", "-b", "main", str(repo))
    for i, name in enumerate(["one.py", "two.py", "three.py"]):
        (repo / name).write_text(f"x = {i}\n")
        _commit_all(repo, name)
    middle = _plain_git("rev-parse", "HEAD~1", cwd=repo)
    _plain_git("config", "uploadpack.allowAnySHA1InWant", "true", cwd=repo)
    d = Path(repo_clone.clone_repo_to_temp(f"file://{repo}", middle, max_bytes=MIB, max_files=100))
    try:
        assert sorted(p.name for p in d.iterdir() if p.name != ".git") == ["one.py", "two.py"]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_unusual_file_names_and_pointer_files_are_counted_exactly(tmp_path, allow_file_transport):
    """Spaces, accents, a tab and a newline in names, an LFS pointer, an empty file, a file in a deep path: the size and
    count read from the tree equal what the checkout holds (the worker's own measure)."""
    from services import repo_clone
    from workers.analysis_task import _tree_bytes
    lfs = b"version https://git-lfs.github.com/spec/v1\noid sha256:" + b"a" * 64 + b"\nsize 123456789\n"
    files = {
        "dir with space/\u00e9t\u00e9.py": b"x = 1\n",
        "tab\tname.txt": b"tab",
        "new\nline.txt": b"newline",
        "\u65e5\u672c\u8a9e/\u30d5\u30a1\u30a4\u30eb.py": b"y = 2\n",
        "model.bin": lfs,
        "empty.txt": b"",
        "a/b/c/d/e/f/deep.py": b"z = 3\n",
    }
    url = _origin(tmp_path, "weird", files)
    seen = {}
    real = repo_clone.tree_totals

    def spy(repo_dir, ref="HEAD", **kw):
        seen["totals"] = real(repo_dir, ref, **kw)
        return seen["totals"]
    mp = pytest.MonkeyPatch()
    mp.setattr(repo_clone, "tree_totals", spy)
    try:
        d = repo_clone.clone_repo_to_temp(url, "main", max_bytes=MIB, max_files=100)
    finally:
        mp.undo()
    try:
        on_disk = [p for p in Path(d).rglob("*") if p.is_file() and ".git" not in p.relative_to(d).parts]
        assert seen["totals"].files == len(on_disk) == len(files)
        assert seen["totals"].bytes == _tree_bytes(d) == sum(len(v) for v in files.values())
    finally:
        shutil.rmtree(d, ignore_errors=True)


# --------------------------------------------------------------------------------- layer 3 and the worker's wording

def test_the_worker_describes_each_refusal():
    from services.repo_clone import RepoTooLarge
    from workers.analysis_task import _too_large_outcome
    exact = _too_large_outcome(RepoTooLarge("bytes", 300 * MIB, 250 * MIB, True), 250 * MIB)
    assert (exact.status, exact.usage, exact.code) == ("failed", "rejected", "REPO_TOO_LARGE_BYTES")
    assert exact.detail["measured"] == {"kind": "bytes", "value": 300 * MIB, "limit": 250 * MIB, "unit": "bytes"}
    part = _too_large_outcome(RepoTooLarge("bytes", 530 * MIB, 516 * MIB, False), 250 * MIB)
    assert part.code == "REPO_TOO_LARGE_BYTES" and part.detail is None       # no number is claimed for a lower bound
    assert "not known" in part.message
    many = _too_large_outcome(RepoTooLarge("files", 200_000, 140_000, True), 250 * MIB)
    assert many.code == "REPO_TOO_MANY_FILES" and many.detail is None and "140,000" in many.message


def test_low_working_space_releases_the_job_instead_of_cloning(monkeypatch):
    import workers.analysis_task as at
    monkeypatch.setattr(at, "MIN_FREE_SCRATCH_BYTES", 2 * 1024 ** 3)
    monkeypatch.setattr(at.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100 * 1024 ** 3, 99 * 1024 ** 3, MIB))
    with pytest.raises(at.Outcome) as e:
        at._require_working_space()
    assert (e.value.status, e.value.usage, e.value.code) == ("failed", "released", "CLONE_FAILED")
    monkeypatch.setattr(at.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(100 * 1024 ** 3, MIB, 50 * 1024 ** 3))
    at._require_working_space()                                               # plenty free: no error
    monkeypatch.setattr(at, "MIN_FREE_SCRATCH_BYTES", 0)
    monkeypatch.setattr(at.shutil, "disk_usage", lambda p: shutil._ntuple_diskusage(1, 1, 0))
    at._require_working_space()                                               # check switched off


def test_the_worker_passes_the_account_limits_to_the_clone():
    import inspect
    import workers.analysis_task as at
    src = inspect.getsource(at._run_attempt)
    assert "max_bytes=policy.max_repo_bytes" in src and "max_files=policy.max_files" in src
    assert src.index("_require_working_space()") < src.index("clone_repo_to_temp(")
