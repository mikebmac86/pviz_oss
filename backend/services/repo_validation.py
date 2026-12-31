# SPDX-License-Identifier: AGPL-3.0-only
# backend/services/repo_validation.py
"""
The one validation boundary for user-supplied repository input (AP-A02-02, AP-A02-03).

Every path that can reach git (POST /jobs/github, the analysis worker, the clone helper)
validates here. URLs are never passed through: the
clone URL is rebuilt from validated components (https://github.com/<owner>/<name>).

  normalize_github_repo(repo)        "owner/repo" or a github.com URL (optionally
                                     /tree/<ref>/... or /commit/<sha>) -> (url, ref)
  canonical_github_url(url)          service form: canonical URL, or RepoInputError
  validate_git_ref(ref)              branch / tag / commit names git may receive
  validate_repo_request(repo, branch)  the submission: (canonical url, ref or None)
  validate_github_token(token)       a GitHub personal access token's shape, or RepoInputError

Public repositories need nothing else. A private repository needs a GitHub access token with
read access: it is validated here (shape only; its message never contains the value), held by
services.job_secrets (encrypted, short-lived, never in the database, the queue, a URL or a log)
and used only by services.git_safe as a host-scoped header. No subpath is accepted anywhere
(P2c, D-03).
"""

from __future__ import annotations

from urllib.parse import urlparse
import ipaddress
import re



class RepoInputError(ValueError):
    """Unsafe or unsupported repository input (URL or ref)."""


ALLOWED_REPO_HOSTS = {
    "github.com",
    "www.github.com",
}
CANONICAL_HOST = "github.com"

# GitHub account names: alphanumerics and single hyphens, max 39. Repository names:
# alphanumerics, '.', '_', '-', max 100; "." and ".." are not names.
_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
# Refs: a conservative subset of git check-ref-format; never starts with '-' (option injection).
_REF_RE = re.compile(r"^[A-Za-z0-9._/-]{1,200}$")
_COMMIT_RE = re.compile(r"^[0-9a-fA-F]{7,40}$")
_UNSAFE_CHARS_RE = re.compile(r"[\x00-\x20\x7f\\]")
# GitHub access tokens: classic and OAuth/app tokens (ghp_, gho_, ghu_, ghs_, ghr_ + 36 alphanumerics;
# GitHub reserves room to grow) and fine-grained personal access tokens (github_pat_ + 22 chars,
# '_', 59 chars). At most 255 characters in all; no other characters are possible.
_TOKEN_RE = re.compile(r"^(?:gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_[A-Za-z0-9_]{22,244})$")


def _is_ip_address(hostname: str) -> bool:
    try:
        ipaddress.ip_address(hostname)
        return True
    except ValueError:
        return False


def _is_private_ip(hostname: str) -> bool:
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        return False

    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_multicast
    )


# ---------------------------------------------------------------------------
# Repository URL
# ---------------------------------------------------------------------------

def normalize_github_repo(repo: str) -> tuple[str, str | None]:
    """
    Turn "owner/repo" or a full URL into (url, ref extracted from /tree/<ref> or /commit/<sha>).

    Shared by /jobs/github and /estimate/github. The result is not yet validated:
    callers pass the URL to canonical_github_url and the ref to validate_git_ref.
    """
    repo = (repo or "").strip()
    extracted_ref = None

    if "/tree/" in repo:
        parts = repo.split("/tree/", 1)
        repo = parts[0]
        extracted_ref = parts[1].split("/")[0] if parts[1] else None
    elif "/commit/" in repo:
        parts = repo.split("/commit/", 1)
        repo = parts[0]
        extracted_ref = parts[1].split("/")[0] if parts[1] else None

    if "://" in repo:
        normalized_url = repo.rstrip("/")
    elif "/" not in repo:
        raise ValueError("GitHub repo must be in 'owner/repo' format or a full URL")
    else:
        owner, name = repo.split("/", 1)
        normalized_url = f"https://github.com/{owner}/{name}"

    return normalized_url, extracted_ref


def canonical_github_url(raw_url: str) -> str:
    """
    Validate a repository URL and return https://github.com/<owner>/<name>, rebuilt from
    validated components. Raises RepoInputError with a user-facing message.

    Rules: HTTPS only; host github.com (or www.github.com), compared exactly (no IDN,
    punycode, trailing dot or IP); no credentials; no port; no whitespace, control
    characters or backslashes; owner and name restricted to GitHub's character sets.
    Query, fragment and any path after /owner/name are dropped.
    """
    if not raw_url or not raw_url.strip():
        raise RepoInputError("Repository URL is required.")
    raw_url = raw_url.strip()
    if _UNSAFE_CHARS_RE.search(raw_url):
        raise RepoInputError("Repository URL contains unsupported characters.")

    parsed = urlparse(raw_url)

    # Enforce HTTPS
    if parsed.scheme.lower() != "https":
        raise RepoInputError("Repository URL must use HTTPS.")

    if "@" in parsed.netloc:
        raise RepoInputError("Repository URL must not contain credentials.")

    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise RepoInputError("Repository URL must include a hostname.")

    host_part = parsed.netloc.rsplit("]", 1)[-1] if parsed.netloc.startswith("[") else parsed.netloc
    if ":" in host_part:
        raise RepoInputError("Repository URL must not specify a port.")

    # Block obvious local/SSRF-style hosts
    if hostname in {"localhost", "127.0.0.1", "::1"}:
        raise RepoInputError("Localhost repositories are not allowed.")

    # Block literal IPs that are private / internal
    if _is_ip_address(hostname) and _is_private_ip(hostname):
        raise RepoInputError("Private or internal network repositories are not allowed.")

    # Allowlist GitHub only
    if hostname not in ALLOWED_REPO_HOSTS:
        raise RepoInputError("Only GitHub HTTPS repositories are supported at this time.")

    # Path must be /owner/repo or /owner/repo.git
    parts = [p for p in (parsed.path or "").split("/") if p]
    if len(parts) < 2:
        raise RepoInputError("Repository URL must be of the form https://github.com/owner/repo.")

    owner, name = parts[0], parts[1]
    if name.endswith(".git"):
        name = name[:-4]
    if not _OWNER_RE.match(owner) or not _NAME_RE.match(name) or name in {".", ".."}:
        raise RepoInputError("Repository owner or name contains unsupported characters.")

    return f"https://{CANONICAL_HOST}/{owner}/{name}"


def github_repo_path(canonical_url: str) -> str:
    """'owner/name' of a URL already returned by canonical_github_url."""
    return canonical_url.removeprefix(f"https://{CANONICAL_HOST}/")


# ---------------------------------------------------------------------------
# Refs and the submission
# ---------------------------------------------------------------------------

def validate_git_ref(ref: str) -> str:
    """A branch, tag or commit that is safe to hand to git as a single argument."""
    ref = (ref or "").strip()
    if (
        not _REF_RE.match(ref)
        or ref.startswith(("-", "/", "."))
        or ref.endswith(("/", ".", ".lock"))
        or ".." in ref
        or "//" in ref
        or "/." in ref
    ):
        raise RepoInputError("Invalid branch, tag or commit reference.")
    return ref


def is_commit_sha(ref: str | None) -> bool:
    return bool(ref) and bool(_COMMIT_RE.match(ref))


def validate_github_token(token: str) -> str:
    """A GitHub personal access token in a recognised shape, safe to hold and to send as a header
    value. The error never contains the submitted value (it is a credential)."""
    token = (token or "").strip()
    if not _TOKEN_RE.match(token):
        raise RepoInputError("The GitHub access token is not in a recognised format. Use a fine-grained or "
                             "classic personal access token with read access to the repository.")
    return token


def validate_repo_request(repo: str, branch: str | None) -> tuple[str, str | None]:
    """Validate a submission before anything reaches git: (canonical url, ref or None).
    Raises RepoInputError."""
    normalized, extracted_ref = normalize_github_repo(repo)
    url = canonical_github_url(normalized)
    ref = (branch or "").strip() or extracted_ref
    if ref:
        ref = validate_git_ref(ref)
    return url, (ref or None)
