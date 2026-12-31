# SPDX-License-Identifier: AGPL-3.0-only
# services/repo_providers.py
"""
Where a repository can come from: one record per hosting service.

A provider is its exact host, the shape of a repository's path on that host, how a pasted page URL names a branch or
commit, and how an access token for a private repository is recognised and sent to git. Everything that reaches git
(POST /jobs/repo, POST /jobs/github, the analysis worker, the clone helper) goes through this table, so a new source is
one more record and one more set of tests, never a new code path.

Rules that hold for every provider (the same as the GitHub-only rules they replace):
  - HTTPS only; the host is compared exactly against the provider's host (no IDN, punycode, trailing dot, IP, port or
    credentials in the URL), and the clone URL is rebuilt from validated path segments;
  - the access token never enters a URL, an argument or a file: services.git_safe sends it as one header, scoped to the
    provider's host, and http.followRedirects=false means a redirect cannot carry it anywhere else;
  - a token that does not have the provider's shape is refused before it is stored, and the error never contains it.

GitHub's own legacy entry points (services.repo_validation.canonical_github_url and friends) are unchanged: they remain
the GitHub-only contract of POST /jobs/github.
"""
from __future__ import annotations

import base64
import re
from dataclasses import dataclass
from typing import Callable, Optional
from urllib.parse import urlparse

from services.repo_validation import (
    RepoInputError,
    _UNSAFE_CHARS_RE,
    _is_ip_address,
    _is_private_ip,
    validate_git_ref,
)

MAX_URL_CHARS = 300                       # jobs.repo_url (migration 0006 keeps the limit the old check had)
UNSUPPORTED_HOST = "Only GitHub, GitLab.com and Bitbucket Cloud HTTPS repositories are supported at this time."


@dataclass(frozen=True)
class Provider:
    key: str                              # stored in jobs.provider
    label: str                            # shown to people
    host: str                             # the one host a repository URL may have
    extra_hosts: tuple[str, ...]          # other spellings of it that are accepted and rewritten to `host`
    min_segments: int                     # path segments of a repository: owner/name, or group/.../name
    max_segments: int
    group_re: re.Pattern                  # every path segment but the last: an owner, workspace or group
    segment_re: re.Pattern                # the last one: the repository's name
    ref_markers: tuple[str, ...]          # in a pasted page URL, what precedes the branch / tag / commit
    path_stop: Optional[str]              # GitLab: everything from "/-/" on is a page, not part of the repository
    token_re: re.Pattern
    token_hint: str
    auth_username: Callable[[str], str]   # the user name sent with the token (HTTP basic)
    not_found_hint: str
    clone_suffix: str = ""                # what git needs after the canonical URL (GitLab answers the bare URL with a 301)

    def clone_url(self, canonical: str) -> str:
        """The URL git is given for a canonical repository URL (the canonical form is what is stored and shown)."""
        return canonical + self.clone_suffix

    @property
    def hosts(self) -> frozenset[str]:
        return frozenset({self.host, *self.extra_hosts})

    @property
    def auth_config_key(self) -> str:
        """git config key of the one header that carries the token: scoped to this provider's host."""
        return f"http.https://{self.host}/.extraheader"

    def auth_header(self, token: str) -> tuple[str, str]:
        credential = base64.b64encode(f"{self.auth_username(token)}:{token}".encode("ascii")).decode("ascii")
        return self.auth_config_key, f"AUTHORIZATION: basic {credential}"


# GitHub: account names are alphanumerics and single hyphens (max 39), repositories alphanumerics, '.', '_', '-' (max 100).
_GITHUB_OWNER = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
_GITHUB_NAME = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
# GitLab: groups, subgroups and projects are letters, digits, '_', '.', '-'; never starting with '-' or '.', never
# ending in .git or .atom (max 255 each). Nested up to 20 groups deep.
_GITLAB_SEGMENT = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,254}$")
# Bitbucket Cloud: workspace and repository slugs.
_BITBUCKET_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")

# GitHub access tokens: classic and OAuth/app tokens (ghp_, gho_, ghu_, ghs_, ghr_ + 36 alphanumerics, room to grow) and
# fine-grained personal access tokens (github_pat_ + 22..244 chars).
_GITHUB_TOKEN = re.compile(r"^(?:gh[pousr]_[A-Za-z0-9]{36,251}|github_pat_[A-Za-z0-9_]{22,244})$")
# GitLab personal, project and group access tokens start glpat- (GitLab's documented token prefix). Anything after it
# is header-safe characters only; GitLab itself rejects a token that is not real.
_GITLAB_TOKEN = re.compile(r"^glpat-[A-Za-z0-9._-]{16,300}$")
# Atlassian tokens for Bitbucket Cloud (app passwords stopped working on 2026-06-09): API tokens start ATATT, repository /
# project / workspace access tokens start ATCTT. UNVERIFIED against a live Bitbucket: see the notes in the tests.
_BITBUCKET_TOKEN = re.compile(r"^(?:ATATT|ATCTT)[A-Za-z0-9_=.-]{20,500}$")


def _bitbucket_username(token: str) -> str:
    # Repository access tokens use the fixed user name x-token-auth; API tokens x-bitbucket-api-token-auth
    # (as reported by Atlassian's community answers; not confirmed by an official page).
    return "x-token-auth" if token.startswith("ATCTT") else "x-bitbucket-api-token-auth"


GITHUB = Provider(
    key="github", label="GitHub", host="github.com", extra_hosts=("www.github.com",),
    min_segments=2, max_segments=2, group_re=_GITHUB_OWNER, segment_re=_GITHUB_NAME, ref_markers=("/tree/", "/commit/"), path_stop=None,
    token_re=_GITHUB_TOKEN,
    token_hint="Use a fine-grained or classic personal access token with read access to the repository.",
    auth_username=lambda t: "x-access-token",
    not_found_hint="add a GitHub access token to analyze a private repository",
)
GITLAB = Provider(
    key="gitlab", label="GitLab", host="gitlab.com", extra_hosts=(),
    min_segments=2, max_segments=20, group_re=_GITLAB_SEGMENT, segment_re=_GITLAB_SEGMENT, ref_markers=("/-/tree/", "/-/commit/"), path_stop="/-/",
    token_re=_GITLAB_TOKEN,
    token_hint="Use a personal, project or group access token (glpat-...) with the read_repository scope.",
    auth_username=lambda t: "oauth2",
    not_found_hint="add a GitLab access token to analyze a private repository",
    clone_suffix=".git",
)
BITBUCKET = Provider(
    key="bitbucket", label="Bitbucket", host="bitbucket.org", extra_hosts=(),
    min_segments=2, max_segments=2, group_re=_BITBUCKET_SEGMENT, segment_re=_BITBUCKET_SEGMENT, ref_markers=("/src/", "/commits/"), path_stop=None,
    token_re=_BITBUCKET_TOKEN,
    token_hint="Use a Bitbucket API token or a repository access token with read access to the repository.",
    auth_username=_bitbucket_username,
    not_found_hint="add a Bitbucket access token to analyze a private repository",
)

PROVIDERS: dict[str, Provider] = {p.key: p for p in (GITHUB, GITLAB, BITBUCKET)}
PROVIDER_KEYS = tuple(PROVIDERS)
_BY_HOST: dict[str, Provider] = {h: p for p in PROVIDERS.values() for h in p.hosts}


def get_provider(key: str) -> Provider:
    try:
        return PROVIDERS[key]
    except KeyError:
        raise RepoInputError(f"Unknown repository provider {key!r}.") from None


def provider_for_host(hostname: str) -> Optional[Provider]:
    return _BY_HOST.get((hostname or "").lower())


def _page_ref(provider: Provider, raw: str) -> tuple[str, Optional[str]]:
    """Cut a pasted page URL at its branch/commit marker: (repository part, ref or None)."""
    for marker in provider.ref_markers:
        start = 0
        while (at := raw.find(marker, start)) != -1:
            head, tail = raw[:at], raw[at + len(marker):]
            # only after the repository's own segments (a repository may itself be named "src" or "tree")
            if len([x for x in head.split("/") if x]) >= provider.min_segments:
                return head, (tail.split("/")[0] or None)
            start = at + 1
    return raw, None


def parse_repo(repo: str, provider_hint: Optional[str] = None) -> tuple[Provider, str, Optional[str]]:
    """
    A submitted repository as (provider, canonical URL, ref found in a pasted page URL or None).

    `repo` is a full https URL on any supported host, or "owner/name" (GitLab: "group/.../name") on the hinted provider
    (GitHub when there is no hint). A hint that disagrees with a URL's host is refused. The result is rebuilt from
    validated segments; the ref is validated by the caller (validate_git_ref). Raises RepoInputError (user-facing text).
    """
    raw = (repo or "").strip()
    if not raw:
        raise RepoInputError("Repository URL is required.")
    if _UNSAFE_CHARS_RE.search(raw):
        raise RepoInputError("Repository URL contains unsupported characters.")

    if "://" in raw:
        parsed = urlparse(raw)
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
        if hostname in {"localhost", "127.0.0.1", "::1"}:
            raise RepoInputError("Localhost repositories are not allowed.")
        if _is_ip_address(hostname) and _is_private_ip(hostname):
            raise RepoInputError("Private or internal network repositories are not allowed.")
        provider = provider_for_host(hostname)
        if provider is None:
            raise RepoInputError(UNSUPPORTED_HOST)
        if provider_hint and provider_hint != provider.key:
            raise RepoInputError(f"That address is on {provider.label}, not {get_provider(provider_hint).label}.")
        path = parsed.path or ""
    else:
        provider = get_provider(provider_hint or "github")
        path = "/" + raw.lstrip("/")

    path, ref = _page_ref(provider, path)
    if provider.path_stop and provider.path_stop in path + "/":
        path = (path + "/").split(provider.path_stop, 1)[0]
    segments = [s for s in path.split("/") if s]
    if len(segments) < provider.min_segments:
        shape = "owner/name" if provider.max_segments == 2 else "group/name"
        raise RepoInputError(f"Repository must be of the form https://{provider.host}/{shape}.")
    if provider.max_segments > provider.min_segments:
        # GitLab: the whole path is the repository's group chain, so a path that is too deep is refused, never cut
        # short (a shorter path would name a different repository).
        if len(segments) > provider.max_segments:
            raise RepoInputError("Repository path has too many levels.")
    else:
        segments = segments[: provider.max_segments]      # GitHub, Bitbucket: anything after owner/name is a page
    if segments[-1].endswith(".git"):
        segments[-1] = segments[-1][:-4]
    for i, seg in enumerate(segments):
        rule = provider.segment_re if i == len(segments) - 1 else provider.group_re
        if not rule.match(seg) or seg in {".", ".."} or seg.endswith((".git", ".atom")):
            raise RepoInputError("Repository owner or name contains unsupported characters.")
    url = f"https://{provider.host}/{'/'.join(segments)}"
    if len(url) > MAX_URL_CHARS:
        raise RepoInputError("Repository URL is too long.")
    return provider, url, ref


def canonical_repo(repo_url: str) -> tuple[Provider, str]:
    """Re-validate a stored or submitted full repository URL (the worker boundary): (provider, canonical URL)."""
    provider, url, _ = parse_repo(repo_url)
    return provider, url


def validate_repo_submission(repo: str, branch: Optional[str], provider_hint: Optional[str] = None
                             ) -> tuple[Provider, str, Optional[str]]:
    """Validate a submission before anything reaches git: (provider, canonical url, ref or None)."""
    provider, url, extracted = parse_repo(repo, provider_hint)
    ref = (branch or "").strip() or extracted
    if ref:
        ref = validate_git_ref(ref)
    return provider, url, (ref or None)


def validate_token(provider: Provider, token: str) -> str:
    """An access token in `provider`'s recognised shape, safe to hold and to send as a header value. The error never
    contains the submitted value (it is a credential)."""
    token = (token or "").strip()
    if not provider.token_re.match(token):
        raise RepoInputError(f"The {provider.label} access token is not in a recognised format. {provider.token_hint}")
    return token
