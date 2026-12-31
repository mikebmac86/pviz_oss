# SPDX-License-Identifier: AGPL-3.0-only
"""Repositories from GitHub, GitLab.com and Bitbucket Cloud (services/repo_providers.py, POST /jobs/repo).

One registry decides, for each provider, which host is allowed, what a repository's path looks like, how a pasted page URL
names a branch, and what a private repository's token looks like and how it is sent. These tests pin the rules for every
provider, that GitHub behaves exactly as before, and that the token only ever travels as a header scoped to its own host.

LOCAL TESTS ONLY: nothing here talks to GitLab or Bitbucket. In particular the Bitbucket token handling (Atlassian token
prefixes, the fixed user names x-token-auth / x-bitbucket-api-token-auth) follows community reports, not an official page,
and has not been tried with a real token."""
from __future__ import annotations

import base64
import shutil

import pytest

from helpers import FAKE_GITHUB_PAT, job_payload, valkey_contains

pytestmark = pytest.mark.current

GL_TOKEN = "glpat-" + "Abc123_def-456GHI789jk"
BB_API_TOKEN = "ATATT3xFfGF0" + "x" * 40
BB_REPO_TOKEN = "ATCTT3xFfGN0" + "y" * 40


def parse(repo, hint=None):
    from services.repo_providers import parse_repo
    p, url, ref = parse_repo(repo, hint)
    return p.key, url, ref


def refused(repo, hint=None):
    from services.repo_validation import RepoInputError
    with pytest.raises(RepoInputError) as e:
        parse(repo, hint)
    return str(e.value)


# ------------------------------------------------------------------------------------------------- addresses

@pytest.mark.parametrize("raw,want", [
    # GitHub: as before
    ("https://github.com/octo-org/hello-world", ("github", "https://github.com/octo-org/hello-world", None)),
    ("https://www.github.com/octo-org/hello-world.git?x=1#y", ("github", "https://github.com/octo-org/hello-world", None)),
    ("https://github.com/octo-org/hello-world/tree/v1.2.3/src", ("github", "https://github.com/octo-org/hello-world", "v1.2.3")),
    # GitLab: nested groups, page URLs after /-/
    ("https://gitlab.com/gitlab-org/gitlab", ("gitlab", "https://gitlab.com/gitlab-org/gitlab", None)),
    ("https://gitlab.com/a/b/c/d.git", ("gitlab", "https://gitlab.com/a/b/c/d", None)),
    ("https://gitlab.com/a/b/c/-/tree/release/notes", ("gitlab", "https://gitlab.com/a/b/c", "release")),
    ("https://gitlab.com/a/b/-/commit/0123456789abcdef", ("gitlab", "https://gitlab.com/a/b", "0123456789abcdef")),
    ("https://gitlab.com/a/b/-/merge_requests/7", ("gitlab", "https://gitlab.com/a/b", None)),
    ("https://gitlab.com/a/b/", ("gitlab", "https://gitlab.com/a/b", None)),
    # Bitbucket Cloud
    ("https://bitbucket.org/atlassian/aui", ("bitbucket", "https://bitbucket.org/atlassian/aui", None)),
    ("https://bitbucket.org/ws/repo.git", ("bitbucket", "https://bitbucket.org/ws/repo", None)),
    ("https://bitbucket.org/ws/repo/src/main/dir", ("bitbucket", "https://bitbucket.org/ws/repo", "main")),
    ("https://bitbucket.org/ws/repo/commits/abcdef1234567", ("bitbucket", "https://bitbucket.org/ws/repo", "abcdef1234567")),
    # a repository may itself be called "src": the marker counts only after the repository's own segments
    ("https://bitbucket.org/ws/src/src/main/", ("bitbucket", "https://bitbucket.org/ws/src", "main")),
    ("https://bitbucket.org/ws/src", ("bitbucket", "https://bitbucket.org/ws/src", None)),
])
def test_addresses_become_one_canonical_form(raw, want):
    assert parse(raw) == want


def test_a_short_name_needs_a_provider_and_defaults_to_github():
    assert parse("octo-org/hello-world") == ("github", "https://github.com/octo-org/hello-world", None)
    assert parse("octo-org/hello-world", "github")[1] == "https://github.com/octo-org/hello-world"
    assert parse("group/sub/proj", "gitlab") == ("gitlab", "https://gitlab.com/group/sub/proj", None)
    assert parse("ws/repo", "bitbucket") == ("bitbucket", "https://bitbucket.org/ws/repo", None)


@pytest.mark.parametrize("raw", [
    "https://gitlab.com.evil.example/a/b", "https://evil.example/gitlab.com/a/b", "https://www.gitlab.com/a/b",
    "https://gitlab.company/a/b", "https://gitlab.com./a/b", "https://bitbucket.org.evil.example/a/b",
    "https://www.bitbucket.org/a/b", "https://api.bitbucket.org/a/b", "https://gitlab.example.org/a/b",
    "https://xn--gitlb-9ua.com/a/b", "https://gítlab.com/a/b", "https://bítbucket.org/a/b",   # punycode / IDN look-alikes
    "https://0x7f000001/a/b", "https://169.254.169.254/a/b", "https://[::1]/a/b",
    "https://localhost/a/b", "https://10.0.0.1/a/b",
])
def test_only_the_three_hosts_are_accepted(raw):
    assert "supported" in refused(raw) or "not allowed" in refused(raw) or "hostname" in refused(raw)


@pytest.mark.parametrize("raw,why", [
    ("http://gitlab.com/a/b", "HTTPS"), ("git://gitlab.com/a/b", "HTTPS"), ("ssh://git@gitlab.com/a/b", "HTTPS"),
    ("git@gitlab.com:a/b.git", "unsupported characters"),
    ("https://user:pw@gitlab.com/a/b", "credentials"), ("https://tok@bitbucket.org/a/b", "credentials"),
    ("https://gitlab.com:8443/a/b", "port"), ("https://bitbucket.org:443/a/b", "port"),
    ("https://gitlab.com/a b/c", "unsupported characters"), ("https://gitlab.com/a\\b/c", "unsupported characters"),
    ("", "required"),
])
def test_unsafe_addresses_are_refused_with_a_reason(raw, why):
    assert why in refused(raw)


@pytest.mark.parametrize("raw", [
    "https://gitlab.com/onlyone", "https://gitlab.com/", "https://bitbucket.org/onlyone", "https://github.com/onlyone",
    "https://gitlab.com/a/../b", "https://gitlab.com/a/./b", "https://gitlab.com/-/b", "https://gitlab.com/.a/b",
    "https://gitlab.com/a/b$", "https://gitlab.com/a/b%20c",
    "https://bitbucket.org/ws/re$po", "https://bitbucket.org/-ws/repo", "https://bitbucket.org/ws/.repo",
    "https://github.com/-bad/repo", "https://github.com/ow_ner/repo",                      # GitHub owners keep their stricter set
    "https://gitlab.com/" + "/".join(["g"] * 20) + "/p",                                   # 21 levels: deeper than GitLab allows
    "https://gitlab.com/a/b.atom", "https://gitlab.com/a.atom/b",
])
def test_bad_paths_are_refused(raw):
    msg = refused(raw)
    assert "of the form" in msg or "unsupported characters" in msg or "supported" in msg or "too many levels" in msg


def test_a_provider_hint_that_disagrees_with_the_address_is_refused():
    assert "GitLab" in refused("https://gitlab.com/a/b", "github")
    assert "GitHub" in refused("https://github.com/a/b", "gitlab")
    assert "not" in refused("https://bitbucket.org/a/b", "gitlab")


def test_too_long_an_address_is_refused():
    assert "too long" in refused("https://gitlab.com/" + "/".join(["g" * 100] * 4))


def test_submission_validates_the_ref_and_lets_an_explicit_branch_win():
    from services.repo_providers import validate_repo_submission
    from services.repo_validation import RepoInputError
    p, url, ref = validate_repo_submission("https://gitlab.com/a/b/-/tree/dev", None)
    assert (p.key, url, ref) == ("gitlab", "https://gitlab.com/a/b", "dev")
    assert validate_repo_submission("https://gitlab.com/a/b/-/tree/dev", "main")[2] == "main"
    assert validate_repo_submission("a/b", None, "gitlab")[2] is None
    for bad in ["--upload-pack=x", "a..b", "/x", ".x", "x.lock", "a b"]:
        with pytest.raises(RepoInputError):
            validate_repo_submission("https://gitlab.com/a/b", bad)


def test_the_original_github_functions_are_unchanged():
    """POST /jobs/github keeps its contract: GitHub only, with GitHub's own message."""
    from services.repo_validation import RepoInputError, validate_repo_request
    assert validate_repo_request("octo-org/hello-world", None) == ("https://github.com/octo-org/hello-world", None)
    with pytest.raises(RepoInputError, match="Only GitHub HTTPS repositories are supported at this time."):
        validate_repo_request("https://gitlab.com/a/b", None)


# --------------------------------------------------------------------------------------------------- tokens

@pytest.mark.parametrize("provider,token", [
    ("github", FAKE_GITHUB_PAT), ("gitlab", GL_TOKEN), ("gitlab", "glpat-" + "x" * 20),
    ("bitbucket", BB_API_TOKEN), ("bitbucket", BB_REPO_TOKEN),
])
def test_each_provider_recognises_its_own_token_shape(provider, token):
    from services.repo_providers import get_provider, validate_token
    assert validate_token(get_provider(provider), f"  {token}\n") == token


@pytest.mark.parametrize("provider,token", [
    # another provider's token, and the old Bitbucket app-password form, are refused
    ("gitlab", FAKE_GITHUB_PAT), ("gitlab", BB_API_TOKEN), ("github", GL_TOKEN), ("github", BB_API_TOKEN),
    ("bitbucket", GL_TOKEN), ("bitbucket", FAKE_GITHUB_PAT), ("bitbucket", "ATBB" + "z" * 36),
    # things that must never be accepted as a header value or smuggle a second credential
    ("gitlab", "glpat-abc"), ("gitlab", "glpat-" + "a" * 20 + "@evil.example/"), ("gitlab", "glpat-" + "a" * 20 + " x"),
    ("gitlab", "glpat-" + "a" * 20 + "\r\nX-Evil: 1"), ("gitlab", "glpat-" + "é" * 20), ("gitlab", "glpat-" + "a" * 400),
    ("bitbucket", "ATATT" + "a" * 20 + "\nX: 1"), ("bitbucket", "ATATT" + "a" * 20 + ":x"), ("bitbucket", "ATATT" + "é" * 24),
    ("gitlab", ""), ("bitbucket", "   "),
])
def test_other_tokens_are_refused_and_never_echoed(provider, token):
    from services.repo_providers import get_provider, validate_token
    from services.repo_validation import RepoInputError
    with pytest.raises(RepoInputError) as e:
        validate_token(get_provider(provider), token)
    msg = str(e.value)
    assert token.strip() == "" or token.strip() not in msg
    assert get_provider(provider).label in msg


# ------------------------------------------------------------------------------------ how git is given the token

def _config(env):
    n = int(env["GIT_CONFIG_COUNT"])
    return {env[f"GIT_CONFIG_KEY_{i}"]: env[f"GIT_CONFIG_VALUE_{i}"] for i in range(n)}


@pytest.mark.parametrize("provider,host,token,user", [
    ("github", "github.com", FAKE_GITHUB_PAT, "x-access-token"),
    ("gitlab", "gitlab.com", GL_TOKEN, "oauth2"),
    ("bitbucket", "bitbucket.org", BB_API_TOKEN, "x-bitbucket-api-token-auth"),
    ("bitbucket", "bitbucket.org", BB_REPO_TOKEN, "x-token-auth"),
])
def test_the_token_is_one_basic_auth_header_scoped_to_its_own_host(provider, host, token, user):
    from services.git_safe import hardened_env
    env = hardened_env(token, provider)
    cfg = _config(env)
    key = f"http.https://{host}/.extraheader"
    assert [k for k in cfg if k.endswith(".extraheader")] == [key]                 # one header, one host, no other
    value = cfg[key]
    assert value.startswith("AUTHORIZATION: basic ")
    assert base64.b64decode(value.rsplit(" ", 1)[1]).decode() == f"{user}:{token}"
    assert cfg["http.followRedirects"] == "false" and cfg["protocol.https.allow"] == "always"
    assert all(token not in v for k, v in env.items()
               if not k.startswith("GIT_CONFIG_VALUE_") and k != "PYTEST_CURRENT_TEST")   # (that one echoes test ids)
    assert not [k for k in _config(hardened_env(None, provider)) if k.endswith(".extraheader")]   # no token, no header


def test_a_clone_of_each_provider_sends_its_token_to_that_provider_only(monkeypatch):
    import services.repo_clone as rc
    for url, token, provider in [("https://gitlab.com/group/sub/proj", GL_TOKEN, "gitlab"),
                                 ("https://bitbucket.org/ws/repo", BB_REPO_TOKEN, "bitbucket"),
                                 ("https://github.com/octo-org/hello-world", FAKE_GITHUB_PAT, "github")]:
        calls = []

        class Result:
            stdout = b"ref: refs/heads/main\tHEAD\n"
            stderr = b""

        def fake(args, *, cwd=None, timeout, should_stop=None, token=None, watch=None, provider="github"):
            calls.append((list(args), token, provider))
            return Result()
        monkeypatch.setattr(rc, "run_git", fake)
        d = rc.clone_repo_to_temp(url, None, token=token)
        shutil.rmtree(d, ignore_errors=True)
        from services.repo_providers import get_provider
        git_url = get_provider(provider).clone_url(url)                            # GitLab wants .git; the others take the bare URL
        assert git_url == (url + ".git" if provider == "gitlab" else url)
        assert any(a[0] == "ls-remote" and git_url in a for a, _, _ in calls)
        assert any(a[0] == "clone" and git_url in a for a, _, _ in calls)          # cloned that host's URL, nothing else
        for args, t, prov in calls:
            assert token not in " ".join(args)
            if t is not None:
                assert (t, prov) == (token, provider), args
        assert any(t == token for _, t, _ in calls)


def test_a_clone_refuses_the_wrong_providers_token_and_a_foreign_host(monkeypatch):
    import services.repo_clone as rc
    monkeypatch.setattr(rc, "run_git", lambda *a, **k: (_ for _ in ()).throw(AssertionError("git must not run")))
    with pytest.raises(RuntimeError, match="Refusing to clone: The GitLab access token"):
        rc.clone_repo_to_temp("https://gitlab.com/a/b", None, token=FAKE_GITHUB_PAT)
    with pytest.raises(RuntimeError, match="Refusing to clone: The Bitbucket access token"):
        rc.clone_repo_to_temp("https://bitbucket.org/a/b", None, token=GL_TOKEN)
    with pytest.raises(RuntimeError, match="Refusing to clone"):
        rc.clone_repo_to_temp("https://gitlab.example.org/a/b", None)


def test_not_found_messages_name_the_provider():
    from services.repo_clone import _not_accessible
    from services.repo_providers import BITBUCKET, GITLAB
    assert "GitLab access token" in _not_accessible(GITLAB, None) and "not found" in _not_accessible(GITLAB, None).lower()
    assert "Bitbucket access token" in _not_accessible(BITBUCKET, None)
    assert "does not have read access" in _not_accessible(GITLAB, GL_TOKEN)


def test_log_redaction_masks_gitlab_and_atlassian_tokens():
    from services.redaction import redact
    text = f"clone failed with {GL_TOKEN} and {BB_API_TOKEN} and {BB_REPO_TOKEN}"
    out = redact(text)
    assert GL_TOKEN not in out and BB_API_TOKEN not in out and BB_REPO_TOKEN not in out


# --------------------------------------------------------------------------------------------- the API

def _post(client, user, repo, *, token=None, provider=None, **kw):
    body = {"repo": repo, **kw}
    if provider:
        body["provider"] = provider
    if token is not None:
        body["access_token"] = token
    return client.post("/jobs/repo", json=body, headers=user.headers)


@pytest.mark.parametrize("repo,provider,url,key", [
    ("https://github.com/octo-org/hello-world", None, "https://github.com/octo-org/hello-world", "github"),
    ("octo-org/hello-world", None, "https://github.com/octo-org/hello-world", "github"),
    ("https://gitlab.com/group/sub/proj", None, "https://gitlab.com/group/sub/proj", "gitlab"),
    ("group/sub/proj", "gitlab", "https://gitlab.com/group/sub/proj", "gitlab"),
    ("https://bitbucket.org/ws/repo/src/main/", None, "https://bitbucket.org/ws/repo", "bitbucket"),
    ("ws/repo", "bitbucket", "https://bitbucket.org/ws/repo", "bitbucket"),
])
def test_repo_endpoint_creates_a_job_per_provider(client, db, verified_user, repo, provider, url, key):
    from s0.models import Job
    r = _post(client, verified_user, repo, provider=provider)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["provider"] == key and body["repo_url"] == url
    job = db.get(Job, body["id"])
    assert (job.provider, job.repo_url) == (key, url)
    listed = client.get("/jobs", headers=verified_user.headers).json()["items"]
    assert [i["provider"] for i in listed if i["id"] == body["id"]] == [key]


def test_a_ref_in_a_pasted_page_url_is_stored(client, db, verified_user):
    from s0.models import Job
    r = _post(client, verified_user, "https://gitlab.com/a/b/-/tree/release")
    assert r.status_code == 201 and db.get(Job, r.json()["id"]).branch == "release"
    r = _post(client, verified_user, "https://bitbucket.org/ws/repo/src/dev/", branch="main")
    assert r.status_code == 201 and db.get(Job, r.json()["id"]).branch == "main"      # an explicit branch wins


@pytest.mark.parametrize("repo,provider", [
    ("https://gitlab.example.org/a/b", None), ("https://evil.example/a/b", None), ("https://gitlab.com.evil.example/a/b", None),
    ("http://gitlab.com/a/b", None), ("https://user:pw@gitlab.com/a/b", None), ("https://gitlab.com/onlyone", None),
    ("https://gitlab.com/a/b", "github"), ("https://github.com/a/b", "bitbucket"), ("onlyone", "gitlab"),
])
def test_repo_endpoint_refuses_unsafe_or_unsupported_input(client, db, verified_user, repo, provider):
    from sqlalchemy import func, select
    from s0.models import Job
    r = _post(client, verified_user, repo, provider=provider)
    assert r.status_code == 422 and r.json()["error"] == "invalid_repository", r.text
    assert db.scalar(select(func.count()).select_from(Job)) == 0


def test_repo_endpoint_refuses_an_unknown_provider_and_extra_fields(client, verified_user):
    assert _post(client, verified_user, "a/b", provider="sourcehut").status_code == 422
    assert client.post("/jobs/repo", json={"repo": "a/b", "github_token": FAKE_GITHUB_PAT},
                       headers=verified_user.headers).status_code == 422
    assert client.post("/jobs/repo", json={"repo": "a/b", "subpath": "src"}, headers=verified_user.headers).status_code == 422


@pytest.mark.parametrize("repo,token", [
    ("https://gitlab.com/a/b", FAKE_GITHUB_PAT), ("https://github.com/a/b", GL_TOKEN),
    ("https://bitbucket.org/a/b", GL_TOKEN), ("https://gitlab.com/a/b", "glpat-short"),
])
def test_repo_endpoint_refuses_a_token_of_the_wrong_shape_without_echoing_it(client, db, redis_conn, verified_user, repo, token):
    from sqlalchemy import func, select
    from s0.models import Job
    r = _post(client, verified_user, repo, token=token)
    assert r.status_code == 422 and r.json()["error"] == "invalid_token", r.text
    assert token not in r.text
    assert db.scalar(select(func.count()).select_from(Job)) == 0
    assert list(redis_conn.scan_iter(match="pviz:jobtoken:*")) == []


@pytest.mark.parametrize("repo,token", [
    ("https://gitlab.com/a/b", GL_TOKEN), ("https://bitbucket.org/ws/repo", BB_REPO_TOKEN),
    ("https://bitbucket.org/ws/repo", BB_API_TOKEN),
])
def test_a_private_job_keeps_its_token_encrypted_and_out_of_everything_else(client, db, redis_conn, verified_user, repo, token):
    from services.job_secrets import load_job_token
    from test_private_repos import _db_contains
    r = _post(client, verified_user, repo, token=token)
    assert r.status_code == 201, r.text
    jid = r.json()["id"]
    assert token not in r.text and "access_token" not in r.text
    assert load_job_token(jid) == (token, True)
    assert valkey_contains(redis_conn, token) == []
    assert _db_contains(db, token) == []


def test_the_github_endpoint_still_means_github_only(client, db, verified_user):
    r = client.post("/jobs/github", json=job_payload("https://gitlab.com/a/b"), headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_repository"
    assert "Only GitHub HTTPS repositories are supported at this time." in r.text
    r = client.post("/jobs/github", json=job_payload("octo-org/hello-world"), headers=verified_user.headers)
    assert r.status_code == 201 and r.json()["provider"] == "github"
    r = client.post("/jobs/github", json=job_payload(github_token=GL_TOKEN), headers=verified_user.headers)
    assert r.status_code == 422 and r.json()["error"] == "invalid_token"


def test_the_same_idempotency_key_replays_across_both_endpoints_for_github_and_not_across_providers(client, verified_user):
    h = {**verified_user.headers, "Idempotency-Key": "provider-key-1"}
    first = client.post("/jobs/repo", json={"repo": "https://github.com/octo-org/hello-world"}, headers=h)
    assert first.status_code == 201
    again = client.post("/jobs/github", json=job_payload("octo-org/hello-world"), headers=h)
    assert again.status_code == 200 and again.json()["id"] == first.json()["id"]       # GitHub keeps one fingerprint
    other = client.post("/jobs/repo", json={"repo": "https://gitlab.com/octo-org/hello-world"}, headers=h)
    assert other.status_code in (409, 422), other.text                                  # a different repository: a conflict


def test_unverified_accounts_cannot_use_the_new_endpoint(client, unverified_user):
    r = client.post("/jobs/repo", json={"repo": "a/b"}, headers=unverified_user.headers)
    assert r.status_code == 403


def test_the_worker_names_the_providers_token_when_it_has_expired():
    import inspect
    import workers.analysis_task as at
    assert "get_provider(job.provider).label" in inspect.getsource(at._run_attempt)
