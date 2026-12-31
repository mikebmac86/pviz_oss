# SPDX-License-Identifier: AGPL-3.0-only
# services/repo_clone.py
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Callable, Optional

from services.git_safe import DirLimit, GitStopped, GitTooLarge, run_git, stderr_text, tree_totals
from services.redaction import redact
from services.repo_providers import Provider, canonical_repo, validate_token
from services.repo_validation import RepoInputError, validate_git_ref

# Wall-clock bound of each git network operation in the worker (PVIZ_CLONE_TIMEOUT_SECONDS).
CLONE_TIMEOUT_SECONDS = int(os.getenv("PVIZ_CLONE_TIMEOUT_SECONDS", "180"))

# The bounded clone. While git downloads and checks out, the clone directory (`.git` included) may grow to
# WATCH_BYTES_FACTOR x the repository size limit (the compressed pack plus a checkout at the limit) plus a little
# slack for git's own bookkeeping, and to WATCH_ENTRIES_FACTOR x the file limit in entries. Past either, git's
# process group is killed and the partial clone removed. The checkout itself is only written after the tree's exact
# size is read from the object database and found within the limit (so a small, highly compressible pack cannot
# expand into a huge working tree).
WATCH_BYTES_FACTOR = 2
WATCH_SLACK_BYTES = 16 * 1024 * 1024
WATCH_ENTRIES_FACTOR = 20


class CloneStopped(Exception):
    """A stop request (cancel / fence) ended the clone; git's processes and the partial clone are gone."""

    def __init__(self, reason: str, elapsed: float):
        super().__init__(f"clone stopped ({reason}) after {elapsed:.1f}s")
        self.reason = reason
        self.elapsed = elapsed


class RepoTooLarge(Exception):
    """The repository is over a size limit, found before or while it was written to disk; the partial clone is gone.
    `kind` is "bytes" or "files". `exact` is True when `value` is the repository's real size (read from its tree),
    False when git was stopped part-way and `value` is only what had been written by then (a lower bound)."""

    def __init__(self, kind: str, value: int, limit: int, exact: bool):
        super().__init__(f"repository too large: {kind} {value} over {limit} (exact={exact})")
        self.kind = kind
        self.value = value
        self.limit = limit
        self.exact = exact


def _is_commit_hash(ref: str) -> bool:
    if not ref or not isinstance(ref, str):
        return False
    ref = ref.strip()
    if len(ref) < 12 or len(ref) > 40:
        return False
    return all(c in "0123456789abcdefABCDEF" for c in ref)


def _validated_inputs(repo_url: str, branch: Optional[str]) -> tuple[Provider, str, Optional[str]]:
    """
    Worker-side re-validation (defence in depth): the same rules as the API, applied
    to whatever reaches a clone helper. Returns (provider, canonical url, validated ref or None).
    """
    try:
        provider, url = canonical_repo(repo_url)
        ref = validate_git_ref(branch) if (branch or "").strip() else None
    except RepoInputError as e:
        raise RuntimeError(f"Refusing to clone: {e}") from None
    return provider, url, ref


def _validated_token(provider: Provider, token: Optional[str]) -> Optional[str]:
    """The access token for a private repository, re-validated at the worker boundary (or None).
    The message never contains the value."""
    if not token:
        return None
    try:
        return validate_token(provider, token)
    except RepoInputError as e:
        raise RuntimeError(f"Refusing to clone: {e}") from None


def _auth(provider: Provider, token: Optional[str]) -> dict:
    """run_git keywords for a clone that carries a token (a public clone carries none)."""
    return {"token": token, "provider": provider.key} if token else {"token": None}


def _not_accessible(provider: Provider, token: Optional[str]) -> str:
    """The host answers 404 / 401 for a private repository the caller cannot read, so one message
    covers 'does not exist' and 'not readable'. Contains "not found" (classified REPO_NOT_FOUND)."""
    if token:
        return "Repository not found, or the access token does not have read access to it."
    return f"Repository not found, or it is private ({provider.not_found_hint})."


def resolve_default_branch(repo_url: str, *, should_stop=None, token: Optional[str] = None) -> str:
    """
    Ask the remote what HEAD points to, and parse the default branch.

    Args:
        repo_url: Repository URL (validated here: a supported provider's canonical form only)
        token: access token of a private repository (that provider's shape) (validated here; sent only as a host-scoped header)

    Returns:
        Default branch name (e.g., "main", "master")

    Raises:
        RuntimeError: If the input is refused or the branch cannot be resolved
        GitStopped: `should_stop` returned a reason
    """
    provider, repo_url, _ = _validated_inputs(repo_url, None)
    token = _validated_token(provider, token)

    try:
        # ls-remote to find default branch without cloning
        output = run_git(["ls-remote", "--symref", "--", provider.clone_url(repo_url), "HEAD"], timeout=60,
                         should_stop=should_stop, **_auth(provider, token)).stdout.decode(
            "utf-8", "replace"
        )

        # Parse output: "ref: refs/heads/main	HEAD"
        for line in output.split('\n'):
            if line.startswith('ref:') and 'refs/heads/' in line:
                branch = line.split('refs/heads/')[1].split('\t')[0].strip()
                return branch

        # Fallback if we can't parse
        raise RuntimeError(
            f"Could not parse default branch from git ls-remote output for '{repo_url}'"
        )

    except subprocess.TimeoutExpired as e:
        raise RuntimeError(f"Timed out resolving the default branch for repo '{repo_url}'") from e

    except subprocess.CalledProcessError as e:
        error_str = stderr_text(e).lower()

        if ('authentication failed' in error_str or 'could not read username' in error_str
                or 'not found' in error_str or 'repository not found' in error_str):
            raise RuntimeError(_not_accessible(provider, token)) from None
        else:
            raise RuntimeError(
                f"Failed to resolve default branch for repo '{repo_url}': {redact(stderr_text(e))}"
            ) from None


def clone_repo_to_temp(repo_url: str, branch: Optional[str] = None, *,
                       timeout: int = CLONE_TIMEOUT_SECONDS,
                       should_stop: Optional[Callable[[], Optional[str]]] = None,
                       on_temp_dir: Optional[Callable[[str], None]] = None,
                       token: Optional[str] = None,
                       max_bytes: Optional[int] = None,
                       max_files: Optional[int] = None) -> str:
    """
    Shallow clone a repository into a temporary directory.
    If branch is None/blank, clones the remote default branch.

    Accepts a branch name, tag OR commit hash. The URL, ref and token are re-validated
    here (the worker boundary) and git runs with services.git_safe's hardened environment.
    `token` (private repositories) reaches git only as a host-scoped header, never in a URL or argument.

    Returns:
        Path to temporary directory containing cloned repository

    `should_stop` (the worker's cancel / fence check) is asked every few seconds while git runs;
    a reason stops git's whole process group and removes the partial clone. `on_temp_dir` is told
    the clone directory before git starts (the worker records it for clean-up if it dies).

    `max_bytes` / `max_files` (the account's repository limits) make the clone bounded: see WATCH_BYTES_FACTOR.
    The checkout is a separate step after a `--no-checkout` download, and happens only if the tree's exact size
    and file count are within the limits.

    Raises:
        RuntimeError: If the input is refused or the clone fails (with user-friendly error messages)
        CloneStopped: `should_stop` returned a reason
        RepoTooLarge: the repository is over `max_bytes` or the file ceiling (see its `exact`)
    """
    provider, repo_url, branch = _validated_inputs(repo_url, branch)
    token = _validated_token(provider, token)

    # Create temp directory
    temp_dir = tempfile.mkdtemp(prefix="pviz-repo-")
    if on_temp_dir is not None:
        on_temp_dir(temp_dir)

    # Check if branch is actually a commit hash
    is_commit = _is_commit_hash(branch) if branch else False

    # Resolve default branch if not specified and not a commit
    resolved_branch: Optional[str] = None
    if branch is None:
        try:
            resolved_branch = resolve_default_branch(repo_url, should_stop=should_stop, token=token)
        except GitStopped as s:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise CloneStopped(s.reason, s.elapsed) from None
        except Exception:
            # Fall back to None - let git figure it out
            resolved_branch = None

    if resolved_branch is not None:
        try:
            resolved_branch = validate_git_ref(resolved_branch)
        except RepoInputError:
            # An unusual remote branch name: clone the remote HEAD without --branch.
            resolved_branch = None
    chosen_branch = branch or resolved_branch

    clone_url = provider.clone_url(repo_url)

    # The ceiling on what git may write into temp_dir while it runs (None: unbounded, as before).
    watch = None
    if max_bytes is not None or max_files is not None:
        watch = DirLimit(
            temp_dir,
            max_bytes=None if max_bytes is None else max_bytes * WATCH_BYTES_FACTOR + WATCH_SLACK_BYTES,
            max_entries=None if max_files is None else max_files * WATCH_ENTRIES_FACTOR,
        )

    def git(args, *, with_token=True, watched=True):
        kw = {"timeout": timeout, "should_stop": should_stop}
        if with_token:
            kw.update(_auth(provider, token))
        if watch is not None and watched:
            kw["watch"] = watch
        return run_git(args, **kw)

    def empty_repository() -> RuntimeError:
        return RuntimeError("Refusing to clone: the repository is empty (it has no commits yet), so there is nothing to analyze.")

    def within_limits(ref: str) -> None:
        """The exact size of what `ref` would check out, read without writing any file."""
        if watch is None:
            return
        try:
            totals = tree_totals(temp_dir, ref, timeout=timeout, should_stop=should_stop)
        except subprocess.CalledProcessError:
            # An empty repository has no HEAD to read: say so, instead of the generic "clone failed" (which is retried)
            try:
                git(["-C", temp_dir, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], with_token=False, watched=False)
            except subprocess.CalledProcessError:
                raise empty_repository() from None
            raise
        if max_bytes is not None and totals.bytes > max_bytes:
            raise RepoTooLarge("bytes", totals.bytes, max_bytes, True)
        if watch.max_entries is not None and totals.files > watch.max_entries:
            raise RepoTooLarge("files", totals.files, watch.max_entries, True)

    try:
        if is_commit:
            sha = chosen_branch  # commit hash

            # An empty repository that fetches only this commit, with its file contents (no clone of the default
            # branch first): the tree's sizes are then read from objects that are all here. (A blobless clone
            # followed by a fetch of a commit it already had, such as the default branch's tip, would leave the file
            # contents on the server, and reading each size would fetch them one at a time.)
            git(["init", "-q", temp_dir], with_token=False)
            git(["-C", temp_dir, "remote", "add", "--", "origin", clone_url], with_token=False)

            # Fetch that SHA directly (no depth guessing).
            try:
                git(["-C", temp_dir, "fetch", "--depth", "1", "--no-tags", "--", "origin", sha])
            except subprocess.CalledProcessError as e:
                # Fallback: sometimes you need to fetch tags (if user pasted a tag-SHA relationship)
                try:
                    git(["-C", temp_dir, "fetch", "--tags", "--depth", "1", "--", "origin"])
                    git(["-C", temp_dir, "fetch", "--depth", "1", "--no-tags", "--", "origin", sha])
                except subprocess.CalledProcessError:
                    raise RuntimeError(
                        f"Commit '{sha}' could not be fetched from the remote. "
                        f"It may be unreachable (force-pushed/deleted branch) or blocked by the server. "
                        f"Try a tag/branch instead."
                    ) from e

            # Now checkout the commit, once its exact size is known to be within the limits
            within_limits(sha)
            try:
                git(["-C", temp_dir, "checkout", "--detach", sha], with_token=False)
            except subprocess.CalledProcessError as e:
                raise RuntimeError(f"Failed to checkout commit '{sha}': {stderr_text(e)}") from None

        else:
            # BRANCH OR TAG: a shallow, single-branch download without a checkout, then the checkout
            args = ["clone", "--depth", "1", "--single-branch", "--no-checkout"]
            if chosen_branch:
                args += ["--branch", chosen_branch]
            git([*args, "--", clone_url, temp_dir])
            within_limits("HEAD")
            try:
                git(["-C", temp_dir, "reset", "--hard", "-q", "HEAD"], with_token=False)
            except subprocess.CalledProcessError as e:
                if "unknown revision" in stderr_text(e) or "ambiguous argument" in stderr_text(e):
                    raise empty_repository() from None
                raise

        return temp_dir

    except GitStopped as s:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise CloneStopped(s.reason, s.elapsed) from None
    except GitTooLarge as g:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise RepoTooLarge(g.kind, g.value, g.limit, False) from None
    except RepoTooLarge:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired, RuntimeError) as e:
        # Clean up failed clone
        shutil.rmtree(temp_dir, ignore_errors=True)

        if isinstance(e, RuntimeError):
            raise

        if isinstance(e, subprocess.TimeoutExpired):
            raise RuntimeError(
                "Clone timeout - repository may be too large or network is slow"
            ) from None

        # Parse error for user-friendly messages
        error_str = stderr_text(e).lower()
        branch_info = f" at ref '{chosen_branch}'" if chosen_branch else ""

        if 'authentication failed' in error_str or 'could not read username' in error_str:
            raise RuntimeError(_not_accessible(provider, token)) from None
        elif 'remote branch' in error_str and 'not found' in error_str:
            raise RuntimeError(
                f"Branch or tag '{chosen_branch}' not found in repository. "
                f"Check that it exists and try again."
            ) from None
        elif 'not found' in error_str or 'repository not found' in error_str:
            if is_commit:
                raise RuntimeError(
                    f"Repository not found or commit '{chosen_branch}' does not exist."
                    + ("" if token else f" If the repository is private, add a {provider.label} access token.")
                ) from None
            else:
                raise RuntimeError(
                    f"Repository or branch '{chosen_branch}' not found or not accessible."
                    + ("" if token else f" If the repository is private, add a {provider.label} access token.")
                ) from None
        else:
            raise RuntimeError(
                f"Git clone failed for repo '{repo_url}'{branch_info}: {redact(stderr_text(e))}"
            ) from None
