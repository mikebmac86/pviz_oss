# SPDX-License-Identifier: AGPL-3.0-only
# backend/services/git_safe.py
"""
The only place the API and workers run git (AP-A02-02).

Every invocation gets a hardened environment:
  - an allowlisted environment (PATH, locale, TLS and proxy settings, HOME, TMPDIR): none of the worker's secrets;
  - no inherited GIT_* variables, no system or global git config (so no credential
    helpers, LFS filters, url.*.insteadOf rewrites or hooks from the image or host);
  - protocol allow-list: https only (no file://, ssh://, git://, ext::, http://);
  - http.followRedirects=false: a redirect is an error, never a new destination;
  - no interactive credential prompts (GIT_TERMINAL_PROMPT=0, non-interactive askpass);
  - core.hooksPath=/dev/null, core.fsmonitor=false: nothing from the checkout executes;
  - core.symlinks=false: repository symlinks are checked out as plain files, so no
    scanner or analyzer can follow one out of the clone;
  - submodules and LFS objects are never fetched.
Arguments are a list (no shell). Callers pass user-derived values only after
services.repo_validation has validated them, and place them after `--` where git allows.

A GitHub access token (private repositories) is never placed in a URL, an argument, a file or
.git/config. It reaches git only as `http.https://github.com/.extraheader`, set through this
process's environment (GIT_CONFIG_*): the header is sent to that one host, and
http.followRedirects=false means a redirect cannot carry it anywhere else.
"""

from __future__ import annotations

from services.trace import swallowed  # trace component (docs/DEBUGGING.md)

import os
import select
import signal
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence

GIT_CONFIG: tuple[tuple[str, str], ...] = (
    ("protocol.allow", "never"),
    ("protocol.https.allow", "always"),
    ("http.followRedirects", "false"),
    ("core.hooksPath", "/dev/null"),
    ("core.fsmonitor", "false"),
    ("core.symlinks", "false"),
    ("submodule.recurse", "false"),
    ("fetch.recurseSubmodules", "false"),
    ("credential.helper", ""),
)

_FIXED_ENV = {
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_ASKPASS": "echo",
    "SSH_ASKPASS": "echo",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_PROTOCOL_FROM_USER": "0",
    "GIT_ALLOW_PROTOCOL": "https",
    "GIT_LFS_SKIP_SMUDGE": "1",
}


GITHUB_AUTH_KEY = "http.https://github.com/.extraheader"


# What git inherits from the worker: an allowlist, not the worker's whole environment. The worker's environment holds
# the database URL, the signing secret, storage keys and the token key; git (and the helper programs it starts) has no
# use for any of it, and the access token of a private repository is also in git's environment for the whole clone.
_INHERITED_ENV = (
    "PATH", "HOME", "TMPDIR", "TZ", "LANG", "LANGUAGE", "LC_ALL", "LC_CTYPE",
    "SSL_CERT_FILE", "SSL_CERT_DIR", "CURL_CA_BUNDLE",                       # TLS trust, if the image sets them
    "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",                    # an egress proxy, if one is configured
    "http_proxy", "https_proxy", "all_proxy", "no_proxy",
)


def hardened_env(token: Optional[str] = None, provider: str = "github") -> dict[str, str]:
    env = {k: os.environ[k] for k in _INHERITED_ENV if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    env.update(_FIXED_ENV)
    config = list(GIT_CONFIG)
    if token:
        # The provider's access token (services.repo_providers) as HTTP basic credentials in ONE header, scoped to that
        # provider's host: git sends it there and nowhere else, and followRedirects=false stops a redirect carrying it.
        from services.repo_providers import get_provider
        config.append(get_provider(provider).auth_header(token))
    env["GIT_CONFIG_COUNT"] = str(len(config))
    for i, (key, value) in enumerate(config):
        env[f"GIT_CONFIG_KEY_{i}"] = key
        env[f"GIT_CONFIG_VALUE_{i}"] = value
    return env


class GitStopped(Exception):
    """A stop request (cancel / fence, from `should_stop`) ended a git command; its process group is gone."""

    def __init__(self, reason: str, elapsed: float):
        super().__init__(f"git stopped ({reason}) after {elapsed:.1f}s")
        self.reason = reason
        self.elapsed = elapsed


class GitTooLarge(Exception):
    """A watched directory grew past its ceiling while git ran; git's process group is gone.
    `kind` is "bytes" or "files"; `value` is what was seen when git was stopped (a lower bound on
    what the command would have written), `limit` the ceiling."""

    def __init__(self, kind: str, value: int, limit: int):
        super().__init__(f"git stopped: {kind} {value} passed the ceiling {limit}")
        self.kind = kind
        self.value = value
        self.limit = limit


@dataclass(frozen=True)
class DirLimit:
    """A ceiling on a directory that a git command writes into (the whole directory, `.git` included)."""
    path: str
    max_bytes: Optional[int] = None
    max_entries: Optional[int] = None


# How often run_git measures a watched directory (PVIZ_GIT_WATCH_SECONDS).
WATCH_SECONDS = float(os.getenv("PVIZ_GIT_WATCH_SECONDS", "1"))


def measure_dir(path: str, max_bytes: Optional[int] = None, max_entries: Optional[int] = None) -> tuple[int, int]:
    """(bytes on disk, entries) under `path`, symlinks not followed. Allocated bytes (st_blocks) where the
    platform reports them, so sparse and tiny files are counted as the disk sees them. Stops counting as soon
    as a ceiling is passed: the result is then a lower bound that is already over it."""
    total = entries = 0
    pending = [path]
    while pending:
        try:
            it = os.scandir(pending.pop())
        except OSError as _exc:                      # a directory git removed or has not made yet
            swallowed("services/git_safe:measure_dir", _exc)
            continue
        with it:
            for e in it:
                entries += 1
                try:
                    st = e.stat(follow_symlinks=False)
                    total += getattr(st, "st_blocks", 0) * 512 or st.st_size
                    if e.is_dir(follow_symlinks=False):
                        pending.append(e.path)
                except OSError as _exc:              # removed between listing and stat
                    swallowed("services/git_safe:measure_dir", _exc)
                if (max_bytes is not None and total > max_bytes) or (max_entries is not None and entries > max_entries):
                    return total, entries
    return total, entries


def _check_watch(watch: DirLimit) -> None:
    used, entries = measure_dir(watch.path, watch.max_bytes, watch.max_entries)
    if watch.max_bytes is not None and used > watch.max_bytes:
        raise GitTooLarge("bytes", used, watch.max_bytes)
    if watch.max_entries is not None and entries > watch.max_entries:
        raise GitTooLarge("files", entries, watch.max_entries)


# How often run_git asks `should_stop` (a database round trip in the worker) while git runs.
STOP_CHECK_SECONDS = float(os.getenv("PVIZ_GIT_STOP_CHECK_SECONDS", "2"))
POLL_SECONDS = 0.25


def _kill_group(proc: subprocess.Popen) -> None:
    """SIGKILL git's process group: git and the helpers it started (remote-https, index-pack, ...).
    Called only while the leader is unreaped, so its pid (the group id) cannot have been reused."""
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def run_git(args: Sequence[str], *, cwd: str | None = None, timeout: float,
            should_stop: Optional[Callable[[], Optional[str]]] = None,
            token: Optional[str] = None, watch: Optional[DirLimit] = None,
            provider: str = "github") -> subprocess.CompletedProcess:
    """git <args> with the hardened environment, in its own process group. `token` (an access token of
    `provider`, already validated) becomes a host-scoped Authorization header in git's
    environment only; it is never part of `args`.

    Raises CalledProcessError (git failed), TimeoutExpired (wall-clock bound) or GitStopped
    (`should_stop` returned a reason, asked every STOP_CHECK_SECONDS) or GitTooLarge (`watch`: the
    directory git writes into passed its ceiling, measured every WATCH_SECONDS). On a timeout, stop or
    ceiling the whole group is killed and reaped, so no git helper outlives the call."""
    cmd = ["git", *args]
    started = time.monotonic()
    deadline = started + timeout
    proc = subprocess.Popen(cmd, cwd=cwd, env=hardened_env(token, provider), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, start_new_session=True)
    next_check = started + STOP_CHECK_SECONDS
    next_watch = started + WATCH_SECONDS
    try:
        while True:
            now = time.monotonic()
            try:
                out, err = proc.communicate(timeout=max(0.0, min(POLL_SECONDS, deadline - now)))
                break
            except subprocess.TimeoutExpired as _exc:
                swallowed("services/git_safe:run_git", _exc)
                pass
            now = time.monotonic()
            if now >= deadline:
                _kill_group(proc)
                out, err = proc.communicate()
                raise subprocess.TimeoutExpired(cmd, timeout, output=out, stderr=err)
            if should_stop is not None and now >= next_check:
                next_check = now + STOP_CHECK_SECONDS
                reason = should_stop()
                if reason:
                    _kill_group(proc)
                    proc.communicate()
                    raise GitStopped(reason, time.monotonic() - started)
            if watch is not None and now >= next_watch:
                try:
                    _check_watch(watch)
                except GitTooLarge:
                    _kill_group(proc)
                    proc.communicate()
                    raise
                next_watch = time.monotonic() + WATCH_SECONDS
    except BaseException:
        if proc.returncode is None:                 # an unexpected error while git still runs
            _kill_group(proc)
            proc.communicate()
        raise
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, cmd, output=out, stderr=err)
    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)


def stderr_text(exc: BaseException) -> str:
    err = getattr(exc, "stderr", None)
    if isinstance(err, bytes):
        return err.decode("utf-8", "replace")
    return err or str(exc)


@dataclass(frozen=True)
class TreeTotals:
    """What a commit would write into a working tree, read from git's object database."""
    bytes: int
    files: int


def tree_totals(repo_dir: str, ref: str = "HEAD", *, timeout: float,
                should_stop: Optional[Callable[[], Optional[str]]] = None) -> TreeTotals:
    """Total size and number of the files of `ref`'s tree (submodule entries excluded), exactly as a checkout
    would write them, without writing anything. `git ls-tree -r -l -z` is read as a stream, so a tree of
    millions of entries is counted in constant memory. Bounded like run_git (timeout, `should_stop`)."""
    cmd = ["git", "-C", repo_dir, "ls-tree", "-r", "-l", "-z", ref]
    started = time.monotonic()
    deadline = started + timeout
    next_check = started + STOP_CHECK_SECONDS
    proc = subprocess.Popen(cmd, env=hardened_env(), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, start_new_session=True)
    total = files = 0
    rest = b""
    try:
        fd = proc.stdout.fileno()
        while True:
            now = time.monotonic()
            if now >= deadline:
                _kill_group(proc)
                proc.wait()
                raise subprocess.TimeoutExpired(cmd, timeout)
            if should_stop is not None and now >= next_check:
                next_check = now + STOP_CHECK_SECONDS
                reason = should_stop()
                if reason:
                    _kill_group(proc)
                    proc.wait()
                    raise GitStopped(reason, time.monotonic() - started)
            ready, _, _ = select.select([fd], [], [], POLL_SECONDS)
            if not ready:
                continue
            chunk = os.read(fd, 1 << 16)
            if not chunk:
                break
            *records, rest = (rest + chunk).split(b"\0")
            for rec in records:
                meta = rec.split(b"\t", 1)[0].split()       # "<mode> <type> <sha> <size>"
                if len(meta) == 4 and meta[1] == b"blob":
                    files += 1
                    total += int(meta[3])
        proc.wait()
    except BaseException:
        if proc.poll() is None:
            _kill_group(proc)
            proc.wait()
        raise
    finally:
        proc.stdout.close()
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, cmd)
    return TreeTotals(total, files)
